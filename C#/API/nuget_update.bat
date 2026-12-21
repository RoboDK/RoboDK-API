@echo off
:: Build and pack the RoboDK .NET API NuGet package.
::
:: IMPORTANT: RoboDkApi.nuspec packs bin\Release\<tfm>\*.* verbatim, so the
:: package contains whatever happens to be compiled on this machine. Always
:: build here before packing: 6.1.0 shipped DLLs that were 2.5 years stale
:: (missing SolveIK_Conf, CollisionActivePairList, ...) because it did not.
::
:: Requires the .NET SDK: https://dotnet.microsoft.com/download
:: nuget.exe ships next to this script; see also
:: https://docs.microsoft.com/en-us/nuget/install-nuget-client-tools

setlocal
cd /d "%~dp0"

:: Prefer the nuget.exe committed next to this script, fall back to PATH
set NUGET=%~dp0nuget.exe
if not exist "%NUGET%" set NUGET=nuget

:: Release from an up to date master only: 6.1.1 was built on a side branch
:: that did not have the latest SolveIK_Conf fix, although master had it.
:: To pack anyway (a local test package), run: nuget_update.bat force
if /i "%~1"=="force" goto :build
echo.
echo === Checking that this is a clean, up to date master ===
git fetch origin master
if %ERRORLEVEL% NEQ 0 (
echo *** Could not fetch origin/master - package NOT created. ***
pause
exit /b 1
)
set HEAD_SHA=
set MASTER_SHA=
for /f %%i in ('git rev-parse HEAD') do set HEAD_SHA=%%i
for /f %%i in ('git rev-parse origin/master') do set MASTER_SHA=%%i
git log -1 --oneline
if not "%HEAD_SHA%"=="%MASTER_SHA%" (
echo.
echo *** HEAD is not origin/master - package NOT created. ***
echo     Merge your branch and pull master first, so the package has everything that is on master.
pause
exit /b 1
)
set DIRTY=
for /f "delims=" %%i in ('git status --porcelain --untracked-files^=no -- .') do set DIRTY=1
if defined DIRTY (
echo.
echo *** There are uncommitted changes in this folder - package NOT created. ***
git status --short --untracked-files=no -- .
pause
exit /b 1
)

:build
echo.
echo === Cleaning bin\Release (so no stale binary can be packed) ===
if exist "bin\Release" rmdir /s /q "bin\Release"

echo.
echo === Building Release: net45, netcoreapp3.1, net6.0-windows ===
dotnet build RoboDkApi.csproj -c Release
if %ERRORLEVEL% NEQ 0 (
echo.
echo *** BUILD FAILED - package NOT created. ***
pause
exit /b %ERRORLEVEL%
)

echo.
echo === Packing RoboDkApi.nuspec ===
"%NUGET%" pack RoboDkApi.nuspec
if %ERRORLEVEL% NEQ 0 (
echo.
echo *** PACK FAILED. ***
pause
exit /b %ERRORLEVEL%
)

echo.
echo === Done. Check the .nupkg before pushing it: ===
echo     "%NUGET%" push RoboDkApi.^<version^>.nupkg -Source https://api.nuget.org/v3/index.json -ApiKey ^<key^>
pause
