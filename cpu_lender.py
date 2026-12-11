"""Discover a lender's available logical CPUs, publish capacity and service leases."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent
BINARY = ROOT / "borrow"


def discover(mode):
    if hasattr(os, "sched_getaffinity"):
        return sorted(os.sched_getaffinity(0))
    if mode == "pinned":
        raise ValueError("Pinned CPU discovery requires Linux affinity support.")
    count = os.sysconf("SC_NPROCESSORS_ONLN")
    if count < 1:
        raise ValueError("The operating system did not report its online CPU count.")
    return list(range(count))


class Lender:
    def __init__(self, directory, transport):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.transport = list(map(str, transport))
        self.recover = set(self.directory.glob("worker-*.lane"))
        self.lock = (self.directory / "publisher.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise ValueError("A CPU lender is already using this lane directory.")

    def gateway(self, packet):
        if len(packet) > 8192:
            raise ValueError("CPU inventory exceeds the gateway frame limit.")
        if self.transport[0] == "local":
            cmd = [BINARY, "gateway", self.transport[1], "owner/" + self.transport[2]]
        else:
            cmd = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                   "-oClearAllForwardings=yes", "--", self.transport[1]]
        return self.call(cmd, packet + "\n").split()

    @staticmethod
    def call(cmd, packet=None):
        result = subprocess.run(cmd, input=packet, text=True, capture_output=True, timeout=45)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Lender command failed.")
        return result.stdout.strip()

    def synchronize(self):
        tag, revision, mode = self.gateway("cpu-revision")
        if tag != "revision":
            raise ValueError("Invalid inventory revision reply.")
        cpus = discover(mode)
        listing = ",".join(map(str, cpus)) or "-"
        tag, ready = self.gateway(f"cpu-report {revision} {mode} {listing}")
        if tag != "ready":
            raise ValueError("Invalid CPU inventory reply.")
        return len(cpus), int(ready)

    def poll(self):
        capacity, ready = self.synchronize()
        # Idle lenders use one poll for drain acknowledgements. Start extra
        # lanes only for runnable stages. Revisit durable lanes after a crash.
        width = max(1, min(capacity, ready))
        paths = {self.directory / f"worker-{i}.lane" for i in range(width)} | self.recover
        with ThreadPoolExecutor(max_workers=max(1, min(len(paths), capacity))) as workers:
            futures = {path: workers.submit(self.call, [BINARY, "owner-once", path, *self.transport])
                       for path in sorted(paths)}
            errors = []
            for path, future in futures.items():
                try:
                    future.result()
                    self.recover.discard(path)
                except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                    self.recover.add(path)
                    errors.append(str(exc))
        if errors:
            raise ValueError(errors[0])

    def serve(self, stop, report):
        while not stop.is_set():
            try:
                self.poll()
                report("")
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                report(str(exc))
            stop.wait(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane_directory", type=Path)
    mode = parser.add_subparsers(dest="mode", required=True)
    local = mode.add_parser("local")
    local.add_argument("database", type=Path)
    local.add_argument("owner")
    ssh = mode.add_parser("ssh")
    ssh.add_argument("alias")
    args = parser.parse_args()
    transport = (["local", args.database, args.owner] if args.mode == "local" else ["ssh", args.alias])
    lender = Lender(args.lane_directory, transport)
    try:
        lender.serve(threading.Event(), lambda error: print(error, file=sys.stderr) if error else None)
    except KeyboardInterrupt:
        pass
    finally:
        lender.lock.close()


if __name__ == "__main__":
    main()
