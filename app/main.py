"""Oto, single-process local / SSM classroom demo. Do not expose to the internet."""
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
import time
import threading
from urllib.parse import urlsplit
import uuid

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException
from filelock import FileLock

from .engine import Engine, Problem, MAX_BYTES, VERSION, elapsed
from .service import Service, playback_key, MIME, RID, log
from .retrieval import requested_fact, LABELS
from .storage import make_store
from .schedule import intent

STATIC = Path(__file__).parent / "static"
api = Service(make_store(), Engine())


@asynccontextmanager
async def lifespan(app):
    owner = None
    if not api.store.remote:
        owner = FileLock(str(api.store.root / "owner.lock"), timeout=0)
        owner.acquire()
    thread = threading.Thread(target=api.serve, name="oto-worker", daemon=True)
    thread.start()
    try:
        yield
    finally:
        api.stopping.set()
        thread.join(timeout=3)
        if owner:
            owner.release()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def response(req, status=200, **fields):
    return JSONResponse(dict(request_id=req.state.uid, model_version=VERSION,
                             latency_ms=elapsed(req.state.begin), **fields), status_code=status)


def error(req, status, code, message):
    req.state.err = code
    return response(req, status, error=dict(code=code, message=message))


@app.exception_handler(Problem)
async def problem(req, exc):
    return error(req, exc.status, exc.code, exc.message)


@app.exception_handler(HTTPException)
async def http_error(req, exc):
    return error(req, exc.status_code, "HTTP_ERROR", "요청 경로 또는 입력을 확인해 주세요.")


@app.exception_handler(RequestValidationError)
async def bad_input(req, exc):
    return error(req, 422, "BAD_INPUT", "올바른 파일이나 질문을 입력해 주세요.")


def guard(req):
    # Only loopback hostnames are supported, even when the port is forwarded by SSM.
    if req.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise Problem(403, "HOST", "로컬 접속 주소를 사용해 주세요.")
    origin = req.headers.get("origin")
    if origin and urlsplit(origin).netloc.lower() != req.headers.get("host", "").lower():
        raise Problem(403, "ORIGIN", "같은 창에서 다시 시도해 주세요.")
    if req.headers.get("sec-fetch-site") == "cross-site" and req.url.path != "/":
        raise Problem(403, "ORIGIN", "오토 화면에서 다시 시도해 주세요.")
    if req.method == "POST":
        if req.url.path == "/recordings" and "content-length" not in req.headers:
            raise Problem(411, "LENGTH_REQUIRED", "파일 크기를 확인할 수 없습니다. 파일을 다시 선택해 주세요.")
        maximum = MAX_BYTES + 65536 if req.url.path == "/recordings" or (req.url.path.startswith("/room/part/") and "room_id" in req.scope) else 8192
        if int(req.headers.get("content-length", 0)) > maximum:
            raise Problem(413, "TOO_LARGE", "요청이 너무 큽니다. 파일은 100 MiB 이하로 올려 주세요.")
    if (req.url.path.startswith("/recordings") or req.url.path == "/compare") and not api.ready:
        raise Problem(503, "WARMING", "모델을 준비 중입니다. 잠시 후 다시 시도해 주세요.")


@app.middleware("http")
async def audit(request, call_next):
    s = request.state
    s.begin, s.uid, s.err, s.rid, s.search_ms = time.perf_counter(), uuid.uuid4().hex, None, None, None
    try:
        guard(request)
        res = await call_next(request)
    except Problem as exc:
        res = await problem(request, exc)
    except Exception as exc:
        log("error", request_id=s.uid, error_type=type(exc).__name__)
        res = error(request, 503, "UNAVAILABLE", "요청을 완료하지 못했습니다. 잠시 후 다시 시도해 주세요.")
    res.headers["X-Request-ID"] = s.uid
    res.headers["Cache-Control"] = "no-store"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "media-src 'self' blob: https://*.amazonaws.com; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
    route = getattr(request.scope.get("route"), "path", "/other")
    log("http", request_id=s.uid, method=request.method, path=route, status=res.status_code,
        latency_ms=elapsed(s.begin), search_ms=s.search_ms, recording_id=s.rid, error_type=s.err,
        **getattr(s, "search_stats", {}))
    return res


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health(request: Request):
    if not api.ready:
        request.state.err = "WARMING"
    info = {"bucket_sha256": sha256(api.store.bucket.encode("utf8")).hexdigest()} if api.store.remote else {}
    return response(request, 200 if api.ready else 503, ready=api.ready,
                    storage="s3" if api.store.remote else "local", interface="351-r2", classroom="room_id" in request.scope, **info)


