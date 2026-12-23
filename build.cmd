@echo off
setlocal
cd /d "%~dp0Work"
if not exist "AF2.EXE" (
    echo [ERROR] Put your original Armored Fist 2 v1.03 AF2.EXE into Work\ first.
    exit /b 1
)
python extract_af2.py AF2.EXE -o af2_103.img || exit /b 1
python img_to_pe.py af2_103.img af2_103.pe.exe || exit /b 1
python run_lift.py || exit /b 1
if not exist "..\Game" mkdir "..\Game"
copy /y af2_103.img "..\Game\af2_103.img" >nul
call compile.cmd || exit /b 1
echo [DONE] Built ..\Game\af2_recomp.exe
