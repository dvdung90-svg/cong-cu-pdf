"""Dựng lại trang scan thành trang PDF có chữ thật, để chuyển sang Word sửa được."""
from __future__ import annotations

import cv2
import numpy as np
import pymupdf

import ocr
from scan_edit import STYLES, _Ink, _font_for, _look

BODY = STYLES[0]  # văn bản hành chính hầu hết dùng Times New Roman


def rebuild(target, page, read: ocr.OcrPage) -> int:
    """Thêm vào target một trang tương ứng với page. Trả về số từ đọc được."""
    z = 72 / read.dpi
    new = target.new_page(width=read.width * z, height=read.height * z)
    image = ocr.page_image(page, read.dpi, read.turn)
    if not read.lines:  # ảnh chụp, sơ đồ… không có chữ: giữ nguyên ảnh, đã xoay thẳng
        _picture(new, new.rect, image)
        return 0
    pictures = _merge(_pictures(image, read) + _colored(image, read))
    read = _outside(read, pictures)
    slope = _slope(read)
    taken = np.zeros(image.shape[:2], np.uint8)
    _tables(new, read, z, slope, taken)
    styles = _styles(image, read)
    for number, line in enumerate(read.lines):
        size, bold, italic = styles[number]
        style = (BODY[0], BODY[1] | 16 * bold | 2 * italic)
        # Dàn dòng nằm ngang: chân chữ lấy ở giữa trang để các cột vẫn thẳng hàng với nhau
        middle = sum(w.base for w in line) / len(line)
        x_mid = sum((w.x0 + w.x1) / 2 for w in line) / len(line)
        base = middle - slope * (x_mid - read.width / 2)
        text, first = [], line[0]
        for k, w in enumerate(line):
            a, b = int(w.base - w.size), int(w.base + 0.4 * w.size)
            taken[max(a, 0):b, max(int(w.x0) - 4, 0):int(w.x1) + 4] = 1
            if k and w.x0 - line[k - 1].x1 > 2.2 * w.size:  # khoảng trống lớn: cột khác
                _write(new, first.x0, line[k - 1].x1, base, z, size, style, text)
                text, first = [], w
            dots = w.text.startswith(ocr.LEADER)
            text.append("." * max(3, int((w.x1 - w.x0) * z / (0.25 * size))) if dots else w.text)
        _write(new, first.x0, line[-1].x1, base, z, size, style, text)
    for x0, y0, x1, y1 in pictures:
        taken[y0:y1, x0:x1] = 1
        _picture(new, pymupdf.Rect(x0 * z, y0 * z, x1 * z, y1 * z), image[y0:y1, x0:x1])
    _leftovers(new, image, read, taken, z)
    return sum(len(line) for line in read.lines)


def _pictures(image, read) -> list[tuple]:
    """Con dấu, chữ ký, logo: nét liền nhau lớn hơn hẳn chữ và không phải khung bảng."""
    gray = image.min(axis=2)
    ink = (gray < int(np.median(gray[::7, ::7])) - 60).astype(np.uint8)
    # Chỉ bỏ đường kẻ dài, vì cung tròn của con dấu cũng có đoạn gần như thẳng
    reach = int(0.9 * read.dpi)
    rules = (cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, reach), np.uint8))
             | cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((reach, 1), np.uint8)))
    ink[cv2.dilate(rules, np.ones((5, 5), np.uint8)) > 0] = 0
    ink = cv2.dilate(ink, np.ones((3, 3), np.uint8))
    _n, _marks, stats, _mid = cv2.connectedComponentsWithStats(ink)
    boxes = []
    for x, y, w, h, _area in stats[1:].tolist():
        edge = x <= 2 or y <= 2 or x + w >= read.width - 2 or y + h >= read.height - 2
        if w > 0.4 * read.dpi and h > 0.33 * read.dpi and not (edge and max(w / read.width, h / read.height) > 0.3):
            boxes.append([max(x - 6, 0), max(y - 6, 0), min(x + w + 6, read.width), min(y + h + 6, read.height)])
    return boxes


def _merge(boxes) -> list[tuple]:
    """Gộp các hình đè nhau, ví dụ dấu và chữ ký, thành một hình."""
    boxes, merged = [list(b) for b in boxes], True
    while merged:
        merged = False
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                    a[:] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    boxes.remove(b)
                    merged = True
                    break
            if merged:
                break
    return [tuple(b) for b in boxes]


