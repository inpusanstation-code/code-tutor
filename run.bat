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
  rem 앱이 업데이트 뒤 창 없이 다시 시작하는 중이면 멈추지 않고 이미 깔린 패키지로 켠다 - 출력은 data\restart.log
  if defined CODETUTOR_QUIET goto start_app
  pause
  exit /b 1
)
call :ensure_webview2
if errorlevel 1 exit /b 1
rem 설치가 끝났음을 기록하고 바로가기 'Code Tutor'를 만든다 - 다음부터는 그 바로가기로 켜면 터미널 창이 뜨지 않는다
".venv\Scripts\python.exe" launch.pyw --setup >nul 2>nul
:start_app
rem 콘솔 없는 원래 파이썬 pythonw로 켠다 - launch.pyw 참고. 가상환경의 pythonw.exe는 대리 실행 파일이라 콘솔이 붙을 수 있다
".venv\Scripts\python.exe" launch.pyw --spawn
if errorlevel 1 start "" ".venv\Scripts\pythonw.exe" app.py
rem 이 창이 run.bat 하나를 돌리려고 열린 것이면 - 더블클릭, 예전 앱이 업데이트 뒤 연 cmd /K - 창까지 닫는다.
rem 직접 연 cmd 창에서 run.bat을 친 경우는 그 창을 닫지 않는다.
setlocal EnableDelayedExpansion
set "CL=!CMDCMDLINE!"
if /i not "!CL:%~nx0=!"=="!CL!" exit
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
  if not defined CODETUTOR_QUIET pause
  exit /b 1
)
echo uv 설치 완료.
exit /b 0

:ensure_webview2
rem 화면은 Microsoft Edge WebView2로 그린다. Windows 11에는 기본으로 있고, 일부 Windows 10에는 없다.
rem 없으면 Microsoft 공식 설치 프로그램(약 2MB)을 받아 조용히 설치한다. 관리자 권한이 없으면 이 사용자에게만 설치되어 UAC 창도 안 뜬다.
call :has_webview2
if not errorlevel 1 exit /b 0
echo Microsoft Edge WebView2 런타임이 없어 설치합니다. 인터넷 연결이 필요하고 1~2분 걸립니다...
set "WV2_SETUP=%TEMP%\MicrosoftEdgeWebview2Setup.exe"
powershell -NoProfile -ExecutionPolicy ByPass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $env:WV2_SETUP"
if errorlevel 1 goto webview2_fail
"%WV2_SETUP%" /silent /install
del "%WV2_SETUP%" >nul 2>nul
call :has_webview2
if errorlevel 1 goto webview2_fail
echo WebView2 설치 완료.
exit /b 0

:webview2_fail
del "%WV2_SETUP%" >nul 2>nul
echo WebView2 설치 실패 - 인터넷 연결을 확인하고 다시 실행하거나,
echo   https://developer.microsoft.com/microsoft-edge/webview2/ 에서 'Evergreen Bootstrapper'를 받아 설치하세요.
if not defined CODETUTOR_QUIET pause
exit /b 1

:has_webview2
rem pywebview가 보는 것과 같은 레지스트리 키(컴퓨터 전체 64/32비트, 사용자별). pv = 설치된 버전
for %%K in ("HKLM\SOFTWARE\WOW6432Node" "HKLM\SOFTWARE" "HKCU\Software") do (
  for /f "tokens=1,3" %%A in ('reg query "%%~K\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" /v pv 2^>nul') do (
    if /i "%%A"=="pv" if not "%%B"=="" if not "%%B"=="0.0.0.0" exit /b 0
  )
)
exit /b 1
