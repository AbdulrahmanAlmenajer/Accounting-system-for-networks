@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "SABA_HOST=127.0.0.1"
set "SABA_PORT=8000"
REM لحفظ النسخ الاحتياطية خارج هذا المجلد احذف REM من السطر التالي وعدّل المسار:
REM set "SABA_BACKUP_DIR=D:\SabaBackups"

set "PY_CMD="
for /f "delims=" %%V in ('py -3 -c "import sys; print(sys.version_info[0])" 2^>nul') do (
  if "%%V"=="3" set "PY_CMD=py -3"
)
if not defined PY_CMD (
  for /f "delims=" %%V in ('python -c "import sys; print(sys.version_info[0])" 2^>nul') do (
    if "%%V"=="3" set "PY_CMD=python"
  )
)

if not defined PY_CMD (
  echo [خطأ] لم يتم العثور على Python 3 على هذا الجهاز.
  echo يرجى تثبيت Python 3 ثم إعادة المحاولة.
  pause
  exit /b 1
)

echo جاري تشغيل نظام حسابات شبكة سبأ...
echo اترك هذه النافذة مفتوحة أثناء العمل، واضغط Ctrl+C أو أغلق النافذة للإيقاف.
echo.

start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:%SABA_PORT%"
%PY_CMD% run.py serve --host %SABA_HOST% --port %SABA_PORT%

if errorlevel 1 (
  echo.
  echo توقف الخادم بسبب خطأ.
  pause
)
