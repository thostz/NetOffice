<#
.SYNOPSIS
    สร้าง USB บูตติดตั้ง Windows 10/11 แบบ UEFI จากไฟล์ ISO
    Create a UEFI-bootable Windows 10/11 installer USB from an ISO.

.DESCRIPTION
    1. ล้างแฟลชไดรฟ์ USB ที่เลือก (ข้อมูลเดิมหายทั้งหมด)
    2. สร้างพาร์ทิชัน GPT (ค่าเริ่มต้น) หรือ MBR แล้วฟอร์แมต FAT32
       - เฟิร์มแวร์ UEFI บูตได้จาก FAT32 เท่านั้น
       - Windows ฟอร์แมต FAT32 ได้สูงสุด 32 GB จึงจำกัดขนาดพาร์ทิชันไว้ที่ 32 GB
    3. เมานต์ ISO แล้วคัดลอกไฟล์ทั้งหมดลง USB
    4. ถ้า sources\install.wim ใหญ่เกิน 4 GB (ขีดจำกัดของ FAT32)
       จะแบ่งเป็น install.swm หลายไฟล์ด้วย DISM ให้อัตโนมัติ

    ต้องรันด้วยสิทธิ์ Administrator บน Windows 10/11

.PARAMETER IsoPath
    path ของไฟล์ ISO ของ Windows

.PARAMETER DriveLetter
    ตัวอักษรไดรฟ์ของ USB เช่น D (ใช้แทน -DiskNumber ได้)

.PARAMETER DiskNumber
    หมายเลขดิสก์ของ USB (ดูได้จาก Get-Disk) ถ้าไม่ใส่ทั้งสองค่า สคริปต์จะแสดงรายการให้เลือก

.PARAMETER PartitionStyle
    GPT  = UEFI อย่างเดียว (แนะนำสำหรับ Windows 11 / เครื่องใหม่)
    MBR  = บูตได้ทั้ง UEFI และ Legacy BIOS (CSM)

.EXAMPLE
    .\Make-UefiUsb.ps1 -IsoPath C:\Users\me\Downloads\Win11_x64.iso -DriveLetter D
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$IsoPath,

    [string]$DriveLetter,

    [int]$DiskNumber = -1,

    [ValidateSet('GPT', 'MBR')]
    [string]$PartitionStyle = 'GPT',

    [string]$Label = 'WINSETUP'
)

$ErrorActionPreference = 'Stop'

# FAT32 เก็บไฟล์ได้ใหญ่สุด 4 GiB - 1 byte
$Fat32MaxFile = 4GB - 1
# Format-Volume ของ Windows ฟอร์แมต FAT32 ได้ไม่เกิน 32 GB
$Fat32MaxPartition = 32GB

function Write-Step([string]$Text) {
    Write-Host ''
    Write-Host "==> $Text" -ForegroundColor Cyan
}

# ---------- ตรวจสอบเบื้องต้น ----------
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'ต้องรันสคริปต์นี้ด้วยสิทธิ์ Administrator (คลิกขวา PowerShell > Run as administrator)'
}

$IsoPath = (Resolve-Path -LiteralPath $IsoPath).Path
if ([IO.Path]::GetExtension($IsoPath) -ne '.iso') {
    throw "ไฟล์ต้องเป็น .iso: $IsoPath"
}

# ---------- เลือกดิสก์ USB ----------
$usbDisks = @(Get-Disk | Where-Object { $_.BusType -eq 'USB' })
if ($usbDisks.Count -eq 0) {
    throw 'ไม่พบไดรฟ์ USB เสียบแฟลชไดรฟ์ (ขนาด 8 GB ขึ้นไป) แล้วลองใหม่'
}

Write-Step 'ไดรฟ์ USB ที่พบ'
$usbDisks | Format-Table -AutoSize Number, FriendlyName,
    @{ Name = 'Size(GB)'; Expression = { [math]::Round($_.Size / 1GB, 1) } },
    PartitionStyle | Out-Host

