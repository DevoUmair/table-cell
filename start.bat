@echo off
rem Starts the parts of Tablecell, each in its own window. Close a window to stop that part.
cd /d "%~dp0"
if not exist ".env" (
  echo There is no .env file yet. Run: uv run python scripts/make_env.py
  pause
  exit /b 1
)
rem Installs new packages once, before anything runs. A running part would lock its own files.
uv sync --python 3.12
if errorlevel 1 (
  echo.
  echo Close every other Tablecell window, or press Ctrl+C in it, and start this file again.
  pause
  exit /b 1
)
if not exist "web\node_modules" (
  pushd web
  call npm install
  popd
)
start "Tablecell voice" cmd /k uvx --python 3.12 --with torch==2.14.0 --with tokenizers==0.23.2 --with huggingface-hub==1.32.0 pocket-tts@4.0.1 serve --language english_7m_2026-10 --port 8001
start "Tablecell API" cmd /k uv run --no-sync tablecall api
start "Tablecell agent" cmd /k uv run --no-sync tablecall agent dev
start "Tablecell staff page" /d "%~dp0web" cmd /k npm run dev
start "Tablecell on your phone" /d "%~dp0web" cmd /k npm run phone
echo Waiting for the parts to start...
timeout /t 15 /nobreak >nul
start "" http://localhost:3000
