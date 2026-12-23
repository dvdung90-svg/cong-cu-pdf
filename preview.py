"""Dựng ảnh xem trước một trang mà không ghi file nào. Chỉ gọi từ một luồng."""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field

import pymupdf

import ocr
import pdf_engine as eng
from text_replace import PageReplacer, Rule


@dataclass
class Request:
    file: str
    page: int = 0
    width: int = 600  # khung hiển thị (điểm ảnh)
    height: int = 800
    zoom: float = 1.0  # 1 = vừa khung
    edited: bool = False
    old: str = ""
    new: str = ""
    texts: list = field(default_factory=list)
    ignore_case: bool = True
    keep_upper: bool = True
    patches: list = field(default_factory=list)
    wait: bool = False  # cho phép dừng lại để đọc chữ trên trang scan (vài giây)
    numbers: object = None  # overlays.PageNumbers
    watermark: object = None  # overlays.Watermark
    label: str = ""
    options: eng.LabelOptions = field(default_factory=eng.LabelOptions)


@dataclass
class View:
    page: int
    count: int  # số trang của tài liệu
    image: bytes
    scale: float  # điểm ảnh trên mỗi điểm PDF
    paper: tuple[float, float]
    changes: int = 0
    numbered: bool = False
    marked: bool = False
    label_image: bytes = b""
    label_box: tuple | None = None  # (x0, y0, x1, y1) theo điểm PDF; None = trang này không dán
    label_ratio: float = 1.0  # cao / rộng
    notes: list[str] = field(default_factory=list)
    scan: bool = False
    pending: bool = False  # trang scan chưa đọc chữ xong, ảnh đang là bản gốc


class Previewer:
    def __init__(self):
        self._labels: dict = {}
        self._plans: dict = {}

    @staticmethod
    def _stamp_of(path: str) -> tuple:
        try:
            info = os.stat(path)
            return path, info.st_mtime_ns, info.st_size
        except OSError:
            return path, 0, 0

    def label(self, path: str) -> eng.Label:
        key = self._stamp_of(path)
        if key not in self._labels:
            self._labels = {key: eng.Label(path)}  # chỉ giữ nhãn đang dùng
        return self._labels[key]

    def _plan(self, doc, r: Request, label):
        key = (self._stamp_of(r.file), self._stamp_of(r.label), dataclasses.astuple(r.options),
               r.numbers)
        if key not in self._plans:
            if len(self._plans) > 50:
                self._plans.clear()
            result = eng.Result(source=r.file)
            if r.numbers:  # nhãn phải tránh cả số trang sắp đánh
                with eng.open_pdf(r.file, permission=0) as copy:
                    try:
                        eng.number_pages(copy, r.numbers, [])
                    except eng.PdfEditError:
                        pass  # lỗi này được báo ở phần đánh số
                    plan = eng.plan_label(copy, label, r.options, result)
            else:
                plan = eng.plan_label(doc, label, r.options, result)
            self._plans[key] = (*plan, result.warnings)
        return self._plans[key]

    def render(self, r: Request) -> View:
        notes: list[str] = []
        with eng.open_pdf(r.file, permission=0) as doc:
            number = max(0, min(r.page, len(doc) - 1))
            page = doc[number]
            targets, plan, label = [], None, None
            if r.edited and r.label:
                try:
                    label = self.label(r.label)
                    targets, plan, warnings = self._plan(doc, r, label)
                    notes += warnings
                except eng.PdfEditError as exc:
                    notes.append(str(exc))
            changes, pending, scan = 0, False, ocr.is_scan_page(page)
            if r.edited:
                rules = [Rule(a, b, ignore_case=r.ignore_case, keep_upper=r.keep_upper)
                         for a, b in r.texts]
                if r.old and r.new:
                    rules.insert(0, Rule(r.old, r.new, symbol=True))
                if rules or r.patches:
                    try:
                        if not scan:
                            if rules:
                                PageReplacer(doc, rules, notes, []).run(page)
                        elif ocr.cached(page) or r.wait or not ocr.available():
                            from scan_edit import ScanReplacer
                            eng.read_scans(doc, [number])
                            work = ScanReplacer(doc, rules, r.patches, notes, [])
                            work.run(page)
                            changes = work.patched
                            if r.patches and not work.patched:
                                notes.append("Vùng đã khoanh không có chữ ở trang này.")
                        else:
                            pending = True
                        changes += sum(rule.count for rule in rules)
                    except eng.PdfEditError as exc:
                        notes.append(str(exc))
            numbered = marked = False
            if r.edited and r.numbers:
                try:
                    numbered = number in eng.number_pages(doc, r.numbers, notes, number)
                except eng.PdfEditError as exc:
                    notes.append(str(exc))
            if r.edited and r.watermark:
                try:
                    from overlays import Mark
                    mark = Mark(r.watermark)
                    marked = number in eng.mark_pages(doc, mark, notes, number)
                    if marked and mark.note:
                        notes.append(mark.note)
                except eng.PdfEditError as exc:
                    notes.append(str(exc))
            paper = page.rect
            scale = min(r.width / paper.width, r.height / paper.height) * r.zoom
            image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("ppm")
            view = View(number, len(doc), image, scale, (paper.width, paper.height), changes, numbered, marked,
                        notes=eng._group_warnings(notes), scan=scan, pending=pending)
            if label and plan and number in targets:
                box = eng._label_rect(page, label, r.options, *plan)
                zoom = box.width * scale / label.clip.width
                view.label_image = label.doc[0].get_pixmap(
                    matrix=pymupdf.Matrix(zoom, zoom), clip=label.clip, alpha=True).tobytes("png")
                view.label_box = tuple(box)
                view.label_ratio = label.clip.height / label.clip.width
            return view
