@echo off
rem ดับเบิลคลิกไฟล์นี้เพื่อสร้าง USB บูต Windows แบบ UEFI
rem ขอสิทธิ์ Administrator อัตโนมัติ แล้วรัน Make-UefiUsb.ps1
chcp 65001 >nul

net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

set /p ISO=ลากไฟล์ ISO ของ Windows มาวางที่นี่ แล้วกด Enter:
set ISO=%ISO:"=%
set USB=
set /p USB=ตัวอักษรไดรฟ์ USB เช่น D (กด Enter เพื่อเลือกจากรายการ): 

if "%USB%"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Make-UefiUsb.ps1" -IsoPath "%ISO%"
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Make-UefiUsb.ps1" -IsoPath "%ISO%" -DriveLetter "%USB%"
)
echo.
pause
