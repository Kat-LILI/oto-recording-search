"""Single-owner job processor. A 202 always has an audio object and a persisted job."""
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import re
import sys
import threading
import time
import uuid

from .engine import INDEX_VERSION, VERSION, Problem, pcm16, wav_preview, RATE, FORMATS, PREVIEW

RID = re.compile("[a-f0-9]{32}")
MAX_ATTEMPTS = 2
PENDING = {"queued", "processing"}
MIME = FORMATS
LOG_LOCK = threading.Lock()


def log(event, **fields):
    line = json.dumps(dict(event=event, timestamp=datetime.now(timezone.utc).isoformat(),
                           model_version=VERSION, **fields), ensure_ascii=True)
    with LOG_LOCK:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def public(job):
    return {key: val for key, val in job.items() if key not in {"run", "fmt", "request_id", "index_version"}}


def key_for(rid):
    if not isinstance(rid, str) or not RID.fullmatch(rid):
        raise Problem(404, "NOT_FOUND", "녹음을 찾을 수 없습니다.")
    return f"jobs/{rid}.json"


def audio_key(job):
    return "audio/" + job["id"] + "." + job["fmt"]


def playback_key(job):
    if job["fmt"] in PREVIEW:
        return "audio/" + job["id"] + ".play.wav"
    return audio_key(job)


def results_key(rid):
    return f"results/{rid}.json"


def expired(job):
    return datetime.now(timezone.utc) - datetime.fromisoformat(job["created_at"]) >= timedelta(days=7)


