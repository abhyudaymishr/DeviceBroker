"""Dynamic admission, withdrawal and discovery through the public owner protocol."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "console"))
from server import Broker, Lender
from cpu_lender import discover


def check(directory):
    cfg = directory / "dynamic.conf"
    users = ["User" + str(i) for i in range(16)]
    sponsors = ",".join(["u." + u for u in users] + ["g.Lab"])
    cfg.write_text(f"autocpu cores east logical {sponsors}\nmember g.Lab User0 seic\n")
    b = Broker(directory / "db", users[0])
    b.cli("init", b.db, cfg)

    def owner(frame):
        return b.cli("gateway", b.db, "owner/east", frame=frame + "\n")

    def submit(i):
        return b.gateway(users[i], "submit", "r", "u." + users[i], "job", "any@cores", "-").split()

    def report(ids):
        revision = owner("cpu-revision").split()[1]
        return owner("cpu-report " + revision + " logical " + (",".join(map(str, ids)) or "-"))

    assert submit(0)[0] == "queued"
    report(range(9))
    with ThreadPoolExecutor(10) as executor:
        replies = list(executor.map(submit, range(1, 11)))
    state = b.state()
    assert sum(j["phase"] == "active" for j in state["jobs"]) == 9
    assert sum(j["phase"] == "queued" for j in state["jobs"]) == 2
    report(range(96))
    assert b.state()["pools"][0]["cap"] == 96
    assert all(j["phase"] == "active" for j in b.state()["jobs"])
    assert len({j["stages"][0]["atom"] for j in b.state()["jobs"]}) == 11
    assert len({j["actor"] for j in b.state()["jobs"]}) == 11
    group = b.gateway(users[0], "submit", "g", "g.Lab", "shared", "cores.95", "-").split()
    b.gateway(users[0], "run", group[2], "op", "2")
    ticket = owner("take worker").split()
    assert ticket[2] == "cores.95"
    old_revision = owner("cpu-revision").split()[1]
    report(range(95))
    assert b.gateway(users[0], "status", "g.Lab", "shared").split()[0] == "closing"
    assert owner("take peer") == "idle"
    assert b.state()["pools"][0]["used"] == 12
    try:
        owner(f"cpu-report {old_revision} logical 0,95")
    except ValueError as err:
        assert "stale" in str(err)
    else:
        raise AssertionError("Stale report accepted")
    report(range(96))
    assert b.gateway(users[0], "submit", "next", "g.Lab", "next", "cores.95", "-").startswith("queued ")
    owner(f"done worker {ticket[1]} 123")
    owner("take peer")
    assert b.gateway(users[0], "status", "g.Lab", "next").startswith("active ")
    report([])
    owner("take peer")
    assert b.state()["pools"][0]["cap"] == 0
    assert all(a["online"] == 0 for a in b.state()["atoms"])
    print("PASS 11 independent borrowers, 96 advertised CPU IDs, queue, group permit, stale report and retirement fence")


def discover_and_execute(directory):
    import os
    mode = "pinned" if hasattr(os, "sched_getaffinity") else "logical"
    cfg = directory / "discovery.conf"
    cfg.write_text(f"autocpu host local {mode} u.Alice\n")
    b = Broker(directory / "discovered.db", "Alice")
    b.cli("init", b.db, cfg)
    service = Lender(directory / "lanes", ["local", b.db, "local"])
    try:
        count, _ = service.synchronize()
        assert count == len(discover(mode)) == b.state()["pools"][0]["cap"]
        handles = []
        for i in range(min(count, 11)):
            response = b.gateway("Alice", "submit", f"req{i}", "u.Alice", f"job{i}", "any@host", "-")
            handles.append(response.split()[2])
            b.gateway("Alice", "dot", handles[-1], "k", "2,3", "4,5")
        service.poll()
        assert len(list(service.directory.glob("worker-*.lane"))) == len(handles)
        for handle in handles:
            b.gateway("Alice", "seal", handle)
        service.poll()
        for i in range(len(handles)):
            assert b.gateway("Alice", "result", "u.Alice", f"job{i}") == "result 23"
        print(f"PASS {count} genuinely discovered {mode} CPU slots, {len(handles)} worker lanes, correct published results")
    finally:
        service.lock.close()


with tempfile.TemporaryDirectory() as tmp:
    check(Path(tmp))
    discover_and_execute(Path(tmp))
