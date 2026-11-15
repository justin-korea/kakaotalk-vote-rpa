@echo off
REM Create rpa11.bat, rpa52.bat, ... in a deploy folder (vote_id from --roomlist).
REM Usage: generate_rpa_bats.bat [deploy_folder]
REM   e.g. generate_rpa_bats.bat deploy\curationj
REM        generate_rpa_bats.bat   (uses deploy\<admin_id> from config.yaml)

cd /d "%~dp0"

if not "%~1"=="" (
    python generate_rpa_bats.py "%~1"
    exit /b %ERRORLEVEL%
)

for /f "usebackq delims=" %%A in (`python -c "from build_config import read_template_admin_id; print(read_template_admin_id())"`) do set "ADMIN_ID=%%A"
if not defined ADMIN_ID (
    echo [ERROR] admin_id required: generate_rpa_bats.bat deploy\your_id
    exit /b 1
)
set "DEPLOY_DIR=deploy\%ADMIN_ID%"
if not exist "%DEPLOY_DIR%\config.yaml" (
    echo [ERROR] %DEPLOY_DIR% not found -- run build.bat first.
    exit /b 1
)
python generate_rpa_bats.py "%DEPLOY_DIR%"
exit /b %ERRORLEVEL%
