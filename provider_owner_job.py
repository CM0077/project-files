"""Private job transport: the broker token never leaves Cloudflare."""
import base64
import hashlib
import hmac
import json
import os
import re
from urllib.parse import urlsplit
from pathlib import Path
import subprocess
from datetime import datetime
from time import monotonic, sleep
from tempfile import TemporaryDirectory
from provider_data import FeedError, ROOT, MASTER, download




class OwnerJob:
    def __init__(self):
        value = os.environ.get("DAILY_SCAN_PUBLISH_TOKEN","")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",value):
            raise FeedError("Owner scanner publishing is not configured.")
        self._origin = os.environ.get("DAILY_SCAN_PRIVATE_ORIGIN", "")
        if not re.fullmatch(r"https://[a-z0-9.-]+\.(?:workers|pages)\.dev", self._origin):
            raise FeedError("Private dashboard origin is not configured.")
        signature = hmac.new(value.encode(),b"daily-scan:owner-upstox-job:v1",hashlib.sha256).digest()
        self._proof = base64.urlsafe_b64encode(signature).decode().rstrip("=")
        self._last_result = None

    def _post(self, path, payload, expect):
        if path not in ("read","result","state"):
            raise ValueError("Unknown owner job route")
        data=json.dumps(payload,separators=(",",":"),allow_nan=False).encode()
        try:
            with TemporaryDirectory(prefix="daily-scan-owner-job-") as folder:
                cfg, out=Path(folder)/"auth",Path(folder)/"reply"
                cfg.write_text('header = "Authorization: Bearer '+self._proof+'"\n',encoding="ascii")
                command=["curl","-q","-K",str(cfg),"--proto","=https","--silent","--max-time","30",
                    "--max-filesize","4000000","--output",str(out),"--write-out","%{http_code}",
                    "--request","POST","--header","Content-Type: application/json",
                    "--data-binary","@-",self._origin+"/_publish/upstox/"+path]
                response=subprocess.run(command,input=data,capture_output=True,check=False)
                if response.returncode or not re.fullmatch(rb"\d{3}",response.stdout):
                    raise FeedError(f"Owner-only transport failure on {path} (curl {response.returncode}).")
                status=int(response.stdout)
                buf=out.read_bytes() if out.exists() else b""
                if status!=expect:
                    label="portal authorization" if buf==b"Forbidden." else "remote response"
                    if status==429:
                        raise FeedError("Upstox rate limit reached.")
                    if status==401:
                        raise FeedError(f"Feed bridge or Upstox rejected the token on {path} (HTTP 401).")
                    if status==403:
                        raise FeedError(f"Owner-only bridge denied {path}: {label} (HTTP 403).")
                    raise FeedError(f"Owner-only bridge {path} returned HTTP {status}.")
                return None if expect==204 else json.loads(buf)
        except (TimeoutError,OSError,ValueError):
            raise FeedError(f"Owner-only feed bridge could not complete {path}.") from None

    def read(self,url,token=None):
        if url==MASTER:
            return download(MASTER)
        parts=urlsplit(url)
        if not url.startswith(ROOT+"/") or parts.query or parts.fragment:
            raise FeedError("Unexpected Upstox candle endpoint.")
        return self._post("read",{"path":parts.path},200)

    def news(self,keys):
        return self._post("read",{"resource":"news","keys":keys},200)

    def state(self,mode):
        return self._post("state",{"mode":mode},200)

    def publish(self,result):
        from provider_insights import compact
        kept=dict(result)
        if result.get("mode") in ("delivery","intraday"):
            compact(kept)
        # The receipt updates the same private key as the primary snapshot.
        # Keep successive writes apart and retry only transient publication failures.
        for attempt in range(2):
            if self._last_result is not None:
                remaining=(2.0 if attempt else 1.1)-(monotonic()-self._last_result)
                if remaining>0:
                    sleep(remaining)
            if attempt and kept.get("mode")=="intraday" and kept.get("candle_end"):
                candle=datetime.fromisoformat(kept["candle_end"])
                if (datetime.now(candle.tzinfo)-candle).total_seconds()>=270:
                    raise FeedError("Publication retry too close to the next candle.")
            try:
                return self._post("result",kept,204)
            except FeedError as exc:
                transient=("transport failure","HTTP 500","HTTP 502","HTTP 503","HTTP 504","rate limit")
                if attempt or not any(message in str(exc) for message in transient):
                    raise
            finally:
                self._last_result=monotonic()