if ($DriveLetter) {
    $letter = $DriveLetter.Trim().TrimEnd(':', '\').ToUpper()
    $p = Get-Partition -DriveLetter $letter -ErrorAction SilentlyContinue
    if (-not $p) { throw "ไม่พบไดรฟ์ ${letter}:" }
    $DiskNumber = $p.DiskNumber
    Write-Host "ไดรฟ์ ${letter}: อยู่บนดิสก์หมายเลข $DiskNumber"
    if ((Split-Path -Qualifier $IsoPath).TrimEnd(':').ToUpper() -eq $letter) {
        throw "ไฟล์ ISO อยู่ในไดรฟ์ ${letter}: ซึ่งจะถูกลบ - ย้าย ISO ไปไว้ไดรฟ์อื่น (เช่น C:) ก่อน"
    }
}

if ($DiskNumber -lt 0) {
    $DiskNumber = [int](Read-Host 'พิมพ์หมายเลขดิสก์ (Number) ของ USB ที่จะใช้')
}

$disk = $usbDisks | Where-Object { $_.Number -eq $DiskNumber }
if (-not $disk) {
    throw "ดิสก์หมายเลข $DiskNumber ไม่ใช่ไดรฟ์ USB - ยกเลิกเพื่อป้องกันการลบฮาร์ดดิสก์ผิดลูก"
}
if ($disk.IsBoot -or $disk.IsSystem) {
    throw "ดิสก์หมายเลข $DiskNumber เป็นดิสก์ระบบ - ยกเลิก"
}
if ($disk.Size -lt 7GB) {
    throw 'USB ต้องมีขนาดอย่างน้อย 8 GB'
}

Write-Host ''
Write-Host "ข้อมูลทั้งหมดใน '$($disk.FriendlyName)' ($([math]::Round($disk.Size / 1GB, 1)) GB) จะถูกลบ!" -ForegroundColor Yellow
$confirm = Read-Host "พิมพ์หมายเลขดิสก์ ($DiskNumber) อีกครั้งเพื่อยืนยัน"
if ($confirm -ne "$DiskNumber") {
    Write-Host 'ยกเลิก' -ForegroundColor Yellow
    return
}

$iso = $null
try {
    # ---------- เตรียมดิสก์ ----------
    Write-Step "ล้างดิสก์และสร้างพาร์ทิชัน $PartitionStyle + FAT32"
    if ($disk.PartitionStyle -ne 'RAW') {
        Clear-Disk -Number $DiskNumber -RemoveData -RemoveOEM -Confirm:$false
    }
    Initialize-Disk -Number $DiskNumber -PartitionStyle $PartitionStyle

    $partSize = [math]::Min((Get-Disk -Number $DiskNumber).LargestFreeExtent, $Fat32MaxPartition)
    if ($PartitionStyle -eq 'MBR') {
        $part = New-Partition -DiskNumber $DiskNumber -Size $partSize -IsActive -AssignDriveLetter
    } else {
        $part = New-Partition -DiskNumber $DiskNumber -Size $partSize -AssignDriveLetter
    }
    # รอให้ Windows ผูก drive letter เสร็จ
    Start-Sleep -Seconds 2
    $part = Get-Partition -DiskNumber $DiskNumber -PartitionNumber $part.PartitionNumber
    Format-Volume -Partition $part -FileSystem FAT32 -NewFileSystemLabel $Label -Confirm:$false | Out-Null
    $usb = "$($part.DriveLetter):"
    Write-Host "USB พร้อมที่ไดรฟ์ $usb"

    # ---------- เมานต์ ISO ----------
    Write-Step 'เมานต์ไฟล์ ISO'
    $iso = Mount-DiskImage -ImagePath $IsoPath -PassThru
    $isoLetter = ($iso | Get-Volume).DriveLetter
    if (-not $isoLetter) { throw 'เมานต์ ISO ไม่สำเร็จ' }
    $src = "${isoLetter}:"
    if (-not (Test-Path "$src\efi\boot\bootx64.efi") -and -not (Test-Path "$src\efi\boot\bootaa64.efi")) {
        throw 'ISO นี้ไม่มีไฟล์บูต UEFI (efi\boot\bootx64.efi) - ใช้ ISO ของ Windows 10/11 แท้'
    }

    # ---------- คัดลอกไฟล์ ----------
    $bigFiles = @(Get-ChildItem -Path $src -Recurse -File | Where-Object { $_.Length -gt $Fat32MaxFile })
    $exclude = @($bigFiles | ForEach-Object { $_.Name })
    $otherBig = @($bigFiles | Where-Object { $_.Name -ne 'install.wim' })
    if ($otherBig.Count -gt 0) {
        throw "มีไฟล์ใหญ่เกิน 4 GB ที่แบ่งไม่ได้: $($otherBig.FullName -join ', ')"
    }

    Write-Step "คัดลอกไฟล์จาก $src ไป $usb (ใช้เวลาหลายนาที)"
    $roboArgs = @($src + '\', $usb + '\', '/E', '/R:2', '/W:2', '/NFL', '/NDL', '/NP')
    if ($exclude.Count -gt 0) { $roboArgs += @('/XF') + $exclude }
    & robocopy @roboArgs | Out-Host
    # robocopy: exit code 0-7 = สำเร็จ, 8 ขึ้นไป = ผิดพลาด
    if ($LASTEXITCODE -ge 8) { throw "robocopy ล้มเหลว (exit code $LASTEXITCODE)" }

    if ($exclude -contains 'install.wim') {
        Write-Step 'install.wim ใหญ่เกิน 4 GB - แบ่งเป็น install.swm ด้วย DISM'
        & dism.exe /Split-Image /ImageFile:"$src\sources\install.wim" /SWMFile:"$usb\sources\install.swm" /FileSize:3800 | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "DISM split ล้มเหลว (exit code $LASTEXITCODE)" }
    }

    # ---------- Legacy BIOS (เฉพาะ MBR) ----------
    if ($PartitionStyle -eq 'MBR' -and (Test-Path "$src\boot\bootsect.exe")) {
        Write-Step 'เขียน boot code สำหรับ Legacy BIOS'
        & "$src\boot\bootsect.exe" /nt60 $usb /mbr /force | Out-Host
    }

    Write-Step 'เสร็จแล้ว'
    Write-Host "USB $usb พร้อมบูตแบบ UEFI ($PartitionStyle / FAT32)" -ForegroundColor Green
    Write-Host 'ขั้นต่อไป: เสียบ USB ที่เครื่องปลายทาง กดปุ่ม Boot Menu (F12/F11/F8/Esc) แล้วเลือกรายการที่ขึ้นต้นด้วย "UEFI:"'
}
finally {
    if ($iso) { Dismount-DiskImage -ImagePath $IsoPath | Out-Null }
}
