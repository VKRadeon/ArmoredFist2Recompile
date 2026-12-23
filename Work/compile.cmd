@echo off
setlocal
set "HERE=%~dp0"
set "SRC=%HERE%src"
set "HOST=%~dp0host"
set "MINGW=e:\apps\dev\VSS\mingw64\bin"
set "CXX=%MINGW%\g++.exe"
set "CC=%MINGW%\gcc.exe"
set "YMFM=%HERE%..\third_party\ymfm\src"

pushd "%HERE%"
if not exist "%HERE%..\Game" mkdir "%HERE%..\Game"

"%CXX%" -O1 -w -c -I"%HOST%" -I"%YMFM%"   "%HOST%\opl3.cpp" "%YMFM%\ymfm_opl.cpp" "%YMFM%\ymfm_adpcm.cpp" "%YMFM%\ymfm_pcm.cpp" || goto :fail

"%CC%" -O1 -foptimize-sibling-calls -w -Wno-int-conversion -Wno-incompatible-pointer-types   -Wno-implicit-function-declaration -Wno-implicit-int   -DGUEST_DS_BASE=0x00400000u -I"%HOST%" -I"%SRC%"   "%HOST%\main.c" "%HOST%\settings.c" "%HOST%\gamepad.c" "%HOST%\dos32.c" "%HOST%\audio.c" "%HOST%\sb.c" "%HOST%\mpu.c"   opl3.o ymfm_opl.o ymfm_adpcm.o ymfm_pcm.o   "%SRC%\recomp_dispatch.c"   "%SRC%\recomp_0000.c" "%SRC%\recomp_0001.c" "%SRC%\recomp_0002.c" "%SRC%\recomp_0003.c"   "%SRC%\recomp_0004.c" "%SRC%\recomp_0005.c" "%SRC%\recomp_0006.c" "%SRC%\recomp_0007.c" -o "%HERE%..\Game\af2_recomp.exe"   -Wl,--stack,33554432 -static -lstdc++ -lwinmm -luser32 -lgdi32 -lopengl32 -lm || goto :fail

popd
echo [compile] BUILT OK!
exit /b 0

:fail
popd
echo [compile] FAILED
exit /b 1
