"""Đánh số trang và watermark (chữ hoặc ảnh tự tách nền)."""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from scan_edit import _font_for
from text_replace import PdfEditError, normalize

MM = 72 / 25.4
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".svg", ".pdf")
COLORS = {"gray": (0.35, 0.35, 0.35), "red": (0.8, 0.05, 0.05), "blue": (0.05, 0.25, 0.65)}
# {n}: số của trang, {t}: số của trang cuối
NUMBER_STYLES = ("{n}", "{n}/{t}", "Trang {n}", "Trang {n}/{t}", "- {n} -")


@dataclass(frozen=True)
class PageNumbers:
    style: str = "{n}"
    align: str = "center"  # left | center | right
    top: bool = False
    first: int = 1  # số ghi trên trang đầu tiên được đánh
    size: float = 12.0
    edge_mm: float = 10.0  # khoảng cách tới mép trên/dưới
    side_mm: float = 20.0
    pages: str = ""  # xem pdf_engine.parse_pages


@dataclass(frozen=True)
class Watermark:
    text: str = ""
    image: str = ""  # có ảnh thì bỏ qua text
    cutout: bool = True  # tự tách nền ảnh
    color: str = "gray"
    opacity: float = 0.15
    size: float = 0.6  # phần bề ngang trang
    angle: float = 45.0
    tile: bool = False
    pages: str = ""


# ------------------------------------------------------------------ số trang
def number_text(o: PageNumbers, index: int, targets: list[int], count: int) -> str:
    """Chữ ghi ở trang index. Trang bị bỏ qua ở giữa vẫn được tính, như khi đóng quyển."""
    shift = o.first - targets[0]
    if len(targets) > 1 and targets[-1] - targets[0] == len(targets) - 1:
        count = targets[-1] + 1  # đánh một khoảng liền: tổng là số của trang cuối khoảng đó
    return o.style.replace("{n}", str(index + shift)).replace("{t}", str(count - 1 + shift))


def number_spot(page, o: PageNumbers, text: str) -> tuple:
    """(font, điểm đặt chữ, khung chữ) theo trang như người đọc nhìn thấy."""
    font = _font_for(("Times New Roman", 4), text)
    width, height = page.rect.width, page.rect.height
    wide = font.text_length(text, o.size)
    side = min(o.side_mm * MM, max(width - wide, 0) / 2)
    x = {"left": side, "center": (width - wide) / 2, "right": width - side - wide}[o.align]
    base = o.edge_mm * MM + 0.68 * o.size if o.top else height - o.edge_mm * MM
    base = min(max(base, 0.7 * o.size), height - 0.25 * o.size)
    return font, pymupdf.Point(x, base), pymupdf.Rect(x, base - 0.7 * o.size, x + wide, base + 0.22 * o.size)


def add_number(page, o: PageNumbers, text: str) -> None:
    font, point, _box = number_spot(page, o, text)
    if not page.is_wrapped:
        page.wrap_contents()
    page.insert_font(fontname="SoTrang", fontbuffer=font.buffer)
    page.insert_text(point * page.derotation_matrix, text, fontname="SoTrang", fontsize=o.size,
                     rotate=page.rotation, overlay=True)


# ------------------------------------------------------------------ tách nền
def _read(path: str) -> np.ndarray:
    """Đọc ảnh thành BGRA."""
    if not Path(path).is_file():
        raise PdfEditError(f"Không tìm thấy ảnh watermark: {path}")
    if Path(path).suffix.lower() in (".svg", ".pdf"):
        try:
            with pymupdf.open(path) as doc:
                page = doc[0]
                zoom = 1600 / max(page.rect.width, page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
        except Exception as exc:
            raise PdfEditError("Không đọc được file watermark.") from exc
        a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 4).astype(np.float32)
        solid = np.maximum(a[:, :, 3:], 1) / 255  # MuPDF trả màu đã nhân độ trong
        return np.dstack([np.minimum(a[:, :, 2::-1] / solid, 255), a[:, :, 3]]).astype(np.uint8)
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise PdfEditError("Không đọc được ảnh watermark: file hỏng hoặc không phải ảnh.")
    if image.dtype != np.uint8:
        image = (image / 257).astype(np.uint8) if image.dtype == np.uint16 else cv2.normalize(
            image, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGRA)
    elif image.shape[2] == 2:
        image = np.dstack([image[:, :, :1]] * 3 + [image[:, :, 1]])
    elif image.shape[2] == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    if (longest := max(image.shape[:2])) > 1600:
        image = cv2.resize(image, None, fx=1600 / longest, fy=1600 / longest, interpolation=cv2.INTER_AREA)
    return image


