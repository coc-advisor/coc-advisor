@echo off
setlocal
cd /d "%~dp0"
title coc-advisor

if exist ".venv\Scripts\pythonw.exe" goto :librerie

:prima
echo.
echo   coc-advisor - prima installazione
echo   ---------------------------------
echo   Preparo Python e le librerie. Serve internet, ci vuole qualche minuto.
echo   Succede solo la prima volta.
echo.

set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY goto :nopython

%PY% -c "import tkinter" >nul 2>&1 || goto :notk

echo   Creo l'ambiente nella cartella .venv ...
%PY% -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
echo   Installo le librerie (numpy, opencv, pywin32) ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet || goto :fail
copy /y requirements.txt ".venv\librerie-installate.txt" >nul
echo.
echo   Installazione finita.
echo.

goto :run

rem Una versione nuova puo' volere librerie in piu': le installa solo quando
rem l'elenco e' cambiato.
:librerie
fc /b requirements.txt ".venv\librerie-installate.txt" >nul 2>&1 && goto :run
rem Se la prima installazione e' stata interrotta la cartella .venv c'e' ma
rem e' a meta', e pip non parte: si butta via e si rifa' da capo.
".venv\Scripts\python.exe" -m pip --version >nul 2>&1 || goto :rifai
echo.
echo   Aggiorno le librerie, un minuto ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet || goto :nolib
copy /y requirements.txt ".venv\librerie-installate.txt" >nul

:run
if /i "%~1"=="--solo-installa" exit /b 0
start "" ".venv\Scripts\pythonw.exe" "scripts\launcher.py"
exit /b 0

:rifai
echo.
echo   L'installazione di prima e' rimasta a meta': la rifaccio da capo.
rmdir /s /q ".venv" 2>nul
if not exist ".venv" goto :prima
echo.
echo   Non riesco a togliere la cartella .venv: chiudi il bot, se e' aperto,
echo   oppure riavvia il PC, e rifai doppio clic.
echo.
pause
exit /b 1

:nopython
echo   Non trovo Python 3.11 o piu' recente su questo PC.
echo.
echo   Installalo in uno di questi due modi:
echo     - da https://www.python.org/downloads/
echo       (durante l'installazione spunta "Add python.exe to PATH")
echo     - oppure apri PowerShell e scrivi:
echo       winget install -e --id Python.Python.3.12
echo.
echo   Poi chiudi questa finestra e fai di nuovo doppio clic su avvia.bat
echo.
pause
exit /b 1

:notk
echo   Python c'e' ma senza tkinter, che serve per la finestra.
echo   Reinstalla Python da python.org lasciando spuntato "tcl/tk and IDLE".
echo.
pause
exit /b 1

:nolib
echo.
echo   Non riesco a scaricare le librerie nuove: controlla internet e rifai
echo   doppio clic su avvia.bat.
echo.
pause
exit /b 1

:fail
echo.
echo   Qualcosa e' andato storto: il messaggio e' qui sopra.
echo   Tolgo l'installazione a meta', cosi' al prossimo doppio clic riparte da capo.
if exist ".venv" rmdir /s /q ".venv"
echo.
pause
exit /b 1
