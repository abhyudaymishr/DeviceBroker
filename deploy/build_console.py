"""Render the public demo from a clean C++ broker fixture."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "console"))
from server import Broker, page

with TemporaryDirectory() as temp:
    broker = Broker(Path(temp) / "demo.db", "Alice", demo=True)
    broker.seed()
    state = broker.state()
    for job in state["jobs"]:
        if job["phase"] == "published":
            result = broker.gateway("Alice", "result", job["p"], job["task"])
            job["output"] = result.split()[1]
    html = page(state, hosted=True)

revision = sys.argv[1] if len(sys.argv) > 1 else "local"
source_revision = sys.argv[2] if len(sys.argv) > 2 else revision
dist = ROOT / "dist"
dist.mkdir(exist_ok=True)
(dist / "index.html").write_text(html, encoding="utf-8")
(dist / "version.json").write_text(json.dumps({"commit": revision, "source": source_revision}) + "\n", encoding="utf-8")
(dist / "_headers").write_text(
    "/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: no-referrer\n"
    "  X-Frame-Options: DENY\n  Content-Security-Policy: default-src 'none'; "
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; "
    "object-src 'none'; form-action 'none'; frame-ancestors 'none'\n"
    "/\n  Cache-Control: no-cache\n/version.json\n  Cache-Control: no-store\n",
    encoding="utf-8",
)
