"""Loopback-only client, never forwards recordings on redirect."""
import http.client
import json
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid


class Client:
    def __init__(self, url):
        parsed = urlsplit(url)
        if parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1") or parsed.path.strip("/"):
            raise ValueError("Use localhost or the local end of an SSM tunnel.")
        self.addr = parsed.hostname, parsed.port or 80

    def call(self, method, path, data=None, headers=None, expect=(200,), raw=False):
        conn = http.client.HTTPConnection(*self.addr, timeout=80)
        try:
            if isinstance(data, dict):
                headers = {"Content-Type": "application/json"}
                data = json.dumps(data, ensure_ascii=False).encode()
            conn.request(method, path, data, headers or {})
            res = conn.getresponse()
            blob = res.read()
            if res.status not in expect:
                raise ValueError(f"HTTP {res.status} (request {res.getheader('X-Request-ID')})")
            if raw:
                return res.status, blob
            d = json.loads(blob)
            assert d["request_id"] == res.getheader("X-Request-ID")
            return res.status, d
        finally:
            conn.close()

    def upload(self, source, name=None, expect=(200, 202)):
        if isinstance(source, bytes):
            data = source
        else:
            data = Path(source).read_bytes()
            name = name or Path(source).name
        if not name or any(x in name for x in ['"', "\r", "\n"]):
            raise ValueError("Filename")
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode() + data + f"\r\n--{boundary}--\r\n".encode()
        return self.call("POST", "/recordings", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}, expect)

    def detail(self, rid):
        return self.call("GET", "/recordings/" + rid)[1]

    def wait(self, rid, statuses=("completed",), timeout=300):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            d = self.detail(rid)
            item = d["recording"]
            if item["status"] in statuses:
                return d
            if item["status"] == "failed":
                raise RuntimeError(item.get("error", {}).get("code"))
            time.sleep(.25)
        raise TimeoutError("job")

    def search(self, rid, question, expect=(200,)):
        return self.call("POST", "/recordings/" + rid + "/search", {"question": question}, expect=expect)[1]

    def remove(self, rid):
        return self.call("DELETE", "/recordings/" + rid)
