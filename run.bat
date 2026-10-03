@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo 첫 실행: 가상환경을 만들고 패키지를 설치합니다...
  uv venv
)
uv pip install -q pywebview pymcprotocol pdfplumber pypdfium2 keyring
if errorlevel 1 (
  echo 패키지 설치 실패 - uv 가 설치되어 있는지 확인하세요.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" app.py
