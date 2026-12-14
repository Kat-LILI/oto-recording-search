"""Classroom HTTPS ingress for Oto. A single presenter and a shared, temporary library."""
from datetime import datetime, timezone, timedelta
from http.cookies import SimpleCookie
from urllib.parse import parse_qs
import asyncio, hashlib, json, os, re, secrets, time, threading
from collections import deque
from pathlib import Path
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, PlainTextResponse
from starlette.requests import Request
from .main import app as core, api, response, UPLOAD_SLOT, Problem, MAX_BYTES, File, UploadFile
import uvicorn

origin = os.environ["OTO_ROOM_ORIGIN"].strip()
pin_hash = os.environ["OTO_ROOM_HASH"].lower()
end = int(os.environ["OTO_ROOM_END"])
live = api.store.remote
if live:
    if not re.fullmatch(r"https://[a-z0-9]{8,18}\.execute-api\.ap-northeast-2\.amazonaws\.com",origin):
        raise RuntimeError("Missing the expected Seoul HTTPS origin")
else:
    if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{3,4}",origin):
        raise RuntimeError("Local rehearsal only")
if not re.fullmatch(r"[a-f0-9]{64}",pin_hash) or not 0 < end-time.time() < 43200:
    raise RuntimeError("Invalid classroom access configuration or deadline")
cookie = "__Host-oto_class" if live else "oto_test"
sessions = {}
failures = deque()
clock = datetime.fromtimestamp(end,timezone(timedelta(hours=9))).strftime("%H시 %M분")
locked_headers = {"Cache-Control":"no-store, private","Referrer-Policy":"same-origin",
                  "Content-Security-Policy":"default-src 'none'; form-action 'self'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
                  "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","X-Robots-Tag":"noindex, nofollow"}
login_form = Path(__file__).with_name('classroom.html').read_text('utf-8')
def login_page(msg="",status=200):
    doc=login_form.replace("[[NOTICE]]",msg).replace("[[UNTIL]]",clock).replace("[[PLACE]]","AWS 서울" if live else "이 컴퓨터에서 시험 중")
    return HTMLResponse(doc,status_code=status,headers=locked_headers)
def reject(status,message):
    return JSONResponse({"error":{"message":message}}, status_code=status, headers=locked_headers)
def read_cookie(request):
    return request.cookies.get(cookie,"")
def valid_key(text):
    raw=text.strip().replace("-","").replace(" ","").upper()
    return secrets.compare_digest(hashlib.sha256(raw.encode()).hexdigest(),pin_hash)

PART=4*1024*1024
# No files outside the session. Incomplete transfers are anonymous memory buffers.
chunks={}
chunk_lock=threading.Lock()

def clean_parts(now,owner=None):
    with chunk_lock:
        for key,buf in list(chunks.items()):
            if key[0]==owner or buf["until"] < now:
                chunks.pop(key,None)

@core.post("/room/part/{upload_id}/{position}/{count}")
def part(request: Request, upload_id:str, position:int, count:int, file:UploadFile=File(...)):
    if not api.ready:
        raise Problem(503,"WARMING","아직 모델을 준비하고 있어요.")
    if not re.fullmatch(r"[a-f0-9]{32}",upload_id) or not 0<=position<count<=25:
        raise Problem(422,"PART","파일을 다시 선택해 주세요.")
    piece=file.file.read(PART+1)
    if not (0<len(piece)<=PART) or (position<count-1 and len(piece)!=PART):
        raise Problem(413,"PART_SIZE","전송 단위를 확인해 주세요.")
    key=(request.scope["room_id"],upload_id)
    with chunk_lock:
        if position==0:
            if len(chunks)>=2 and key not in chunks:
                raise Problem(429,"SLOTS","다른 파일이 전송 중이에요. 잠시 후 다시 시도해 주세요.")
            chunks[key]=dict(name=file.filename, count=count, data=bytearray(),until=time.time()+120)
        acc=chunks.get(key)
        if not acc or (len(acc["data"]),acc["name"],acc["count"])!=(position*PART,file.filename,count):
            raise Problem(409,"PART_ORDER","전송이 끊겼어요. 녹음을 다시 선택해 주세요.")
        acc["data"].extend(piece)
        acc["until"]=time.time()+120
        if position+1<count:
            return response(request,accepted=position+1)
        chunks.pop(key,None)
    with UPLOAD_SLOT:
        item,reused=api.create(bytes(acc["data"]),file.filename or "",request.state.uid)
    request.state.rid=item["id"]
    return response(request,200 if item["status"]=="completed" else 202,recording=item,reused=reused)

