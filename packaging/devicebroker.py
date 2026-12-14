"""Installable role commands for a self-hosted DeviceBroker network."""
import argparse
import base64
import binascii
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
BINARY = ROOT / "borrow"
SSH_OPTIONS = ["-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
               "-oClearAllForwardings=yes"]


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,78}", value) or value in (".", ".."):
        raise argparse.ArgumentTypeError("Use 1–78 letters, digits, dots, underscores or hyphens.")
    return value


def state_home():
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base and Path(base).is_absolute()
            else Path.home() / ".local" / "state") / "devicebroker"


def init_database(database, inventory):
    if database.exists():
        raise ValueError(f"Broker database already exists at {database}.")
    database.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=database.parent) as temporary:
        candidate = Path(temporary) / "broker.db"
        subprocess.run([BINARY, "init", candidate, inventory], check=True, stdout=subprocess.DEVNULL)
        # Publish the complete database without replacing one created by another initializer.
        os.link(candidate, database)
    print(database)


def authorized_key(database, role, name, key_file):
    key_text = key_file.read_text().splitlines()
    fields = key_text[0].split(maxsplit=2) if len(key_text) == 1 else []
    if len(fields) < 2 or fields[0] != "ssh-ed25519":
        raise ValueError("Supply one OpenSSH Ed25519 public key.")
    try:
        key = base64.b64decode(fields[1], validate=True)
    except binascii.Error as error:
        raise ValueError("Invalid Ed25519 public key.") from error
    prefix = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
    if not key.startswith(prefix) or len(key) != len(prefix) + 32:
        raise ValueError("Invalid Ed25519 public key.")
    if any(char in str(BINARY) + str(database) for char in ('\\', '\r', '\n')):
        raise ValueError("The broker installation and database paths must avoid backslashes and line breaks.")
    principal = ("owner/" if role == "lender" else "user/") + name
    command = " ".join(shlex.quote(str(part)) for part in (BINARY, "gateway", database, principal))
    command = command.replace('"', '\\"')
    print(f'restrict,command="{command}" ssh-ed25519 {fields[1]} devicebroker:{principal}')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action, help_text in [
            ("init", "Initialize a new broker database from an inventory"),
            ("console", "Open the broker operator dashboard"),
            ("enroll", "Print the restricted OpenSSH authorized_keys entry for a peer")]:
        actions.add_parser(action, help=help_text).add_argument(
            "--db", type=Path, default=state_home() / "broker.db")
    actions.choices["init"].add_argument(
        "inventory", type=Path, help=f"Inventory configuration (examples in {ROOT / 'examples'})")
    console = actions.choices["console"]
    console.add_argument("--actor", required=True, type=identifier)
    console.add_argument("--public-origin")
    console.add_argument("--port", type=int)
    console.add_argument("--no-browser", action="store_true")
    enroll = actions.choices["enroll"]
    enroll.add_argument("role", choices=("borrower", "lender"))
    enroll.add_argument("name", type=identifier)
    enroll.add_argument("public_key", type=Path)
    lender = actions.add_parser("lend", help="Publish local CPUs and execute assigned jobs")
    lender.add_argument("alias", type=identifier, help="Lender's trusted SSH host alias")
    lender.add_argument("--lanes", type=Path, help="Persistent lender lane directory")
    borrower = actions.add_parser("request", help="Send one borrower command to a broker")
    borrower.add_argument("alias", type=identifier, help="Borrower's trusted SSH host alias")
    borrower.add_argument("fields", nargs=argparse.REMAINDER, metavar="COMMAND")
    args = parser.parse_args()

    if args.action in ("lend", "request") and args.alias.startswith("-"):
        parser.error("An SSH alias cannot begin with a hyphen.")
    try:
        if args.action in ("init", "enroll", "console"):
            args.db = args.db.expanduser().resolve()
        if args.action == "init":
            init_database(args.db, args.inventory)
        elif args.action == "enroll":
            if not args.db.is_file():
                raise ValueError(f"Initialize the broker database at {args.db} first.")
            authorized_key(args.db, args.role, args.name, args.public_key)
        elif args.action == "console":
            command = [sys.executable, str(ROOT / "console/server.py"), "--db", str(args.db),
                       "--actor", args.actor]
            for flag, value in (("--public-origin", args.public_origin), ("--port", args.port)):
                if value is not None:
                    command.extend((flag, str(value)))
            if args.no_browser:
                command.append("--no-browser")
            os.execv(sys.executable, command)
        elif args.action == "lend":
            lanes = args.lanes or state_home() / "lenders" / args.alias
            os.execv(sys.executable, [sys.executable, str(ROOT / "cpu_lender.py"),
                                    str(lanes), "ssh", args.alias])
        else:
            frame = " ".join(args.fields)
            if (not args.fields or len(frame) > 8192 or
                    any(not re.fullmatch(r"[!-~]+", field) for field in args.fields)):
                raise ValueError("Pass a borrower command with printable, space-free fields.")
            return subprocess.run(["ssh", *SSH_OPTIONS, "--", args.alias],
                                  input=frame + "\n", text=True).returncode
    except subprocess.CalledProcessError as error:
        return error.returncode
    except (OSError, ValueError) as error:
        print(f"devicebroker: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
