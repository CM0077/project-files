"""Publish a bounded editorial news edition to the protected site."""
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlsplit

LIMIT = 32768
HOST = re.compile(r"[a-z0-9.-]+\.(?:workers\.dev|pages\.dev)\Z")


def transfer(origin: str, token: str, method: str, key: str, body: bytes | None = None) -> bytes:
    if key != "market-impact.json" or method != "PUT" or not body:
        raise ValueError("Only an editorial update is accepted")
    url = urlsplit(origin)
    if not url.hostname or not HOST.fullmatch(url.hostname) or origin != f"https://{url.hostname}":
        raise ValueError("Use the exact protected Cloudflare HTTPS origin")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise ValueError("Invalid private publisher credential configuration")
    if body is not None and not 0 < len(body) <= LIMIT:
        raise ValueError("The upload exceeds the private publisher size limit")
    with tempfile.TemporaryDirectory(prefix="daily-scan-transfer-") as work:
        cfg, output = Path(work) / "auth", Path(work) / "payload"
        cfg.write_text('header = "Authorization: Bearer ' + token + '"\n', encoding="ascii")
        command = ["curl", "-q", "-K", str(cfg), "--proto", "=https", "--silent", "--show-error",
                   "--max-time", "40", "--max-filesize", str(LIMIT), "--output", str(output),
                   "--write-out", "%{http_code}", "--request", method]
        if body is not None:
            command += ["--header", "Content-Type: application/octet-stream", "--data-binary", "@-"]
        command.append(origin + "/_publish/" + quote(key, safe="/"))
        result = subprocess.run(command, input=body, capture_output=True, check=False)
        if result.returncode:
            raise RuntimeError(f"Private transfer failed (transport exit {result.returncode}); no public fallback")
        expected = b"204" if method == "PUT" else b"200"
        if result.stdout != expected:
            label = result.stdout.decode("ascii") if re.fullmatch(rb"[0-9]{3}",result.stdout) else "unknown"
            raise RuntimeError(f"Private transfer failed (HTTP {label}); no public fallback")
        if not output.is_file():
            return b""
        if output.stat().st_size > LIMIT:
            raise ValueError("Private response exceeded the size limit")
        return output.read_bytes()


