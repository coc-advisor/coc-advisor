@echo off
setlocal
title coc-advisor

rem L'unico file da dare a chi usa il bot. Lo si mette dove si vuole e si fa
rem doppio clic: scarica da GitHub la versione piu' recente nella cartella
rem coc-advisor accanto a se', e apre il launcher. Se la versione e' gia'
rem quella, o se GitHub non risponde, apre quella che c'e'.
rem Impostazioni, contatori e log non vengono toccati.
rem Va bene anche dentro la cartella del bot: in quel caso aggiorna quella,
rem invece di crearne una seconda all'interno.

set "REPO=coc-advisor/coc-advisor"
set "API=https://api.github.com"
set "SITO=https://github.com"

set "DEST=%~dp0coc-advisor"
set "SALTA="
if exist "%~dp0scripts\launcher.py" set "DEST=%~dp0."
if exist "%~dp0scripts\launcher.py" set "SALTA=/XF scarica-e-avvia.bat"
rem La cartella di chi sviluppa il bot non si aggiorna: perderebbe il lavoro.
if exist "%DEST%\.git" goto :avvia
set "LAVORO=%TEMP%\coc-advisor-aggiorna"
set "TAR=%SystemRoot%\System32\tar.exe"
set "CURL=%SystemRoot%\System32\curl.exe"

if exist "%LAVORO%" rmdir /s /q "%LAVORO%"
mkdir "%LAVORO%\nuova" || goto :fail

echo.
echo   Cerco aggiornamenti ...
set "NUOVA="
set "VECCHIA="
"%CURL%" -fsSL --connect-timeout 10 -H "Accept: application/vnd.github.sha" "%API%/repos/%REPO%/commits/main" -o "%LAVORO%\versione.txt" 2>nul
if exist "%LAVORO%\versione.txt" set /p NUOVA=<"%LAVORO%\versione.txt"
if exist "%DEST%\stato\versione.txt" set /p VECCHIA=<"%DEST%\stato\versione.txt"
if not defined NUOVA goto :senzarete
if "%NUOVA%"=="%VECCHIA%" (
    echo   Hai gia' l'ultima versione.
    goto :avvia
)

echo   Scarico la versione nuova ...
"%CURL%" -fsSL --connect-timeout 10 "%SITO%/%REPO%/archive/%NUOVA%.zip" -o "%LAVORO%\nuova.zip" || goto :senzarete
"%TAR%" -xf "%LAVORO%\nuova.zip" -C "%LAVORO%\nuova" || goto :fail
set "ORIGINE="
for /d %%D in ("%LAVORO%\nuova\*") do set "ORIGINE=%%D"
if not defined ORIGINE goto :fail
if not exist "%ORIGINE%\avvia.bat" goto :fail

robocopy "%ORIGINE%" "%DEST%" /E %SALTA% /R:2 /W:1 /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :fail
if not exist "%DEST%\stato" mkdir "%DEST%\stato"
>"%DEST%\stato\versione.txt" echo %NUOVA%
echo   Aggiornato.

:avvia
rmdir /s /q "%LAVORO%" 2>nul
call "%DEST%\avvia.bat" %*
exit /b %errorlevel%

:senzarete
if exist "%DEST%\avvia.bat" (
    echo   GitHub non risponde: apro la versione che hai gia'.
    goto :avvia
)
echo   Non riesco a scaricare il bot: controlla internet e riprova.
echo.
pause
exit /b 1

:fail
echo   Aggiornamento non riuscito: il messaggio, se c'e', e' qui sopra.
if exist "%DEST%\avvia.bat" (
    echo   Apro la versione che hai gia'.
    goto :avvia
)
echo.
pause
exit /b 1
