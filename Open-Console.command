#!/bin/sh
set -eu
cd "$(dirname "$0")"
make borrow
exec python3 console/server.py "$@"