@app.get("/recordings")
def recordings(request: Request):
    return response(request, recordings=api.list())


UPLOAD_SLOT = threading.BoundedSemaphore(1)


@app.post("/recordings")
def upload(request: Request, file: UploadFile = File(...)):
    with UPLOAD_SLOT:
        data = file.file.read(MAX_BYTES + 1)
        item, reused = api.create(data, file.filename or "", request.state.uid)
    request.state.rid = item["id"]
    return response(request, 200 if item["status"] == "completed" else 202, recording=item, reused=reused)


@app.get("/recordings/{id}")
def detail(request: Request, id: str):
    result = api.describe(id)
    request.state.rid = id
    return response(request, **result)


@app.get("/recordings/{id}/audio")
def audio(request: Request, id: str):
    job = api.job(id)
    request.state.rid = id
    if api.store.remote or job["status"] != "completed":
        raise Problem(409, "NOT_READY", "녹음을 다시 선택해 주세요.")
    key = playback_key(job)
    return FileResponse(api.store.root / key, media_type=MIME[key.rsplit(".", 1)[1]])


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str


class Compare(Search):
    recording_ids: list[str] = Field(min_length=2, max_length=5)


def validate_question(text):
    question = text.strip()
    if not 1 <= len(question) <= 300:
        raise Problem(422, "BAD_QUESTION", "질문을 1자 이상 300자 이하로 입력해 주세요.")
    return question


def hint(question):
    return LABELS.get(requested_fact(question))


@app.post("/recordings/{id}/search")
def search(request: Request, id: str, payload: Search):
    t = time.perf_counter()
    question = validate_question(payload.question)
    job = api.job(id)
    request.state.rid = id
    matches = api.engine.search(api.index(job), question)
    request.state.search_ms = elapsed(t)
    request.state.search_stats = {"recording_count": 1, "hit_count": len(matches)}
    mode = intent(question)
    return response(request, matches=matches, search_mode="schedule" if mode else "semantic", schedule_kind=mode,
                    search_ms=request.state.search_ms, expected_unit=hint(question))


@app.post("/compare")
def compare(request: Request, payload: Compare):
    """Rank each explicitly requested source independently with one query embedding."""
    t = time.perf_counter()
    ids = payload.recording_ids
    question = validate_question(payload.question)
    if len(set(ids)) != len(ids) or not all(RID.fullmatch(i) for i in ids):
        raise Problem(422, "BAD_SELECTION", "서로 다른 녹음을 2~5개 선택해 주세요.")
    mode = intent(question)
    vector = None if mode else api.engine.query_vector(question)
    groups = []
    for rid in ids:
        try:
            job = api.job(rid)
            idx = api.index(job)
        except Problem as exc:
            if exc.status not in (404, 409):
                raise
            groups.append(dict(recording_id=rid, status="unavailable", matches=[], reason=exc.code))
            continue
        hits = api.engine.search(idx, question, vector=vector)
        groups.append(dict(recording_id=rid, status="matched" if hits else "no_match",
                           filename=job["filename"], matches=hits[:1]))
    request.state.search_ms = elapsed(t)
    request.state.search_stats = {"recording_count": len(ids),
                                  "hit_count": sum(bool(g["matches"]) for g in groups)}
    return response(request, groups=groups, search_mode="schedule" if mode else "semantic", schedule_kind=mode,
                    search_ms=request.state.search_ms, expected_unit=hint(question))


@app.delete("/recordings/{id}")
def delete(request: Request, id: str):
    api.remove(id)
    request.state.rid = id
    return response(request, deleted=True)