async def gate(scope,receive,send):
    if scope["type"]=="lifespan":
        return await core(scope,receive,send)
    if scope["type"]!="http":
        return
    async def finish(resp):
        return await resp(scope,receive,send)
    req=Request(scope,receive)
    path=scope.get("path","")
    method=scope.get("method","")
    if path=="/room/internal" and method=="GET" and scope["client"][0] in {"127.0.0.1","::1"}:
        return await finish(PlainTextResponse("ready" if api.ready else "starting",200 if api.ready else 503))
    now=time.time()
    if now>=end:
        return await finish(reject(410,"오늘 시연이 끝났습니다."))
    if method not in {"GET","POST","DELETE","HEAD"} or len(path)>220 or not path.startswith("/") or path.startswith("//"):
        return await finish(reject(404,"잘못된 요청입니다."))
    for x,expires in list(sessions.items()):
        if now>=expires:
            sessions.pop(x,None)
            clean_parts(now,x)
    clean_parts(now)
    while failures and failures[0]<now-60:
        failures.popleft()
    source=req.headers.get("origin")
    site=req.headers.get("sec-fetch-site","")
    if (source is not None and source!=origin) or (method in {"POST","DELETE"} and (source!=origin or site not in {"","same-origin"})):
        return await finish(reject(403,"오토 화면에서 다시 시도해 주세요."))
    if method=="POST" and path=="/room/enter":
        if len(failures)>=8:
            return await finish(login_page("입력 횟수가 많습니다. 1분 뒤 다시 시도하세요.",429))
        raw=bytearray()
        if req.headers.get("content-type","").split(";")[0]!="application/x-www-form-urlencoded":
            return await finish(reject(400,"올바른 접속 화면을 열어 주세요."))
        async for b in req.stream():
            if len(raw)+len(b)>256:
                return await finish(reject(413,"접속번호가 너무 깁니다."))
            raw.extend(b)
        code=parse_qs(bytes(raw).decode("utf8",errors="ignore")).get("pin",[""])[0]
        if not valid_key(code):
            failures.append(now)
            return await finish(login_page("접속번호가 맞지 않아요. 다시 확인해 주세요.",401))
        if len(sessions)>=10:
            old=min(sessions,key=sessions.get)
            sessions.pop(old,None)
            clean_parts(now,old)
        token=secrets.token_urlsafe(32)
        sessions[token]=min(end,now+1800)
        res=RedirectResponse("/",303,headers=locked_headers)
        res.set_cookie(cookie,token,secure=live,httponly=True,samesite="strict",path="/")
        return await finish(res)
    key=read_cookie(req)
    if path=="/room/exit" and method=="POST":
        sessions.pop(key,None)
        clean_parts(now,key)
        res=JSONResponse({"ended":True},headers=locked_headers)
        res.delete_cookie(cookie,path="/",secure=live,httponly=True,samesite="strict")
        res.headers["Clear-Site-Data"]='"cache", "cookies", "storage"' if live else '"cache"'
        return await finish(res)
    if key not in sessions:
        if path=="/" and method=="GET": return await finish(login_page())
        return await finish(reject(401,"시연 접속번호를 입력해 주세요."))
    if site=="cross-site" and path!="/":
        return await finish(reject(403,"오토 창에서 다시 시도해 주세요."))
    chunked=path.startswith("/room/part/")
    if method in {"POST","DELETE"}:
        limit=(PART+65536) if (chunked or path=="/recordings") else 8192
        provided=req.headers.get("content-length","")
        if provided and (not provided.isdigit() or len(provided)>9 or int(provided)>limit):
            return await finish(reject(413,"요청이 너무 커요. 오토 화면에서 다시 선택해 주세요."))
        data=bytearray()
        async for buf in req.stream():
            if len(data)+len(buf)>limit:
                return await finish(reject(413,"파일을 나눠서 전송할 수 있도록 화면을 새로고침하세요."))
            data.extend(buf)
        delivered=False
        async def fixed_receive():
            nonlocal delivered
            if not delivered:
                delivered=True
                return {"type":"http.request","body":bytes(data),"more_body":False}
            return await receive()
        getbody=fixed_receive
    else: getbody=receive
    # The inner app sees only a validated internal request, never outside forwarding headers.
    headers=[(a,b) for a,b in scope["headers"] if a.lower() in {b"content-type",b"range",b"if-range",b"accept",b"sec-fetch-site",b"user-agent"}]
    headers.append((b"host",b"127.0.0.1:8000"))
    if method in {"POST","DELETE"}: headers.append((b"content-length",str(len(data)).encode()))
    if source: headers.append((b"origin",b"http://127.0.0.1:8000"))
    internal=dict(scope, headers=headers, room_id=key, room_end=end)
    return await core(internal,getbody,send)

def run():
    # Standalone task only. Stop even if the operator laptop goes offline.
    server=uvicorn.Server(uvicorn.Config(gate,host="0.0.0.0",port=8000,proxy_headers=False,access_log=False,timeout_graceful_shutdown=6,ws="none"))
    def expire():
        time.sleep(max(0,end-time.time()))
        server.should_exit=True
        time.sleep(15)
        os._exit(0)
    threading.Thread(target=expire,name="end-demo",daemon=True).start()
    server.run()
if __name__=="__main__": run()
