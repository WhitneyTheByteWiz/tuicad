@echo off
setlocal
cd /d "%~dp0"

rem The LLM planner needs NVIDIA_API_KEY; the default flasher class does not.
echo %* | findstr /C:"--planner llm" >nul && (
  if not defined NVIDIA_API_KEY (
    echo NVIDIA_API_KEY is not set - the LLM planner needs it: setx NVIDIA_API_KEY your-key, then reopen the terminal.
    exit /b 1
  )
)

if defined KICAD_PYTHON (set "KICAD_PY=%KICAD_PYTHON%") else (set "KICAD_PY=C:\Program Files\KiCad\10.0\bin\python.exe")

"%KICAD_PY%" -c "import sys; sys.path.insert(0, 'src'); sys.argv = ['tuicad.build'] + sys.argv[1:]; import runpy; runpy.run_module('tuicad.build', run_name='__main__')" %*
