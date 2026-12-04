@echo off
REM Deployment build script. exe is built once; each recipient (admin_id)
REM just gets their own config.yaml alongside it.
REM Usage: build.bat [admin_id] [--no-build]
REM   e.g. build.bat todayroi              -> rebuild + deploy\todayroi\
REM        build.bat                        -> admin_id from config.yaml
REM        build.bat todayroi --no-build   -> reuse existing dist\ exe (faster)

cd /d "%~dp0"
setlocal EnableDelayedExpansion

if /I "%~1"=="--no-build" (
    set "ADMIN_ID="
    set "NO_BUILD=1"
    goto :resolve_admin
)
if /I "%~2"=="--no-build" set "NO_BUILD=1"
if not "%~2"=="" if /I not "%~2"=="--no-build" (
    echo [ERROR] Unknown option: %~2
    echo Usage: build.bat [admin_id] [--no-build]
    exit /b 1
)

if not "%~1"=="" (
    set "ADMIN_ID=%~1"
    goto :after_admin
)

:resolve_admin
for /f "usebackq delims=" %%A in (`python -c "from build_config import read_template_admin_id; print(read_template_admin_id())"`) do set "ADMIN_ID=%%A"

:after_admin
if not defined ADMIN_ID (
    echo [ERROR] admin_id required.
    echo   build.bat ^<admin_id^> [--no-build]
    echo   or set admin_id in config.yaml and run build.bat with no args
    exit /b 1
)
if "!ADMIN_ID!"=="" (
    echo [ERROR] admin_id in config.yaml is empty -- pass admin_id on the command line.
    exit /b 1
)

if not exist "KakaoVoteExtractor.spec" (
    echo [ERROR] KakaoVoteExtractor.spec not found -- required for PyInstaller.
    exit /b 1
)

if not exist "extract_votes.py" (
    echo [ERROR] extract_votes.py not found -- run build.bat from the project root.
    exit /b 1
)

python -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo [ERROR] PyInstaller not installed. Run: pip install pyinstaller
    exit /b 1
)

set "DEPLOY_DIR=deploy\!ADMIN_ID!"

if defined NO_BUILD (
    if not exist "dist\KakaoVoteExtractor.exe" (
        echo [ERROR] dist\KakaoVoteExtractor.exe not found - run without --no-build first.
        exit /b 1
    )
    echo [1/4] --no-build given - reusing existing dist\KakaoVoteExtractor.exe
) else (
    echo [1/4] Building KakaoVoteExtractor.exe with PyInstaller...
    python -m PyInstaller KakaoVoteExtractor.spec --noconfirm
    if errorlevel 1 (
        echo [ERROR] Build failed -- check PyInstaller output above.
        exit /b 1
    )
)

echo [1b] Building Dashboard.exe ...
python -m PyInstaller Dashboard.spec --noconfirm
if errorlevel 1 (
    echo [ERROR] Dashboard build failed -- check PyInstaller output above.
    exit /b 1
)

echo [2/4] Preparing deploy folder: !DEPLOY_DIR!
if exist "!DEPLOY_DIR!" rmdir /s /q "!DEPLOY_DIR!"
mkdir "!DEPLOY_DIR!"
copy /y "dist\KakaoVoteExtractor.exe" "!DEPLOY_DIR!\" >nul
copy /y "dist\Dashboard.exe" "!DEPLOY_DIR!\" >nul
if errorlevel 1 (
    echo [ERROR] Failed to copy exe
    exit /b 1
)

echo [3/4] Generating config.yaml (admin_id=!ADMIN_ID!)
python build_config.py "!ADMIN_ID!" "!DEPLOY_DIR!\config.yaml"
if errorlevel 1 (
    echo [ERROR] Failed to generate config.yaml -- check admin_id in config.yaml template.
    exit /b 1
)

echo [4/4] Generating rpa*.bat launchers (--roomlist vote_id)...
python generate_rpa_bats.py "!DEPLOY_DIR!"
if errorlevel 1 (
    echo [WARN] rpa*.bat generation failed -- run generate_rpa_bats.bat after first exe run or when online.
)

echo.
echo [DONE] Deployment package ready in !DEPLOY_DIR!
echo   - !DEPLOY_DIR!\KakaoVoteExtractor.exe
echo   - !DEPLOY_DIR!\Dashboard.exe
echo   - !DEPLOY_DIR!\config.yaml (admin_id=!ADMIN_ID!)
echo   - !DEPLOY_DIR!\rpaNN.bat (double-click: manual mode for vote_id NN)
echo rooms.json / id_nickname_map.json etc. will be created automatically on first run.
endlocal
