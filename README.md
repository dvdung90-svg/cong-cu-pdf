# Công cụ PDF

Phần mềm Windows xử lý PDF hàng loạt, chạy hoàn toàn trên máy, không gửi tài liệu đi đâu:

- Dán nhãn (Nội bộ, Bảo mật…) vào footer hoặc vị trí bất kỳ, cho mọi trang hay một số trang.
- Thay ký hiệu tài liệu cũ bằng ký hiệu mới, giữ font, cỡ và màu chữ. Dùng được cả với bản scan.
- Đánh số trang; dán watermark chữ hoặc ảnh, ảnh được tự tách nền.
- Tìm và thay chữ, tách file, gộp file, chuyển sang Word (bản scan được đọc thành chữ sửa được).

Cách dùng từng chức năng: [HUONG_DAN.md](HUONG_DAN.md).

## Cài đặt

Cần Windows 10/11 64-bit. Chọn **một** trong hai cách.

### Cách 1: Bản .exe, không cần Python (dễ nhất)

1. Vào [Releases](../../releases/latest), tải `CongCuPDF.zip`.
2. Bấm chuột phải vào file, chọn **Extract All** (Giải nén tất cả), để ở Desktop hoặc Documents.
3. Mở thư mục `CongCuPDF`, bấm đúp `CongCuPDF.exe`.

File `.exe` chưa ký số nên Windows SmartScreen có thể cảnh báo ở lần mở đầu. Máy công ty thì hỏi bộ phận IT trước khi cho phép chạy.

### Cách 2: Chạy từ mã nguồn, cần Python

**Bước 1. Cài Python** (bỏ qua nếu máy đã có Python 3.12 trở lên). Phần mềm được thử với Python 3.15.

Nhanh nhất là mở **PowerShell** và chạy:

```powershell
winget install -e --id Python.Python.3.15
```

Nếu máy không có `winget`:

1. Vào <https://www.python.org/downloads/windows/>, tải **Windows installer (64-bit)** của Python 3.15.
2. Mở file vừa tải, đánh dấu ô **Add python.exe to PATH**, rồi bấm **Install Now**.
3. Nếu chọn **Customize installation**, giữ dấu ở ô **tcl/tk and IDLE**. Thiếu phần này thì không mở được giao diện.

Kiểm tra bằng cách mở một cửa sổ PowerShell **mới**:

```powershell
py --version
```

**Bước 2. Tải phần mềm.** Trên trang GitHub này, bấm **Code** → **Download ZIP**, rồi giải nén. Hoặc dùng Git:

```powershell
git clone https://github.com/dvdung90-svg/cong-cu-pdf.git
```

**Bước 3. Chạy.** Mở thư mục phần mềm, bấm đúp `chay.bat`. Lần đầu máy tự tải thư viện, mất vài phút và cần mạng. Các lần sau mở ngay và không cần mạng.

### Khi gặp lỗi

| Hiện tượng | Cách xử lý |
|---|---|
| Báo “May nay chua co Python 3.12 tro len” dù đã cài | Đóng hết cửa sổ rồi bấm lại `chay.bat`. Vẫn lỗi thì cài lại Python, nhớ đánh dấu **Add python.exe to PATH** và **tcl/tk and IDLE**. |
| Gõ `python` thì mở Microsoft Store | Máy chưa cài Python thật. Làm lại Bước 1. |
| Báo “Khong cai dat duoc” | Kiểm tra mạng. Mạng công ty có thể chặn `pypi.org` và `files.pythonhosted.org`; nhờ IT mở, hoặc dùng Cách 1. |
| Chép thư mục sang máy khác thì không chạy | Không chép thư mục `.venv`. Xoá nó ở máy mới rồi bấm `chay.bat`. |

## Cập nhật

- Bản .exe: tải file mới trong Releases. Muốn giữ thiết lập thì chép `cai_dat.json` từ thư mục cũ sang.
- Bản mã nguồn: chạy `git pull`, hoặc tải ZIP mới.

## Dành cho người sửa mã

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

Đóng gói lại thành `.exe`: xem cuối [HUONG_DAN.md](HUONG_DAN.md).

## Thành phần bên ngoài

Phần mềm dùng [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (giấy phép AGPL-3.0 hoặc thương mại), pdf2docx, fontTools, NumPy, OpenCV, và dữ liệu nhận dạng tiếng Việt `vie.traineddata` từ [tessdata_best](https://github.com/tesseract-ocr/tessdata_best) (Apache-2.0).
