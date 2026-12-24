"""Nhận dạng chữ (OCR) trên trang scan, chạy hoàn toàn trên máy.

Mỗi trang được đọc trong một tiến trình riêng: vừa đọc được nhiều trang cùng lúc, vừa không làm
đơ giao diện. Ảnh trang được truyền qua đường ống, không ghi ra đĩa.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

TESSDATA = Path(__file__).with_name("tessdata")
LANGUAGE = "vie"
DPI = 300
MAX_SIDE = 5200  # điểm ảnh; khổ giấy lớn thì giảm độ phân giải
WORKERS = max(1, min(4, (os.cpu_count() or 2) // 2))

# Giao diện gán hai hàm này để hiện tiến độ và để dừng giữa chừng
on_progress = None  # (số trang đã đọc, tổng số)
should_stop = None


class OcrError(Exception):
    """Lỗi có thông báo dành cho người dùng."""


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    base: float  # chân chữ
    size: float  # chiều cao dòng do OCR ước lượng


@dataclass
class OcrPage:
    """Toạ độ tính bằng điểm ảnh trên ảnh trang đã xoay thẳng."""
    turn: int  # góc phải xoay thêm (theo chiều kim đồng hồ) để đọc được
    dpi: float
    width: int
    height: int
    lines: list[list[Word]] = field(default_factory=list)
    cells: list[tuple] = field(default_factory=list)  # ô bảng (x0, y0, x1, y1)
    where: list[int] = field(default_factory=list)  # ô chứa từng dòng, -1 = ngoài bảng

    @property
    def text(self) -> str:
        return "\n".join(" ".join(w.text for w in line) for line in self.lines)


def available() -> bool:
    return (TESSDATA / f"{LANGUAGE}.traineddata").is_file()


# --------------------------------------------------------------- nhận ra bản scan
def is_scan_page(page) -> bool:
    """Trang mà chữ nhìn thấy được chỉ là ảnh (kể cả khi có lớp chữ ẩn của máy scan)."""
    area = abs(page.rect.width * page.rect.height) or 1
    cover = 0.0
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        cover = max(cover, abs((x1 - x0) * (y1 - y0)) / area)
    plain = "".join(page.get_text().split())
    if cover >= 0.5:
        if len(plain) < 40:
            return True
        seen = sum(len(t["chars"]) for t in page.get_texttrace() if t["type"] != 3)
        return seen < 40
    return not plain and (cover > 0.02 or bool(page.get_drawings()))


# ------------------------------------------------------------------ ảnh của trang
def page_dpi(page) -> float:
    return min(DPI, MAX_SIDE * 72 / max(page.rect.width, page.rect.height))


def page_image(page, dpi: float, turn: int = 0):
    """Ảnh RGB của trang như người đọc nhìn thấy, rồi xoay thêm turn độ."""
    import numpy as np
    import pymupdf
    pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), colorspace=pymupdf.csRGB, alpha=False)
    image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    return np.rot90(image, -(turn // 90)).copy()


# ---------------------------------------------------------------- đọc nhiều trang
_cache: dict = {}
_lock = threading.Lock()


def _key(page) -> tuple:
    name = os.path.abspath(page.parent.name or "")
    try:
        info = os.stat(name)
        return name, info.st_mtime_ns, info.st_size, page.number
    except OSError:
        return id(page.parent), 0, 0, page.number


def cached(page) -> OcrPage | None:
    return _cache.get(_key(page))


def _ask(image) -> dict:
    """Gửi ảnh cho tiến trình OCR, nhận lại các từ."""
    height, width = image.shape[:2]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    env = {**os.environ, "OMP_THREAD_LIMIT": "1", "PYTHONUTF8": "1"}
    # Bản .exe không có python đi kèm nên tự gọi lại chính nó (xem app.py)
    program = [sys.executable, "--doc-chu"] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__))]
    done = subprocess.run([*program, str(width), str(height)],
                          input=image.tobytes(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=flags, env=env)
    answer = done.stdout.rpartition(b"\nKETQUA")[2]
    if done.returncode or not answer:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OcrError("Không đọc được chữ trên bản scan" + (f": {detail[-1]}" if detail else "."))
    return json.loads(answer)


def read_pages(doc, numbers) -> dict[int, OcrPage]:
    """Đọc chữ các trang; trang đã đọc rồi được dùng lại."""
    if not available():
        raise OcrError(f"Thiếu dữ liệu nhận dạng chữ: {TESSDATA / (LANGUAGE + '.traineddata')}")
    numbers = list(numbers)
    result, waiting = {}, []
    for n in numbers:
        if (page := cached(doc[n])) is not None:
            result[n] = page
        else:
            waiting.append(n)
    # MuPDF chỉ dùng được ở một luồng nên dựng ảnh tại đây; phần đọc chữ chạy song song
    with ThreadPoolExecutor(WORKERS) as pool:
        running: list = []

        def collect():
            n, key, dpi, (height, width), job = running.pop(0)
            data = job.result()
            if data["turn"] % 180:
                height, width = width, height
            page = OcrPage(data["turn"], dpi, width, height,
                           [[Word(w[0].replace("Ð", "Đ"), *w[1:]) for w in line] for line in data["lines"]],
                           [tuple(c) for c in data["cells"]], data["where"])
            with _lock:
                if len(_cache) > 2000:
                    _cache.clear()
                _cache[key] = page
            result[n] = page
            if on_progress:
                on_progress(len(result), len(numbers))

        for n in waiting:
            if should_stop and should_stop():
                for item in running:
                    item[-1].cancel()
                raise OcrError("Đã dừng khi đang đọc chữ.")
            dpi = page_dpi(doc[n])
            image = page_image(doc[n], dpi)
            running.append((n, _key(doc[n]), dpi, image.shape[:2], pool.submit(_ask, image)))
            if len(running) > WORKERS:
                collect()
        while running:
            collect()
    return result


# ------------------------------------------------------------- tiến trình đọc chữ
_SYLLABLE = re.compile(r"(ngh|ng|nh|gh|gi|kh|ph|th|tr|ch|qu|[bcdghklmnprstvx])?[aeiouy]{1,3}"
                       r"(ng|nh|ch|[cmnpt])?")


_ALIKE = str.maketrans({"o": "0", "O": "0", "l": "1", "I": "1", "|": "1", "i": "1",
                        "đ": "D", "Đ": "D", "Ð": "D", "G": "C", "g": "C"})


def same_shape(text: str) -> str:
    """OCR hay lẫn O/0, l/I/1, C/G, Đ/D và dấu: coi như nhau khi so ký hiệu. Giữ nguyên độ dài."""
    text = unicodedata.normalize("NFC", text)
    return "".join(unicodedata.normalize("NFD", c)[0].translate(_ALIKE).upper() for c in text)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


def _quality(lines) -> tuple[float, int]:
    """(tỉ lệ từ đọc ra tiếng Việt, số từ như vậy)."""
    lines = [[w for w in line if not w[0].startswith(LEADER)] for line in lines]
    words = [_plain(w[0]).strip(".,:;()“”\"'!?") for line in lines for w in line]
    good = sum(len(w) >= 2 and bool(_SYLLABLE.fullmatch(w)) for w in words)
    return good / max(len(words), 1), good


def find_cells(image):
    """(mặt nạ các đường kẻ, danh sách ô bảng)."""
    import cv2
    import numpy as np
    gray = image.min(axis=2)
    dark = (gray < 150).astype(np.uint8)
    reach = max(40, image.shape[1] // 30)
    rules = (cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, reach), np.uint8))
             | cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((reach, 1), np.uint8)))
    walls = cv2.dilate(rules, np.ones((7, 7), np.uint8))
    _count, _marks, stats, _mid = cv2.connectedComponentsWithStats(1 - walls, connectivity=4)
    page = gray.size
    cells = []
    for x, y, w, h, area in stats[1:].tolist():
        if w > 40 and h > 24 and area > 0.85 * w * h and w * h < 0.45 * page:
            cells.append((max(x - 2, 0), max(y - 2, 0), x + w + 2, y + h + 2))
    cells.sort(key=lambda c: c[1])
    rows, top, bottom = [], 0, -1  # bản scan hơi nghiêng: các ô lệch nhau vài điểm vẫn là một hàng
    for c in cells:
        if not rows or c[1] > top + 0.5 * (bottom - top):
            rows.append([])
            top, bottom = c[1], c[3]
        rows[-1].append(c)
    return rules, [c for row in rows for c in sorted(row)]


def tinted(image, dpi: float = 300):
    """Vùng nền tô nhạt hoặc bút dạ quang, tính cả chữ nằm trên đó."""
    import cv2
    import numpy as np
    light = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    wash = ((image.max(axis=2).astype(np.int16) - image.min(axis=2) > 25) & (light >= 185)).astype(np.uint8)
    # Mở: bỏ viền mờ mảnh quanh chữ màu. Đóng: lấp chỗ chữ. Mở lần nữa: chỉ giữ mảng đủ lớn
    for how, inches in ((cv2.MORPH_OPEN, 0.025), (cv2.MORPH_CLOSE, 0.12), (cv2.MORPH_OPEN, 0.1)):
        side = max(int(inches * dpi), 3)
        wash = cv2.morphologyEx(wash, how, np.ones((side, side), np.uint8))
    return wash


def _bleach(image):
    """Tẩy trắng nền tô: OCR bỏ qua hẳn chữ nằm dưới bút dạ quang."""
    import numpy as np
    spots = tinted(image) > 0
    if not spots.any():
        return image
    image = image.copy()
    image[spots] = np.minimum(image[spots].max(axis=1).astype(np.int16) + 15, 255).astype(np.uint8)[:, None]
    return image


def _has_ink(image, paper, word) -> bool:
    text, x0, x1, base, size = word
    wide = sum(c not in "iIl1|.,:;!'’‘-–()[]/tfjr" for c in text)
    if x1 - x0 < 0.17 * size * wide:
        return False  # hạt nhiễu bị đọc thành chữ: quá hẹp so với chiều cao dòng
    box = image[max(int(base - size * 0.8), 0):max(int(base), 1), max(int(x0), 0):max(int(x1), 1)]
    return box.size > 0 and int((box.min(axis=2) < int(paper.min()) - 60).sum()) >= 8


def _level(image, paper, lines) -> None:
    """Đo lại chân chữ của từng từ: bản scan thường hơi nghiêng còn OCR trả về dòng nằm ngang."""
    import numpy as np
    limit = int(paper.min()) - 70
    marks, slopes = [], []
    for line in lines:
        points = []
        for _text, x0, x1, base, size in line:
            top = max(int(base - 0.45 * size), 0)
            zone = image[top:int(base + 0.45 * size), max(int(x0), 0):int(x1)]
            if zone.shape[0] < 4 or not zone.shape[1]:
                continue
            rows = (zone.min(axis=2) < limit).sum(axis=1).astype(float)
            drop = rows[:-2] - rows[2:]  # chân chữ là chỗ lượng mực giảm mạnh nhất
            if drop.max() > 2:
                points.append(((x0 + x1) / 2, top + int(drop.argmax()) + 1.5))
        marks.append(points)
        if len(points) > 3 and points[-1][0] - points[0][0] > 0.25 * image.shape[1]:
            xs, ys = np.array(points).T
            pairs = [(ys[j] - ys[i]) / (xs[j] - xs[i]) for i in range(len(xs))
                     for j in range(i + 1, len(xs)) if xs[j] - xs[i] > 100]
            slopes.append(float(np.median(pairs)))
    slope = float(np.median(slopes)) if slopes else 0.0
    for line, points in zip(lines, marks):
        if points:
            start = float(np.median([y - slope * x for x, y in points]))
            for w in line:
                w[3] = start + slope * (w[1] + w[2]) / 2


LEADER = "......"  # từ do phần mềm thêm vào, thay cho cả dãy chấm


def _leaders(image, dpi: float = 300) -> list[tuple]:
    """Các dãy chấm dẫn (mục lục, chỗ để điền): (x0, y0, x1, y1)."""
    import cv2
    import numpy as np
    gray = image.min(axis=2)
    ink = (gray < int(np.median(gray[::7, ::7])) - 60).astype(np.uint8)
    _n, marks, stats, _mid = cv2.connectedComponentsWithStats(ink)
    x, y, w, h, area = stats.T
    small = (h <= 0.04 * dpi) & (w <= 0.05 * dpi) & (area >= 4)
    small[0] = False
    if small.sum() < 5:
        return []
    joined = cv2.morphologyEx(small[marks].astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, int(0.1 * dpi)), np.uint8))
    joined[(ink > 0) & ~small[marks]] = 0  # “..../..../....” là chỗ điền ngày tháng, không phải một dãy
    _n, groups, runs, _mid = cv2.connectedComponentsWithStats(joined)
    dots = np.nonzero(small)[0]
    owner = groups[y[dots] + h[dots] // 2, x[dots] + w[dots] // 2]
    found = []
    for k, (rx, ry, rw, rh, _area) in enumerate(runs[1:].tolist(), 1):
        if rw < 0.17 * dpi or rh > 0.07 * dpi:
            continue
        starts = np.sort(x[dots[owner == k]])
        if len(starts) < 5:
            continue
        gaps = np.diff(starts)
        # Chấm in cách đều nhau; hạt bẩn trên giấy thì không
        if (np.abs(gaps - np.median(gaps)) < 0.012 * dpi).mean() > 0.75:
            found.append((rx, ry, rx + rw, ry + rh))
    return found


def _add_leaders(lines, where, cells, leaders) -> None:
    """Đưa dãy chấm về đúng dòng, nối các mẩu ở hai đầu dãy chấm thành một dòng."""
    for x0, y0, x1, y1 in leaders:
        cell = next((n for n, c in enumerate(cells) if c[0] < (x0 + x1) / 2 < c[2] and c[1] < y0 < c[3]), -1)
        same = [i for i, line in enumerate(lines) if where[i] == cell and abs(
            min(line, key=lambda w: min(abs(w[1] - x1), abs(w[2] - x0)))[3] - y1) < 16]
        size = max((w[4] for i in same for w in lines[i]), default=50.0)
        dots = [LEADER, float(x0), float(x1), float(y1), size]
        if not same:
            lines.append([dots])
            where.append(cell)
            continue
        # Chữ OCR còn đọc ra ngay trên dãy chấm là vết sót
        words = [w for i in same for w in lines[i] if not (w[1] > x0 - 4 and w[2] < x1 + 4)]
        lines[same[0]] = sorted(words + [dots], key=lambda w: w[1])
        for i in reversed(same[1:]):
            del lines[i], where[i]


def _recognize(image):
    """Đọc cả trang. Chữ trong ô bảng hay bị bỏ sót nên từng ô được xếp thành cột dưới trang để đọc."""
    import cv2
    import numpy as np
    rules, cells = find_cells(image)
    clean = image.copy()
    clean[cv2.dilate(rules, np.ones((3, 3), np.uint8)) > 0] = np.median(image.reshape(-1, 3)[::97], axis=0)
    leaders = _leaders(image)
    for x0, y0, x1, y1 in leaders:  # dãy chấm làm OCR đọc sai cả dòng
        clean[max(y0 - 3, 0):y1 + 3, max(x0 - 2, 0):x1 + 3] = np.median(image.reshape(-1, 3)[::97], axis=0)
    bare = clean.copy()  # đủ chữ nhưng không còn đường kẻ
    height, width = image.shape[:2]
    parts, spots, y = [clean], [], height
    paper = np.median(image.reshape(-1, 3)[::97], axis=0).astype(np.uint8)
    for number, (x0, y0, x1, y1) in enumerate(cells):
        crop = clean[y0:y1, x0:x1].copy()
        clean[y0:y1, x0:x1] = paper
        inner = crop[4:-4, 4:-4]
        if (inner.min(axis=2) < 140).sum() < 12:
            continue
        band = np.full((y1 - y0 + 50, width, 3), paper, np.uint8)
        left = min(80, width - (x1 - x0))
        band[25:25 + y1 - y0, left:left + x1 - x0] = crop
        parts.append(band)
        spots.append((y, y + len(band), x0 - left, y0 - y - 25, number))
        y += len(band)
    lines, where = [], []
    for line in _read_image(np.concatenate(parts)):
        base = sum(w[3] for w in line) / len(line)
        dx, dy, cell = next(((dx, dy, n) for top, bottom, dx, dy, n in spots if top <= base < bottom),
                            (0, 0, -1))
        line = [[t, a + dx, b + dx, v + dy, size] for t, a, b, v, size in line]
        if cell >= 0 and len(line) == 1 and line[0][0] in "l|I":
            line[0][0] = "1"  # số thứ tự đứng một mình trong ô
        line = [w for w in line if w[0].strip("|_~—") and _has_ink(bare, paper, w)]
        if line:
            lines.append(line)
            where.append(cell)
    # Xếp lại theo thứ tự đọc: từ trên xuống, trái sang phải
    _level(bare, paper, lines)
    # Khi đã biết đúng chân chữ thì lọc lại: chữ do OCR tự nghĩ ra nằm ở chỗ giấy trắng
    kept = [[w for w in line if _has_ink(bare, paper, w)] for line in lines]
    where = [cell for line, cell in zip(kept, where) if line]
    lines = [line for line in kept if line]
    _level(bare, paper, lines)
    _add_leaders(lines, where, cells, leaders)
    tops: dict[int, float] = {}
    for n, c in enumerate(cells):  # cả bảng đứng ở chỗ hàng đầu tiên của nó
        tops[n] = tops[n - 1] if n and c[1] <= cells[n - 1][3] + 60 else c[1]
    order = sorted(range(len(lines)), key=lambda i: (
        (tops[where[i]], where[i]) if where[i] >= 0 else (lines[i][0][3], 0), i))
    return [lines[i] for i in order], cells, [where[i] for i in order]


def _read_image(image):
    import pymupdf
    height, width = image.shape[:2]
    pix = pymupdf.Pixmap(pymupdf.csRGB, width, height, image.tobytes(), False)
    data = pix.pdfocr_tobytes(language=LANGUAGE, tessdata=str(TESSDATA))
    with pymupdf.open("pdf", data) as doc:
        page = doc[0]
        zoom = width / page.rect.width
        stream = page.read_contents().decode("latin1")
        tall = page.rect.height
    # Mỗi lệnh Tj là một từ; đọc thẳng từ đây chính xác hơn để MuPDF đoán lại khoảng trắng
    lines, x, y, size, stretch = [], 0.0, 0.0, 1.0, 1.0
    for m in re.finditer(r"/F0 ([\d.]+) Tf|([\d.]+) Tz|(-?[\d.]+) (-?[\d.]+) Td|<([0-9a-fA-F]+)>\s*Tj|\bBT\b",
                         stream):
        if m[1]:
            size = float(m[1])
        elif m[2]:
            stretch = float(m[2]) / 100
        elif m[3]:
            x, y = x + float(m[3]), y + float(m[4])
            if float(m[3]) < 0 or not lines or abs(float(m[4])) > size * 0.6:
                lines.append([])
        elif m[5]:
            text = bytes.fromhex(m[5]).decode("utf-16-be", "replace").strip()
            span = len(m[5]) / 4 * size * stretch / 2
            if text and lines:
                lines[-1].append([unicodedata.normalize("NFC", text), x * zoom, (x + span) * zoom,
                                  (tall - y) * zoom, size * zoom])
        else:
            x = y = 0.0
    return [line for line in lines if line]


def _serve(width: int, height: int) -> None:
    import numpy as np
    raw = sys.stdin.buffer.read()
    image = np.frombuffer(raw, np.uint8).reshape(height, width, 3)
    image = _bleach(image)
    tries = {}
    if (image.min(axis=2) < 140).mean() > 0.0002:  # trang trắng thì khỏi đọc
        for turn in (0, 180, 90, 270):
            found = _recognize(np.ascontiguousarray(np.rot90(image, -(turn // 90))))
            share, good = _quality(found[0])
            tries[turn] = (share * min(good, 40), found)
            if share > 0.6 and good >= 8:
                break
    best = max(tries, key=lambda t: tries[t][0], default=0)
    # Quá ít chữ để biết chiều (hoặc đọc không ra) thì giữ nguyên
    if best and tries[best][0] < 1.3 * tries[0][0] + 1:
        best = 0
    lines, cells, where = tries[best][1] if tries else ([], [], [])
    answer = {"turn": best, "lines": lines, "cells": cells, "where": where}
    sys.stdout.buffer.write(b"\nKETQUA" + json.dumps(answer).encode())


if __name__ == "__main__":
    _serve(int(sys.argv[1]), int(sys.argv[2]))
