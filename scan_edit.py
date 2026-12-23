"""Thay chữ trên trang scan: xoá nét chữ cũ, lấp bằng nền giấy xung quanh rồi viết chữ mới.

Font, cỡ, độ đậm và màu được dò từ chính nét chữ cũ. Mọi tính toán dùng toạ độ điểm ảnh trên ảnh
trang đã xoay thẳng (xem ocr.OcrPage), cuối cùng mới đổi về toạ độ PDF.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, replace
from functools import lru_cache

import cv2
import numpy as np
import pymupdf

import ocr
from text_replace import PdfEditError, Rule, _Edges, _find, _Line, _pick_font, normalize, squash


@dataclass
class Patch:
    """Vùng người dùng tự khoanh: xoá chữ bên trong và viết chữ mới."""
    box: tuple  # (x0, y0, x1, y1) theo tỉ lệ 0..1 của trang như người đọc nhìn thấy
    text: str
    page: int | None = None  # None = mọi trang


# ------------------------------------------------------------- so khớp ký hiệu
def _bare(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


# ------------------------------------------------------------------- mẫu chữ
STYLES = [("Times New Roman", 4), ("Arial", 0)]


@lru_cache(maxsize=16)
def _font(family: str, flags: int):
    with pymupdf.open() as doc:
        span = {"font": family, "flags": flags}
        try:  # nạp sẵn các chữ OCR hay sinh ra khi đọc nhầm, để không phải nạp lại font nhiều lần
            return _pick_font(doc, doc.new_page(), span, "ÑñØøŒœŠšŽž¡¿‹›«»ÄäÅåÆæÇçËëÏïÎîÖöÜüÛû§©®±×÷£¥€")[0]
        except PdfEditError:
            return _pick_font(doc, doc.new_page(), span, "")[0]


def _font_for(style, text: str):
    font = _font(*style)
    rare = "".join(sorted({c for c in text if not c.isspace() and not font.has_glyph(ord(c))}))
    return _rare_font(style, rare) if rare else font


@lru_cache(maxsize=64)
def _rare_font(style, rare: str):
    """Font có thêm ký tự hiếm. Nạp font rất chậm nên nhớ theo ký tự, không theo từng từ."""
    with pymupdf.open() as doc:
        return _pick_font(doc, doc.new_page(), {"font": style[0], "flags": style[1]}, rare)[0]


@lru_cache(maxsize=512)
def _sample(style, text: str):
    """Vẽ chữ ở cỡ 100: (ảnh nét chữ, lề trái, đỉnh, đáy so với chân chữ)."""
    font = _font_for(style, text)
    width = font.text_length(text, 100)
    with pymupdf.open() as doc:
        page = doc.new_page(width=width + 100, height=250)
        writer = pymupdf.TextWriter(page.rect)
        writer.append((50, 150), text, font=font, fontsize=100)
        writer.write_text(page)
        pix = page.get_pixmap(colorspace=pymupdf.csGRAY)
    ink = 255 - np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    ys, xs = np.nonzero(ink > 100)
    if not len(xs):
        return None
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    return ink[y0:y1, x0:x1].copy(), x0 - 50, y0 - 150, y1 - 150


@dataclass
class Look:
    """Kiểu chữ dò được."""
    style: tuple
    size: float
    base: float
    color: tuple


class _Ink:
    """Nét chữ trong một dải ngang của ảnh trang."""

    def __init__(self, image, x0, y0, x1, y1):
        h, w = image.shape[:2]
        self.x0, self.y0 = max(int(x0), 0), max(int(y0), 0)
        self.x1, self.y1 = min(int(math.ceil(x1)), w), min(int(math.ceil(y1)), h)
        self.crop = image[self.y0:self.y1, self.x0:self.x1]
        gray = self.crop.min(axis=2).astype(np.int16)
        self.paper = int(np.percentile(gray, 85)) if gray.size else 255
        dark = int(np.percentile(gray, 1)) if gray.size else 0
        self.gap = max(self.paper - dark, 1)
        self.strong = (gray < self.paper - max(0.45 * self.gap, 35)).astype(np.uint8)
        # Đường kẻ bảng, gạch chân: tách riêng để không bị xoá và không dính vào chữ
        self.rules = (cv2.morphologyEx(self.strong, cv2.MORPH_OPEN, np.ones((1, 90), np.uint8))
                      | cv2.morphologyEx(self.strong, cv2.MORPH_OPEN, np.ones((90, 1), np.uint8)))
        self.rules = cv2.dilate(self.rules, np.ones((3, 3), np.uint8)) & self.strong
        self.halo = (gray < self.paper - max(0.12 * self.gap, 12)).astype(np.uint8)

    def letters(self, a, b, base, size):
        """Mặt nạ các nét thuộc chữ nằm trong khoảng ngang a..b, bỏ đường kẻ và nét của dòng khác."""
        count, marks, stats, mids = cv2.connectedComponentsWithStats(self.strong & (1 - self.rules), connectivity=8)
        keep = np.zeros(count, np.uint8)
        height = self.y1 - self.y0
        for n in range(1, count):
            x, y, w, h, _area = stats[n]
            cx, cy = mids[n][0] + self.x0, mids[n][1] + self.y0
            if not (a - 1 <= cx <= b + 1 and base - 0.95 * size < cy < base + 0.3 * size):
                continue
            if w > 2.5 * size and h < 0.3 * size or h > 1.6 * size or w > 4 * size:
                continue  # đường kẻ, khung bảng, nét dấu
            if (y == 0 or y + h == height) and not base - 0.6 * size < cy < base:
                continue
            keep[n] = 1
        return keep[marks]


def _bounds(mask):
    ys, xs = np.nonzero(mask)
    return (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1) if len(xs) else None


def _look(ink: _Ink, mask, text: str, styles=None) -> tuple[float, Look] | None:
    """So nét chữ thật với chữ vẽ bằng từng font để tìm kiểu giống nhất."""
    box = _bounds(mask)
    if not box or not text:
        return None
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    real = (mask[y0:y1, x0:x1] * 255).astype(np.uint8)
    best = None
    for style in styles or [(f, flags | extra) for f, flags in STYLES for extra in (0, 16, 2, 18)]:
        try:
            sample = _sample(style, text)
        except PdfEditError:
            continue
        if sample is None:
            continue
        glyphs, _left, _top, bottom = sample
        sh, sw = glyphs.shape
        off = abs(math.log((sw / sh) / (w / h)))
        test = cv2.resize(glyphs, (int(w), int(h)), interpolation=cv2.INTER_AREA)
        blur = max(h / 40, 0.6)
        a = cv2.GaussianBlur(real, (0, 0), blur).astype(float)
        b = cv2.GaussianBlur((test > 110).astype(np.uint8) * 255, (0, 0), blur).astype(float)
        match = float((a * b).sum() / math.sqrt((a * a).sum() * (b * b).sum() + 1))
        score = match - 1.2 * off - 0.4 * abs(a.mean() - b.mean()) / 255
        if best is None or score > best[0]:
            # Bề rộng đáng tin hơn chiều cao, trừ khi chữ quá ngắn
            size = 100 * (w / sw if w > 2 * h else (w / sw + h / sh) / 2)
            best = score, Look(style, size, ink.y0 + y1 - bottom * h / sh, (0, 0, 0))
    if best:
        core = cv2.erode(mask.astype(np.uint8), np.ones((2, 2), np.uint8)) > 0
        pixels = ink.crop[core if core.sum() > 20 else mask > 0]
        rank = pixels.min(axis=1)
        pixels = pixels[rank <= np.percentile(rank, 50)]
        best[1].color = tuple(float(v) / 255 for v in np.median(pixels, axis=0))
    return best


# --------------------------------------------------------------- thay trên trang
class ScanReplacer:
    """Thay chữ trên các trang scan của một tài liệu."""

    def __init__(self, doc, rules: list[Rule], patches: list[Patch], warnings: list[str], fonts: list[str]):
        self.doc, self.rules, self.patches = doc, rules, patches
        self.warnings, self.fonts = warnings, fonts
        self.patched = 0

    def warn(self, page, text: str) -> None:
        self.warnings.append(f"Trang {page.number + 1}: {text}")

    def run(self, page) -> None:
        patches = [p for p in self.patches if p.page in (None, page.number)]
        if not self.rules and not patches:
            return
        read = ocr.read_pages(self.doc, [page.number])[page.number]
        read = self.corrected(page, read)
        lines, words = self.as_lines(read)
        edits = self.find(page, lines) if self.rules else {}
        if not edits and not patches:
            return
        self.page, self.read = page, read
        self.image = ocr.page_image(page, read.dpi, read.turn)
        self.back = self._to_page()
        outside = [line for line, cell in zip(lines, read.where) if cell < 0] or lines
        self.margins = (min((line.x0 for line in outside), default=0),
                        max((line.x1 for line in outside), default=read.width))
        for i, changes in sorted(edits.items()):
            self.rewrite(lines, i, words[i], sorted(changes), read.where[i])
        for patch in patches:
            self.fill(patch, words)

    # -- tìm
    def corrected(self, page, read):
        """Sửa từ OCR đọc lệch một chữ so với ký hiệu cũ (ABC thành AGBC), nếu nét chữ trên ảnh
        khớp ký hiệu cũ hơn khớp chữ OCR đọc ra."""
        image, lines = None, []
        for line in read.lines:
            fixed = []
            for w in line:
                core = w.text.strip(".,:;()")
                for rule in self.rules:
                    old = squash(rule.old)
                    if not rule.symbol or not _one_off(ocr.same_shape(core), ocr.same_shape(old)):
                        continue
                    if image is None:
                        image = ocr.page_image(page, read.dpi, read.turn)
                    ink = _Ink(image, w.x0 - w.size, w.base - 1.2 * w.size, w.x1 + w.size, w.base + 0.45 * w.size)
                    mask = ink.letters(w.x0, w.x1, w.base, w.size)
                    as_old = _look(ink, mask, w.text.replace(core, old))
                    as_read = _look(ink, mask, w.text)
                    if as_old and as_old[0] > 0.4 and (not as_read or as_old[0] > as_read[0] + 0.03):
                        w = replace(w, text=w.text.replace(core, old))
                        break
                fixed.append(w)
            lines.append(fixed)
        return read if image is None else replace(read, lines=lines)

    @staticmethod
    def as_lines(read) -> tuple[list[_Line], list[list]]:
        """Đổi kết quả OCR sang kiểu dòng của bộ tìm kiếm trong text_replace."""
        sizes = sorted(w.size for line in read.lines for w in line)
        usual = sizes[len(sizes) // 2] if sizes else 1
        lines, words = [], []
        for number, line in enumerate(read.lines):
            size = sorted(w.size for w in line)[len(line) // 2]
            span = {"size": usual if 0.7 < size / usual < 1.4 else round(size, -1), "flags": 0, "font": ""}
            units, spots = [], []
            for k, w in enumerate(line):
                if k:
                    gap = pymupdf.Rect(line[k - 1].x1, w.base - 1, w.x0, w.base)
                    units.append({"raw": " ", "c": " ", "rect": gap, "boxes": [],
                                  "origin": pymupdf.Point(gap.x0, w.base), "span": span})
                    spots.append(None)
                step = (w.x1 - w.x0) / len(w.text)
                for n, c in enumerate(w.text):
                    box = pymupdf.Rect(w.x0 + n * step, w.base - w.size, w.x0 + (n + 1) * step, w.base)
                    units.append({"raw": c, "c": normalize(c), "rect": box, "boxes": [box],
                                  "origin": pymupdf.Point(box.x0, w.base), "span": span})
                    spots.append((k, n))
            lines.append(_Line(units, (1.0, 0.0), read.where[number]))
            words.append((line, spots))
        return lines, words

    def find(self, page, lines) -> dict[int, list]:
        edges = _Edges()
        edits: dict[int, list] = {}
        symbols = [r for r in self.rules if r.symbol]
        texts = [r for r in self.rules if not r.symbol]
        for rule in symbols:
            shaped = [_Line([{**u, "c": ocr.same_shape(u["c"])} for u in line.units], line.dir, line.block)
                      for line in lines]
            twin = replace(rule, old=ocr.same_shape(rule.old), count=0)
            found = _find(shaped, [twin], edges)
            rule.count += twin.count
            for i, spots in found.items():
                # Chữ mới lấy từ quy tắc gốc, không phải bản đã quy đổi
                edits.setdefault(i, []).extend((a, b, rule.new if new else "") for a, b, new in spots)
            self.near_symbols(page, rule, lines, edits)
        for i, spots in (_find(lines, texts, edges) if texts else {}).items():
            taken = edits.setdefault(i, [])
            for a, b, new in spots:
                if all(b < s or a > e for s, e, _new in taken):
                    taken.append((a, b, new))
        whole = [normalize("".join(u["c"] for u in line.units)) for line in lines]
        for rule in texts:  # chỗ OCR đọc sai dấu: báo để người dùng biết, không tự thay
            for i, text in enumerate(whole):
                for m in _finditer(_bare(rule.old), _bare(text)):
                    if not any(a <= m and m < b + 1 for a, b, _new in edits.get(i, [])):
                        near = text[m:m + len(rule.old)]
                        if normalize(near).lower() != rule.old.lower():
                            self.warn(page, f"thấy “{near}” gần giống “{rule.old}”, chưa thay")
        return {i: spots for i, spots in edits.items() if spots}

    def near_symbols(self, page, rule, lines, edits) -> None:
        want = ocr.same_shape(squash(rule.old))
        if len(want) < 5:
            return
        for i, line in enumerate(lines):
            if i in edits:
                continue
            for word in "".join(u["c"] for u in line.units).split():
                if _one_off(ocr.same_shape(word.strip(".,:;()")), want):
                    self.warn(page, f"thấy “{word}” gần giống “{rule.old}”, chưa thay")

    # -- toạ độ
    def _to_page(self) -> pymupdf.Matrix:
        """Ma trận từ ảnh đã xoay thẳng về toạ độ PDF (chưa xoay)."""
        w, h, z = self.read.width, self.read.height, 72 / self.read.dpi
        turned = {0: (z, 0, 0, z, 0, 0), 180: (-z, 0, 0, -z, w * z, h * z),
                  90: (0, -z, z, 0, 0, w * z), 270: (0, z, -z, 0, h * z, 0)}[self.read.turn]
        return pymupdf.Matrix(*turned) * self.page.derotation_matrix

    @property
    def angle(self) -> int:
        return (self.read.turn + self.page.rotation) % 360

    # -- vẽ
    def cover(self, x0, y0, x1, y1, picture) -> None:
        """Dán mảnh ảnh đã sửa đè đúng lên chỗ cũ."""
        turned = np.ascontiguousarray(np.rot90(picture, self.angle // 90))
        ok, data = cv2.imencode(".jpg", turned[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 92])
        if ok:
            self.page.insert_image(pymupdf.Rect(x0, y0, x1, y1) * self.back, stream=data.tobytes(),
                                   keep_proportion=False, overlay=True)

    def write(self, x, look: Look, text: str, fit: float = 1.0) -> None:
        font = _font_for(look.style, text)
        name = "Scan" + "".join(c for c in look.style[0] if c.isalpha()) + str(look.style[1]) + str(
            abs(hash(font.buffer)) % 9973)
        self.page.insert_font(fontname=name, fontbuffer=font.buffer)
        point = pymupdf.Point(x, look.base) * self.back
        self.page.insert_text(point, text, fontname=name, fontsize=look.size * fit * 72 / self.read.dpi,
                              rotate=self.angle, color=look.color, overlay=True)
        kind = {0: "", 16: " đậm", 2: " nghiêng", 18: " đậm nghiêng"}[look.style[1] & 18]
        label = f"{look.style[0]}{kind} (dò từ bản scan)"
        if label not in self.fonts:
            self.fonts.append(label)

    @staticmethod
    def erase(ink: _Ink, mask):
        """Lấp nét chữ bằng nền giấy xung quanh, giữ nguyên đường kẻ."""
        if not mask.any():
            return ink.crop.copy()
        grown = cv2.dilate(mask.astype(np.uint8), np.ones((9, 9), np.uint8))
        others = cv2.dilate((ink.strong & (1 - mask)).astype(np.uint8), np.ones((3, 3), np.uint8))
        hole = (grown & (1 - others)) | mask
        # Đuôi nét mảnh mờ hơn ngưỡng: xoá tiếp phần mờ dính liền, nếu gần chữ này hơn chữ bên cạnh
        away = cv2.distanceTransform((1 - mask).astype(np.uint8), cv2.DIST_L2, 5)
        beside = cv2.distanceTransform((1 - (ink.strong & (1 - mask))).astype(np.uint8), cv2.DIST_L2, 5)
        faint = ink.halo & (away < beside) & (1 - others)
        reach = hole
        for _ in range(12):
            reach = cv2.dilate(reach.astype(np.uint8), np.ones((3, 3), np.uint8)) & faint
        hole = hole | (cv2.dilate(reach, np.ones((3, 3), np.uint8)) & (1 - others))
        # Không lấy màu từ đường kẻ và chữ bên cạnh, kẻo nền bị lem
        source = hole | cv2.dilate((ink.strong & (1 - mask)).astype(np.uint8), np.ones((7, 7), np.uint8))
        filled = cv2.inpaint(np.ascontiguousarray(ink.crop), source.astype(np.uint8), 4, cv2.INPAINT_TELEA)
        clean = ink.crop.copy()
        clean[hole > 0] = filled[hole > 0]
        return clean

    def limit(self, x, base, size) -> float:
        """Mép phải xa nhất được phép: đường kẻ dọc, mép ô bảng hoặc lề phải của chữ."""
        a, b = int(max(base - size, 0)), int(base + 0.2 * size)
        strip = self.image[a:b, int(x):].min(axis=2)
        wall = np.nonzero((strip < 150).mean(axis=0) > 0.95)[0]
        return x + wall[0] - 0.25 * size if len(wall) else self.read.width

    # -- một dòng
    def rewrite(self, lines, i, words, changes, cell) -> None:
        line, spots = words
        units = lines[i].units
        size = lines[i].size
        k0, k1 = spots[changes[0][0]][0], len(line) - 1
        first = k0
        while first and line[first].x0 - line[first - 1].x1 < 1.6 * size:
            first -= 1
        for k in range(spots[changes[-1][1]][0], len(line) - 1):  # dừng ở khoảng trống lớn (sang cột khác)
            if line[k + 1].x0 - line[k].x1 > 1.6 * size:
                k1 = k
                break
        top = min(w.base for w in line[first:k1 + 1]) - 1.2 * size
        low = max(w.base for w in line[first:k1 + 1]) + 0.45 * size
        wall = self.limit(line[k1].x1 + 2, line[k1].base, size)
        left, right = self.margins
        if cell >= 0:
            left, _t, right, _b = self.read.cells[cell]
            left, right = left + 0.35 * size, right - 0.35 * size
        right = max(min(wall, right), line[k1].x1)
        # Căn lề của khúc chữ
        x0, x1 = line[first].x0, line[k1].x1
        before, after = x0 - left, right - x1
        if before > 0.8 * size and abs(before - after) < 0.7 * size:
            align = "center"
        elif after < 0.6 * size and before > 0.25 * (right - left) and cell < 0:
            align = "right"
        elif after < 0.6 * size and cell < 0:
            align = "justify"
        else:
            align = "left"
        start = spots[changes[0][0]] and changes[0][0]
        if align != "left":  # cả khúc phải dời để giữ căn lề
            start = next(p for p, s in enumerate(spots) if s and s[0] == first)
        else:
            first = k0
        ink = _Ink(self.image, line[first].x0 - size, top, min(right + size, wall), low)

        # Kiểu chữ: lấy từ dài nhất trong cụm cũ để so, vì nhiều nét hơn thì chắc hơn
        pieces = []
        position, pending = start, list(changes)
        while position < len(units):
            spot = spots[position]
            if spot and spot[0] > k1:
                break
            if pending and position == pending[0][0]:
                a, b, new = pending.pop(0)
                x0, x1 = self.edge(ink, line, spots, a, 0), self.edge(ink, line, spots, b, 1)
                look = self.style_of(ink, line, spots, units, a, b)
                mask = ink.letters(x0, x1, line[spots[a][0]].base, size)
                box = _bounds(mask)
                if not box or box[2] - box[0] < 0.6 * (x1 - x0):
                    # Dấu mộc, chữ ký dính vào chữ: xoá mọi nét đậm trong khung chữ
                    base = line[spots[a][0]].base
                    mask = np.zeros_like(ink.strong)
                    rows = slice(max(int(base - 0.85 * size) - ink.y0, 0), int(base + 0.25 * size) - ink.y0)
                    cols = slice(max(int(x0) - ink.x0, 0), int(x1) - ink.x0 + 1)
                    mask[rows, cols] = (ink.strong & (1 - ink.rules))[rows, cols]
                    self.warn(self.page, "chữ cũ bị dấu hoặc nét khác đè lên, nên xem lại chỗ thay")
                pieces.append(("new", new, x0, x1, mask, look))
                position = b + 1
            elif spot:
                end = position
                while end + 1 < len(units) and spots[end + 1] and spots[end + 1][0] == spot[0] and not (
                        pending and end + 1 == pending[0][0]):
                    end += 1
                x0, x1 = self.edge(ink, line, spots, position, 0), self.edge(ink, line, spots, end, 1)
                pieces.append(("old", "", x0, x1, ink.letters(x0, x1, line[spot[0]].base, size), None))
                position = end + 1
            else:
                position += 1
        self.lay_out(ink, pieces, size, align, left, right)

    def lay_out(self, ink, pieces, size, align, left, right) -> None:
        start, end = pieces[0][2], pieces[-1][3]
        gaps = [0.0] + [max(b[2] - a[3], 0) for a, b in zip(pieces, pieces[1:])]
        widths = []
        for kind, new, x0, x1, _mask, look in pieces:
            if kind == "new":
                widths.append(_font_for(look.style, new).text_length(new, look.size) if new else 0)
            else:
                widths.append(x1 - x0)
        for n, p in enumerate(pieces):  # cụm bị xoá hẳn thì bỏ luôn khoảng cách của nó
            if p[0] == "new" and not p[1] and len(pieces) > 1:
                gaps[n or 1] = 0
        total = sum(widths) + sum(gaps)
        middle = (start + end) / 2
        available = {"center": 2 * min(middle - left, right - middle), "right": end - left}.get(
            align, max(right, end) - start)
        fit = 1.0
        if total > available:
            fresh = sum(w for w, p in zip(widths, pieces) if p[0] == "new")
            slack = 0.35 * sum(gaps)
            if slack:
                share = min(1.0, (total - available) / slack)
                gaps = [g * (1 - 0.35 * share) for g in gaps]
            total = sum(widths) + sum(gaps)
            if total > available + 1 and fresh:
                fit = max(0.5, (available - (total - fresh)) / fresh)
                widths = [w * fit if p[0] == "new" else w for w, p in zip(widths, pieces)]
                if fit < 0.97:
                    self.warn(self.page, "nội dung mới dài hơn chỗ trống, đã thu nhỏ chữ cho vừa")
        elif align == "justify" and len(pieces) > 1:  # đoạn căn đều hai bên: chia phần thừa vào các dấu cách
            extra = min((end - start - total) / (len(pieces) - 1), 0.6 * size)
            if extra > 0:
                gaps = [g + extra * (n > 0 and g > 0) for n, g in enumerate(gaps)]
        total = sum(widths) + sum(gaps)
        x = {"center": middle - total / 2, "right": end - total}.get(align, start)
        moves = []
        for gap, width in zip(gaps, widths):
            x += gap
            moves.append(x)
            x += width
        still = all(abs(x - p[2]) < 1.5 for x, p in zip(moves, pieces) if p[0] == "old")
        gone = np.zeros_like(ink.strong)
        for p in pieces:
            if p[0] == "new" or not still:
                gone |= p[4]
        clean = self.erase(ink, gone)
        for x, p in zip(moves, pieces):
            if p[0] == "old" and not still:
                self.shift(ink, clean, p[4], round(x - p[2]))
        dirty = _bounds(gone)
        if dirty is None:
            return
        dirty = (min(dirty[0], int(moves[0]) - ink.x0), *dirty[1:])
        # Mảnh vá phủ cả chỗ chữ vừa dời tới
        reach = int(max(max(m + w for m, w in zip(moves, widths)) - ink.x0 + 4, dirty[2] + 6))
        x0, y0 = max(dirty[0] - 6, 0), max(dirty[1] - 6, 0)
        x1, y1 = min(reach, clean.shape[1]), min(dirty[3] + 6, clean.shape[0])
        box = (ink.x0 + x0, ink.y0 + y0, ink.x0 + x1, ink.y0 + y1)
        self.drop_hidden_text(pieces, ink)
        self.cover(*box, clean[y0:y1, x0:x1])
        self.image[box[1]:box[3], box[0]:box[2]] = clean[y0:y1, x0:x1]
        for x, p in zip(moves, pieces):
            if p[0] == "new" and p[1]:
                self.write(x - self.bearing(p[5], p[1]) * fit, p[5], p[1], fit)

    @staticmethod
    def bearing(look, text) -> float:
        sample = _sample(look.style, text[0])
        return sample[1] * look.size / 100 if sample else 0

    @staticmethod
    def shift(ink, clean, mask, dx) -> None:
        """Dời một từ cũ theo chiều ngang."""
        zone = (cv2.dilate(mask, np.ones((5, 5), np.uint8)) & ink.halo) | mask
        ys, xs = np.nonzero(zone)
        ok = (xs + dx >= 0) & (xs + dx < clean.shape[1])
        ys, xs = ys[ok], xs[ok]
        clean[ys, xs + dx] = np.minimum(clean[ys, xs + dx], ink.crop[ys, xs])

    def drop_hidden_text(self, pieces, ink) -> None:
        """Bản scan có lớp chữ ẩn: xoá cả ở đó để tìm kiếm không còn ra chữ cũ."""
        if not self.page.get_text().strip():
            return
        for kind, _new, x0, x1, mask, _look in pieces:
            if kind == "new" and (box := _bounds(mask)):
                middle = ink.y0 + (box[1] + box[3]) / 2
                r = pymupdf.Rect(x0 + 2, middle - 1, x1 - 2, middle + 1) * self.back
                self.page.add_redact_annot(r, fill=False, cross_out=False)
        self.page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                   graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                   text=pymupdf.PDF_REDACT_TEXT_REMOVE)

    def edge(self, ink, line, spots, position, side) -> float:
        """Mép trái (side=0) hoặc phải (1) của một ký tự, dời tới khe trắng gần nhất nếu ở giữa từ."""
        k, n = spots[position]
        word = line[k]
        n += side
        if n in (0, len(word.text)):
            x = word.x1 if n else word.x0
            # Khung của OCR có thể cắt bớt nét ngoài cùng
            columns = self.columns(ink, word)
            step = 1 if n else -1
            for _ in range(int(word.size * 0.2)):
                at = int(x) - ink.x0
                if not 0 <= at < len(columns) or not columns[at]:
                    break
                x += step
            return x
        style = STYLES[0]
        widths = [_font(*style).text_length(c, 1) for c in word.text]
        x = word.x0 + (word.x1 - word.x0) * sum(widths[:n]) / sum(widths)
        columns, middle = self.columns(ink, word), int(x) - ink.x0
        for away in range(int(word.size * 0.35)):
            for at in (middle - away, middle + away):
                if 0 <= at < len(columns) and not columns[at]:
                    return ink.x0 + at + 0.5
        return x

    @staticmethod
    def columns(ink, word):
        rows = slice(max(int(word.base - 0.7 * word.size) - ink.y0, 0), int(word.base + 0.2 * word.size) - ink.y0)
        return ink.strong[rows].sum(axis=0) > 0

    def style_of(self, ink, line, spots, units, a, b) -> Look:
        """Kiểu chữ của cụm cũ; cụm quá ngắn thì tham khảo thêm từ dài nhất trong dòng."""
        size = units[a]["span"]["size"]
        parts, run = [], []
        for p in range(a, b + 2):
            if p <= b and spots[p]:
                run.append(p)
            elif run:
                parts.append(run)
                run = []
        own = max(parts, key=len)
        others = sorted(range(len(line)), key=lambda k: -len(line[k].text))[:4]
        found = []
        for part in [own] + [[p for p, s in enumerate(spots) if s and s[0] == k] for k in others]:
            text = "".join(units[p]["raw"] for p in part)
            if part is not own and len(text) < 3:
                continue
            x0, x1 = self.edge(ink, line, spots, part[0], 0), self.edge(ink, line, spots, part[-1], 1)
            zone = ink
            if x0 < ink.x0 or x1 > ink.x1:
                zone = _Ink(self.image, x0 - 5, ink.y0, x1 + 5, ink.y1)
            look = _look(zone, zone.letters(x0, x1, line[spots[part[0]][0]].base, size), text)
            found.append((part, look))
        base = line[spots[a][0]].base
        good = [(part, look) for part, look in found if look and look[0] > 0.5]
        if not good:
            return Look(STYLES[0], size * 0.78, base, (0.1, 0.1, 0.1))
        mine = found[0][1] if found[0][1] and found[0][1][0] > 0.5 else None
        clearest, longest = max((look for _part, look in good), key=lambda look: look[0])
        if mine and mine[1].style != longest.style and mine[0] < clearest - 0.08:
            mine[1].style = longest.style  # nét bị che hoặc dính đường kẻ nên dò không chắc
        look = mine[1] if mine and (len(own) >= 3 or len(good) == 1) else longest
        if mine:
            look = replace(look, color=mine[1].color)
        sizes = sorted(item[1].size for _part, item in good)
        usual = sizes[len(sizes) // 2]
        if len(sizes) > 2 and abs(look.size / usual - 1) > 0.08:  # chữ trong một dòng hầu như cùng cỡ
            look = replace(look, size=usual)
        # Chân chữ đo từ cả dòng ổn định hơn đo từ một cụm ngắn
        return replace(look, base=base if abs(look.base - base) > 0.06 * size else (look.base + base) / 2)

    # -- vùng tự khoanh
    @staticmethod
    def inside(ink, box, size):
        """Nét chữ thuộc khung: chữ nằm quá nửa trong khung lấy trọn, nét lớn (dấu, gạch) chỉ lấy phần trong khung."""
        strong = ink.strong & (1 - ink.rules)
        frame = np.zeros_like(strong)
        frame[max(int(box.y0) - ink.y0, 0):max(int(box.y1) - ink.y0, 0),
              max(int(box.x0) - ink.x0, 0):max(int(box.x1) - ink.x0, 0)] = 1
        count, marks, stats, _mid = cv2.connectedComponentsWithStats(strong, connectivity=8)
        within = np.bincount(marks[frame > 0], minlength=count)
        areas = stats[:, cv2.CC_STAT_AREA]
        big = (stats[:, cv2.CC_STAT_WIDTH] > 2 * size) | (stats[:, cv2.CC_STAT_HEIGHT] > 1.3 * size)
        whole = (within > 0.5 * areas) & ~big
        whole[0] = big[0] = False
        return (whole[marks] | (big[marks] & (frame > 0))).astype(np.uint8)

    def fill(self, patch: Patch, words) -> None:
        r = self.page.rect
        shown = pymupdf.Rect(patch.box[0] * r.width, patch.box[1] * r.height,
                             patch.box[2] * r.width, patch.box[3] * r.height)
        box = shown * self.page.derotation_matrix * ~self.back
        every = [w for line, _spots in words for w in line
                 if box.y0 < w.base - 0.3 * w.size < box.y1 and w.x0 < box.x1 and w.x1 > box.x0]
        for w in every:  # khung kéo hụt một chút: nới cho đủ từ
            if min(w.x1, box.x1) - max(w.x0, box.x0) > 0.7 * (w.x1 - w.x0):
                box.x0, box.x1 = min(box.x0, w.x0 - 2), max(box.x1, w.x1 + 2)
        size = min(box.height, 0.05 * self.read.height)
        ink = _Ink(self.image, box.x0 - size, box.y0 - 0.5 * size, box.x1 + size, box.y1 + 0.5 * size)
        if not ink.crop.size:
            return
        mask = self.inside(ink, box, size)
        bounds = _bounds(mask)
        look = None
        if every:  # dò kiểu trên cả từ, kể cả khi chỉ khoanh một phần của từ
            w = max(every, key=lambda w: (min(w.x1, box.x1) - max(w.x0, box.x0)))
            zone = _Ink(self.image, w.x0 - w.size, w.base - 1.2 * w.size, w.x1 + w.size, w.base + 0.45 * w.size)
            found = _look(zone, zone.letters(w.x0 - 2, w.x1 + 2, w.base, w.size), w.text)
            if found and found[0] > 0.3:
                look = found[1]
        if look is None and bounds:
            tall = min(bounds[3] - bounds[1], size)
            pixels = ink.crop[mask > 0]
            look = Look(("Times New Roman", 4), tall / 0.68, ink.y0 + bounds[3],
                        tuple(float(v) / 255 for v in np.median(pixels, axis=0)))
        elif look is None:
            look = Look(("Times New Roman", 4), size * 0.8, box.y1 - 0.25 * size, (0.1, 0.1, 0.1))
        if patch.page is None and not bounds:
            return  # áp dụng mọi trang nhưng trang này để trống chỗ đó
        clean = self.erase(ink, mask)
        if bounds:
            self.drop_hidden_text([("new", "", box.x0, box.x1, mask, None)], ink)
            self.cover(ink.x0, ink.y0, ink.x1, ink.y1, clean)
        self.patched += 1
        text = normalize(patch.text.strip())
        if text:
            x = ink.x0 + (bounds[0] if bounds else 2)
            width = _font_for(look.style, text).text_length(text, look.size)
            wall = self.limit(box.x1 + 1, look.base, look.size)
            room = max(min(wall, box.x1 + 0.5 * box.width), box.x1) - x
            fit = min(1.0, max(0.4, room / width))
            if fit < 0.97:
                self.warn(self.page, "chữ mới dài hơn vùng đã khoanh, đã thu nhỏ cho vừa")
            self.write(x - self.bearing(look, text), look, text, fit)


def _one_off(shape: str, want: str) -> bool:
    """Hai ký hiệu lệch đúng một chữ (sai, thừa hoặc thiếu). Lệch chữ số là ký hiệu khác thật."""
    if len(want) < 5 or shape == want or abs(len(shape) - len(want)) > 1:
        return False
    a = next((n for n, (x, y) in enumerate(zip(shape, want)) if x != y), min(len(shape), len(want)))
    if len(shape) == len(want):
        return shape[a + 1:] == want[a + 1:] and not (shape[a].isdigit() and want[a].isdigit())
    more, less = (shape, want) if len(shape) > len(want) else (want, shape)
    return more[a + 1:] == less[a:] and not more[a].isdigit()


def _finditer(needle: str, hay: str):
    """Vị trí các cụm trọn từ."""
    start = 0
    while needle and (at := hay.find(needle, start)) >= 0:
        end = at + len(needle)
        if not (at and hay[at - 1].isalnum()) and not (end < len(hay) and hay[end].isalnum()):
            yield at
        start = at + 1
