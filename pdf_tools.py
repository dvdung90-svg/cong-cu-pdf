"""Tách, gộp PDF và chuyển PDF sang Word. File gốc không bao giờ bị sửa."""
from __future__ import annotations

import contextlib
import io
import logging
import re
from pathlib import Path

import pymupdf

from pdf_engine import PdfEditError, free_path, open_pdf, parse_pages

ASSEMBLE = pymupdf.PDF_PERM_ASSEMBLE | pymupdf.PDF_PERM_MODIFY
COPY = pymupdf.PDF_PERM_COPY
SPLIT_MODES = {
    "each": "Mỗi trang thành một file",
    "every": "Cứ mỗi N trang thành một file",
    "ranges": "Mỗi khoảng trang thành một file",
    "pick": "Lấy các trang đã chọn ra một file",
}


def _pages(spec: str, count: int) -> tuple[list[int], list[str]]:
    pages, beyond = parse_pages(spec, count)
    if not pages:
        raise PdfEditError(f"Tài liệu có {count} trang, không có trang “{spec}”.")
    return pages, ([f"Tài liệu chỉ có {count} trang, bỏ qua phần vượt quá của “{spec}”"]
                   if beyond else [])


def _name(pages: list[int], width: int) -> str:
    """0,1,2,6 -> 1-3_7; danh sách quá dài thì rút gọn."""
    runs: list[list[int]] = []
    for p in pages:
        if runs and p == runs[-1][1] + 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    parts = [f"{a + 1:0{width}}" if a == b else f"{a + 1:0{width}}-{b + 1:0{width}}"
             for a, b in runs]
    return "_".join(parts) if len(parts) <= 6 else "_".join(parts[:5]) + "_v.v"


def _keep_pages(doc, pages: list[int]) -> None:
    """Chỉ giữ các trang này; tự dựng lại mục lục vì select() làm mất."""
    spot = {p + 1: i for i, p in enumerate(pages, 1)}
    toc, last = [], 0
    for level, title, page in doc.get_toc():
        if page in spot:
            last = min(level, last + 1)
            toc.append([last, title, spot[page]])
    doc.select(pages)
    doc.set_toc(toc)


def split_plan(count: int, mode: str, value: str = "") -> tuple[list[list[int]], list[str]]:
    """Các nhóm trang (tính từ 0) sẽ thành từng file, kèm cảnh báo."""
    if mode == "each":
        return [[i] for i in range(count)], []
    if mode == "every":
        if not value.strip().isdigit() or int(value) < 1:
            raise PdfEditError("Số trang mỗi file phải là số nguyên từ 1 trở lên.")
        step = int(value)
        return [list(range(i, min(i + step, count))) for i in range(0, count, step)], []
    if mode not in SPLIT_MODES:
        raise PdfEditError(f"Không có kiểu tách “{mode}”.")
    if not value.strip():
        raise PdfEditError("Hãy nhập các trang cần tách, ví dụ: 1-3,4-6.")
    parts = [value] if mode == "pick" else [p for p in re.split(r"[,;]", value) if p.strip()]
    groups, warnings = [], []
    for part in parts:
        pages, notes = _pages(part.strip(), count)
        groups.append(pages)
        warnings += notes
    return groups, warnings


def split(source, out_dir, mode: str = "each", value: str = "", password: str = ""):
    """Trả về (danh sách file tạo ra, cảnh báo)."""
    with open_pdf(source, password, ASSEMBLE) as doc:
        count = len(doc)
        groups, warnings = split_plan(count, mode, value)
        if doc.get_sigflags() > 0:
            warnings.append("PDF có chữ ký số; các file tách ra không còn chữ ký hợp lệ")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs, width = [], len(str(count))
    for pages in groups:
        # Mở lại rồi chỉ giữ trang cần: liên kết, biểu mẫu, mục lục được giữ tốt hơn sao chép
        with open_pdf(source, password, ASSEMBLE) as part:
            _keep_pages(part, pages)
            target = free_path(out_dir / f"{Path(source).stem}_trang_{_name(pages, width)}.pdf")
            part.save(target, garbage=3, deflate=True)
            outputs.append(str(target))
    return outputs, warnings


def merge(items, out_file, bookmarks: bool = True, password: str = ""):
    """items: danh sách (đường dẫn, trang cần lấy). Trả về (file kết quả, số trang, cảnh báo)."""
    if not items:
        raise PdfEditError("Chưa có file nào để gộp.")
    warnings, toc = [], []
    with pymupdf.open() as result:
        for path, spec in items:
            name = Path(path).name
            try:
                with open_pdf(path, password, ASSEMBLE) as doc:
                    pages, notes = _pages(spec, len(doc))
                    warnings += [f"{name}: {n}" for n in notes]
                    if doc.get_sigflags() > 0:
                        warnings.append(f"{name}: có chữ ký số, bản gộp không còn chữ ký hợp lệ")
                    base = len(result)
                    if len(pages) < len(doc):
                        _keep_pages(doc, pages)
                    result.insert_pdf(doc)
                    if bookmarks:
                        toc.append([1, Path(path).stem, base + 1])
                        last = 1
                        for level, title, page in doc.get_toc():
                            if page > 0:
                                last = min(level + 1, last + 1)
                                toc.append([last, title, base + page])
            except PdfEditError as exc:
                raise PdfEditError(f"{name}: {exc}") from exc
        if toc:
            result.set_toc(toc)
        out_file = Path(out_file)
        if out_file.suffix.lower() != ".pdf":
            out_file = out_file.with_name(out_file.name + ".pdf")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        target = free_path(out_file)
        result.save(target, garbage=4, deflate=True)
        return str(target), len(result), warnings


