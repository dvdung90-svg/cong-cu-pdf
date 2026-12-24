# Công cụ PDF: đóng nhãn, thay ký hiệu, đánh số trang, watermark, tách, gộp, sang Word

**Bản .exe (không cần Python):** giải nén `CongCuPDF.zip` ra Desktop hoặc Documents, mở thư mục rồi bấm đúp `CongCuPDF.exe`. Không cần cài gì, không cần mạng. Giữ nguyên cả thư mục, không tách riêng file `.exe`. Cần Windows 10/11 64-bit.

**Bản mã nguồn:** bấm đúp `chay.bat`. Máy cần có Python 3.12 trở lên (cách cài: xem `README.md`); lần chạy đầu tự cài thư viện (cần mạng). Không chép thư mục `.venv` sang máy khác.

## Cửa sổ chính

- **Bên trái:** chọn chức năng.
- **Ở giữa:** danh sách tài liệu và các tuỳ chọn.
- **Bên phải:** trang PDF của file đang chọn. Ở màn hình Sửa tài liệu, bấm **Bản gốc** / **Sau khi sửa** để so sánh. Lăn chuột để sang trang, `Ctrl` + lăn chuột (hoặc nút − +) để phóng to, kéo nền để di chuyển trang đang phóng to.

File gốc không bao giờ bị sửa. Kết quả lưu vào thư mục ghi ở dòng **Lưu vào**; bấm **Đổi nơi lưu…** để đổi. Khi đang chạy, nút chính thành **Dừng lại**: phần mềm làm nốt file hiện tại rồi dừng.

## Sửa tài liệu

Thêm file, bật những việc cần làm, xem trang bên phải, rồi bấm **Xử lý**. Các việc dưới đây dùng riêng hoặc cùng lúc.

Nhãn, cặp chữ thay và các tuỳ chọn được nhớ cho lần sau (trong file `cai_dat.json`). Kết quả vào thư mục `DA_SUA`, kèm báo cáo CSV.

### Thay ký hiệu

1. Chọn file trong danh sách. **Ký hiệu cũ** được tự nhận diện; hãy kiểm tra lại, hoặc chọn ký hiệu khác trong ô này.
2. Nhập **Ký hiệu mới**, bấm Enter để sang file kế tiếp. Nếu mọi file dùng chung, bấm **Dùng ký hiệu mới này cho mọi file**.

### Bản scan (trang chỉ là ảnh)

Phần mềm tự nhận ra trang scan và đọc chữ trên ảnh (OCR) ngay trên máy, không gửi tài liệu đi đâu. Khi thay, nét chữ cũ được lấp bằng màu nền giấy xung quanh, rồi chữ mới được viết lên với font, cỡ, độ đậm và màu dò từ chữ cũ. **Thay ký hiệu** và **Tìm và thay chữ** dùng như bình thường, kể cả khi trang bị quét ngược.

- Mỗi trang mất vài giây ở lần đọc đầu tiên.
- OCR có thể đọc nhầm. Hãy kiểm tra ô **Ký hiệu cũ** và xem trang bên phải trước khi xử lý.
- **Không đọc ra** (chữ mờ, bị dấu đè, viết tay): bấm **Khoanh vùng…**, kéo khung quanh chữ cũ trên trang, gõ chữ mới, rồi chọn áp dụng cho mọi trang hoặc chỉ trang đó. Không cần kéo thật khít: chữ nằm quá nửa trong khung được lấy trọn.
- Chữ cũ được **che đi**, ảnh gốc vẫn nằm bên dưới. Người có phần mềm chỉnh sửa PDF có thể gỡ lớp che ra. Nếu cần giấu hẳn nội dung cũ, hãy in ra rồi quét lại, hoặc xuất trang thành ảnh.

### Tìm và thay chữ

Nhập **Tìm** và **Thay bằng**, ví dụ `Công Ty A` thành `Bên A`. Bấm **+ Thêm cặp** nếu có nhiều cặp. Áp dụng cho mọi trang của mọi file.

- Chỉ khớp trọn cụm từ: tìm `Công Ty A` thì `Công Ty An Bình`, `Công Ty ABC` được giữ nguyên.
- Cụm bị ngắt sang dòng dưới vẫn được thay.
- Mặc định không phân biệt hoa/thường, và `CÔNG TY A` thành `BÊN A`. Tắt được bằng hai ô chọn bên dưới.
- Chữ còn lại trong dòng tự dồn lại, giữ căn trái, giữa, phải hoặc căn đều. Chữ **không** chạy lên từ dòng dưới, nên dòng có thể ngắn hơn hoặc thưa hơn.
- Nội dung mới dài hơn chỗ trống thì chữ trong dòng được thu nhỏ cho vừa, có cảnh báo.
- Nét gạch chân cũ không tự đổi độ dài.

### Đóng nhãn

