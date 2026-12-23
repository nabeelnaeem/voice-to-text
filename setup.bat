@echo off
cd /d "%~dp0"
py -3.13 -m venv --clear .venv || goto failed
.venv\Scripts\python -m pip install -r requirements.txt || goto failed
powershell -NoProfile -Command "$d = (Get-Location).Path; $s = (New-Object -ComObject WScript.Shell).CreateShortcut(\"$d\Voice to Text.lnk\"); $s.TargetPath = \"$d\.venv\Scripts\pythonw.exe\"; $s.Arguments = '\"' + $d + '\app.py\"'; $s.WorkingDirectory = $d; $s.IconLocation = \"$d\app.ico\"; $s.Save()" || goto failed
echo.
echo Done. Double-click "Voice to Text" to start.
if not defined NO_PAUSE pause
exit /b 0

:failed
echo.
echo Setup failed. Check that 64-bit Python 3.13 and the py launcher are installed.
if not defined NO_PAUSE pause
exit /b 1
