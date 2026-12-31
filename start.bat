@echo off
rem Starts the four parts of Tablecall, each in its own window. Close a window to stop that part.
cd /d "%~dp0"
if not exist ".env" (
  echo There is no .env file yet. Run: uv run python scripts/make_env.py
  pause
  exit /b 1
)
if not exist "web\node_modules" (
  pushd web
  call npm install
  popd
)
start "Tablecall voice" cmd /k uvx --python 3.12 --with torch==2.14.0 --with tokenizers==0.23.2 --with huggingface-hub==1.32.0 pocket-tts@4.0.1 serve --port 8001
start "Tablecall API" cmd /k uv run tablecall api
start "Tablecall agent" cmd /k uv run tablecall agent dev
start "Tablecall staff page" /d "%~dp0web" cmd /k npm run dev
echo Waiting for the parts to start...
timeout /t 15 /nobreak >nul
start "" http://localhost:3000
