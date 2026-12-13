# ทำ USB บูต Windows แบบ UEFI

คู่มือนี้อธิบายวิธีทำแฟลชไดรฟ์ USB สำหรับลง Windows 10/11 บนเครื่องที่บูตแบบ **UEFI**

## สิ่งที่ต้องมี

- แฟลชไดรฟ์ USB ขนาด 8 GB ขึ้นไป (**ข้อมูลในแฟลชไดรฟ์จะถูกลบทั้งหมด**)
- ไฟล์ ISO ของ Windows ดาวน์โหลดจาก <https://www.microsoft.com/software-download/windows11>
  (Windows 10: <https://www.microsoft.com/software-download/windows10>)
- เครื่อง Windows ที่ใช้สร้าง USB โดยมีสิทธิ์ Administrator

## UEFI คืออะไร ต่างจาก Legacy BIOS อย่างไร

| | UEFI | Legacy BIOS (CSM) |
|---|---|---|
| ตารางพาร์ทิชันของดิสก์ที่ลง Windows | GPT | MBR |
| ระบบไฟล์ของ USB ที่บูตได้ | FAT32 | FAT32 / NTFS |
| Secure Boot | ได้ | ไม่ได้ |
| Windows 11 | **ต้องใช้** | ไม่รองรับ |

ตรวจว่าเครื่องตอนนี้บูตแบบไหน: กด `Win + R` พิมพ์ `msinfo32` แล้วดูบรรทัด **BIOS Mode**
(ขึ้น `UEFI` หรือ `Legacy`)

---

## วิธีที่ 1: ใช้สคริปต์ในโฟลเดอร์นี้ (แนะนำ)

1. ดาวน์โหลดไฟล์ `Make-UefiUsb.cmd` และ `Make-UefiUsb.ps1` ไว้ในโฟลเดอร์เดียวกัน
2. เสียบแฟลชไดรฟ์
3. ดับเบิลคลิก `Make-UefiUsb.cmd` แล้วกด **Yes** เมื่อ Windows ขอสิทธิ์ Administrator
4. ลากไฟล์ ISO มาวางในหน้าต่าง แล้วกด Enter (ISO ต้องไม่อยู่ในไดรฟ์ USB)
5. พิมพ์ตัวอักษรไดรฟ์ของ USB เช่น `D` หรือกด Enter เพื่อเลือกจากรายการ แล้วพิมพ์หมายเลขดิสก์ที่แสดงอีกครั้งเพื่อยืนยัน
6. รอจนขึ้นว่า **เสร็จแล้ว** (ประมาณ 5–20 นาที)

หรือรันจาก PowerShell (Run as administrator):

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\Make-UefiUsb.ps1 -IsoPath "D:\Win11_x64.iso"
```

ตัวเลือก:

- `-DriveLetter D`: ระบุ USB ด้วยตัวอักษรไดรฟ์ เช่น `D`
- `-DiskNumber 2`: ระบุหมายเลขดิสก์ USB ไว้เลย ไม่ต้องเลือกตอนรัน
- `-PartitionStyle MBR`: ให้ USB บูตได้ทั้ง UEFI และ Legacy BIOS (ค่าเริ่มต้นคือ `GPT` ซึ่งบูตได้เฉพาะ UEFI)

สคริปต์ทำงานดังนี้:

- เลือกได้เฉพาะไดรฟ์ USB เท่านั้น ไม่ยอมให้เลือกฮาร์ดดิสก์ระบบ
- ฟอร์แมตเป็น **FAT32** เพราะ UEFI บูตจาก NTFS ไม่ได้
- ถ้าไฟล์ `install.wim` ใหญ่เกิน 4 GB ซึ่ง FAT32 เก็บไม่ได้ จะใช้ DISM แบ่งเป็น `install.swm` หลายไฟล์ให้เอง
  โดย Windows Setup อ่านไฟล์ที่แบ่งแล้วได้ตามปกติ

## วิธีที่ 2: ใช้โปรแกรม

- **Media Creation Tool** ของ Microsoft ซึ่งได้ USB ที่บูตได้ทั้ง UEFI และ Legacy ใช้ง่ายที่สุด
- **Rufus** (<https://rufus.ie>) ให้ตั้งค่าดังนี้
  - Partition scheme: **GPT**
  - Target system: **UEFI (non CSM)**
  - File system: FAT32 หรือ NTFS (Rufus ใส่ไดรเวอร์ UEFI:NTFS ให้เอง)

## วิธีที่ 3: ทำเองด้วย diskpart

เปิด Command Prompt แบบ Run as administrator แล้วพิมพ์ทีละบรรทัด
บรรทัด `select disk 2` ให้เปลี่ยน `2` เป็นหมายเลขของ USB ที่เห็นจาก `list disk`
**ดูขนาดให้แน่ใจก่อน เพราะถ้าเลือกผิดลูก ข้อมูลในฮาร์ดดิสก์จะหายหมด**

```bat
diskpart
list disk
select disk 2
clean
convert gpt
create partition primary size=32000
format fs=fat32 quick label=WINSETUP
assign
exit
```

จากนั้นดับเบิลคลิกไฟล์ ISO เพื่อเมานต์ (สมมติได้ไดรฟ์ `E:` และ USB เป็น `F:`):

```bat
robocopy E:\ F:\ /E /XF install.wim
dism /Split-Image /ImageFile:E:\sources\install.wim /SWMFile:F:\sources\install.swm /FileSize:3800
```

ถ้า `install.wim` เล็กกว่า 4 GB หรือ ISO ใช้ `install.esd` ให้ใช้ `robocopy E:\ F:\ /E` คำสั่งเดียวพอ

---

## บูตเครื่องปลายทางจาก USB แบบ UEFI

1. เข้า BIOS/UEFI Setup (กด `F2` หรือ `Del` ตอนเปิดเครื่อง แล้วแต่ยี่ห้อ)
   - **Boot Mode**: `UEFI` (ปิด `CSM` / `Legacy Support`)
   - **Secure Boot**: เปิดไว้ได้ (Windows 11 ต้องการ)
   - **TPM / PTT / fTPM**: เปิด (Windows 11 ต้องการ)
2. บันทึกแล้วรีสตาร์ต กดปุ่ม **Boot Menu** แล้วเลือกรายการที่ขึ้นต้นด้วย **`UEFI:`** ตามด้วยชื่อ USB

| ยี่ห้อ | Boot Menu | BIOS Setup |
|---|---|---|
| Acer | F12 | F2 |
| ASUS | F8 / Esc | F2 / Del |
| Dell | F12 | F2 |
| HP | F9 (หรือ Esc) | F10 |
| Lenovo | F12 / ปุ่ม Novo | F1 / F2 |
| MSI / Gigabyte | F11 / F12 | Del |

3. ในหน้าเลือกพื้นที่ติดตั้งของ Windows Setup ถ้าขึ้นว่า
   *"Windows cannot be installed to this disk. The selected disk has an MBR partition table"*
   ให้ลบพาร์ทิชันเดิมบนดิสก์นั้นทั้งหมด (ข้อมูลหาย) แล้วกด Next เพื่อให้ Setup สร้าง GPT ใหม่เอง

## แปลง Windows ที่ลงไว้แล้วจาก Legacy/MBR เป็น UEFI/GPT (ไม่ต้องลงใหม่)

ใช้ได้กับ Windows 10 1703 ขึ้นไป **สำรองข้อมูลก่อนเสมอ**

```bat
mbr2gpt /validate /allowFullOS
mbr2gpt /convert /allowFullOS
```

เสร็จแล้วรีสตาร์ต เข้า BIOS เปลี่ยน Boot Mode เป็น **UEFI** แล้วปิด CSM

## แก้ปัญหา

| อาการ | วิธีแก้ |
|---|---|
| ไม่เห็นรายการ `UEFI: USB` ใน Boot Menu | ตรวจว่า USB เป็น FAT32 และปิด CSM แล้ว ลองเสียบพอร์ต USB 2.0 |
| ขึ้น Secure Boot Violation | ใช้ ISO แท้จาก Microsoft หรือปิด Secure Boot ชั่วคราว |
| ฟอร์แมต FAT32 ไม่ได้ (USB ใหญ่กว่า 32 GB) | สคริปต์จำกัดพาร์ทิชันไว้ที่ 32 GB ให้แล้ว ถ้าทำเองให้ใส่ `size=32000` |
| คัดลอกแล้วขึ้น "file too large" | ไฟล์ `install.wim` เกิน 4 GB ให้แบ่งด้วย `dism /Split-Image` ตามวิธีที่ 3 |
| Windows 11 ขึ้นว่า "This PC can't run Windows 11" | เปิด TPM 2.0 และ Secure Boot ใน BIOS |