1. **Chọn nhãn…** (PDF, PNG, JPG, SVG). PDF hoặc SVG cho nét in đẹp nhất.
2. **Vị trí:** kéo nhãn ngay trên trang bên phải tới chỗ mong muốn, phím mũi tên để nhích 0,5 mm. Hoặc chọn Tự động (tìm chỗ trống ở chân trang), Trái, Giữa, Phải. Vị trí dùng chung cho mọi file.
3. **Bề rộng:** kéo ô vuông ở góc nhãn, hoặc kéo thanh trượt. **Tự tính** để về cỡ mặc định.
4. **Dán vào trang:** Tất cả, Trang đầu, Trang cuối, Trang lẻ, Trang chẵn, hoặc tự nhập:
   - `3` – chỉ trang 3; `1,3,5-8` – các trang 1, 3 và từ 5 đến 8; `5-` – từ trang 5 tới hết; `1,cuối` – trang đầu và trang cuối.
   - File nào cần khác thì chọn file đó và nhập vào ô **Riêng file này**.
   - Số trang tính theo thứ tự trong file PDF. Lựa chọn này chỉ áp dụng cho nhãn; chữ và ký hiệu vẫn được thay ở mọi trang.

### Đánh số trang

1. Bật **Đánh số trang**, chọn kiểu: `1`, `1/9`, `Trang 1`, `Trang 1/9` hoặc `- 1 -`.
2. Chọn đầu trang hay chân trang; trái, giữa hay phải. Chỉnh được cỡ chữ và khoảng cách tới mép.
3. **Đánh số từ trang bất kỳ:** chọn **Từ trang…**, nhập trang bắt đầu. Ô **đến trang** để trống nếu đánh tới hết. Ví dụ bỏ trang bìa: từ trang 2.
4. **Bắt đầu từ số:** số ghi trên trang đầu tiên được đánh. Từ trang 3, bắt đầu từ số 1 thì trang 3 ghi số 1. Muốn trang 3 ghi số 3 thì nhập 3.
5. **Tự chọn:** trang lẻ, trang chẵn, hoặc tự nhập như `1,3,5-8`.

- Kiểu `1/9`: số sau là số của trang cuối trong khoảng được đánh.
- Trang bị bỏ qua ở giữa vẫn được tính: đánh số ở `1,3,5` cho ra số 1, 3, 5.
- Số trang có sẵn trong tài liệu **không** bị xoá. Nếu số mới đè lên nội dung cũ, phần mềm cảnh báo; hãy đổi vị trí.

### Watermark

1. Bật **Watermark**, chọn **Chữ** (nhập nội dung, chọn màu) hoặc **Ảnh, logo** (PNG, JPG, WEBP, BMP, TIFF, SVG, PDF).
2. Ảnh được **tự tách nền**, kể cả phần nền nằm giữa hình. Ảnh đã có nền trong suốt được giữ nguyên. Muốn giữ nền thì bỏ chọn **Tự tách nền ảnh**.
3. Chỉnh độ đậm, bề rộng, hướng ngang hoặc chéo, dán giữa trang hoặc lặp kín trang, và các trang cần dán.

- Tách nền tốt nhất với logo trên nền một màu, kể cả ảnh chụp sáng tối không đều. Phần hình có màu gần giống nền cũng bị tách theo. Nền nhiều chi tiết (ảnh phong cảnh, hoa văn) có thể tách sai, và phần mềm có cảnh báo.
- Watermark nằm trên nội dung ở dạng mờ, nên hiện được cả trên bản scan. Độ đậm 10–20% thường vẫn dễ đọc chữ.
- Người có phần mềm chỉnh sửa PDF vẫn có thể gỡ watermark ra.

## Nhiều file, mỗi file một ký hiệu

Tạo CSV (trong Excel: Lưu thành “CSV UTF-8”), rồi bấm **Nhập CSV…** ở màn hình Sửa tài liệu:

```
file;nhan;ky_hieu_cu;ky_hieu_moi;trang
D:\TaiLieu\QT01.pdf;D:\Nhan\noi_bo.png;QT-01/ABC;QT-01/XYZ;1,3,5-8
D:\TaiLieu\QT02.pdf;D:\Nhan\bao_mat.pdf;;QT-02/XYZ;
```

Bỏ trống `ky_hieu_cu` thì phần mềm tự nhận diện. Bỏ trống `trang` thì theo lựa chọn chung. Trong Excel, hãy định dạng cột `trang` là Text trước khi nhập, vì Excel có thể đổi `5-8` thành ngày tháng.

## Tách PDF

Thêm file, chọn cách tách (phần mềm ghi rõ sẽ tạo ra những file nào), rồi bấm **Tách**. Kết quả vào thư mục `DA_TACH`.

- Mỗi trang thành một file.
- Cứ mỗi N trang thành một file.
- Mỗi khoảng thành một file: `1-3,4-6,7-` tạo ra 3 file.
- Lấy các trang đã chọn ra một file: `1,3,5-8` tạo ra 1 file.

## Gộp PDF

Thêm các file, dùng nút **↑** **↓** để xếp thứ tự, rồi bấm **Gộp**. Nếu chỉ lấy vài trang của một file, chọn file đó và nhập vào ô **Trang cần lấy**.

## Chuyển sang Word

Thêm file rồi bấm **Chuyển**. Kết quả `.docx` vào thư mục `DA_CHUYEN_WORD`. Không cần cài Microsoft Word để chuyển.

