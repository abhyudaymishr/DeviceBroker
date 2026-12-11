"""Exercise the executable through fresh borrower and owner processes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
from unittest.mock import patch
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "borrow"
DEMO = "--demo" in sys.argv


def invoke(args, frame=None, error=None):
    proc = subprocess.run([EXE, *args], input=frame, text=True, capture_output=True, timeout=15)
    if error:
        assert proc.returncode and error in proc.stderr, (args, frame, proc)
    else:
        assert proc.returncode == 0, (args, frame, proc.stderr)
    return proc.stdout.strip().split()


def digest(value, atom):
    for byte in atom.encode():
        value = (33 * value + byte) % 1000000007
    return value


class Lab:
    def __init__(self, directory, extra=""):
        self.root = Path(directory)
        self.db = self.root / "state.db"
        config = self.root / "inventory"
        config.write_text((ROOT / "examples/lab.conf").read_text() + extra)
        invoke(["init", self.db, config])

    def api(self, principal, line, error=None):
        return invoke(["gateway", self.db, principal], line + "\n", error)

    def step(self, owner):
        return invoke(["owner-once", self.root / owner, "local", self.db, owner])


def gang(lab):
    alice = lambda line, error=None: lab.api("user/Alice", line, error)
    bob = lambda line, error=None: lab.api("user/Bob", line, error)
    a = alice("submit q1 u.Alice A east.gpu.a -")
    b = bob("submit q2 u.Bob B east.gpu.b -")
    assert a[0] == b[0] == "active" and a[2] != b[2]
    assert bob("submit q3 g.Lab L @lab-pair -")[0] == "queued"
    if DEMO: print("Alice and Bob hold disjoint East slices. Lab waits for East b and West c.")
    assert alice("submit q1 u.Alice A east.gpu.a -") == a
    alice("submit q1 u.Alice A east.gpu.a A", "different payload")
    alice("run " + b[2] + " op 1", "permission denied")
    bob("run " + b[2] + " op 5")
    bob("run " + b[2] + " op 5")
    bob("run " + b[2] + " op 9", "different operation")
    bob("seal " + b[2], "incomplete")
    assert lab.step("east") == ["completed", "east.gpu.b"]
    assert bob("seal " + b[2])[0] == "closing"
    assert bob("status g.Lab L")[0] == "queued"
    lab.step("east")
    assert bob("result u.Bob B") == ["result", str(digest(5, "east.gpu.b"))]
    group = alice("status g.Lab L")
    assert group[0] == "active"
    alice("run " + group[2] + " shared 7")
    ticket = lab.api("owner/east", "take eastlane")
    assert ticket[0] == "work" and ticket[2] == "east.gpu.b"
    assert lab.api("owner/east", "take eastlane") == ticket
    bob("submit q4 u.Bob B2 east.gpu.b -")
    invoke(["revoke", lab.db, "g.Lab", "Bob"])
    bob("status g.Lab L", "denied")
    alice("run " + group[2] + " new 1", "different operation")
    assert alice("status g.Lab L")[0] == "closing"
    lab.step("west")
    assert bob("status u.Bob B2")[0] == "queued"
    assert alice("status u.Alice A") == a
    if DEMO: print("Bob leaves Lab. West acknowledges closure. East still has in-flight work.")
    alice("run " + a[2] + " personal 2")
    assert lab.step("east") == ["completed", "east.gpu.a"]
    assert bob("status u.Bob B2")[0] == "queued"
    lab.api("owner/west", "done eastlane " + ticket[1] + " 3", "unknown work")
    result = str(digest(7, "east.gpu.b"))
    lab.api("owner/east", "done eastlane " + ticket[1] + " " + result)
    lab.api("owner/east", "done eastlane " + ticket[1] + " " + result)
    lab.api("owner/east", "done eastlane " + ticket[1] + " 4", "payload changed")
    lab.step("east")
    assert alice("status g.Lab L")[0] == "cancelled"
    alice("result g.Lab L", "unavailable")
    assert bob("status u.Bob B2")[0] == "active"
    if DEMO: print("Alice's personal worker completed during drain. Bob's next lease starts after both acknowledgements.")


def workflow(lab):
    user = lambda line, error=None: lab.api("user/Alice", line, error)
    parent = user("submit r1 g.Lab encode @lab-pair -")[2]
    assert user("submit r2 g.Lab consume west.cpu.c encode")[0] == "queued"
    user("run " + parent + " k 17")
    assert lab.step("west") == ["idle"]
    assert lab.step("east") == ["completed", "east.gpu.b"]
    assert lab.step("west") == ["completed", "west.cpu.c"]
    user("seal " + parent)
    lab.step("east")
    assert user("status g.Lab consume")[0] == "queued"
    lab.step("west")
    output = digest(digest(17, "east.gpu.b"), "west.cpu.c")
    assert user("result g.Lab encode") == ["result", str(output)]
    child = user("status g.Lab consume")[2]
    user("run " + child + " k 3")
    lab.step("west")
    user("seal " + child)
    lab.step("west")
    assert user("result g.Lab consume") == ["result", str(digest(output + 3, "west.cpu.c"))]
    if DEMO: print(f"East and West produced {output}. The dependent task consumed that published result.")


def contention(lab):
    def submit(i):
        return lab.api("user/Bob", f"submit r{i} u.Bob t{i} east.gpu.b -")
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(submit, range(12)))
    assert [r[0] for r in answers].count("active") == 1
    assert [r[0] for r in answers].count("queued") == 11
    assert len(set(r[1] for r in answers)) == 12


def policy(lab):
    alice = lambda line, error=None: lab.api("user/Alice", line, error)
    eve = lambda line, error=None: lab.api("user/Eve", line, error)
    eve("submit q u.Alice a east.gpu.a -", "permission denied")
    eve("submit q g.Lab a @lab-pair -", "permission denied")
    alice("submit q u.Alice a west.cpu.c -", "device policy denied")
    alice("submit q g.Lab a @lab-pair,east.gpu.b -", "overlap")
    alice("submit q g.Lab a east.gpu.b missing", "predecessor")
    alice("submit q g.Lab a east.gpu.b,east.gpu.full -", "pool capacity")
    a = alice("submit q g.Lab a east.gpu.full -")
    b = lab.api("user/Bob", "submit q u.Bob b east.gpu.b -")
    assert a[0] == "active" and b[0] == "queued"  # disjoint atoms, same pool
    eve("run " + a[2] + " work 3")  # execute-only member
    eve("run " + a[2] + " work 3", "permission denied")
    eve("cancel " + a[2], "permission denied")
    eve("result g.Lab a", "permission denied")
    eve("take lane", "unknown lease")
    alice("cancel " + a[2])
    lab.step("east")
    alice("run " + a[2] + " new 0", "different operation")
    other = alice("submit retry g.Lab a east.gpu.full -")
    assert other[0] == "queued"
    assert alice("withdraw g.Lab a")[0] == "cancelled"


def dot_product(lab):
    alice = lambda line, error=None: lab.api("user/Alice", line, error)
    handle = alice("submit dot1 g.Lab similarity @lab-pair -")[2]
    alice(f"dot {handle} v1 1,2,3 5,6", "shape mismatch")
    alice(f"dot {handle} v1 1,2,3,4 5,6,7,8")
    alice(f"dot {handle} v1 1,2,3,4 5,6,7,9", "different operation")
    assert lab.step("west") == ["idle"]
    assert lab.step("east") == ["completed", "east.gpu.b"]
    assert lab.step("west") == ["completed", "west.cpu.c"]
    alice("seal " + handle)
    lab.step("west")
    alice("result g.Lab similarity", "unavailable")
    lab.step("east")
    assert alice("result g.Lab similarity") == ["result", "70"]
    if DEMO: print("Distributed dot product [1,2,3,4] · [5,6,7,8] = 70.")


def transport_frames(lab):
    # Stand-in for the external SSH program. Exercise pipes, child exit status,
    # gateway parsing and ticket exchange. Live SSH requires provisioned hosts.
    stub = lab.root / "ssh"
    stub.write_text("""#!/usr/bin/env python3
