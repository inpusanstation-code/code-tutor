@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem uv가 없으면 먼저 설치 (공식 설치 스크립트, 사용자 폴더에 설치되어 관리자 권한 불필요)
where uv >nul 2>nul
if errorlevel 1 call :install_uv
if errorlevel 1 exit /b 1
if not exist .venv (
  echo 첫 실행: 가상환경을 만들고 패키지를 설치합니다...
  uv venv
)
uv pip install -q pywebview pymcprotocol pdfplumber pypdfium2 keyring
if errorlevel 1 (
  echo 패키지 설치 실패 - 위의 메시지를 확인하세요.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" app.py
exit /b 0

:install_uv
echo uv가 없어 먼저 설치합니다. 인터넷 연결이 필요합니다...
powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
rem 설치 스크립트가 PATH를 바꿔도 이 창에는 반영되지 않으므로 설치 위치를 직접 붙인다
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv 설치 실패 - 인터넷 연결을 확인하거나 PowerShell에서 아래 명령을 직접 실행한 뒤 다시 실행하세요.
  echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  pause
  exit /b 1
)
echo uv 설치 완료.
exit /b 0
