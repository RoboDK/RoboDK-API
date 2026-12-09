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