import os, sys
expected = ['-T','-oBatchMode=yes','-oStrictHostKeyChecking=yes','-oClearAllForwardings=yes','--','east-test']
if sys.argv[1:] != expected: sys.exit(9)
os.execv(os.environ['TEST_BORROW'], ['borrow','gateway',os.environ['TEST_DB'],'owner/east'])
""")
    stub.chmod(0o700)
    handle = lab.api("user/Alice", "submit net u.Alice n east.gpu.a -")[2]
    lab.api("user/Alice", f"dot {handle} compute 2,3 4,5")
    args = ["owner-once", lab.root / "lane", "ssh", "east-test"]
    env = {"PATH": str(lab.root) + os.pathsep + os.environ["PATH"],
           "TEST_BORROW": str(EXE), "TEST_DB": str(lab.db)}
    with patch.dict(os.environ, env):
        assert invoke(args) == ["completed", "east.gpu.a"]
        lab.api("user/Alice", "seal " + handle)
        assert invoke(args) == ["idle"]
    assert lab.api("user/Alice", "result u.Alice n") == ["result", "23"]
    invoke(["gateway", lab.db, "user/Alice"], "submit cut u.Alice n2 east.gpu.a -", "incomplete")
    lab.api("user/Alice", "status u.Alice n2", "unknown task")
    invoke(["gateway", lab.db, "user/Alice"], "a" * 8193 + "\n", "oversized")


def retry_and_fence(lab):
    alice = lambda cmd, error=None: lab.api("user/Alice", cmd, error)
    old = alice("submit prev g.Lab compute @lab-pair -")[2]
    child = alice("submit child g.Lab report west.cpu.c compute")
    alice("cancel " + old)
    lab.step("east")
    lab.step("west")
    assert child[0] == alice("status g.Lab report")[0] == "queued"
    new = alice("submit retry g.Lab compute @lab-pair -")[2]
    assert old != new
    alice("run " + old + " stale 1", "lease closed")
    alice("dot " + new + " k 8 9")
    # Fewer coordinates than owners produces an empty first chunk.
    lab.step("east")
    lab.step("west")
    alice("seal " + new)
    lab.step("east")
    lab.step("west")
    assert alice("result g.Lab compute") == ["result", "72"]
    assert alice("status g.Lab report")[0] == "active"


def shared_pools(lab):
    # The East and West stages use different atoms and primary pools. Their
    # shared fabric holds two units. The third stage uses an independent path.
    user = lambda cmd, error=None: lab.api("user/Alice", cmd, error)
    user("submit bundle g.Lab impossible @lab-pair -", "bundle exceeds pool capacity")
    east = user("submit e g.Lab first east.gpu.b -")[2]
    user("run " + east + " op 7")
    ticket = lab.api("owner/east", "take lane")
    assert ticket[0] == "work"
    assert user("submit w g.Lab second west.cpu.c -")[0] == "queued"
    assert user("cancel " + east)[0] == "closing"
    lab.step("west")
    other = user("submit a u.Alice independent east.gpu.a -")[2]
    user("dot " + other + " independent 2,3 4,5")
    assert lab.step("east") == ["completed", "east.gpu.a"]
    user("seal " + other)
    lab.step("east")
    assert user("result u.Alice independent") == ["result", "23"]
    assert user("status g.Lab second")[0] == "queued"
    lab.api("owner/east", f"done lane {ticket[1]} {digest(7, 'east.gpu.b')}")
    assert user("status g.Lab second")[0] == "queued"
    lab.step("east")
    assert user("status g.Lab second")[0] == "active"


def withdraw_waiter(lab):
    user = lambda cmd: lab.api("user/Alice", cmd)
    user("submit east g.Lab occupied east.gpu.b -")
    assert user("submit gang g.Lab waiting @lab-pair -")[0] == "queued"
    assert user("submit west g.Lab free west.cpu.c -")[0] == "queued"
    user("withdraw g.Lab waiting")
    assert user("status g.Lab free")[0] == "active"


def legacy_pool_schema(lab):
    user = lambda cmd: lab.api("user/Alice", cmd)
    lease = user("submit legacy g.Lab old west.cpu.c -")[2]
    user(f"dot {lease} k 2 9")
    ticket = lab.api("owner/west", "take legacy")
    # Version zero has only the primary pool fields on atom.
    with sqlite3.connect(lab.db) as db:
        db.executescript("DROP TABLE cpu_policy; DROP TABLE cpu_source; ALTER TABLE atom DROP COLUMN online; DROP INDEX owner_cpu; ALTER TABLE atom DROP COLUMN cpu; DROP VIEW atom_demand; DROP TABLE extra_charge; PRAGMA user_version=0;")
    assert lab.step("east") == ["idle"]  # upgrade through the local owner entry point
    assert lab.api("owner/west", "take legacy") == ticket
    lab.api("owner/west", f"done legacy {ticket[1]} 18")
    user("seal " + lease)
    lab.step("west")
    assert user("result g.Lab old") == ["result", "18"]


def charge_validation(lab):
    base = (ROOT / "examples/lab.conf").read_text()
    for directive, error in [
        ("charge east.gpu.a east-bandwidth 1", "duplicate pool charge"),
        ("charge east.gpu.a west-bandwidth 1\ncharge east.gpu.a west-bandwidth 2", "duplicate pool charge"),
        ("charge east.gpu.a west-bandwidth 0", "invalid pool charge"),
        ("charge east.gpu.a missing 1", "FOREIGN KEY"),
        ("charge missing west-bandwidth 1", "FOREIGN KEY"),
    ]:
        config = lab.root / "invalid.conf"
        config.write_text(base + directive + "\n")
        invoke(["init", lab.root / "invalid.db", config], error=error)


for scenario in ([gang, workflow, dot_product] if DEMO else
                 [gang, workflow, contention, policy, dot_product, transport_frames, retry_and_fence,
                  shared_pools, legacy_pool_schema, charge_validation, withdraw_waiter]):
    with tempfile.TemporaryDirectory() as directory:
        extra = "member g.Lab Eve e\natom east.gpu.full east east-bandwidth 2\npermit g.Lab east.gpu.full\n"
        if scenario is shared_pools:
            extra += "pool fabric 2\ncharge east.gpu.b fabric 1\ncharge west.cpu.c fabric 2\n"
        scenario(Lab(directory, extra))
    print(f"PASS {scenario.__name__}")