- Bố cục có thể lệch so với PDF, nhất là bảng phức tạp hoặc nhiều cột; hãy xem lại.
- **Mục lục** có dãy chấm dẫn (`Điều 1. Mục đích ........ 3`) được dựng thành mục lục thật của Word, cả với bản scan: số trang thẳng hàng, `Ctrl` + bấm để nhảy tới mục, đề mục mang kiểu Heading.
  - Sửa nội dung xong, bấm chuột phải vào mục lục, chọn **Update Field** để Word tính lại số trang.
  - Mục lục dài nhiều trang, hoặc có mục không tìm thấy trong thân bài, thì chỉ cập nhật được số trang (chọn cả mục lục rồi bấm `F9`), không tự thêm mục mới.
  - Mục lục không có dãy chấm chưa được nhận ra, và được chuyển như chữ thường.
- Bản scan được đọc thành chữ sửa được, kèm bảng; trang quét ngược hoặc nằm ngang được xoay thẳng. Con dấu, chữ ký, logo, hình minh hoạ có khung màu và chữ viết tay bằng mực màu giữ dạng ảnh.
- Chữ viết tay bằng mực **đen**, hoặc bản scan **đen trắng**, không phân biệt được với chữ in nên vẫn bị đọc thành chữ và thường sai. Hãy kiểm tra các chỗ đó.
- OCR không đúng tuyệt đối, nhất là dấu của chữ IN HOA, số và tên riêng. Hãy đọc soát lại trước khi dùng.
- Muốn giữ trang scan dạng ảnh thì bỏ chọn **Bản scan: đọc ảnh thành chữ sửa được**.

## Dòng lệnh

```powershell
.\chay.bat --file "D:\TaiLieu\QT01.pdf" --nhan "D:\Nhan\noi_bo.png" --moi "QT-01/XYZ"
```

Tìm và thay văn bản: thêm `--thay "Công Ty A" "Bên A"` (lặp lại được nhiều lần).

Chỉ dán một số trang: thêm `--trang 1,3,5-8` (hoặc `dau`, `cuoi`, `le`, `chan`).

Đặt nhãn ở vị trí tuỳ ý: thêm `--toa-do 100 98` (phần trăm ngang và dọc; `0 0` là góc trên trái, `100 100` là góc dưới phải).

Đánh số trang (bỏ trang bìa) và dán watermark:

```powershell
.\chay.bat --file "D:\TaiLieu\A.pdf" --danh-so "Trang {n}/{t}" --so-trang 2- --so-vi-tri chan-phai
.\chay.bat --file "D:\TaiLieu\A.pdf" --watermark "D:\Nhan\logo.jpg" --wm-dam 15 --wm-goc 0
.\chay.bat --file "D:\TaiLieu\A.pdf" --watermark "NỘI BỘ" --wm-mau do --wm-lap
```

Tách, gộp, chuyển sang Word:

```powershell
.\chay.bat tach --file "D:\TaiLieu\A.pdf" --khoang 1-3,4-6
.\chay.bat gop --file "D:\TaiLieu\A.pdf" "D:\TaiLieu\B.pdf" --ra "D:\TaiLieu\Gop.pdf"
.\chay.bat word --file "D:\TaiLieu\A.pdf"
```

Xem thêm tuỳ chọn (vị trí, kích thước nhãn, mật khẩu…): `.\chay.bat --help`

## Cần biết

- **Font:** dùng đúng font gốc nếu máy có cài, hoặc font nhúng trong PDF nếu đủ ký tự. Nếu không, dùng font gần giống và ghi cảnh báo.
- **Ký hiệu mới dài hơn:** chữ được thu nhỏ cho vừa ô, có cảnh báo. Chữ phía sau trong cùng dòng tự dồn lại; nếu máy không có đúng font gốc thì chữ phía sau đứng yên và có cảnh báo.
- **Chỉ khớp trọn ký hiệu:** `QT-01` không khớp `QT-011`, nhưng có khớp phần đầu của `QT-01-BM02`.
- **Bản scan:** cần file `tessdata\vie.traineddata` trong thư mục phần mềm; hãy chép cả thư mục `tessdata` khi chuyển sang máy khác.
- **Ký hiệu bị ngắt sang hai dòng:** được thay nếu hai dòng thuộc cùng một đoạn; nếu không sẽ có cảnh báo.
- **PDF có chữ ký số:** chữ ký mất hiệu lực sau khi sửa.
- Trạng thái **Cần kiểm tra**: file đã tạo nhưng nên mở xem lại. Bấm vào file trong danh sách để đọc lý do.

## Đóng gói lại thành .exe

Các lệnh `chay.bat` ở trên chỉ dùng với bản mã nguồn. Sau khi sửa mã, đóng gói lại bằng:

```
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe dong_goi.py
```

Kết quả nằm trong `phat_hanh\`. Khi có chứng thư ký mã (code signing) do tổ chức được Windows tin cậy cấp, thêm `--ky` và dấu vân tay (thumbprint) của chứng thư:

```
.venv\Scripts\python.exe dong_goi.py --ky 0123ABCD...
```
