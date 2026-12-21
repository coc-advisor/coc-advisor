@echo off
REM Build a self-contained folder your friend can unzip and run.
REM --onedir (not --onefile): starts faster and trips antivirus heuristics
REM less often, which matters a lot for a tool that captures the screen
REM and injects clicks.
setlocal
cd /d "%~dp0\.."

if not exist .venv\Scripts\python.exe (
  echo No .venv found. Run: py -m venv .venv ^&^& .venv\Scripts\pip install -e .[build]
  exit /b 1
)

.venv\Scripts\pyinstaller ^
  --noconfirm ^
  --onedir ^
  --name CoCAdvisor ^
  --collect-all cv2 ^
  --paths src ^
  src\coc_advisor\cli.py

if errorlevel 1 exit /b 1

echo.
echo Built dist\CoCAdvisor\
echo Zip that folder and send it over.
echo Note: Windows Defender will probably flag it. Add an exclusion on both PCs.
endlocal
