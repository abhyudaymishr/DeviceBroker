"""Local trusted-operator interface to DeviceBroker. Python standard library only."""
import argparse
import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import webbrowser

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from cpu_lender import Lender

PHASES_HELD = {"active", "closing"}
MAX_ACTION_BYTES = 16384


class ConsoleServer(ThreadingHTTPServer):
    def __init__(self, address, request_handler):
        self.request_slots = threading.BoundedSemaphore(32)
        super().__init__(address, request_handler)

    def process_request(self, request, client_address):
        if not self.request_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(10)
            super().process_request(request, client_address)
        except BaseException:
            self.request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.request_slots.release()


class Broker:
    def __init__(self, db, actor, demo=False):
        self.db = db.resolve()
        self.actor = actor
        self.demo = demo
        self.owner_error = ""

    def cli(self, *args, frame=None):
        completed = subprocess.run([str(ROOT / "borrow"), *map(str, args)], input=frame,
                                   text=True, capture_output=True, timeout=15)
        if completed.returncode:
            raise ValueError(completed.stderr.strip() or "Broker command failed.")
        return completed.stdout.strip()

    def gateway(self, actor, *fields):
        if any(not isinstance(v, str) or not re.fullmatch(r'[!-~]+', v) for v in fields):
            raise ValueError("Each command field must be a single printable token.")
        return self.cli("gateway", self.db, "user/" + actor, frame=" ".join(fields) + "\n")

    def connect(self):
        db = sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        return db

    def state(self):
        with closing(self.connect()) as db:
            def rows(query, args=()):
                return [dict(r) for r in db.execute(query, args)]

            # A read transaction keeps the counts, reservations and stages consistent.
            jobs = rows("SELECT id,actor,p,task,selector,deps,phase,op,kind,reason FROM job ORDER BY id DESC")
            claims = rows("SELECT job,atom,stage FROM claim ORDER BY job,seq")
            modern = db.execute("PRAGMA user_version").fetchone()[0] >= 3
            availability = "online" if modern else "1 AS online"
            atoms = rows(f"SELECT name,owner,pool,cpu,{availability} FROM atom ORDER BY owner,name")
            demand = rows("SELECT atom,pool,cost FROM atom_demand ORDER BY atom,pool")
            pools = rows("SELECT name,cap FROM pool ORDER BY name")
            members = rows("SELECT p,rights FROM member WHERE user=? ORDER BY p", (self.actor,))
            permits = rows("SELECT p,atom FROM permit")
            bundles = rows("SELECT name,atoms FROM bundle ORDER BY name")
            if modern:
                policies = rows("SELECT pool,p FROM cpu_policy ORDER BY pool,p")
                for bundle in bundles:
                    bundle["sponsors"] = [p["p"] for p in policies if p["pool"] == bundle["name"]]
        rights = {m["p"]: m["rights"] for m in members}
        rights["u." + self.actor] = "seic"
        by_id = {j["id"]: j for j in jobs}
        holders = {}
        for job in jobs:
            job.update(stages=[], rights=rights.get(job["p"], ""))
        for claim in claims:
            job = by_id[claim["job"]]
            job["stages"].append({"atom": claim["atom"], "stage": claim["stage"]})
            if job["phase"] in PHASES_HELD:
                holders[claim["atom"]] = job["id"]
        for atom in atoms:
            atom["lease"] = holders.get(atom["name"])
        pool_map = {p["name"]: p for p in pools}
        for pool in pools:
            pool.update(used=0, atoms=[])
        for charge in demand:
            pool = pool_map[charge["pool"]]
            pool["atoms"].append(charge["atom"])
            if charge["atom"] in holders:
                pool["used"] += charge["cost"]
        return dict(jobs=jobs, atoms=atoms, pools=pools, permits=permits, bundles=bundles,
                    rights=rights, actor=self.actor, demo=self.demo, ownerError=self.owner_error,
                    updated=datetime.now(timezone.utc).isoformat())

    def action(self, data):
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON action object.")
        cmd = data["action"]
        if cmd == "submit":
            return self.gateway(self.actor, cmd, data["key"], data["sponsor"], data["task"],
                                data["selector"], data.get("deps") or "-")
        lease_id = data["id"]
        if type(lease_id) is not int or not 0 < lease_id < 2**63:
            raise ValueError("Invalid lease ID.")
        with closing(self.connect()) as db:
            j = db.execute("SELECT h,p,task FROM job WHERE id=?", (lease_id,)).fetchone()
        if not j:
            raise ValueError("Unknown lease.")
        if cmd in ("result", "withdraw"):
            return self.gateway(self.actor, cmd, j["p"], j["task"], str(lease_id))
        if cmd in ("cancel", "seal"):
            return self.gateway(self.actor, cmd, j["h"])
        if cmd == "dot":
            return self.gateway(self.actor, cmd, j["h"], "console-op", data["x"], data["y"])
        if cmd == "run":
            return self.gateway(self.actor, cmd, j["h"], "console-op", data["seed"])
        raise ValueError("Unknown action.")

    def poll_demo(self):
        for owner in ("east", "west"):
            self.cli("owner-once", self.db.parent / (owner + ".lane"), "local", self.db, owner)

    def seed(self):
        self.cli("init", self.db, HERE / "demo.conf")
        grant = self.gateway("Alice", "submit", "seed1", "g.Lab", "vector-baseline", "@lab-pair", "-")
        self.gateway("Alice", "dot", grant.split()[2], "baseline", "1,2,3,4", "5,6,7,8")
        self.poll_demo()
        self.gateway("Alice", "seal", grant.split()[2])
        self.poll_demo()
        for user, key, sponsor, name, selector in [
                ("Alice", "seed2", "u.Alice", "feature-extract", "any@east-cores"),
                ("Bob", "seed3", "u.Bob", "batch-evaluation", "any@east-cores"),
                ("Alice", "seed4", "g.Lab", "tensor-reduce", "@lab-pair"),
                ("Alice", "seed5", "g.Lab", "vector-aggregate", "@lab-pair")]:
            self.gateway(user, "submit", key, sponsor, name, selector, "-")

    def owners(self, stop):
        while not stop.wait(1):
            try:
                self.poll_demo()
                self.owner_error = ""
            except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                self.owner_error = str(exc)


