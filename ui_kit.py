"""Màu sắc, kiểu chữ và các thành phần giao diện dùng chung."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

import pymupdf

INK, MUTED, FAINT = "#1b2624", "#5a6764", "#8a9693"
CANVAS, CARD, LINE = "#eef1f0", "#ffffff", "#d5dcda"
ACCENT, ACCENT_DARK, ACCENT_SOFT = "#0f6b5c", "#0a5145", "#e2f0ed"
SIDE, SIDE_HOVER, SIDE_ON, SIDE_TEXT = "#143a34", "#1c4a43", "#24594f", "#d6e5e1"
GOOD, WARN, BAD = "#1d7040", "#8a5300", "#b3261e"

_scale = 1.0
_images: dict = {}


def px(value: float) -> int:
    return round(value * _scale)


def svg(body: str, w: float, h: float, name: str) -> tk.PhotoImage:
    """Vẽ SVG thành ảnh nét theo độ phóng của màn hình."""
    if name not in _images:
        source = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
                  f'viewBox="0 0 {w} {h}">{body}</svg>')
        with pymupdf.open("svg", source.encode()) as doc:
            zoom = px(w) / doc[0].rect.width
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
            _images[name] = tk.PhotoImage(data=pix.tobytes("png"))
    return _images[name]


_ICONS = {
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
    "split": '<path d="M12 3v18"/><path d="M8 8l-4 4 4 4"/><path d="M16 8l4 4-4 4"/>',
    "merge": '<path d="M4 5h7v14H4z"/><path d="M13 5h7v14h-7z"/><path d="M8 12h8"/>',
    "word": '<path d="M6 3h9l4 4v14H6z"/><path d="M9 11l1.5 6L12 12l1.5 5L15 11"/>',
}


def icon(name: str, color: str) -> tk.PhotoImage:
    body = (f'<g fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round">{_ICONS[name]}</g>')
    return svg(body, 24, 24, f"icon-{name}-{color}")


def _plate(fill: str, stroke: str, radius: int = 6, width: float = 1,
           size: int = 200) -> tk.PhotoImage:
    """Tấm nền bo góc, kéo giãn được, dùng cho nút, ô nhập và thẻ.

    Tk ghép phần giữa bằng cách lát ảnh; ảnh nhỏ thì phải lát hàng nghìn mảnh và rất chậm.
    """
    half = width / 2
    a, b, r = half, size - half, radius
    path = (f"M{a + r} {a}H{b - r}Q{b} {a} {b} {a + r}V{b - r}Q{b} {b} {b - r} {b}"
            f"H{a + r}Q{a} {b} {a} {b - r}V{a + r}Q{a} {a} {a + r} {a}Z")
    return svg(f'<path d="{path}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"/>',
               size, size, f"plate-{fill}-{stroke}-{radius}-{width}-{size}")


def setup(root: tk.Tk) -> None:
    global _scale
    _images.clear()  # ảnh thuộc về cửa sổ đã tạo ra nó
    _scale = max(1.0, root.winfo_fpixels("1i") / 96)
    for name, size, weight in (("TkDefaultFont", 10, "normal"), ("TkTextFont", 10, "normal"),
                               ("TkMenuFont", 10, "normal"), ("TkHeadingFont", 9, "normal")):
        tkfont.nametofont(name).configure(family="Segoe UI", size=size, weight=weight)
    root.configure(background=CANVAS)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=CARD, foreground=INK, font="TkDefaultFont", bordercolor=LINE,
                    lightcolor=CARD, darkcolor=CARD, focuscolor=ACCENT, troughcolor=CANVAS)
    edge = px(8)

    def element(name, normal, *states):
        style.element_create(name, "image", normal, *states, border=edge, sticky="nsew",
                             width=2 * edge, height=2 * edge)

    element("Card.plate", _plate(CARD, LINE, 8, size=600))
    style.layout("Card.TFrame", [("Card.plate", {"sticky": "nsew"})])
    style.configure("Card.TFrame", background=CANVAS)
    style.configure("Page.TFrame", background=CANVAS)
    style.configure("TFrame", background=CARD)

    kinds = {
        "TButton": (CARD, "#b9c4c1", INK, "#f3f6f5", "#e7edeb"),
        "Accent.TButton": (ACCENT, ACCENT, "#ffffff", ACCENT_DARK, "#083f36"),
    }
    for name, (fill, stroke, text, hover, down) in kinds.items():
        plate = f"{name}.plate"
        element(plate, _plate(fill, stroke), ("disabled", _plate("#e4e9e7", "#e4e9e7")),
                ("pressed", _plate(down, stroke if fill == CARD else down)),
                ("focus", _plate(hover, ACCENT if fill == CARD else INK, 6, 2)),
                ("active", _plate(hover, stroke if fill == CARD else hover)))
        style.layout(name, [(plate, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
        style.configure(name, foreground=text, background=CARD, padding=(px(12), px(6)), anchor="center",
                        width=0)
        style.map(name, foreground=[("disabled", FAINT)], background=[])
    style.configure("Big.Accent.TButton", padding=(px(20), px(9)), font=("Segoe UI Semibold", 11))
    style.configure("Foot.TButton", padding=(px(12), px(9)))
    style.configure("Tiny.TButton", padding=(px(9), px(3)))

    element("Field.plate", _plate(CARD, "#aebab7"), ("disabled", _plate("#f1f4f3", LINE)),
            ("focus", _plate(CARD, ACCENT, 6, 2)))
    style.layout("TEntry", [("Field.plate", {"sticky": "nsew", "children": [
        ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]})])
    style.configure("TEntry", padding=(px(8), px(6)), selectbackground=ACCENT, selectforeground="#fff")
    style.layout("TCombobox", [("Field.plate", {"sticky": "nsew", "children": [
        ("Combobox.downarrow", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])
    style.configure("TCombobox", padding=(px(8), px(6)), arrowsize=px(14), arrowcolor=MUTED,
                    background=CARD, bordercolor=CARD, selectbackground=ACCENT, selectforeground="#fff")
    style.map("TCombobox", background=[], arrowcolor=[("disabled", FAINT)])
    root.option_add("*TCombobox*Listbox.font", "TkDefaultFont")
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.unbind_class("TCombobox", "<MouseWheel>")  # cuộn trang không được làm đổi lựa chọn

    style.configure("Treeview", rowheight=px(30), background=CARD, fieldbackground=CARD, borderwidth=0)
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
    style.map("Treeview", background=[("selected", ACCENT_SOFT)], foreground=[])
    style.configure("Treeview.Heading", background=CARD, foreground=MUTED, relief="flat",
                    padding=(px(6), px(5)), borderwidth=0)
    style.map("Treeview.Heading", background=[("active", CARD)])
    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
    style.configure("Vertical.TScrollbar", width=px(10), arrowsize=px(10), relief="flat", background="#bcc7c4", troughcolor=CANVAS,
                    bordercolor=CANVAS, lightcolor="#bcc7c4", darkcolor="#bcc7c4", gripsize=0)
    style.map("Vertical.TScrollbar", background=[("disabled", CANVAS), ("active", "#96a5a1")],
              lightcolor=[("disabled", CANVAS)], darkcolor=[("disabled", CANVAS)])
    style.configure("TProgressbar", background=ACCENT, troughcolor=LINE, bordercolor=LINE,
                    lightcolor=ACCENT, darkcolor=ACCENT, thickness=px(6))
    style.configure("Horizontal.TScale", background=ACCENT, troughcolor=LINE, bordercolor=LINE,
                    lightcolor=ACCENT, darkcolor=ACCENT, sliderthickness=px(16), gripsize=0)
    style.map("Horizontal.TScale", background=[("active", ACCENT_DARK)])
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Head.TLabel", font=("Segoe UI Semibold", 11))
    style.configure("Title.TLabel", font=("Segoe UI Semibold", 17), background=CANVAS)
    style.configure("Sub.TLabel", foreground=MUTED, background=CANVAS)
    def tick(fill, stroke, mark):
        return svg(f'<path d="M1 1H17V17H1Z" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
                   f'<path d="M4.5 9.5L7.5 12.5L13.5 5.5" fill="none" stroke="{mark}" stroke-width="2"/>',
                   24, 18, f"tick-{fill}-{stroke}")
    style.element_create("Tick.mark", "image", tick(CARD, "#8a9693", CARD),
                         ("selected", tick(ACCENT, ACCENT, "#ffffff")), sticky="w")
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nsew", "children": [
        ("Tick.mark", {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
            ("Checkbutton.label", {"sticky": "nsew"})]})]})])
    style.configure("TCheckbutton", background=CARD, padding=(0, px(3)))
    style.map("TCheckbutton", background=[], foreground=[("disabled", FAINT)])
    style.configure("TRadiobutton", background=CARD, indicatorsize=px(14), padding=(0, px(4)),
                    indicatorforeground=ACCENT, indicatorbackground=CARD)
    style.map("TRadiobutton", background=[], indicatorbackground=[("selected", ACCENT)],
              indicatorforeground=[("selected", "#ffffff")])


def wrap(label: ttk.Label) -> ttk.Label:
    """Cho nhãn tự xuống dòng theo bề rộng thật của nó."""
    def fit(event):
        width = max(event.width - 2, 60)
        if str(label.cget("wraplength")) != str(width):
            label.configure(wraplength=width)
    label.bind("<Configure>", fit, add="+")
    return label


class Switch(tk.Checkbutton):
    """Công tắc bật/tắt; dùng được bằng phím Tab và phím cách."""

    def __init__(self, parent, variable, command=None):
        def pill(fill, x):
            return (f'<path d="M12 2H32A10 10 0 0 1 32 22H12A10 10 0 0 1 12 2Z" fill="{fill}"/>'
                    f'<circle cx="{x}" cy="12" r="7" fill="#ffffff"/>')
        super().__init__(parent, variable=variable, command=command, indicatoron=False,
                         image=svg(pill("#a9b5b2", 12), 44, 24, "switch-off"),
                         selectimage=svg(pill(ACCENT, 32), 44, 24, "switch-on"),
                         borderwidth=0, background=CARD, activebackground=CARD, selectcolor=CARD,
                         highlightthickness=px(2), highlightbackground=CARD, highlightcolor=ACCENT,
                         offrelief="flat", relief="flat", overrelief="flat", cursor="hand2")


class Segments(tk.Frame):
    """Nhóm lựa chọn nằm ngang, luôn thấy hết các khả năng."""

    def __init__(self, parent, variable, choices, command=None, back=CARD):
        super().__init__(parent, background=LINE, padx=1, pady=1)
        for column, (value, text) in enumerate(choices):
            tk.Radiobutton(self, text=text, value=value, variable=variable, command=command,
                           indicatoron=False, borderwidth=0, background=back, foreground=INK,
                           activebackground="#f0f4f3", activeforeground=INK, selectcolor=ACCENT_SOFT,
                           font="TkDefaultFont", padx=px(10), pady=px(5), cursor="hand2",
                           offrelief="flat", relief="flat", highlightthickness=px(1),
                           highlightbackground=back, highlightcolor=ACCENT).grid(
                row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 1, 0))
            self.columnconfigure(column, weight=1)


class Card(ttk.Frame):
    """Một việc: tiêu đề, công tắc tuỳ chọn, và phần thân chỉ hiện khi bật."""

    def __init__(self, parent, title, hint="", variable=None, command=None):
        super().__init__(parent, style="Card.TFrame", padding=(px(16), px(12)))
        self.columnconfigure(0, weight=1)
        self.command, self.variable = command, variable
        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        title_label = ttk.Label(head, text=title, style="Head.TLabel")
        title_label.grid(row=0, column=0, sticky="w")
        self.tools = ttk.Frame(head)
        self.tools.grid(row=0, column=1, sticky="e")
        if hint:
            wrap(ttk.Label(head, text=hint, style="Muted.TLabel")).grid(
                row=1, column=0, columnspan=2, sticky="ew")
        self.inside = ttk.Frame(self)
        self.inside.columnconfigure(0, weight=1)
        if variable is not None:
            Switch(self.tools, variable, self.toggle).pack()
            title_label.configure(cursor="hand2")
            title_label.bind("<Button-1>", lambda _e: (variable.set(not variable.get()), self.toggle()))
        self.sync()

    def sync(self):
        if self.variable is None or self.variable.get():
            self.inside.grid(row=1, column=0, sticky="nsew", pady=(px(10), 0))
        else:
            self.inside.grid_remove()

    def toggle(self):
        self.sync()
        if self.command:
            self.command()


class Scroller(ttk.Frame):
    """Vùng cuộn dọc; đặt nội dung vào .body."""

    def __init__(self, parent):
        super().__init__(parent, style="Page.TFrame")
        self.offset = 0
        self.body = ttk.Frame(self, style="Page.TFrame")
        self.body.place(x=0, y=0, relwidth=1)
        self.bar = ttk.Scrollbar(parent, command=self.scroll)
        self.bind("<Configure>", lambda _e: self.move_to(self.offset))
        self.body.bind("<Configure>", lambda _e: self.move_to(self.offset))

    def move_to(self, offset):
        whole, seen = max(self.body.winfo_height(), 1), self.winfo_height()
        offset = int(max(0, min(offset, whole - seen)))
        if offset != self.offset:
            self.offset = offset
            self.body.place_configure(y=-offset)
        self.bar.set(offset / whole, min(1.0, (offset + seen) / whole))

    def scroll(self, action, amount, unit="units"):
        if action == "moveto":
            self.move_to(float(amount) * self.body.winfo_height())
        else:
            self.move_to(self.offset + int(amount) * (px(60) if unit == "units" else self.winfo_height()))

    def wheel(self, delta):
        self.scroll("scroll", -1 if delta > 0 else 1)


class Worker:
    """Một luồng nền duy nhất cho mọi việc PDF (MuPDF không chạy được trên nhiều luồng).

    Yêu cầu xem trước mới thay yêu cầu cũ còn đang chờ, nên giao diện luôn theo kịp.
    """

    def __init__(self, root):
        self.root = root
        self.jobs: queue.PriorityQueue = queue.PriorityQueue()
        self.count = 0
        self.done: queue.Queue = queue.Queue()
        self.latest: dict[str, int] = {}
        self.active = False
        threading.Thread(target=self._loop, daemon=True).start()
        self._poll()

    def submit(self, work, on_done=None, on_error=None, group: str = "") -> None:
        number = 0
        if group:
            number = self.latest[group] = self.latest.get(group, 0) + 1
        self.count += 1
        # Việc có nhóm (xem trước) được làm trước, để không phải chờ các file đang đọc dở
        self.jobs.put((not group, self.count, work, on_done, on_error, group, number))

    def post(self, call, *args) -> None:
        """Gọi một hàm trên luồng giao diện."""
        self.done.put((call, args))

    def _loop(self):
        while True:
            self.active = False
            _rank, _count, work, on_done, on_error, group, number = self.jobs.get()
            self.active = True
            if group and self.latest[group] != number:
                continue
            try:
                value, target = work(), on_done
            except Exception as exc:
                value, target = exc, on_error
            if target:
                self.done.put((self._deliver, (target, value, group, number)))

    def _deliver(self, target, value, group, number):
        if not group or self.latest[group] == number:
            target(value)

    def _poll(self):
        try:
            while True:
                call, args = self.done.get_nowait()
                call(*args)
        except queue.Empty:
            pass
        finally:
            self.root.after(30, self._poll)
