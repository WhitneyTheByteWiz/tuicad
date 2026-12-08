@echo off
setlocal
cd /d "%~dp0"
if not defined NVIDIA_API_KEY (
  echo NVIDIA_API_KEY is not set - the LLM planner needs it: setx NVIDIA_API_KEY your-key, then reopen the terminal.
  exit /b 1
)
"C:\Program Files\KiCad\10.0\bin\python.exe" -c "import sys; sys.path.insert(0, 'src'); sys.argv = ['ai_kicad.build'] + sys.argv[1:]; import runpy; runpy.run_module('ai_kicad.build', run_name='__main__')" %*
