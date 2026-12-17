"""Bundle the protected dashboard as a single Pages worker. No public data assets."""
from pathlib import Path
import sys, json, zipfile

root = Path(__file__).resolve().parent
page = (root.parent / "dashboard.html").read_text(encoding="utf8")
source = (root / "private-worker.mjs").read_text(encoding="utf8")
marker = '/* BUNDLE_DASHBOARD */""'
if source.count(marker) != 1 or "data=upstox-data" not in page or "credentials:'omit'" in page:
    raise ValueError("Check the owner dashboard and bundle marker")
worker = source.replace(marker, json.dumps(page, ensure_ascii=True))
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as bundle:
    bundle.writestr("_worker.js", worker)
    bundle.writestr("index.html", "<!doctype html><title>Project Workspace</title>Access unavailable.")
