"""Lõi xử lý: thay ký hiệu tài liệu và đóng nhãn vào footer mọi trang PDF.

File gốc không bao giờ bị ghi đè; kết quả luôn là một file mới.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

import ocr
from text_replace import PageReplacer, PdfEditError, Rule, normalize, squash

MM = 72 / 25.4
pymupdf.TOOLS.mupdf_display_errors(False)


@dataclass
class LabelOptions:
    align: str = "auto"  # auto | left | center | right | custom
    width_mm: float | None = None
    height_mm: float | None = None
    bottom_mm: float = 6.0
    side_mm: float = 15.0
    max_height_mm: float = 12.0  # chỉ dùng khi không chỉ định kích thước
    # Với align="custom": vị trí (ngang, dọc) từ 0 (sát trái/trên) tới 1 (sát phải/dưới).
    # Dùng tỉ lệ để nhãn không lọt ra ngoài khi các trang khác khổ giấy.
    pos: tuple[float, float] = (0.5, 1.0)
    pages: str = ""  # trang cần dán, xem parse_pages; trống = tất cả


@dataclass
class Result:
    source: str
    output: str = ""
    old: str = ""
    new: str = ""
    replaced: int = 0
    pages: int = 0
    stamped: int = 0
    numbered: int = 0  # số trang đã đánh số
    marked: int = 0  # số trang có watermark
    patched: int = 0  # số vùng tự khoanh đã sửa
    texts: list[tuple[str, str, int]] = field(default_factory=list)  # (tìm, thay, số chỗ)
    fonts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def status(self) -> str:
        if self.error:
            return "LỖI"
        return "CẦN KIỂM TRA" if self.warnings else "XONG"


# ------------------------------------------------------- tự nhận diện ký hiệu cũ
_TOKEN = r"[0-9A-Za-zÀ-ỹĐđ]+(?:(?:\s?[-/_]\s?|\.)[0-9A-Za-zÀ-ỹĐđ]+)+"
_KEYWORDS = [
    (re.compile(r"(?:số[ /,]*)?(?:ký|kí)\s*hiệu(?:\s*tài\s*liệu)?\s*[:.]?\s*(" + _TOKEN + ")", re.I), 100),
    (re.compile(r"mã\s*(?:hiệu|số|tài\s*liệu|tl|văn\s*bản)(?:\s*tài\s*liệu)?\s*[:.]?\s*(" + _TOKEN + ")", re.I), 90),
    (re.compile(r"số\s*hiệu\s*[:.]?\s*(" + _TOKEN + ")", re.I), 80),
    (re.compile(r"(?:document|doc\.?)\s*(?:no|code|number)\.?\s*:?\s*(" + _TOKEN + ")", re.I), 80),
    (re.compile(r"(?<!\w)số\s*:\s*(" + _TOKEN + ")", re.I), 60),
]
_BARE = re.compile(r"(?<![\w/.-])([0-9A-ZĐ]+(?:[-/._][0-9A-ZĐ]+)+)(?![\w/-])")


def _rows(page: pymupdf.Page, words=None) -> list[tuple[float, str]]:
    """Ghép chữ cùng hàng ngang (kể cả khác ô bảng) thành một dòng văn bản."""
    rows: list[list] = []
    if words is None:
        words = page.get_text("words")
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        mid = (w[1] + w[3]) / 2
        if rows and abs(rows[-1][0] - mid) < 0.35 * (w[3] - w[1]):
            rows[-1][1].append(w)
        else:
            rows.append([mid, [w]])
    return [(y, normalize(" ".join(w[4] for w in sorted(ws, key=lambda w: w[0]))))
            for y, ws in rows]


def read_scans(doc, numbers) -> dict:
    try:
        return ocr.read_pages(doc, numbers)
    except ocr.OcrError as exc:
        raise PdfEditError(str(exc)) from exc


def _looks_like_code(token: str) -> bool:
    return any(c.isupper() for c in token) and len(squash(token)) >= 4


def detect_symbols(doc: pymupdf.Document, max_pages: int = 10) -> list[tuple[str, int]]:
    """Danh sách (ký hiệu, điểm) xếp từ khả năng cao tới thấp."""
    score: Counter = Counter()
    edge: Counter = Counter()
    numbers = list(range(min(len(doc), max_pages)))
    scans = [i for i in numbers if ocr.is_scan_page(doc[i])][:3]  # OCR chậm: ba trang là đủ để đoán
    numbers = [i for i in numbers if i in scans or not ocr.is_scan_page(doc[i])]
    read = read_scans(doc, scans) if scans else {}
    n = len(numbers)
    for pno in numbers:
        page = doc[pno]
        height, words = page.cropbox.height, None
        if pno in read:
            z = 72 / read[pno].dpi
            height = read[pno].height * z
            words = [(w.x0 * z, (w.base - 0.7 * w.size) * z, w.x1 * z, w.base * z, w.text)
                     for line in read[pno].lines for w in line]
        for y, text in _rows(page, words):
            for regex, weight in _KEYWORDS:
                for m in regex.finditer(text):
                    token = squash(m.group(1)).rstrip(".")
                    if _looks_like_code(token):
                        score[token] = max(score[token], weight) + 1
            if y < height * 0.15 or y > height * 0.85:
                for token in {m.group(1) for m in _BARE.finditer(text)}:
                    if _looks_like_code(token):
                        edge[token] += 1
    for token, count in edge.items():
        if token in score:
            score[token] += 10
        elif n > 1 and count >= max(2, n * 0.6):
            score[token] = 40 + count
    return _merge_readings(score, edge, Path(doc.name or "").stem) if read else score.most_common()


def _merge_readings(score: Counter, edge: Counter, filename: str) -> list[tuple[str, int]]:
    """Gộp các kiểu OCR đọc khác nhau của cùng một ký hiệu (ABC/ABG, QĐ/QD)."""
    groups: dict[str, list[str]] = {}
    for token in score:
        groups.setdefault(ocr.same_shape(token), []).append(token)
    name = normalize(filename)
    name_shape = ocr.same_shape(name)
    merged: Counter = Counter()
    for shape, tokens in groups.items():
        # Kiểu gặp nhiều nhất; bằng nhau thì lấy kiểu còn dấu vì OCR hay làm rơi dấu
        best = max(tokens, key=lambda t: (edge[t] + score[t] % 10, sum(ord(c) > 127 for c in t)))
        at = name_shape.find(shape)
        if at >= 0 and len(name_shape) == len(name):  # tên file thường ghi đúng ký hiệu
            best = name[at:at + len(shape)]
        merged[best] = max(score[t] for t in tokens) + sum(edge[t] for t in tokens)
    return merged.most_common()


# ------------------------------------------------------------------- đóng nhãn
LABEL_TYPES = (".pdf", ".png", ".jpg", ".jpeg", ".svg", ".bmp", ".tif", ".tiff", ".gif")


class Label:
    """File nhãn, đã cắt bỏ phần lề trắng xung quanh."""

    def __init__(self, path: str | Path):
        path = Path(path)
        if not path.is_file():
            raise PdfEditError(f"Không tìm thấy file nhãn: {path}")
        if path.suffix.lower() not in LABEL_TYPES:
            raise PdfEditError("File nhãn phải là PDF, PNG, JPG hoặc SVG.")
        try:
            doc = pymupdf.open(path)
            if not doc.is_pdf:
                doc = pymupdf.open("pdf", doc.convert_to_pdf())
            page = doc[0]
        except Exception as exc:
            raise PdfEditError(f"Không đọc được file nhãn: {exc}") from exc
        if page.rotation:
            page.remove_rotation()
        self.doc = doc
        self.clip = self._ink_box(doc[0])

    @staticmethod
    def _ink_box(page) -> pymupdf.Rect:
        zoom = min(4.0, 1500 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
        table = bytes(1 if v < 250 else 0 for v in range(256))
        x0, x1, y0, y1 = pix.width, -1, None, None
        data = pix.samples.translate(table)
        for y in range(pix.height):
            row = data[y * pix.stride:y * pix.stride + pix.width]
            if (first := row.find(1)) >= 0:
                y0 = y if y0 is None else y0
                y1 = y
                x0, x1 = min(x0, first), max(x1, row.rfind(1))
        if y0 is None:
            raise PdfEditError("File nhãn trống (toàn màu trắng).")
        box = pymupdf.Rect(x0 - 1, y0 - 1, x1 + 2, y1 + 2) / zoom
        return box & page.rect

    def size(self, page_width: float, page_height: float, o: LabelOptions) -> tuple[float, float]:
        w, h = self.clip.width, self.clip.height
        if o.width_mm and o.height_mm:
            scale = min(o.width_mm * MM / w, o.height_mm * MM / h)
        elif o.width_mm:
            scale = o.width_mm * MM / w
        elif o.height_mm:
            scale = o.height_mm * MM / h
        else:
            scale = min(1.0, o.max_height_mm * MM / h)
        if o.align == "custom":
            scale = min(scale, page_width / w, page_height / h)
        else:
            scale = min(scale, (page_width - 2 * min(o.side_mm * MM, page_width / 4)) / w)
        return w * scale, h * scale


def _label_rect(page, label: Label, o: LabelOptions, align, scale, bottom_mm) -> pymupdf.Rect:
    width, height = page.rect.width, page.rect.height  # theo hướng người đọc nhìn thấy
    w, h = label.size(width, height, o)
    if o.align == "custom":
        x, y = (width - w) * o.pos[0], (height - h) * o.pos[1]
        return pymupdf.Rect(x, y, x + w, y + h)
    w, h = w * scale, h * scale
    side = min(o.side_mm * MM, (width - w) / 2)
    x = {"left": side, "center": (width - w) / 2, "right": width - side - w}[align]
    y = height - bottom_mm * MM - h
    return pymupdf.Rect(x, y, x + w, y + h)


_ALL_PAGES = ("", "tất cả", "tat ca", "all")
_PAGE_WORDS = {
    "trang đầu": lambda n: [1], "đầu": lambda n: [1], "dau": lambda n: [1],
    "trang cuối": lambda n: [n], "cuối": lambda n: [n], "cuoi": lambda n: [n],
    "trang lẻ": lambda n: range(1, n + 1, 2), "lẻ": lambda n: range(1, n + 1, 2),
    "le": lambda n: range(1, n + 1, 2),
    "trang chẵn": lambda n: range(2, n + 1, 2), "chẵn": lambda n: range(2, n + 1, 2),
    "chan": lambda n: range(2, n + 1, 2),
}


def parse_pages(spec: str, count: int) -> tuple[list[int], bool]:
    """Đổi “1,3,5-8,cuối” thành (số thứ tự trang tính từ 0, có trang vượt quá tài liệu).

    Nhận: tất cả, đầu, cuối, lẻ, chẵn, số trang, khoảng 5-8, 5- (tới hết), -3 (từ đầu).
    """
    text = normalize(spec).strip().lower()
    if text in _ALL_PAGES:
        return list(range(count)), False
    chosen: set[int] = set()
    beyond = False
    for part in filter(None, (p.strip() for p in re.split(r"[,;]", text))):
        if part in _PAGE_WORDS:
            chosen.update(_PAGE_WORDS[part](count))
            continue
        m = re.fullmatch(r"(?:trang\s*)?(\d*)\s*(-?)\s*(\d*|cuối|cuoi)", part)
        if not m or not (m[1] or m[3]) or (m[3] and not m[2]):
            raise PdfEditError(f"Không hiểu trang “{part}”. Ví dụ đúng: 1,3,5-8 hoặc cuối.")
        first = int(m[1] or 1)
        if not m[2]:
            last = first
        else:
            last = int(m[3]) if m[3].isdigit() else max(count, first)
        if first < 1 or last < first:
            raise PdfEditError(f"Khoảng trang “{part}” không hợp lệ.")
        beyond |= last > count
        chosen.update(range(first, min(last, count) + 1))
    if not chosen and not beyond and not re.search(r"\w", text):
        raise PdfEditError(f"Không hiểu trang “{spec}”. Ví dụ đúng: 1,3,5-8 hoặc cuối.")
    return [n - 1 for n in sorted(chosen)], beyond


class _Footer:
    """Ảnh thu nhỏ phần chân trang, để biết chỗ nào đã có nội dung."""
    ZOOM = 1.0

    def __init__(self, page, top: float):
        clip = pymupdf.Rect(0, max(0, top), page.rect.width, page.rect.height)
        self.pix = page.get_pixmap(matrix=pymupdf.Matrix(self.ZOOM, self.ZOOM),
                                   colorspace=pymupdf.csGRAY, clip=clip)
        samples = self.pix.samples
        back = Counter(samples).most_common(1)[0][0]
        self.ink = samples.translate(bytes(1 if abs(v - back) > 45 else 0 for v in range(256)))

    def busy(self, r: pymupdf.Rect) -> bool:
        p = self.pix
        x0, x1 = max(0, int(r.x0 - 2) - p.x), min(p.width, int(r.x1 + 3) - p.x)
        y0, y1 = max(0, int(r.y0 - 1) - p.y), min(p.height, int(r.y1 + 2) - p.y)
        ink = sum(self.ink[y * p.stride + x0:y * p.stride + x1].count(1) for y in range(y0, y1))
        return ink > 3


def plan_label(doc, label: Label, o: LabelOptions, result: Result) -> tuple[list[int], tuple]:
    """Chọn vị trí nhãn cho cả tài liệu. Trả về (các trang cần dán, vị trí cho _label_rect)."""
    aligns = ("center", "left", "right") if o.align == "auto" else (o.align,)
    fixed = o.width_mm or o.height_mm
    bottoms = (o.bottom_mm,) if o.align != "auto" else tuple(
        dict.fromkeys((o.bottom_mm, min(o.bottom_mm, 3.0))))
    plans = [(al, sc, bt) for sc in ((1.0,) if fixed else (1.0, 0.85, 0.7))
             for bt in bottoms for al in aligns]
    targets, beyond = parse_pages(o.pages, len(doc))
    if not targets:
        raise PdfEditError(f"Tài liệu có {len(doc)} trang, không có trang “{o.pages}” để dán nhãn.")
    if beyond:
        result.warnings.append(f"Tài liệu chỉ có {len(doc)} trang, bỏ qua phần vượt quá của “{o.pages}”")
    footers = []
    for page in (doc[i] for i in targets):
        rects = [_label_rect(page, label, o, *plan) for plan in plans]
        if min(r.y0 for r in rects) < 0:
            raise PdfEditError("Nhãn cao hơn cả trang, hãy giảm kích thước nhãn.")
        view = _Footer(page, min(r.y0 for r in rects) - 3)
        footers.append([view.busy(r) for r in rects])
    # Cùng một vị trí cho cả tài liệu: chọn vị trí ít trang bị đè nhất
    best = min(range(len(plans)), key=lambda k: (sum(f[k] for f in footers), k))
    blocked = [i + 1 for i, f in zip(targets, footers) if f[best]]
    if blocked:
        shown = ", ".join(map(str, blocked[:10])) + ("…" if len(blocked) > 10 else "")
        result.warnings.append(f"Nhãn có thể đè nội dung sẵn có ở trang {shown}")
    return targets, plans[best]


def _targets(spec: str, count: int, what: str, warnings: list[str]) -> list[int]:
    targets, beyond = parse_pages(spec, count)
    if not targets:
        raise PdfEditError(f"Tài liệu có {count} trang, không có trang “{spec}” để {what}.")
    if beyond:
        warnings.append(f"Tài liệu chỉ có {count} trang, bỏ qua phần vượt quá của “{spec}”")
    return targets


def number_pages(doc, o, warnings: list[str], only: int | None = None) -> list[int]:
    """Đánh số trang (overlays.PageNumbers). only: chỉ vẽ trang này. Trả về các trang được đánh số."""
    from overlays import add_number, number_spot, number_text
    targets = _targets(o.pages, len(doc), "đánh số", warnings)
    for n in targets:
        if only is not None and n != only:
            continue
        page, text = doc[n], number_text(o, n, targets, len(doc))
        box = number_spot(page, o, text)[2]
        if _Footer(page, box.y0 - 3).busy(box):
            warnings.append(f"Trang {n + 1}: số trang có thể đè nội dung sẵn có")
        add_number(page, o, text)
    return targets


def mark_pages(doc, mark, warnings: list[str], only: int | None = None) -> list[int]:
    """Dán watermark (overlays.Mark). only: chỉ dán trang này."""
    targets = _targets(mark.options.pages, len(doc), "dán watermark", warnings)
    for n in targets:
        if only is None or n == only:
            mark.add(doc[n])
    return targets


def _stamp(doc, label: Label, o: LabelOptions, targets, plan, result: Result) -> None:
    result.stamped = len(targets)
    for page in (doc[i] for i in targets):
        rect = _label_rect(page, label, o, *plan)
        page.show_pdf_page(rect * page.derotation_matrix, label.doc, 0,
                           clip=label.clip, rotate=page.rotation, overlay=True)


# ------------------------------------------------------------------ hàm chính
def open_pdf(path: str | Path, password: str = "",
             permission: int = pymupdf.PDF_PERM_MODIFY) -> pymupdf.Document:
    """Mở PDF; permission là quyền cần có (đủ một trong các bit), 0 = chỉ xem."""
    path = Path(path)
    if not path.is_file():
        raise PdfEditError(f"Không tìm thấy file: {path}")
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PdfEditError("Không mở được: file bị hỏng hoặc không phải PDF.") from exc
    if not doc.is_pdf:
        raise PdfEditError("File cần sửa phải là PDF.")
    if doc.needs_pass and not doc.authenticate(password):
        raise PdfEditError("PDF có mật khẩu mở; hãy nhập đúng mật khẩu.")
    if permission and not doc.permissions & permission:
        raise PdfEditError("PDF bị khoá thao tác này; hãy dùng bản không khoá hoặc mật khẩu chủ sở hữu.")
    return doc


def free_path(path: Path) -> Path:
    """Tên file chưa tồn tại, để không ghi đè kết quả cũ."""
    candidate, n = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        n += 1
    return candidate


def process(source, output_dir, new: str = "", old: str = "", label_path="",
            options: LabelOptions | None = None, password: str = "",
            texts=(), ignore_case: bool = True, keep_upper: bool = True, patches=(),
            numbers=None, watermark=None) -> Result:
    """Xử lý một file. Lỗi được ghi vào Result chứ không ném ra ngoài.

    texts: danh sách (tìm, thay) áp dụng cho mọi trang, ngoài việc thay ký hiệu.
    patches: các vùng người dùng tự khoanh trên trang scan (scan_edit.Patch).
    numbers, watermark: overlays.PageNumbers và overlays.Watermark, None = không dùng.
    """
    result = Result(source=str(source), old=old.strip(), new=normalize(new.strip()))
    doc = None
    try:
        if not (result.new or label_path or texts or patches or numbers or watermark):
            raise PdfEditError("Chưa chọn việc cần làm: ký hiệu mới, văn bản cần thay, nhãn, số trang "
                               "hoặc watermark.")
        rules = [Rule(a, b, ignore_case=ignore_case, keep_upper=keep_upper) for a, b in texts]
        doc = open_pdf(source, password)
        result.pages = len(doc)
        if doc.get_sigflags() > 0:
            result.warnings.append("PDF có chữ ký số; chữ ký sẽ mất hiệu lực sau khi sửa")
        if result.new:
            if not result.old:
                found = detect_symbols(doc)
                if not found:
                    raise PdfEditError(_no_symbol_reason(doc))
                if len(found) > 1 and found[0][1] - found[1][1] < 5:
                    raise PdfEditError("Có nhiều ký hiệu, hãy chỉ rõ ký hiệu cũ: "
                                       + ", ".join(s for s, _ in found[:5]))
                result.old = found[0][0]
            rules.insert(0, Rule(result.old, result.new, symbol=True))
        if rules or patches:
            scans = [page.number for page in doc if ocr.is_scan_page(page)]
            if scans:
                _edit_scans(doc, scans, rules, patches, result)
            elif patches:
                result.warnings.append("Vùng tự khoanh chỉ áp dụng cho trang scan")
        if rules:
            replacer = PageReplacer(doc, rules, result.warnings, result.fonts)
            for page in doc:
                if page.number not in scans:
                    replacer.run(page)
            replacer.run_properties()
            if result.new:
                result.replaced = rules[0].count
                if not result.replaced:
                    result.warnings.append(f"Không thấy ký hiệu cũ “{result.old}”")
            result.texts = [(r.old, r.new, r.count) for r in rules if not r.symbol]
            if result.texts and not any(n for *_, n in result.texts):
                result.warnings.append("Không thấy văn bản cần thay")
        # Đánh số trước để nhãn tự tránh số trang; watermark dán sau khi đã chọn chỗ cho nhãn
        if numbers:
            result.numbered = len(number_pages(doc, numbers, result.warnings))
        if label_path:
            label, options = Label(label_path), options or LabelOptions()
            plan = plan_label(doc, label, options, result)
        if watermark:
            from overlays import Mark
            mark = Mark(watermark)
            result.marked = len(mark_pages(doc, mark, result.warnings))
            if mark.note:
                result.warnings.append(mark.note)
        if label_path:
            _stamp(doc, label, options, *plan, result)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = free_path(out_dir / Path(source).name)
        doc.save(target, garbage=4, deflate=True)
        result.output = str(target)
    except PdfEditError as exc:
        result.error = str(exc)
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"
    finally:
        result.warnings = _group_warnings(result.warnings)
        if doc is not None:
            doc.close()
    return result


def _edit_scans(doc, scans, rules, patches, result: Result) -> None:
    """Thay chữ trên các trang scan: đọc bằng OCR, che chữ cũ, viết chữ mới."""
    from scan_edit import ScanReplacer
    read_scans(doc, scans)
    replacer = ScanReplacer(doc, rules, list(patches), result.warnings, result.fonts)
    missing = []
    for n in scans:
        before = sum(r.count for r in rules if r.symbol) + replacer.patched
        replacer.run(doc[n])
        if sum(r.count for r in rules if r.symbol) + replacer.patched == before:
            missing.append(n)
    result.patched = replacer.patched
    if patches and not replacer.patched:
        result.warnings.append("Vùng đã khoanh không có nét chữ nào nên không sửa gì ở đó")
    # Ký hiệu thường có ở mọi trang: trang nào thiếu thì nhiều khả năng OCR đọc sót
    if result.new and missing and len(missing) <= 0.4 * len(scans):
        result.warnings += [f"Trang {n + 1}: không thấy ký hiệu cũ trên bản scan, nên xem lại" for n in missing]


def _group_warnings(warnings: list[str]) -> list[str]:
    """Gộp cảnh báo giống nhau ở nhiều trang thành một dòng."""
    pages: dict[str, list[str]] = {}
    for w in warnings:
        m = re.match(r"Trang (\d+): (.*)", w, re.S)
        numbers = pages.setdefault(m.group(2) if m else w, [])
        if m and m.group(1) not in numbers:
            numbers.append(m.group(1))
    return [f"Trang {', '.join(n[:10])}{'…' if len(n) > 10 else ''}: {text}" if n else text
            for text, n in pages.items()]


def _is_scan(doc) -> bool:
    return all(ocr.is_scan_page(page) for page in doc)


def _no_symbol_reason(doc) -> str:
    if _is_scan(doc):
        return "Không tự nhận ra ký hiệu cũ trên bản scan, hãy nhập ký hiệu cũ hoặc khoanh vùng cần thay."
    return "Không tự nhận ra ký hiệu cũ, hãy nhập ký hiệu cũ."
