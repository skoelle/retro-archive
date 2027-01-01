@echo off
rem Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
rem Licensed under the MIT License. See LICENSE file in project root for details.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0usb-mirror.ps1" -IncludeNoUsb -Overlay local -Interactive %*
set "EXIT_CODE=%ERRORLEVEL%"
pause
exit /b %EXIT_CODE%
