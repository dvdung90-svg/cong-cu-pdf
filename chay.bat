@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -c "import sys" >nul 2>nul && goto thuvien
)
rem Tim Python 3.12 tro len, co kem tkinter
set "PY="
for %%P in ("py -3" "python" "python3") do if not defined PY (
  %%~P -c "import sys, tkinter, venv; sys.exit(sys.version_info < (3, 12))" >nul 2>nul && set "PY=%%~P"
)
if not defined PY goto thieu
echo Dang cai dat lan dau, mat vai phut, vui long cho...
%PY% -m venv --clear .venv || goto loi
:thuvien
.venv\Scripts\python.exe -c "import pdf2docx, cv2, pymupdf" >nul 2>nul || (
  echo Dang cai thu vien, vui long cho...
  .venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt || goto loi
)
if "%~1"=="" (
  start "" .venv\Scripts\pythonw.exe app.py
  exit /b 0
)
.venv\Scripts\python.exe app.py %*
exit /b %errorlevel%
:thieu
echo.
echo May nay chua co Python 3.12 tro len.
echo   Cach 1: mo PowerShell, chay lenh:  winget install -e --id Python.Python.3.15
echo   Cach 2: tai tai  https://www.python.org/downloads/windows/
echo Cai xong, bam dup lai chay.bat. Xem them trong README.md.
echo.
pause
exit /b 1
:loi
echo.
echo Khong cai dat duoc. Hay kiem tra ket noi mang roi bam dup lai chay.bat.
pause
exit /b 1
