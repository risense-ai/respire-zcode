#!/usr/bin/env bash
# Offline HTTP fixtures only; never discover or write the user's memory library.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
"$PYTHON" -B -m unittest discover -s tests -p test_ci.py -v