def page(snapshot=None, hosted=False):
    template = (HERE / "index.html").read_text()
    template = template.replace("/* STYLES */", (HERE / "style.css").read_text())
    snapshot_json = json.dumps(snapshot).replace("<", "\\u003c")
    demo = (HERE / "web_demo.js").read_text() if hosted else ""
    output = (template.replace("/* SNAPSHOT */null", snapshot_json)
              .replace("/* DEMO */", demo)
              .replace("/* APP */", (HERE / "app.js").read_text()))
    script_hashes = []
    for script in re.findall(r"<script>(.*?)</script>", output, re.DOTALL):
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        script_hashes.append(f"'sha256-{digest}'")
    policy = ("default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'; "
              "img-src 'self' data:; style-src 'unsafe-inline'; script-src "
              + " ".join(script_hashes))
    return output.replace("<head>", f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">', 1)


def public_origin(value):
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or parsed.username is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or not re.fullmatch(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?", parsed.netloc)
                or port == 0):
            raise ValueError()
    except ValueError:
        raise argparse.ArgumentTypeError("Use an HTTPS origin such as https://broker.example.org")
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != 443:
        authority += f":{port}"
    return "https://" + authority


def handler(broker, token, external_origin=None):

    class Console(BaseHTTPRequestHandler):
        def reply(self, status, data, mime="application/json"):
            body = (json.dumps(data) if mime == "application/json" else data).encode()
            self.send_response(status)
            for k, v in {"Content-Type": mime + "; charset=utf-8", "Content-Length": str(len(body)),
                         "Cache-Control": "no-store", "X-Frame-Options": "DENY",
                         "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def origin(self):
            return external_origin or f"http://127.0.0.1:{self.server.server_port}"

        def valid_host(self):
            return self.headers.get_all("Host") == [urlsplit(self.origin()).netloc]

        def authorized(self):
            values = self.headers.get_all("X-Console-Token", [])
            return len(values) == 1 and secrets.compare_digest(values[0].encode(), token.encode())

        def do_GET(self):
            if not self.valid_host():
                return self.reply(403, {"error": "Use the configured console address."})
            if self.path == "/":
                return self.reply(200, page(), "text/html")
            if self.path == "/api/state":
                if not self.authorized():
                    return self.reply(403, {"error": "Open the launch link from your terminal."})
                try:
                    state = broker.state()
                    state["brokerHosted"] = external_origin is not None
                    return self.reply(200, state)
                except sqlite3.Error:
                    return self.reply(503, {"error": "The broker database is unavailable."})
            self.reply(404, {"error": "Unknown route."})

        def do_POST(self):
            if (not self.valid_host() or self.headers.get_all("Origin") != [self.origin()] or
                    not self.authorized()):
                return self.reply(403, {"error": "Reopen the operator launch link."})
            if self.path != "/api/action":
                return self.reply(404, {"error": "Unknown route."})
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if (self.headers.get_all("Transfer-Encoding") or len(lengths) != 1
                        or not re.fullmatch(r"[0-9]{1,5}", lengths[0])):
                    raise ValueError("Invalid request length.")
                size = int(lengths[0])
                if not 0 < size <= MAX_ACTION_BYTES:
                    raise ValueError("Invalid request length.")
                body = self.rfile.read(size)
                if len(body) != size:
                    raise ValueError("Incomplete request.")
                reply = broker.action(json.loads(body.decode("utf-8")))
                # Keep opaque handles on the broker side.
                self.reply(200, {"message": " ".join(reply.split()[:2])})
            except (KeyError, TypeError, RecursionError, UnicodeDecodeError, json.JSONDecodeError):
                self.reply(400, {"error": "Invalid action payload."})
            except ValueError as exc:
                self.reply(400, {"error": str(exc)})
            except TimeoutError:
                self.reply(408, {"error": "Request timed out."})
            except (sqlite3.Error, subprocess.TimeoutExpired, OSError):
                self.reply(503, {"error": "The broker could not process this action."})

        def log_message(self, *args):
            pass

    return Console


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    workspace = parser.add_mutually_exclusive_group()
    workspace.add_argument("--db", type=Path, help="Existing local operator database")
    workspace.add_argument("--demo", action="store_true", help="Open the guided two-lender demo")
    workspace.add_argument("--local-state-dir", type=Path,
                           help="Keep the built-in CPU lender and broker state across restarts")
    parser.add_argument("--actor", default="Alice", help="Fixed borrower identity for commands")
    parser.add_argument("--public-origin", type=public_origin,
                        help="External HTTPS origin served by the broker host’s reverse proxy")
    parser.add_argument("--port", type=int, help="Loopback port (hosted default 8780)")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    port = args.port if args.port is not None else (8780 if args.public_origin else 0)
    if not 0 <= port <= 65535:
        parser.error("--port must be between 0 and 65535")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="devicebroker-") as tmp:
        state_dir = args.local_state_dir or Path(tmp)
        broker = Broker(args.db or state_dir / "demo.db", args.actor, args.demo)
        stop = threading.Event()
        lender = None
        if broker.demo:
            broker.seed()
        elif args.db is None:
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,78}", args.actor):
                parser.error("Invalid actor name")
            lender = Lender(state_dir / "lanes", ["local", broker.db, "local"])
            if not broker.db.exists():
                mode = "pinned" if hasattr(os, "sched_getaffinity") else "logical"
                inventory = Path(tmp) / "local.conf"
                inventory.write_text(f"autocpu local-cpus local {mode} u.{args.actor}\n")
                broker.cli("init", broker.db, inventory)
            lender.synchronize()
        broker.state()
        token = secrets.token_urlsafe(32)
        with ConsoleServer(("127.0.0.1", port), handler(broker, token, args.public_origin)) as http:
            origin = args.public_origin or f"http://127.0.0.1:{http.server_port}"
            url = f"{origin}/#access={token}"
            print("DeviceBroker console at", url, flush=True)
            thread = None
            if lender:
                thread = threading.Thread(target=lender.serve, args=(stop, lambda e: setattr(broker, "owner_error", e)), daemon=True)
            elif broker.demo:
                thread = threading.Thread(target=broker.owners, args=(stop,), daemon=True)
            if thread:
                thread.start()
            if not (args.no_browser or args.public_origin):
                webbrowser.open(url)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()
                if thread:
                    thread.join()
                if lender:
                    lender.lock.close()


if __name__ == "__main__":
    main()
