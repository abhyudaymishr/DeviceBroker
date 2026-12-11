"""Exercise two private leases against one lender through the public commands."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import sqlite3
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "borrow"
TEMPLATE = (ROOT / "examples/personal-cpus.conf").read_text()


def cli(args, line=None, error=None):
    p = subprocess.run([EXE, *args], input=line, text=True, capture_output=True, timeout=15)
    if error:
        assert p.returncode and error in p.stderr, (args, line, p)
    else:
        assert p.returncode == 0, (args, line, p)
    return p.stdout.split()


def config(ids):
    lines = []
    for line in TEMPLATE.splitlines():
        if line.startswith("cpu "):
            fields = line.split()
            index = int(fields[-1])
            if ids is None:
                fields = ["atom", *fields[1:-1]]
            else:
                fields[-1] = str(ids[index])
            line = " ".join(fields)
        lines.append(line)
    return "\n".join(lines) + "\n"


def personal(root, ids):
    inventory = root / "inventory"
    inventory.write_text(config(ids) + "permit u.Chen east.first\n")
    db = root / "db"
    cli(["init", db, inventory])

    def api(actor, cmd, error=None):
        return cli(["gateway", db, "user/" + actor], cmd + "\n", error)

    def lane(name):
        return cli(["owner-once", root / name, "local", db, "east"])

    # Queue a conflicting request before Bob asks. It must not double-charge
    # Alice's core and thereby prevent Bob from using the second core.
    a = api("Alice", "submit req u.Alice mine any@east-cores -")
    assert a[0] == "active"
    assert api("Chen", "submit req u.Chen mine east.first -")[0] == "queued"
    b = api("Bob", "submit req u.Bob mine any@east-cores -")
    assert b[0] == "active" and a[2] != b[2]
    assert api("Alice", "submit req u.Alice mine any@east-cores -") == a
    assert api("Bob", "submit next u.Bob next any@east-cores -")[0] == "queued"
    api("Dan", "submit req u.Dan mine any@east-cores -", "no permitted")
    api("Bob", f"run {a[2]} k 1", "permission denied")
    api("Alice", f"cancel {b[2]}", "permission denied")
    api("Alice", "dot " + a[2] + " k 2,3 4,5")
    api("Bob", "dot " + b[2] + " k 3 7")
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lane, ["lane1", "lane2"]))
    assert sorted(results) == [["completed", "east.first"], ["completed", "east.second"]]
    api("Bob", "seal " + b[2])
    lane("lane2")
    assert api("Bob", "result u.Bob mine") == ["result", "21"]
    assert api("Bob", "status u.Bob next")[0] == "active"
    assert api("Chen", "status u.Chen mine")[0] == "queued"
    api("Alice", "seal " + a[2])
    lane("lane1")
    assert api("Alice", "result u.Alice mine") == ["result", "23"]
    assert api("Chen", "status u.Chen mine")[0] == "active"
    api("Bob", "result u.Alice mine", "permission denied")


def unavailable(root, cpu):
    inventory = root / "inventory"
    inventory.write_text(f"pool p 1\ncpu a east p 1 {cpu}\npermit u.Alice a\n")
    db = root / "db"
    cli(["init", db, inventory])

    def user(cmd):
        return cli(["gateway", db, "user/Alice"], cmd + "\n")

    h = user("submit a u.Alice a a -")[2]
    user(f"run {h} k 1")
    assert user("submit b u.Alice b a -")[0] == "queued"
    cli(["owner-once", root / "lane", "local", db, "east"], error="cannot bind worker")
    assert user("status u.Alice a")[0] == "closing"
    assert user("status u.Alice b")[0] == "queued"
    cli(["owner-once", root / "lane", "local", db, "east"])
    assert user("status u.Alice a")[0] == "cancelled"
    assert user("status u.Alice b")[0] == "active"


def pinned_tickets(root):
    inventory = root / "inventory"
    inventory.write_text(config([3, 5]) + "permit u.Chen east.second\n")
    db = root / "db"
    cli(["init", db, inventory])
    for user, cpu, atom in [("Chen", "5", "east.second"), ("Alice", "3", "east.first")]:
        gateway = ["gateway", db, "user/" + user]
        handle = cli(gateway, f"submit r u.{user} t any@east-cores -\n")[2]
        cli(gateway, f"run {handle} k 1\n")
        owner = ["gateway", db, "owner/east"]
        ticket = cli(owner, f"take lane{user}\n")
        assert ticket[:3] == ["pinned", cpu, "work"] and ticket[4] == atom
        assert cli(owner, f"take lane{user}\n") == ticket


def race(root):
    inv = root / "inventory"
    inv.write_text(config(None))
    db = root / "db"
    cli(["init", db, inv])

    def submit(actor):
        return cli(["gateway", db, "user/" + actor], f"submit q u.{actor} t any@east-cores -\n")
    with ThreadPoolExecutor(2) as pool:
        leases = list(pool.map(submit, ["Alice", "Bob"]))
    assert [r[0] for r in leases] == ["active", "active"]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(DISTINCT atom) FROM claim").fetchone() == (2,)


def validate(root):
    inventory = root / "inventory"
    for index, (body, error) in enumerate([
        (config([0, 0]), "UNIQUE"),
        (config([0, 1]) + "atom other east east.cpu 1\n", "CPU binding"),
    ]):
        inventory.write_text(body)
        cli(["init", root / f"db{index}", inventory], error=error)


def run(fn, *args):
    with tempfile.TemporaryDirectory() as directory:
        fn(Path(directory), *args)


run(personal, None)
run(race)
run(pinned_tickets)
run(validate)
print("PASS independent personal leases, simultaneous pool requests and inventory validation")
allowed = sorted(cpu for cpu in os.sched_getaffinity(0) if cpu < 1024) if hasattr(os, "sched_getaffinity") else []
if len(allowed) >= 2:
    run(personal, allowed[:2])
    print("PASS two distinct Linux logical CPU bindings with worker mask verification")
else:
    print("SKIP two-CPU placement requires Linux with two allowed logical CPUs")
missing = next((i for i in range(1024) if i not in allowed), None)
if missing is not None:
    run(unavailable, missing)
    print("PASS unavailable CPU cancels work before execution and releases after drain")
