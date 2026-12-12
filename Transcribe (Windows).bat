@echo off
cd /d "%~dp0"
where uv >nul 2>nul || (
  echo Installing uv, one time only...
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)
uv run --python 3.12 transcribe.py
if errorlevel 1 pause
