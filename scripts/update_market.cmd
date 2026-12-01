@echo off
rem Fetch TWSE/TPEx daily reports into data\ and push them to GitHub Pages.
rem Runs from Windows Task Scheduler in a dedicated clone (D:\claude\portfolio-data), never in a working copy with edits.
rem TWSE blocks cloud IPs (Cloudflare, GitHub Actions), so this must run from a home connection.
rem ASCII only.
setlocal
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONIOENCODING=utf-8
set PY=C:\Users\Raid.L\AppData\Local\Programs\Python\Python312\python.exe
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set RUNDATE=%%i
set LOG=logs\market_%RUNDATE%.log
echo ===== %RUNDATE% %TIME% start ===== >> "%LOG%"
git pull -q --rebase --autostash origin main >> "%LOG%" 2>&1
"%PY%" scripts\fetch_market.py >> "%LOG%" 2>&1
git add data >> "%LOG%" 2>&1
git diff --cached --quiet
if %ERRORLEVEL%==0 goto nochange
git commit -q -m "data: %RUNDATE% %TIME:~0,5%" >> "%LOG%" 2>&1
git push -q origin HEAD:main >> "%LOG%" 2>&1
echo pushed, exit %ERRORLEVEL% >> "%LOG%"
goto done
:nochange
echo no changes >> "%LOG%"
:done
echo ===== %RUNDATE% %TIME% end ===== >> "%LOG%"
exit /b 0