def _backdrop(color: np.ndarray) -> tuple[np.ndarray, float]:
    """Ước lượng nền từ viền ảnh, cho phép nền sáng tối không đều. Trả về (nền, độ lệch)."""
    h, w = color.shape[:2]
    band = max(2, min(h, w) // 40)
    edge = np.zeros((h, w), bool)
    edge[:band] = edge[-band:] = edge[:, :band] = edge[:, -band:] = True
    ys, xs = np.nonzero(edge)
    step = max(len(ys) // 6000, 1)
    ys, xs = ys[::step], xs[::step]

    def terms(y, x):
        y, x = y / h - 0.5, x / w - 0.5
        return np.stack([np.ones_like(x), x, y, x * y, x * x, y * y], -1)
    basis, values = terms(ys, xs), color[ys, xs]
    keep = np.abs(values - np.median(values, axis=0)).max(axis=1) < 60  # hình có thể chạm viền
    share = keep.mean()
    for _ in range(3):
        if keep.sum() < 60:
            return np.broadcast_to(np.median(values, axis=0), color.shape), 99.0
        fit = np.linalg.lstsq(basis[keep], values[keep], rcond=None)[0]
        off = np.abs(basis @ fit - values).max(axis=1)
        keep = off < max(3 * np.median(off), 8)
    spread = float(np.percentile(off[keep], 90)) if share > 0.6 and keep.mean() > 0.55 else 99.0
    grid = terms(*(g.astype(np.float32) for g in np.mgrid[0:h, 0:w]))
    return np.clip(grid @ fit, 1, 255).astype(np.float32), spread


def remove_background(image: np.ndarray) -> tuple[np.ndarray, str]:
    """Tách nền ảnh BGRA. Trả về (ảnh, điều cần người dùng xem lại hoặc chuỗi trống)."""
    if (image[:, :, 3] < 128).mean() > 0.02:
        return image, ""  # đã có nền trong suốt
    color = image[:, :, :3].astype(np.float32)
    back, spread = _backdrop(color)
    note = ""
    if spread < 25:
        noise = max(spread, 3.0)
        tone = np.median(back.reshape(-1, 3), axis=0)
        if tone.min() > 170 and tone.max() - tone.min() < 45:
            # Nền giấy trắng: đổi độ nhạt thành độ trong, viền mịn và in lên giấy trắng giống hệt bản gốc
            alpha = ((back - color) / back).max(axis=2)
            floor = min(2.5 * noise / float(tone.min()), 0.3)
        else:
            alpha = np.sqrt(((color - back) ** 2).sum(axis=2)) / 110
            floor = min(3 * noise / 110, 0.4)
        alpha = np.clip((alpha - floor) / (1 - floor), 0, 1)
    else:
        note = "Ảnh watermark có nền phức tạp, hãy xem lại phần tách nền"
        scale = min(1.0, 500 / max(image.shape[:2]))
        small = cv2.resize(image[:, :, :3], None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        h, w = small.shape[:2]
        mask = np.zeros((h, w), np.uint8)
        px, py = max(int(0.03 * w), 1), max(int(0.03 * h), 1)
        try:
            cv2.setRNGSeed(1)
            cv2.grabCut(small, mask, (px, py, w - 2 * px, h - 2 * py), np.zeros((1, 65)), np.zeros((1, 65)), 5,
                        cv2.GC_INIT_WITH_RECT)
        except cv2.error:
            return image, "Không tách được nền ảnh watermark, đang dùng nguyên ảnh"
        front = np.isin(mask, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.float32)
        alpha = cv2.resize(cv2.GaussianBlur(front, (0, 0), 0.8), image.shape[1::-1], interpolation=cv2.INTER_LINEAR)
        back = color
    solid = alpha > 0.1
    if solid.mean() < 0.0005:
        return image, "Không tách được nền ảnh watermark, đang dùng nguyên ảnh"
    # Hạt nhiễu lẻ tẻ trên nền
    count, marks, stats, _mid = cv2.connectedComponentsWithStats(solid.astype(np.uint8), connectivity=8)
    small_bits = stats[:, cv2.CC_STAT_AREA] < max(6, 2e-5 * solid.size)
    small_bits[0] = False
    alpha[cv2.dilate(small_bits[marks].astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = 0
    # Bỏ màu nền lẫn trong viền mờ
    pure = np.clip(back + (color - back) / np.maximum(alpha, 0.05)[:, :, None], 0, 255)
    return np.dstack([pure, alpha * 255]).round().astype(np.uint8), note


# ----------------------------------------------------------------- watermark
@lru_cache(maxsize=8)
def _picture(path: str, _stamp, cutout: bool) -> tuple[np.ndarray, str]:
    image, note = _read(path), ""
    if cutout:
        image, note = remove_background(image)
    ys, xs = np.nonzero(image[:, :, 3] > 12)
    if not len(ys):
        raise PdfEditError("Ảnh watermark trống.")
    return image[ys.min():ys.max() + 1, xs.min():xs.max() + 1], note


def _lettering(text: str, color: str) -> np.ndarray:
    font = _font_for(("Arial", 16), text)
    unit = font.text_length(text, 1)
    size = min(1800 / unit, 400)
    with pymupdf.open() as doc:
        page = doc.new_page(width=unit * size + size * 0.2, height=1.5 * size)
        writer = pymupdf.TextWriter(page.rect)
        writer.append((0.1 * size, 1.1 * size), text, font=font, fontsize=size)
        writer.write_text(page)
        pix = page.get_pixmap(colorspace=pymupdf.csGRAY)
    alpha = 255 - np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w)
    ys, xs = np.nonzero(alpha)
    if not len(ys):
        raise PdfEditError("Chưa nhập chữ watermark.")
    alpha = alpha[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    flat = np.empty((*alpha.shape, 4), np.uint8)
    flat[:, :, :3] = [round(255 * v) for v in COLORS[color][::-1]]
    flat[:, :, 3] = alpha
    return flat


def _turned(image: np.ndarray, angle: float) -> np.ndarray:
    if not angle % 360:
        return image
    h, w = image.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    wide, tall = (int(np.ceil(abs(m[0, 0]) * a + abs(m[0, 1]) * b)) for a, b in ((w, h), (h, w)))
    m[:, 2] += (wide - w) / 2, (tall - h) / 2
    solid = image[:, :, 3:].astype(np.float32) / 255
    mixed = cv2.warpAffine(np.dstack([image[:, :, :3] * solid, solid]), m, (wide, tall), flags=cv2.INTER_LINEAR)
    return np.dstack([mixed[:, :, :3] / np.maximum(mixed[:, :, 3:], 1 / 255), mixed[:, :, 3] * 255]
                     ).clip(0, 255).round().astype(np.uint8)


@lru_cache(maxsize=4)
def _drawn(o: Watermark, stamp) -> tuple[np.ndarray, str]:
    image, note = _picture(o.image, stamp, o.cutout) if o.image else (_lettering(o.text, o.color), "")
    image = _turned(image, o.angle).copy()
    image[:, :, 3] = (image[:, :, 3] * o.opacity).round()
    return image, note


class Mark:
    """Watermark đã dựng sẵn; add() dán lên từng trang, dùng chung một ảnh trong file."""

    def __init__(self, o: Watermark):
        text = normalize(o.text).strip()
        if not o.image and not text:
            raise PdfEditError("Chưa nhập chữ hoặc chọn ảnh watermark.")
        o = replace(o, text="" if o.image else text, color="gray" if o.image else o.color,
                    opacity=min(max(o.opacity, 0.02), 1.0), size=min(max(o.size, 0.05), 1.0))
        try:
            info = os.stat(o.image) if o.image else None
        except OSError:
            info = None
        # Cỡ, kiểu lặp, trang không làm đổi ảnh nên không đưa vào khoá nhớ
        self.image, self.note = _drawn(replace(o, size=1.0, tile=False, pages=""),
                                       (info.st_mtime_ns, info.st_size) if info else None)
        self.options, self.xrefs = o, {}

    def boxes(self, width: float, height: float) -> list[pymupdf.Rect]:
        """Các khung cần dán, theo trang như người đọc nhìn thấy."""
        o, ratio = self.options, self.image.shape[0] / self.image.shape[1]
        wide = min(o.size * width, 0.95 * height / ratio)
        if not o.tile:
            x, y = (width - wide) / 2, (height - wide * ratio) / 2
            return [pymupdf.Rect(x, y, x + wide, y + wide * ratio)]
        wide *= 0.4
        tall = wide * ratio
        across, down = max(wide * 1.3, width / 12), max(tall * 1.4, wide * 0.5, height / 16)
        found, page = [], pymupdf.Rect(0, 0, width, height)
        rows, columns = int(height / down) + 2, int(width / across) + 3
        for r in range(rows):
            for c in range(columns):
                x = (c - 1 + 0.5 * (r % 2)) * across + (across - wide) / 2
                y = r * down + (down - tall) / 2 - 0.25 * down
                box = pymupdf.Rect(x, y, x + wide, y + tall)
                if box.intersects(page):
                    found.append(box)
        return found

    def add(self, page) -> None:
        turn = page.rotation
        if not page.is_wrapped:
            page.wrap_contents()
        for box in self.boxes(page.rect.width, page.rect.height):
            place = box * page.derotation_matrix
            if turn in self.xrefs:
                page.insert_image(place, xref=self.xrefs[turn], keep_proportion=False, overlay=True)
                continue
            _ok, data = cv2.imencode(".png", np.ascontiguousarray(np.rot90(self.image, turn // 90)))
            self.xrefs[turn] = page.insert_image(place, stream=data.tobytes(), keep_proportion=False, overlay=True)