def _colored(image, read) -> list[list]:
    """Logo, chữ viết tay bằng mực màu: nét có màu mà không phải chữ in.

    Chữ in màu được nhận ra nhờ khớp với font chữ, hoặc cùng màu với chữ in đã khớp trên trang.
    """
    paper = np.maximum(np.median(image[::7, ::7].reshape(-1, 3), axis=0), 120)
    flat = np.minimum(image / paper.astype(np.float32) * 255, 255).astype(np.uint8)
    low, high = flat.min(axis=2), flat.max(axis=2)
    light = cv2.cvtColor(flat, cv2.COLOR_RGB2GRAY)
    color = ((high - low > 50) & (low < 165) & (light < 185)).astype(np.uint8)
    # Bút dạ quang, nền tô nhạt: viền chữ đen trên đó cũng ngả màu nhưng vẫn là chữ in
    wash = ocr.tinted(flat, read.dpi)
    color[wash > 0] = 0
    if color.sum() < 0.01 * read.dpi ** 2:  # bản scan đen trắng
        return []

    def zone(w):
        return (slice(max(int(w.base - 0.95 * w.size), 0), max(int(w.base + 0.32 * w.size), 0)),
                slice(max(int(w.x0) - 4, 0), int(w.x1) + 4))

    def match(w) -> float:
        ink = _Ink(image, w.x0 - 3, w.base - w.size, w.x1 + 3, w.base + 0.35 * w.size)
        if not ink.crop.size:
            return 0.0
        mask, best = ink.letters(w.x0, w.x1, w.base, w.size), 0.0
        for family, flags in STYLES:
            look = _look(ink, mask, w.text, [(family, flags), (family, flags | 16)])
            best = max(best, look[0] if look else 0.0)
            if best > 0.7:
                break
        return min(best, 1.0)

    dark, frames = low < 165, color.copy()
    tint = ((high - low > 30) & (low < 225)).astype(np.uint8)
    runs, black = [], []  # runs: các từ màu đứng liền nhau trong một dòng
    for line in read.lines:
        run = []
        for w in line:
            ink = int(dark[zone(w)].sum())
            if ink and color[zone(w)].sum() > 0.4 * ink:
                run.append(w)
                continue
            if ink:
                black.append(w)
            if run:
                runs.append(run)
                run = []
        if run:
            runs.append(run)
    # Bản scan mờ thì chữ in cũng khớp kém, nên lấy chữ đen của chính trang này làm mốc
    long = [w for w in black if len(w.text) > 3]
    usual = float(np.median([match(w) for w in long[::max(len(long) // 24, 1)]])) if long else 0.8
    usual = min(max(usual, 0.4), 0.95)

    printed, unsure, tones = [], [], []
    for run in runs:
        letters = sum(len(w.text) for w in run)
        score = sum(match(w) * len(w.text) for w in run) / letters
        pixels = np.concatenate([flat[zone(w)][color[zone(w)] > 0] for w in run])
        tone = np.median(pixels, axis=0)
        if score > (0.65 if letters > 4 else 0.9) * usual:
            printed += run
            if letters > 4:
                tones.append(tone)
        else:
            unsure.append((run, tone))
    for run, tone in unsure:
        if any(np.abs(tone - t).max() < 25 for t in tones):
            printed += run
    for w in printed:
        color[zone(w)] = 0

    # Ô tô màu nền có chữ đen bên trên không phải là hình
    thick = max(int(0.1 * read.dpi), 3)
    _n, marks = cv2.connectedComponents(cv2.morphologyEx(color, cv2.MORPH_OPEN, np.ones((thick, thick), np.uint8)))
    filled = {int(n) for w in black for n in np.unique(marks[zone(w)])} - {0}
    if filled:
        color[cv2.dilate(np.isin(marks, list(filled)).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0] = 0
    reach = int(0.9 * read.dpi)  # đường kẻ màu
    for shape in ((1, reach), (reach, 1)):
        rule = cv2.morphologyEx(color, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
        color[cv2.dilate(rule, np.ones((5, 5), np.uint8)) > 0] = 0

    # Nối theo chiều ngang để "03/11/2026" thành một hình, nhưng không dính sang dòng trên dưới
    color = cv2.morphologyEx(color, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    blobs = cv2.dilate(color, np.ones((max(int(0.03 * read.dpi), 1), int(0.24 * read.dpi)), np.uint8))
    count, marks = cv2.connectedComponents(blobs)
    boxes = []
    ys, xs = np.nonzero(color)
    owner = marks[ys, xs]
    order = np.argsort(owner, kind="stable")
    ys, xs, owner = ys[order], xs[order], owner[order]
    starts = np.searchsorted(owner, np.arange(1, count + 1))
    for a, b in zip(starts, starts[1:]):
        if b - a < 20:
            continue
        x0, x1, y0, y1 = xs[a:b].min(), xs[a:b].max() + 1, ys[a:b].min(), ys[a:b].max() + 1
        if y1 - y0 > 0.08 * read.dpi and x1 - x0 > 0.08 * read.dpi and not (
                x1 - x0 > 0.95 * read.width or y1 - y0 > 0.95 * read.height):
            boxes.append([max(int(x0) - 5, 0), max(int(y0) - 5, 0), min(int(x1) + 5, read.width),
                          min(int(y1) + 5, read.height)])
    return boxes + _figures(frames, tint, boxes, read)


def _figures(color, tint, boxes, read) -> list[list]:
    """Hình minh hoạ có khung màu và nhiều chi tiết màu bên trong: giữ nguyên cả hình."""
    found = []
    _n, marks, stats, _mid = cv2.connectedComponentsWithStats(color)
    for x0, y0, x1, y1 in (map(int, c) for c in read.cells):
        if y1 - y0 > 0.6 * read.height:
            continue  # khung bao cả trang
        inside = sum(x0 < (b[0] + b[2]) / 2 < x1 and y0 < (b[1] + b[3]) / 2 < y1 for b in boxes)
        if inside < 3:
            continue
        pad = 8
        sides = [marks[max(y0 - pad, 0):y0 + pad, x0:x1], marks[max(y1 - pad, 0):y1 + pad, x0:x1],
                 marks[y0:y1, max(x0 - pad, 0):x0 + pad].T, marks[y0:y1, max(x1 - pad, 0):x1 + pad].T]
        edges = [tint[max(y0 - pad, 0):y0 + pad, x0:x1], tint[max(y1 - pad, 0):y1 + pad, x0:x1],
                 tint[y0:y1, max(x0 - pad, 0):x0 + pad].T, tint[y0:y1, max(x1 - pad, 0):x1 + pad].T]
        if min(edge.any(axis=0).mean() for edge in edges) < 0.6:
            continue  # khung đen là bảng thường
        box = [x0 - 5, y0 - 5, x1 + 5, y1 + 5]
        for n in np.unique(np.concatenate([side.ravel() for side in sides])):
            x, y, w, h, _area = stats[n]
            if n and w < 1.3 * (x1 - x0) and h < 1.5 * (y1 - y0):  # khung và thanh tiêu đề dính liền
                box = [min(box[0], int(x) - 3), min(box[1], int(y) - 3),
                       max(box[2], int(x + w) + 3), max(box[3], int(y + h) + 3)]
        found.append([max(box[0], 0), max(box[1], 0), min(box[2], read.width), min(box[3], read.height)])
    return found


def _outside(read, pictures):
    """Bỏ chữ nằm trong các hình: chúng vẫn thấy được trong hình, còn OCR ở đó thường đọc sai."""
    lines, where = [], []
    for line, cell in zip(read.lines, read.where):
        kept = [w for w in line if not any(
            x0 <= (w.x0 + w.x1) / 2 <= x1 and y0 <= w.base - 0.3 * w.size <= y1 for x0, y0, x1, y1 in pictures)]
        if kept:
            lines.append(kept)
            where.append(cell)
    cells = [c for c in read.cells if not any(
        x0 <= (c[0] + c[2]) / 2 <= x1 and y0 <= (c[1] + c[3]) / 2 <= y1
        and (x1 - x0) * (y1 - y0) > 0.9 * (c[2] - c[0]) * (c[3] - c[1]) for x0, y0, x1, y1 in pictures)]
    return ocr.OcrPage(read.turn, read.dpi, read.width, read.height, lines, cells, where)


def _slope(read) -> float:
    """Độ nghiêng của trang, tính từ các dòng dài."""
    values = [(line[-1].base - line[0].base) / (line[-1].x0 - line[0].x0) for line in read.lines
              if len(line) > 3 and line[-1].x0 - line[0].x0 > 0.25 * read.width]
    return float(np.median(values)) if values else 0.0


def _write(page, x0, x1, base, z, size, style, words) -> None:
    text = " ".join(words)
    font = _font_for(style, text)
    name = f"T{style[1]}x{abs(hash(font.buffer)) % 9973}"
    page.insert_font(fontname=name, fontbuffer=font.buffer)
    natural = font.text_length(text, size)
    point = pymupdf.Point(x0 * z, base * z)
    # Co giãn dấu cách (không co giãn chữ) để dòng dài đúng như bản scan, nhờ đó nhận ra căn đều
    shape = page.new_shape()
    spaces = len(words) - 1
    extra = ((x1 - x0) * z - natural) / spaces if spaces else 0
    if spaces and -0.12 * size < extra < 1.2 * size and abs(extra) > 0.02 * size:
        x = point.x
        for k, word in enumerate(words):
            piece = word + " "
            shape.insert_text((x, point.y), piece, fontname=name, fontsize=size)
            x += font.text_length(piece, size) + extra
    else:
        shape.insert_text(point, text + " ", fontname=name, fontsize=size)
    shape.commit()


def _styles(image, read) -> list[tuple]:
    """(cỡ chữ, đậm, nghiêng) của từng dòng; các dòng gần bằng nhau được đưa về cùng một cỡ."""
    found, height = [], image.shape[0]
    for line in read.lines:
        looks = []
        for w in sorted((w for w in line if not w.text.startswith(ocr.LEADER)), key=lambda w: -len(w.text))[:3]:
            ink = _Ink(image, w.x0 - 6, max(w.base - 1.2 * w.size, 0), w.x1 + 6,
                       min(w.base + 0.45 * w.size, height))
            if not ink.crop.size:
                continue
            look = _look(ink, ink.letters(w.x0 - 2, w.x1 + 2, w.base, w.size), w.text,
                         [(BODY[0], BODY[1] | extra) for extra in (0, 16, 2, 18)])
            if look and look[0] > 0.45:
                looks.append(look[1])
        if looks:
            size = float(np.median([look.size for look in looks])) * 72 / read.dpi
            bold = sum(bool(look.style[1] & 16) for look in looks) * 2 > len(looks)
            italic = sum(bool(look.style[1] & 2) for look in looks) * 2 > len(looks)
            found.append((size, bold, italic, sum(len(w.text) for w in line)))
        else:
            found.append((0.0, False, False, 0))
    weights: dict[float, int] = {}
    for size, _b, _i, letters in found:
        if size:
            weights[round(size * 2) / 2] = weights.get(round(size * 2) / 2, 0) + letters
    usual = max(weights, key=weights.get, default=13.0)
    result = []
    for size, bold, italic, _letters in found:
        if not size or abs(size / usual - 1) < 0.09:
            size = usual
        result.append((max(5.0, round(size * 2) / 2), bold, italic))
    return result


def _tables(page, read, z, slope, taken) -> None:
    """Vẽ lại khung bảng bằng nét thẳng, các ô kề nhau dùng chung cạnh."""
    if not read.cells:
        return

    def flat(x0, y0, x1, y1):  # bù độ nghiêng của bản scan
        cx, cy = (x0 + x1) / 2 - read.width / 2, (y0 + y1) / 2 - read.height / 2
        dy, dx = slope * cx, -slope * cy
        return [x0 - dx, y0 - dy, x1 - dx, y1 - dy]

    boxes = [flat(*c) for c in read.cells]
    for axis in (0, 1):
        edges = sorted({b[axis] for b in boxes} | {b[axis + 2] for b in boxes})
        snap, group = {}, []
        for e in edges + [float("inf")]:
            if group and e - group[-1] > 0.055 * read.dpi:
                for g in group:
                    snap[g] = sum(group) / len(group)
                group = []
            group.append(e)
        for b in boxes:
            b[axis], b[axis + 2] = snap[b[axis]], snap[b[axis + 2]]
    lines = set()
    for (x0, y0, x1, y1), c in zip(boxes, read.cells):
        lines |= {(x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)}
        pad = 12
        for r in ((c[0] - pad, c[1] - pad, c[2] + pad, c[1] + pad), (c[0] - pad, c[3] - pad, c[2] + pad, c[3] + pad),
                  (c[0] - pad, c[1] - pad, c[0] + pad, c[3] + pad), (c[2] - pad, c[1] - pad, c[2] + pad, c[3] + pad)):
            taken[max(r[1], 0):r[3], max(r[0], 0):r[2]] = 1
    for x0, y0, x1, y1 in lines:
        page.draw_line((x0 * z, y0 * z), (x1 * z, y1 * z), width=0.5)


def _leftovers(page, image, read, taken, z) -> None:
    """Con dấu, chữ ký, logo: phần có nét mực mà OCR không đọc thành chữ, giữ lại dạng ảnh."""
    gray = image.min(axis=2)
    paper = int(np.median(gray[::7, ::7]))
    ink = ((gray < paper - 60) & (taken == 0)).astype(np.uint8)
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    gap = int(read.dpi * 0.12)
    blobs = cv2.dilate(ink, np.ones((gap, gap), np.uint8))
    _n, _marks, stats, _mid = cv2.connectedComponentsWithStats(blobs)
    least = 0.3 * read.dpi + gap
    for x, y, w, h, _area in stats[1:].tolist():
        x0, y0, x1, y1 = x + gap // 2, y + gap // 2, x + w - gap // 2, y + h - gap // 2
        if w < least or h < least or int(ink[y:y + h, x:x + w].sum()) < 0.004 * w * h:
            continue
        if w > 0.97 * read.width and h > 0.97 * read.height:
            continue  # viền đen quanh bản scan
        _picture(page, pymupdf.Rect(x0 * z, y0 * z, x1 * z, y1 * z), image[y0:y1, x0:x1])


def _picture(page, rect, pixels) -> None:
    ok, data = cv2.imencode(".jpg", pixels[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])
    if ok:
        page.insert_image(rect, stream=data.tobytes(), keep_proportion=False)
