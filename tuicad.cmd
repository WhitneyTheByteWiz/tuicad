@echo off
setlocal
cd /d "%~dp0"

if defined KICAD_PYTHON (set "KICAD_PY=%KICAD_PYTHON%") else (set "KICAD_PY=C:\Program Files\KiCad\10.0\bin\python.exe")

"%KICAD_PY%" -c "import sys; sys.path.insert(0, 'src'); sys.argv = ['tuicad.build'] + sys.argv[1:]; import runpy; runpy.run_module('tuicad.build', run_name='__main__')" %*