class _PageErrors(logging.Handler):
    """pdf2docx chỉ ghi log khi một trang hỏng; gom lại để báo người dùng."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record):
        m = re.search(r"page (\d+)", record.getMessage())
        text = f"Trang {m.group(1)} chuyển bị lỗi, nội dung có thể thiếu" if m else record.getMessage()
        if text not in self.messages:
            self.messages.append(text)


def _load_converter():
    root = logging.getLogger()
    if not root.handlers:
        root.addHandler(logging.NullHandler())  # để pdf2docx không tự in log ra màn hình
    pymupdf.set_messages(pylogging=True)  # không in cảnh báo nội bộ ra màn hình
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            from pdf2docx import Converter
        return Converter
    except ImportError as exc:
        raise PdfEditError("Chưa cài thư viện chuyển sang Word. Hãy chạy lại chay.bat.") from exc


def _clean_docx(path, contents=None) -> list[str]:
    """PDF hay lưu dấu gạch/dấu cách dưới dạng ký tự đặc biệt mà Word không hiện hoặc khó tìm."""
    from docx import Document
    from docx.oxml.ns import qn
    document = Document(str(path))
    parts = [document.element] + [r.target_part.element for r in document.part.rels.values()
                                  if r.reltype.endswith(("/header", "/footer"))]
    for element in parts:
        for node in element.iter(qn("w:t")):
            if node.text:
                node.text = node.text.replace("\u00ad", "-").replace("\u00a0", " ")
    notes = []
    if contents:
        import toc_word
        notes = toc_word.put_back(document, *contents)
    document.save(str(path))
    return notes


def _readable_copy(source, password, chosen, scans, warnings) -> bytes:
    """Bản sao (trong bộ nhớ) chỉ gồm các trang đã chọn, trang scan được dựng lại thành chữ."""
    import ocr
    import scan_word
    with open_pdf(source, password, COPY) as doc, pymupdf.open() as result:
        try:
            read = ocr.read_pages(doc, scans)
        except ocr.OcrError as exc:
            raise PdfEditError(str(exc)) from exc
        blank = []
        for n in chosen:
            if n not in read:
                result.insert_pdf(doc, from_page=n, to_page=n)
            elif not scan_word.rebuild(result, doc[n], read[n]):
                blank.append(n + 1)
        if blank:
            warnings.append(f"Trang {_short(blank)}: không đọc được chữ nào, giữ dạng ảnh")
        warnings.append(f"{len(scans) - len(blank)} trang scan được đọc bằng nhận dạng chữ (OCR), "
                        "hãy đọc soát lại, nhất là số và tên riêng")
        return result.tobytes()


def _contents(source, password, stream, chosen, scans):
    """Lấy mục lục ra khỏi PDF để dựng lại sau. Trả về (PDF đem chuyển, dữ liệu cho toc_word.put_back)."""
    import toc_word
    with (pymupdf.open("pdf", stream) if stream else open_pdf(source, password, COPY)) as doc:
        if not stream and len(chosen) < len(doc):
            doc.select(chosen)
        read = {k for k, n in enumerate(chosen) if n in scans}
        blocks = toc_word.find(doc, read)
        if not blocks:
            return stream, None
        shift = toc_word.check_numbers(doc, blocks, read)
        toc_word.take_out(doc, blocks)
        return doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE), (blocks, shift, read)


def _short(numbers) -> str:
    return ", ".join(map(str, numbers[:10])) + ("…" if len(numbers) > 10 else "")


def to_word(source, out_dir, pages: str = "", password: str = "", read_scans: bool = True):
    """Trả về (file Word, cảnh báo). read_scans: nhận dạng chữ trên trang scan."""
    from ocr import is_scan_page
    with open_pdf(source, password, COPY) as doc:
        chosen, warnings = _pages(pages, len(doc))
        scans = [i for i in chosen if is_scan_page(doc[i])]
        whole = len(chosen) == len(doc)
    stream = None
    if scans and read_scans:
        stream = _readable_copy(source, password, chosen, scans, warnings)
        whole, password = True, ""
    elif scans:
        warnings.append(f"Trang {_short([i + 1 for i in scans])} là ảnh scan, không sửa được chữ")
    stream, contents = _contents(source, password, stream, chosen, scans if read_scans else [])
    if contents:
        whole, password = True, ""
    Converter = _load_converter()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = free_path(out_dir / f"{Path(source).stem}.docx")
    errors = _PageErrors()
    logging.getLogger().addHandler(errors)
    try:
        converter = (Converter(stream=stream) if stream else Converter(str(source), password or None))
        try:
            converter.convert(str(target), pages=None if whole else chosen)
        finally:
            converter.close()
        warnings += _clean_docx(target, contents)
    except Exception as exc:
        target.unlink(missing_ok=True)  # file dở dang do chính hàm này vừa tạo
        raise PdfEditError(f"Không chuyển được sang Word: {exc}") from exc
    finally:
        logging.getLogger().removeHandler(errors)
    return str(target), warnings + errors.messages
