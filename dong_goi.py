"""Đóng gói phần mềm thành .exe rồi nén .zip để chép sang máy không cài Python.

    .venv\\Scripts\\python.exe -m pip install pyinstaller
    .venv\\Scripts\\python.exe dong_goi.py
    .venv\\Scripts\\python.exe dong_goi.py --ky DAU_VAN_TAY_CHUNG_THU

--ky: dấu vân tay (thumbprint) của chứng thư ký mã trong kho Windows, kể cả chứng thư trên USB token.
Cần signtool (Windows SDK). Chỉ chứng thư do tổ chức được Windows tin cậy cấp mới có tác dụng.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NAME, VERSION = "CongCuPDF", (1, 0, 0, 0)
HERE = Path(__file__).resolve().parent
OUT = HERE / "phat_hanh"

INFO = f"""VSVersionInfo(ffi=FixedFileInfo(filevers={VERSION}, prodvers={VERSION}, mask=0x3f, flags=0x0,
  OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)), kids=[
  StringFileInfo([StringTable('042A04B0', [
    StringStruct('FileDescription', 'Công cụ PDF'), StringStruct('ProductName', 'Công cụ PDF'),
    StringStruct('InternalName', '{NAME}'), StringStruct('OriginalFilename', '{NAME}.exe'),
    StringStruct('FileVersion', '{".".join(map(str, VERSION))}'),
    StringStruct('ProductVersion', '{".".join(map(str, VERSION))}')])]),
  VarFileInfo([VarStruct('Translation', [0x042A, 1200])])])"""

README = """CÔNG CỤ PDF

1. Giải nén cả thư mục ra Desktop hoặc Documents (không chạy ngay trong file nén).
2. Mở thư mục CongCuPDF, bấm đúp CongCuPDF.exe. Không cần cài Python, không cần mạng.
3. Không tách riêng file .exe ra khỏi thư mục. Muốn mở nhanh: bấm chuột phải, tạo shortcut.

Cần Windows 10/11 64-bit. Cách dùng chi tiết: HUONG_DAN.md (mở bằng Notepad).
"""


def signtool() -> str:
    found = sorted(Path(r"C:\Program Files (x86)\Windows Kits\10\bin").glob("*/x64/signtool.exe"))
    return shutil.which("signtool") or (str(found[-1]) if found else sys.exit("Không thấy signtool (Windows SDK)."))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ky", metavar="DAU_VAN_TAY", help="ký số bằng chứng thư này")
    ap.add_argument("--dau-thoi-gian", default="http://timestamp.digicert.com", help="máy chủ dấu thời gian")
    a = ap.parse_args()
    folder, archive = OUT / NAME, OUT / f"{NAME}.zip"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        info = Path(tmp) / "info.txt"
        info.write_text(INFO, encoding="utf-8")
        # Dạng thư mục và không nén UPX: ít bị phần mềm diệt virus nghi ngờ hơn dạng một file tự bung
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
            "--onedir", "--windowed", "--noupx", "--name", NAME, "--version-file", str(info),
            "--icon", str(HERE / "bieu_tuong.ico"), "--add-data", f"{HERE / 'tessdata'};tessdata",
            "--exclude-module", "pytest", "--exclude-module", "setuptools", "--exclude-module", "pip",
            "--specpath", tmp, "--workpath", tmp, "--distpath", str(OUT), str(HERE / "app.py")], check=True)
    for extra in folder.rglob("opencv_videoio_ffmpeg*.dll"):  # phần đọc video, không dùng tới
        extra.unlink()
    shutil.copy(HERE / "HUONG_DAN.md", folder)
    (folder / "DOC_TRUOC.txt").write_text(README, encoding="utf-8-sig")
    if a.ky:
        exe = str(folder / f"{NAME}.exe")
        subprocess.run([signtool(), "sign", "/sha1", a.ky.replace(" ", ""), "/fd", "SHA256",
                        "/tr", a.dau_thoi_gian, "/td", "SHA256", exe], check=True)
        subprocess.run([signtool(), "verify", "/pa", exe], check=True)
    archive.unlink(missing_ok=True)
    shutil.make_archive(str(archive.with_suffix("")), "zip", OUT, NAME)
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    print(f"Thư mục: {folder} ({size / 1e6:.0f} MB)\nFile nén: {archive} ({archive.stat().st_size / 1e6:.0f} MB)")
    print("Đã ký số." if a.ky else "Chưa ký số.")


if __name__ == "__main__":
    main()
