@echo off
REM Launch Chrome with remote debugging bound to 127.0.0.1 only and a dedicated profile folder.
REM Recent Chrome versions ignore --remote-debugging-port on the default user data dir.

set "PROFILE_DIR=%LOCALAPPDATA%\JobAgent\ChromeProfile"
if not exist "%PROFILE_DIR%" mkdir "%PROFILE_DIR%"

start "" "chrome.exe" ^
  --remote-debugging-port=9333 ^
  --remote-debugging-address=127.0.0.1 ^
  --user-data-dir="%PROFILE_DIR%" ^
  --no-first-run ^
  --no-default-browser-check
