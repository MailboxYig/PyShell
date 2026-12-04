@echo off
REM fix_davey.bat - put davey below 0.2 so discord.py voice actually sends audio.
REM Run it in the same window you start the bot from. Double-click works too,
REM but if you use a venv, activate it first so this hits the right python.
setlocal
echo Which python:
python -c "import sys; print(sys.executable)"
echo.
echo Installing the pin ...
python -m pip install --only-binary=:all: --no-deps "davey>=0.1.0,<0.2.0"
if errorlevel 1 (
    echo.
    echo No wheel for this python. Trying a source build.
    python -m pip install --no-deps "davey>=0.1.0,<0.2.0"
)
echo.
echo Verdict:
python voice_guard.py
echo.
echo exit code above: 0 good pair / 1 silent pair / 3 cannot tell
pause
