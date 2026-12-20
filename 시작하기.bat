@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PLANETA_ROOT=%~dp0"
powershell -NoProfile -Command "$p = $env:PLANETA_ROOT; if ($p -match '[^\x21-\x7E]|[\x22\x27\x26\x5E\x21\x25]') { Write-Host '[오류] 설치 경로에 한글, 공백 또는 특수문자가 포함되어 있어요.'; Write-Host ('       현재 경로: ' + $p); Write-Host '       예: C:\Planeta-TTS-Studio 처럼 영문·숫자만 있는 폴더로 옮긴 뒤 다시 실행해 주세요.'; exit 1 }"
if errorlevel 1 (
    pause
    exit /b 1
)

set "UV_PYTHON_INSTALL_DIR=%~dp0.runtime\python"
set "UV_CACHE_DIR=%~dp0.runtime\cache"
set "UV_PYTHON_PREFERENCE=only-managed"

echo ================================================
echo   Planeta TTS Studio 시작 중...
echo ================================================

if not exist "%~dp0tools\uv.exe" (
    echo [1/4] 처음 실행 준비 중입니다. 설치 도구^(uv^)를 내려받는 중...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$env:UV_INSTALL_DIR='%~dp0tools'; $env:UV_NO_MODIFY_PATH='1'; irm https://astral.sh/uv/install.ps1 | iex"
    if not exist "%~dp0tools\uv.exe" (
        echo.
        echo [오류] 설치 도구를 내려받지 못했어요. 인터넷 연결을 확인하고 다시 실행해 주세요.
        pause
        exit /b 1
    )
)

echo [2/4] 앱 실행 환경을 확인하고 있습니다. 몇 분 걸릴 수 있어요...
"%~dp0tools\uv.exe" sync --frozen --no-dev
if errorlevel 1 (
    echo.
    echo [오류] 실행 환경 준비에 실패했어요. 인터넷 연결과 남은 디스크 공간을 확인한 뒤 다시 실행해 주세요.
    pause
    exit /b 1
)

echo [3/4] 음성 엔진^(GPT-SoVITS v2Pro^)을 확인하고 있습니다.
echo       처음 한 번은 약 8GB를 내려받아요^(인터넷 속도에 따라 30분~1시간^). 중간에 꺼져도 다시 실행하면 이어받아요.
"%~dp0.venv\Scripts\python.exe" -m app.engine_setup
if errorlevel 1 (
    echo.
    echo [오류] 음성 엔진 준비에 실패했어요. 인터넷 연결과 남은 디스크 공간^(최소 25GB^)을 확인하고 다시 실행해 주세요.
    pause
    exit /b 1
)

echo [4/4] Planeta TTS Studio를 여는 중입니다...
"%~dp0.venv\Scripts\python.exe" -m app.main
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [오류] 앱이 예상치 못하게 종료됐어요^(코드 %EXIT_CODE%^).
    pause
    exit /b %EXIT_CODE%
)
