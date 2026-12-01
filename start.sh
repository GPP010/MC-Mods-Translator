#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="${SCRIPT_DIR}/src${PYTHONPATH:+:${PYTHONPATH}}"

PYTHON_BIN=""
if [[ -x "${SCRIPT_DIR}/.venv/bin/python" ]]; then
  PYTHON_BIN="${SCRIPT_DIR}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "Error: se necesita Python 3.9+ para ejecutar MC-Mods-Transformer." >&2
  exit 1
fi

if [[ $# -eq 0 ]]; then
  exec "${PYTHON_BIN}" -m mc_migrator ui
else
  exec "${PYTHON_BIN}" -m mc_migrator "$@"
fi
