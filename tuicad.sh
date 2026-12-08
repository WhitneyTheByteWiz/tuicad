#!/bin/sh
# TUICAD launcher for macOS/Linux. Windows uses tuicad.cmd.
# pcbnew imports only under KiCad's own Python; override with KICAD_PYTHON
# if plain python3 cannot `import pcbnew`.
set -eu

cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

PY="${KICAD_PYTHON:-python3}"

exec "$PY" -c "import sys; sys.path.insert(0, 'src'); sys.argv = ['tuicad.build'] + sys.argv[1:]; import runpy; runpy.run_module('tuicad.build', run_name='__main__')" "$@"