class Service:
    def __init__(self, store, engine):
        self.store, self.engine = store, engine
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.progress = {}
        self.ready = False

    def save(self, job):
        self.store.write(key_for(job["id"]), job)
        stats = {k: job[k] for k in ("processing_ms", "asr_ms", "index_ms") if k in job}
        log("job", status=job["status"], attempt=job["attempts"], recording_id=job["id"],
            request_id=job["request_id"], error_type=job.get("error", {}).get("code"), **stats)

    def job(self, rid):
        job = self.store.read(key_for(rid))
        if not job or expired(job):
            raise Problem(404, "NOT_FOUND", "녹음을 찾을 수 없습니다. 삭제되었거나 보관 기간이 지났습니다.")
        return job

    def visible(self, job):
        item = public(job)
        if job["status"] == "processing":
            item["progress"] = self.progress.get(job["run"], 0)
        return item

    def list(self):
        return sorted((self.visible(j) for j in self.store.all_jobs() if not expired(j)),
                      key=lambda j: j["created_at"], reverse=True)

    def index(self, job):
        if job["status"] != "completed":
            raise Problem(409, "NOT_READY", "녹음 처리가 끝난 뒤 다시 검색해 주세요.")
        if job["index_version"] != INDEX_VERSION:
            raise Problem(409, "VERSION_CHANGED", "처리 방식이 변경됐습니다. 원본을 다시 올려 주세요.")
        result = self.store.read(results_key(job["id"]))
        if not result or result["run"] != job["run"]:
            raise Problem(409, "INDEX_MISSING", "검색 결과가 만료됐습니다. 원본을 다시 올려 주세요.")
        return result

    def describe(self, rid):
        item = self.job(rid)
        data = self.index(item) if item["status"] == "completed" else {}
        return dict(recording=self.visible(item), segments=data.get("segments", []),
                    peaks=data.get("peaks", []),
                    audio_url=self.store.url(playback_key(item), rid) if data else None)

    def create(self, blob, name, request_id):
        name = re.sub(r"[\x00-\x1f\x7f]", "", name.replace("\\", "/").split("/")[-1]).strip()[-160:]
        ext = name.rsplit(".", 1)[-1].lower()
        if "." not in name or ext not in MIME:
            raise Problem(415, "BAD_TYPE", "M4A, MP3, WAV, AAC, FLAC, OGG 중 하나를 선택해 주세요.")
        pcm, fmt = pcm16(blob)
        if fmt != ext:
            raise Problem(415, "BAD_TYPE", "파일 이름의 확장자와 실제 음성 형식이 다릅니다.")
        rid = sha256(INDEX_VERSION.encode() + b"\0" + blob).hexdigest()[:32]
        with self.lock:
            current = self.store.read(key_for(rid))
            if current and not expired(current):
                if current["status"] == "processing":
                    return public(current), True
                if current["status"] == "queued":
                    self.store.send(rid)  # Re-deliver if the original dispatch was interrupted.
                    return public(current), True
                if current["status"] == "completed" and self.store.read(results_key(rid)):
                    return public(current), True
            item = dict(id=rid, filename=name, fmt=fmt, request_id=request_id, index_version=INDEX_VERSION,
                        status="queued", attempts=0, duration_seconds=round(len(pcm)/(2*RATE), 3),
                        created_at=datetime.now(timezone.utc).isoformat(), run=uuid.uuid4().hex)
            self.store.put(audio_key(item), blob, MIME[fmt])
            try:
                if fmt in PREVIEW:
                    self.store.put(playback_key(item), wav_preview(pcm), MIME["wav"])
                self.save(item)
            except Exception:
                self.store.remove(audio_key(item))
                if fmt in PREVIEW:
                    self.store.remove(playback_key(item))
                raise
            self.store.send(rid)
            return public(item), False

    def remove(self, rid):
        with self.lock:
            item = self.store.read(key_for(rid))
            if not item:
                raise Problem(404, "NOT_FOUND", "녹음을 찾을 수 없습니다.")
            self.store.remove(audio_key(item))
            if item["fmt"] in PREVIEW:
                self.store.remove(playback_key(item))
            self.store.remove(results_key(rid))
            self.store.remove(key_for(rid))

    def finalize(self, job, result):
        job.update(status="completed", **{k: result[k] for k in ("processing_ms", "asr_ms", "index_ms")})
        self.save(job)

    def fail(self, job, detail):
        job.update(status="failed", error=detail)
        self.save(job)

    def reconcile(self, startup=False):
        with self.lock:
            for job in self.store.all_jobs():
                rid = job["id"]
                if expired(job):
                    self.remove(rid)
                elif startup and job["status"] in PENDING:
                    self.store.send(rid)

    def process(self, rid):
        if not isinstance(rid, str) or not RID.fullmatch(rid):
            log("discard", error_type="INVALID_MESSAGE")
            return
        with self.lock:
            job = self.store.read(key_for(rid))
            if not job or job["status"] not in PENDING or expired(job):
                return
            if job["index_version"] != INDEX_VERSION:
                self.fail(job, dict(code="VERSION_CHANGED", message="처리 방식이 변경됐습니다. 다시 올려 주세요."))
                return
            prev = self.store.read(results_key(rid))
            if prev and job["run"] == prev["run"]:
                self.finalize(job, prev)
                return
            if job["attempts"] >= MAX_ATTEMPTS:
                self.fail(job, dict(code="INTERRUPTED", message="처리가 두 번 중단됐습니다. 다시 올려 주세요."))
                return
            blob = self.store.get(audio_key(job))
            if not blob:
                self.fail(job, dict(code="MISSING_AUDIO", message="원본 녹음을 찾지 못했습니다. 다시 올려 주세요."))
                return
            job.update(status="processing", attempts=job["attempts"]+1)
            self.save(job)

        result = failure = None
        try:
            def update_progress(pct):
                self.progress[job["run"]] = pct
            self.engine.progress = update_progress
            result = self.engine.index(blob)
        except Problem as exc:
            failure = exc.detail()
        except Exception as exc:
            log("error", recording_id=rid, request_id=job["request_id"], error_type=type(exc).__name__)
            failure = dict(code="INDEX_ERROR", message="녹음을 처리할 수 없습니다. 잠시 후 다시 시도해 주세요.")
        finally:
            self.engine.progress = None
            self.progress.pop(job["run"], None)
        with self.lock:
            latest = self.store.read(key_for(rid))
            if not latest or latest["run"] != job["run"]:
                return  # Deleted or replaced while the CPU was working.
            if failure:
                self.fail(job, failure)
            else:
                self.store.write(results_key(rid), dict(run=job["run"], **result))
                self.finalize(job, result)

    def heartbeat(self, handle, finished):
        while not finished.wait(45):
            try:
                self.store.extend(handle)
            except Exception as exc:
                log("visibility", error_type=type(exc).__name__)

    def serve(self):
        try:
            self.engine.load()
            self.reconcile(startup=True)
        except Exception as exc:
            log("startup", status="failed", error_type=type(exc).__name__)
            return
        self.ready = True
        log("startup", status="ready", storage="s3" if self.store.remote else "local")
        cleanup = time.monotonic() + 3600
        while not self.stopping.is_set():
            try:
                if time.monotonic() >= cleanup:
                    self.reconcile()
                    cleanup = time.monotonic() + 3600
                task = self.store.receive()
                if task:
                    rid, handle = task
                    done = threading.Event()
                    if self.store.remote:
                        threading.Thread(target=self.heartbeat, args=(handle, done), daemon=True).start()
                    try:
                        self.process(rid)
                        self.store.ack(handle)
                    finally:
                        done.set()
            except Exception as exc:
                log("worker", status="retry", error_type=type(exc).__name__)
                self.stopping.wait(3)
                if not self.store.remote and not self.stopping.is_set():
                    try:
                        self.reconcile(startup=True)
                    except OSError:
                        log("storage", status="unavailable")
        self.ready = False
