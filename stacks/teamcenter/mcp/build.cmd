@echo off
rem Build teamcenter-mcp.jar and the simulator fake-soa.jar with a Java 11+ JDK (javac and jar on PATH).
rem Usage: build.cmd [SOA_LIBS]   without SOA_LIBS the server is compiled against fake-soa only.
setlocal
cd /d "%~dp0"
if exist build rmdir /s /q build
mkdir build\fake build\main dist 2>nul
dir /s /b fake-soa\src\*.java > build\fake.txt
javac --release 11 -encoding UTF-8 -nowarn -d build\fake @build\fake.txt || exit /b 1
jar cf dist\fake-soa.jar -C build\fake . || exit /b 1
set CP=dist\fake-soa.jar
if not "%~1"=="" set CP=%~1\*
dir /s /b src\main\java\*.java > build\main.txt
javac --release 11 -encoding UTF-8 -cp "%CP%" -d build\main @build\main.txt || exit /b 1
jar cfe dist\teamcenter-mcp.jar kbe.tcmcp.Main -C build\main . || exit /b 1
echo Built dist\teamcenter-mcp.jar and dist\fake-soa.jar
