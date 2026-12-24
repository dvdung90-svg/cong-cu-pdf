"""Giao diện chính."""
from __future__ import annotations

import dataclasses
import json
import os
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import ocr
import pdf_engine as eng
import pdf_tools
import ui_kit as ui
from jobs import OUT_NAME, expand, read_list, write_report
from overlays import IMAGE_TYPES, NUMBER_STYLES, PageNumbers, Watermark
from preview import Previewer, Request, View
from scan_edit import Patch
from ui_kit import Card, Scroller, Segments, Worker, px, wrap

SETTINGS = (Path(sys.executable) if getattr(sys, "frozen", False)  # bản .exe: để cạnh file .exe
            else Path(__file__)).with_name("cai_dat.json")
PAGE_CHOICES = ["Tất cả", "Trang đầu", "Trang cuối", "Trang lẻ", "Trang chẵn"]
COLORS = {"good": ui.GOOD, "warn": ui.WARN, "bad": ui.BAD, "busy": ui.ACCENT, "": ui.MUTED}


def short_path(path: str, limit: int = 44) -> str:
    return path if len(path) <= limit else path[:12] + "…" + path[-(limit - 13):]


def open_path(path) -> None:
    try:
        os.startfile(path)
    except OSError as exc:
        messagebox.showerror("Không mở được", str(exc))


# ================================================================ khung xem trước
class PreviewPane(ttk.Frame):
    """Trang PDF bên phải: xem bản gốc hoặc bản sau khi sửa, kéo nhãn trực tiếp."""

    def __init__(self, parent, app):
        super().__init__(parent, style="Page.TFrame", padding=(0, px(14), px(14), px(14)))
        self.app, self.worker = app, app.worker
        self.previewer = Previewer()
        self.source = None  # trang chức năng đang mở
        self.view: View | None = None
        self.page_no, self.zoom = 0, 1.0
        self.timer = None
        self.last_file = ""
        self.hold = None  # thao tác kéo đang diễn ra
        self.marking = False  # đang chờ người dùng khoanh vùng
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        bar = ttk.Frame(self, style="Page.TFrame")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, px(8)))
        bar.columnconfigure(1, weight=1)
        self.mode = tk.StringVar(value="edited")
        self.modes = Segments(bar, self.mode, [("original", "Bản gốc"), ("edited", "Sau khi sửa")],
                              self.refresh_now)
        self.modes.grid(row=0, column=0, sticky="w")
        nav = ttk.Frame(bar, style="Page.TFrame")
        nav.grid(row=0, column=2, sticky="e")
        self.page_text = tk.StringVar()

        def fold(event):  # cửa sổ hẹp: đưa phần chuyển trang xuống dòng dưới
            narrow = self.modes.winfo_ismapped() and event.width < (
                self.modes.winfo_reqwidth() + nav.winfo_reqwidth() + px(8))
            nav.grid(row=int(narrow), column=0 if narrow else 2, columnspan=3 if narrow else 1,
                     sticky="w" if narrow else "e", pady=(px(6) if narrow else 0, 0))
        bar.bind("<Configure>", fold)

        def small(text, command):
            b = ttk.Button(nav, text=text, style="Tiny.TButton", command=command)
            b.pack(side="left", padx=px(2))
            return b
        self.controls = [small("‹", lambda: self.turn(-1))]
        self.page_entry = ttk.Entry(nav, textvariable=self.page_text, width=3, justify="center")
        self.page_entry.pack(side="left", padx=px(2))
        self.page_entry.bind("<Return>", self.jump)
        self.total = ttk.Label(nav, text="/ –", style="Sub.TLabel")
        self.total.pack(side="left", padx=px(4))
        self.controls += [self.page_entry, small("›", lambda: self.turn(1))]
        ttk.Frame(nav, style="Page.TFrame", width=px(6)).pack(side="left")
        self.controls += [small("−", lambda: self.set_zoom(-1)), small("+", lambda: self.set_zoom(1))]

        box = tk.Frame(self, background="#dbe1df")
        box.grid(row=1, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(box, background="#dbe1df", highlightthickness=0, takefocus=True)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.configure(xscrollincrement=px(24), yscrollincrement=px(24))
        self.canvas.bind("<Configure>", lambda _e: self.refresh())
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.canvas.bind(f"<{key}>", lambda _e, dx=dx, dy=dy: self.nudge(dx, dy))
        self.canvas.bind("<Escape>", lambda _e: (self.stop_marking(), self.refresh_now()))
        self.canvas.bind("<Prior>", lambda _e: self.turn(-1))
        self.canvas.bind("<Next>", lambda _e: self.turn(1))
        self.note = wrap(ttk.Label(self, style="Sub.TLabel"))
        self.note.grid(row=2, column=0, sticky="ew", pady=(px(8), 0))
        self.empty()

    # -- tải ảnh
    def attach(self, source):
        self.stop_marking()
        self.source = source
        if source.editable:
            self.modes.grid()
        else:
            self.modes.grid_remove()
        self.refresh_now()

    def refresh(self, _event=None, delay=250):
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(delay, self.refresh_now)

    def refresh_now(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if not self.source or self.hold or self.canvas.winfo_width() < 60:
            return
        request: Request | None = self.source.preview_request()
        if request is None:
            self.last_file = ""
            self.worker.submit(lambda: None, group="preview")  # bỏ yêu cầu còn đang chờ
            self.empty()
            return
        if request.file != self.last_file:
            self.last_file, self.page_no = request.file, self.source.first_page()
        request.page, request.zoom = self.page_no, self.zoom
        request.edited = self.source.editable and self.mode.get() == "edited"
        request.width = max(self.canvas.winfo_width() - px(28), 100)
        request.height = max(self.canvas.winfo_height() - px(28), 100)
        self.request = request
        self.worker.submit(lambda: self.previewer.render(request), self.show, self.fail, "preview")

    def empty(self, text="Chọn một file PDF để xem trước tại đây"):
        self.view = None
        self.canvas.delete("all")
        self.canvas.configure(scrollregion=(0, 0, 0, 0))
        self.canvas.create_text(self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2, text=text,
                                fill=ui.MUTED, font=("Segoe UI", 11), width=px(300), justify="center")
        self.page_text.set("")
        self.total.configure(text="/ –")
        self.note.configure(text="")
        for c in self.controls:
            c.state(["disabled"])

    def fail(self, exc):
        self.empty(str(exc))

    def show(self, view: View):
        self.view, self.page_no = view, view.page
        for c in self.controls:
            c.state(["!disabled"])
        self.page_text.set(str(view.page + 1))
        self.total.configure(text=f"/ {view.count}")
        self.image = tk.PhotoImage(data=view.image)
        cw, ch, m = self.canvas.winfo_width(), self.canvas.winfo_height(), px(14)
        self.left = max(m, (cw - self.image.width()) // 2)
        self.top = max(m, (ch - self.image.height()) // 2)
        self.canvas.delete("all")
        self.canvas.create_rectangle(self.left + 2, self.top + 3, self.left + self.image.width() + 3,
                                     self.top + self.image.height() + 4, fill="#b9c3c0", outline="")
        self.canvas.create_image(self.left, self.top, image=self.image, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, max(cw, self.image.width() + 2 * m),
                                            max(ch, self.image.height() + 2 * m)))
        self.stamp = None
        if view.label_box:
            self.stamp = tk.PhotoImage(data=view.label_image)
            self.draw_label(view.label_box)
        self.source.preview_shown(view)
        self.note.configure(text=self.source.preview_note(view),
                            foreground=ui.WARN if view.notes else ui.MUTED)
        if view.pending:
            self.note.configure(text="Bản scan: đang đọc chữ trên trang này…", foreground=ui.ACCENT)
            again = dataclasses.replace(self.request, wait=True)
            self.worker.submit(lambda: self.previewer.render(again), self.show, self.fail, "preview")
        elif self.marking:
            self.mark_hint()

    # -- khoanh vùng
    def start_marking(self):
        if self.view:
            self.marking = True
            self.canvas.configure(cursor="crosshair")
            self.mark_hint()

    def stop_marking(self):
        self.marking, self.hold = False, None
        self.canvas.delete("mark")
        self.canvas.configure(cursor="")

    def mark_hint(self):
        self.note.configure(text="Kéo chuột thành khung quanh phần chữ cũ trên trang. Bấm Esc để thôi.",
                            foreground=ui.ACCENT)

    # -- nhãn
    def draw_label(self, box, with_image=True):
        x0, y0, x1, y1 = (v * self.view.scale for v in box)
        x0, x1, y0, y1 = x0 + self.left, x1 + self.left, y0 + self.top, y1 + self.top
        self.canvas.delete("label")
        if with_image:
            self.canvas.create_image(x0, y0, image=self.stamp, anchor="nw", tags="label")
        self.canvas.create_rectangle(x0, y0, x1, y1, outline=ui.ACCENT, width=px(1.5),
                                     dash=(4, 3), tags="label")
        k = px(5)
        self.canvas.create_rectangle(x1 - k, y1 - k, x1 + k, y1 + k, fill=ui.ACCENT,
                                     outline="#fff", tags=("label", "grip"))
        self.canvas.tag_bind("label", "<Enter>", lambda _e: self.canvas.configure(cursor="fleur"))
        self.canvas.tag_bind("grip", "<Enter>", lambda _e: self.canvas.configure(cursor="sizing"))
        self.canvas.tag_bind("label", "<Leave>", lambda _e: self.canvas.configure(cursor=""))

    def spot(self, event):
        return ((self.canvas.canvasx(event.x) - self.left) / self.view.scale,
                (self.canvas.canvasy(event.y) - self.top) / self.view.scale)

    def press(self, event):
        self.canvas.focus_set()
        self.canvas.scan_mark(event.x // px(24), event.y // px(24))
        if self.marking and self.view:
            self.hold = ("mark", *self.spot(event))
            return
        if not self.view or not self.view.label_box:
            return
        x, y = self.spot(event)
        x0, y0, x1, y1 = self.view.label_box
        near = px(9) / self.view.scale
        if abs(x - x1) < near and abs(y - y1) < near:
            self.hold = ("size", 0, 0)
        elif x0 <= x <= x1 and y0 <= y <= y1:
            self.hold = ("move", x - x0, y - y0)

    def drag(self, event):
        if not self.view:
            return
        if not self.hold:  # kéo ngoài nhãn: di chuyển trang đang phóng to
            if self.zoom > 1:
                self.canvas.scan_dragto(event.x // px(24), event.y // px(24), gain=1)
            return
        x, y = self.spot(event)
        kind, dx, dy = self.hold
        if kind == "mark":
            s = self.view.scale
            self.canvas.delete("mark")
            self.canvas.create_rectangle(dx * s + self.left, dy * s + self.top, x * s + self.left,
                                         y * s + self.top, outline=ui.BAD, width=px(1.5), tags="mark")
            return
        if not self.view.label_box:  # ảnh xem trước vừa đổi sang trang không dán nhãn
            self.hold = None
            return
        x0, y0, x1, y1 = self.view.label_box
        width, height = self.view.paper
        if kind == "move":
            w, h = x1 - x0, y1 - y0
            x0, y0 = min(max(x - dx, 0), width - w), min(max(y - dy, 0), height - h)
            box = (x0, y0, x0 + w, y0 + h)
        else:
            ratio = self.view.label_ratio
            w = min(max(x - x0, 10 * eng.MM), width - x0, (height - y0) / ratio)
            box = (x0, y0, x0 + w, y0 + w * ratio)
        self.view.label_box = box
        self.draw_label(box, kind == "move")

    def release(self, event):
        if not self.view or (self.hold and self.hold[0] != "mark" and not self.view.label_box):
            self.hold = None
            return
        if self.hold and self.hold[0] == "mark":
            _kind, x0, y0 = self.hold
            x1, y1 = self.spot(event)
            width, height = self.view.paper
            box = (max(min(x0, x1), 0) / width, max(min(y0, y1), 0) / height,
                   min(max(x0, x1), width) / width, min(max(y0, y1), height) / height)
            if abs(x1 - x0) > 4 and abs(y1 - y0) > 4:
                self.stop_marking()
                self.source.area_marked(box, self.view.page)
            self.hold = None
        elif self.hold:
            self.hold = None
            self.commit()

    def nudge(self, dx, dy):
        if self.view and self.view.label_box:
            x0, y0, x1, y1 = self.view.label_box
            step, (width, height) = eng.MM / 2, self.view.paper
            x = min(max(x0 + dx * step, 0), width - (x1 - x0))
            y = min(max(y0 + dy * step, 0), height - (y1 - y0))
            self.view.label_box = (x, y, x + x1 - x0, y + y1 - y0)
            self.draw_label(self.view.label_box)
            self.commit()

    def commit(self):
        x0, y0, x1, y1 = self.view.label_box
        free_x, free_y = self.view.paper[0] - (x1 - x0), self.view.paper[1] - (y1 - y0)
        self.source.label_placed((x0 / free_x if free_x > 0.01 else 0.5,
                                  y0 / free_y if free_y > 0.01 else 0.5), (x1 - x0) / eng.MM)

    # -- trang và phóng to
    def turn(self, step):
        if self.view:
            self.page_no = max(0, min(self.view.count - 1, self.page_no + step))
            self.canvas.yview_moveto(0)
            self.refresh_now()

    def jump(self, _event):
        if self.view and self.page_text.get().strip().isdigit():
            self.page_no = max(0, min(self.view.count - 1, int(self.page_text.get()) - 1))
            self.refresh_now()

    def set_zoom(self, step):
        levels = [1.0, 1.5, 2.0, 3.0]
        self.zoom = levels[max(0, min(len(levels) - 1, levels.index(self.zoom) + step))]
        self.refresh_now()

    def wheel(self, delta):
        if self.view and self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(-3 if delta > 0 else 3, "units")
        else:
            self.turn(-1 if delta > 0 else 1)


# ================================================================ danh sách file
class FileList(Card):
    """Danh sách PDF. Mỗi dòng là một dict; trang chức năng quyết định cột nào hiện ra."""

    def __init__(self, parent, page, columns, ordered=False, csv_import=None):
        super().__init__(parent, "Tài liệu")
        self.page = page
        self.rows: dict[str, dict] = {}
        self.columns = columns
        self.app = page.app

        def tool(text, command):
            b = ttk.Button(self.tools, text=text, style="Tiny.TButton", command=command)
            b.pack(side="left", padx=(px(4), 0))
            page.lockable.append(b)
            return b
        if ordered:
            tool("↑", lambda: self.shift(-1))
            tool("↓", lambda: self.shift(1))
        self.drop_button = tool("Bỏ file", self.drop)
        if csv_import:
            tool("Nhập CSV…", csv_import)
        tool("Thêm thư mục…", self.ask_folder)
        tool("Thêm file…", self.ask_files)

        box = tk.Frame(self.inside, background=ui.LINE, padx=1, pady=1)
        box.grid(row=0, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(box, columns=[c[0] for c in columns], show="headings", height=5,
                                 selectmode="extended")
        for key, title, width, stretch in columns:
            self.tree.heading(key, text=title, anchor="w")
            self.tree.column(key, width=px(width), minwidth=px(50), stretch=stretch, anchor="w")
        for tag, color in COLORS.items():
            if tag:
                self.tree.tag_configure(tag, foreground=color)
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(box, command=self.tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.bind("<Configure>", lambda _e: self.fit_columns())
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        self.tree.bind("<Delete>", lambda _e: self.drop())
        self.tree.bind("<Double-1>", self.open_result)

        self.blank = ttk.Frame(box, padding=px(10))
        inner = ttk.Frame(self.blank)
        inner.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(inner, text="Chưa có tài liệu nào", style="Head.TLabel").pack()
        ttk.Label(inner, text="File gốc luôn được giữ nguyên, kết quả lưu thành file mới.",
                  style="Muted.TLabel").pack(pady=(px(2), px(10)))
        ttk.Button(inner, text="Chọn file PDF…", style="Accent.TButton", command=self.ask_files).pack()

        self.detail = ttk.Frame(self.inside)
        self.detail.grid(row=1, column=0, sticky="ew", pady=(px(8), 0))
        self.detail.columnconfigure(0, weight=1)
        self.detail_text = wrap(ttk.Label(self.detail))
        self.detail_text.grid(row=0, column=0, sticky="ew")
        self.open_button = ttk.Button(self.detail, text="Mở kết quả", style="Tiny.TButton",
                                      command=self.open_result)
        self.update_blank()

    # -- thêm, bớt, sắp xếp
    def ask_files(self):
        self.add([{"file": f} for f in filedialog.askopenfilenames(
            title="Chọn file PDF", filetypes=[("PDF", "*.pdf")])])

    def ask_folder(self):
        if folder := filedialog.askdirectory(title="Chọn thư mục chứa PDF"):
            files = expand([folder])
            if files:
                self.add([{"file": str(f)} for f in files])
            else:
                self.page.say("Thư mục này không có file PDF nào.", "warn")

    def add(self, items):
        known = {r["file"] for r in self.rows.values()}
        first = None
        for item in items:
            path = str(Path(item["file"]))
            if path in known and not self.page.allow_repeat:
                continue
            known.add(path)
            row = {"old": "", "new": "", "label": "", "pages": "", "count": "", "found": [],
                   "state": "Đang đọc…", "note": "", "tag": "", "output": "", "patches": [],
                   **item, "file": path}
            iid = self.tree.insert("", "end")
            self.rows[iid] = row
            first = first or iid
            self.show(iid)
            self.page.inspect(iid, row)
        self.update_blank()
        if first:
            self.tree.selection_set(first)
            self.tree.focus(first)
            self.page.say("")
        self.page.changed()

    def drop(self):
        chosen = self.tree.selection()
        if self.app.working or not chosen:
            return
        spot = self.tree.index(chosen[0])
        for iid in chosen:
            self.tree.delete(iid)
            del self.rows[iid]
        rest = self.tree.get_children()
        if rest:
            self.tree.selection_set(rest[min(spot, len(rest) - 1)])
        self.update_blank()
        self.selected()
        self.page.changed()

    def shift(self, step):
        chosen = self.tree.selection()
        for iid in chosen if step < 0 else reversed(chosen):
            spot = self.tree.index(iid) + step
            if 0 <= spot < len(self.rows) and self.tree.get_children()[spot] not in chosen:
                self.tree.move(iid, "", spot)
        self.page.changed()

    # -- hiển thị
    def fit_columns(self):
        shown = [c for c in self.tree["displaycolumns"] if c != "#all"] or [c[0] for c in self.columns]
        used = sum(int(self.tree.column(c, "width")) for c in shown if c != "name")
        self.tree.column("name", width=max(px(140), self.tree.winfo_width() - used))

    def update_blank(self):
        if self.rows:
            self.blank.place_forget()
        else:
            self.blank.place(x=0, y=0, relwidth=1, relheight=1)
        self.drop_button.state(["!disabled" if self.rows else "disabled"])

    def show(self, iid):
        if iid in self.rows:
            r = dict(self.rows[iid])
            r["name"] = Path(r["file"]).name
            self.tree.item(iid, values=[r[c[0]] for c in self.columns], tags=(r["tag"],))

    def put(self, iid, **values):
        if iid in self.rows:
            self.rows[iid].update(values)
            self.show(iid)
            if self.current() == iid:
                self.show_detail()

    def current(self):
        chosen = self.tree.selection()
        return chosen[0] if chosen else None

    def ordered(self):
        return [(iid, self.rows[iid]) for iid in self.tree.get_children()]

    def selected(self, _event=None):
        self.show_detail()
        self.page.row_selected(self.current())

    def show_detail(self):
        row = self.rows.get(self.current() or "")
        text = row["note"] if row else ""
        self.detail_text.configure(text=text, foreground=COLORS[row["tag"]] if row else ui.MUTED)
        if row and row["output"]:
            self.open_button.grid(row=0, column=1, sticky="ne", padx=(px(8), 0))
        else:
            self.open_button.grid_remove()
        if text or (row and row["output"]):
            self.detail.grid()
        else:
            self.detail.grid_remove()

    def open_result(self, event=None):
        if event is not None and self.tree.identify_region(event.x, event.y) != "cell":
            return
        row = self.rows.get(self.current() or "")
        if row and row["output"]:
            open_path(row["output"])


# ================================================================ trang chức năng
class TaskPage(ttk.Frame):
    title = hint = verb = ""
    folder_name = OUT_NAME
    editable = False  # có bản “Sau khi sửa” để xem trước hay không
    allow_repeat = False
    saves_file = False

    def __init__(self, parent, app):
        super().__init__(parent, style="Page.TFrame")
        self.app = app
        self.lockable: list = []  # bị khoá khi đang xử lý
        self.out = ""  # trống = cạnh file đầu tiên
        self.last_folder = ""
        self.stop = threading.Event()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        head = ttk.Frame(self, style="Page.TFrame", padding=(px(18), px(12), px(18), px(8)))
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text=self.title, style="Title.TLabel").pack(anchor="w")
        wrap(ttk.Label(head, text=self.hint, style="Sub.TLabel")).pack(fill="x")
        middle = ttk.Frame(self, style="Page.TFrame", padding=(px(18), 0, px(4), 0))
        middle.grid(row=1, column=0, sticky="nsew")
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(0, weight=1)
        self.scroller = Scroller(middle)
        self.scroller.grid(row=0, column=0, sticky="nsew")
        self.scroller.bar.grid(row=0, column=1, sticky="ns", padx=(px(4), 0))
        self.scroller.body.columnconfigure(0, weight=1)

        foot = ttk.Frame(self, padding=(px(18), px(10)))
        foot.grid(row=2, column=0, sticky="ew", pady=(px(8), 0))
        foot.columnconfigure(0, weight=1)
        self.message = wrap(ttk.Label(foot))
        self.message.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.message.grid_remove()
        self.progress = ttk.Progressbar(foot)
        self.progress.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(px(4), px(4)))
        self.progress.grid_remove()
        self.where = ttk.Label(foot, style="Muted.TLabel")
        self.where.grid(row=2, column=0, sticky="w", pady=(px(4), px(8)))
        self.lockable.append(ttk.Button(foot, text="Đổi nơi lưu…", style="Tiny.TButton",
                                        command=self.pick_out))
        self.lockable[-1].grid(row=2, column=1, columnspan=2, sticky="e", pady=(px(4), px(8)))
        buttons = ttk.Frame(foot)
        buttons.grid(row=3, column=0, columnspan=3, sticky="ew")
        buttons.columnconfigure(0, weight=1)
        self.go = ttk.Button(buttons, style="Big.Accent.TButton", command=self.go_or_stop)
        self.go.grid(row=0, column=0, sticky="ew")
        self.open_out = ttk.Button(buttons, text="Mở thư mục kết quả", style="Foot.TButton",
                                   command=lambda: open_path(self.last_folder))
        self.build(self.scroller.body)
        self.changed()

    # -- để trang con định nghĩa
    def build(self, body):
        raise NotImplementedError

    def inspect(self, iid, row):
        """Đọc thông tin file mới thêm ở luồng nền."""
        def work():
            with eng.open_pdf(row["file"], permission=0) as doc:
                return len(doc)

        def done(count):
            self.files.put(iid, count=count, state="")
            self.changed()
        self.app.worker.submit(work, done, lambda exc: self.files.put(iid, note=str(exc), tag="bad",
                                                                      state="Lỗi"))

    def row_selected(self, _iid):
        self.app.preview.refresh_now()

    def preview_request(self):
        row = self.files.rows.get(self.files.current() or "")
        return Request(row["file"]) if row else None

    def first_page(self) -> int:
        return 0

    def preview_shown(self, view):
        pass

    def preview_note(self, view) -> str:
        return " ".join(view.notes)

    def summary(self) -> str:
        return ""

    def start(self):
        raise NotImplementedError

    # -- dùng chung
    def stack(self, card):
        card.grid(sticky="ew", pady=(0, px(10)))
        return card

    def say(self, text, tag=""):
        self.message.configure(text=text, foreground=COLORS[tag])
        self.message.grid() if text else self.message.grid_remove()

    def changed(self):
        """Gọi khi danh sách hoặc tuỳ chọn thay đổi."""
        if not hasattr(self, "files"):
            return
        count = len(self.files.rows)
        if not self.app.working:
            self.go.configure(text=self.verb.format(n=count) if count else "Hãy thêm tài liệu trước")
            self.go.state(["!disabled" if count else "disabled"])
        out = self.out_path()
        self.where.configure(text=f"Lưu vào: {short_path(str(out))}" if out else
                             "Kết quả sẽ lưu cạnh file gốc")

    def out_path(self) -> Path | None:
        if self.out:
            return Path(self.out)
        rows = self.files.ordered()
        return Path(rows[0][1]["file"]).parent / self.folder_name if rows else None

    def pick_out(self):
        if p := filedialog.askdirectory(title="Chọn thư mục lưu kết quả"):
            self.out = p
            self.changed()

    def go_or_stop(self):
        if self.app.working:
            self.stop.set()
            self.go.configure(text="Đang dừng sau file này…")
            self.go.state(["disabled"])
            return
        self.focus_set()  # chốt ô đang gõ dở
        try:
            self.start()
        except eng.PdfEditError as exc:
            self.say(str(exc), "bad")

    def begin(self, total):
        self.scroller.move_to(0)  # để thấy tiến độ trong danh sách
        self.stop.clear()
        self.app.set_busy(True)
        self.go.configure(text="Dừng lại")
        self.go.state(["!disabled"])
        self.open_out.grid_remove()
        self.progress.configure(maximum=max(total, 1), value=0)
        self.progress.grid()

    def finish(self, text, tag, folder=None):
        self.app.set_busy(False)
        self.progress.grid_remove()
        self.say(text, tag)
        self.changed()
        if folder and Path(folder).is_dir():
            self.last_folder = str(folder)
            self.open_out.grid(row=0, column=1, padx=(px(8), 0))

    def run_batch(self, work, after=None):
        """work(row) -> (trạng thái, ghi chú, màu, file kết quả) cho từng file, ở luồng nền."""
        rows = [(iid, dict(row)) for iid, row in self.files.ordered()]
        out, post = self.out_path(), self.app.worker.post
        for iid, _row in rows:
            self.files.put(iid, state="Đang chờ", note="", tag="", output="")
        self.begin(len(rows))

        def step(n, iid, name):
            self.files.put(iid, state="Đang xử lý…", tag="busy")
            self.files.tree.see(iid)
            self.progress.configure(value=n)
            self.say(f"Đang xử lý {n + 1}/{len(rows)}: {name}")

        def reading(i, total):
            post(lambda: self.say(f"{self.message.cget('text').split(' (đọc')[0]} (đọc chữ bản scan: "
                                  f"{i}/{total} trang)"))

        def job():
            ocr.on_progress, ocr.should_stop = reading, self.stop.is_set
            try:
                return work_all()
            finally:
                ocr.on_progress = ocr.should_stop = None

        def work_all():
            tally = {"good": 0, "warn": 0, "bad": 0}
            for n, (iid, row) in enumerate(rows):
                if self.stop.is_set():
                    post(lambda i=iid: self.files.put(i, state="Chưa làm"))
                    continue
                post(step, n, iid, Path(row["file"]).name)
                try:
                    state, note, tag, output = work(row, out)
                except Exception as exc:
                    state, note, tag, output = "Lỗi", str(exc) or type(exc).__name__, "bad", ""
                if tag == "bad" and self.stop.is_set():  # dừng khi đang đọc dở bản scan
                    post(lambda i=iid: self.files.put(i, state="Chưa làm", tag="", note=""))
                    continue
                tally[tag] += 1
                post(lambda i=iid, v=dict(state=state, note=note, tag=tag, output=output):
                     self.files.put(i, **v))
            if after:
                after(out)
            return tally

        def done(tally):
            parts = [text.format(n) for key, text in (("good", "{} file xong"), ("warn", "{} file cần kiểm tra"),
                                                      ("bad", "{} file lỗi")) if (n := tally[key])]
            text = ", ".join(parts) or "Chưa xử lý file nào"
            if tally["warn"] or tally["bad"]:
                text += ". Bấm vào từng file để xem lý do."
            if self.stop.is_set() and sum(tally.values()) < len(rows):
                text = f"Đã dừng. {text}, còn {len(rows) - sum(tally.values())} file chưa làm."
            tag = "bad" if tally["bad"] else "warn" if tally["warn"] else "good"
            self.finish(text, tag, out)
        self.app.worker.submit(job, done, lambda exc: self.finish(f"Lỗi: {exc}", "bad", out))


# ---------------------------------------------------------------- sửa tài liệu
class EditPage(TaskPage):
    title = "Sửa tài liệu"
    hint = "Bật những việc cần làm. Có thể làm nhiều việc cùng lúc trên nhiều file."
    verb = "Xử lý {n} file"
    editable = True

    def build(self, body):
        s = self.app.settings
        self.label = tk.StringVar(value=s.get("label", ""))
        self.use = {k: tk.BooleanVar(value=s.get(f"use_{k}", d))
                    for k, d in (("symbol", True), ("text", False), ("label", True), ("number", False), ("water", False))}
        self.files = self.stack(FileList(body, self, [
            ("name", "Tên file", 170, True), ("old", "Ký hiệu cũ", 110, False),
            ("new", "Ký hiệu mới", 110, False), ("state", "Kết quả", 95, False)],
            csv_import=self.import_csv))
        self.build_symbol(self.stack(Card(body, "Thay ký hiệu", "Ký hiệu cũ được tự nhận diện, hãy kiểm "
                                          "tra lại. Font, cỡ và màu chữ giữ như bản gốc.",
                                          self.use["symbol"], self.touch)))
        self.build_text(self.stack(Card(body, "Tìm và thay chữ", "Ví dụ: Công Ty A thành Bên A. Áp dụng "
                                        "cho mọi file.", self.use["text"], self.touch)))
        self.build_label(self.stack(Card(body, "Đóng nhãn", "Nhãn nội bộ, bảo mật… Áp dụng cho mọi file.",
                                         self.use["label"], self.touch)))
        self.build_number(self.stack(Card(body, "Đánh số trang", "Nhãn đặt “Tự động” sẽ tránh số trang. "
                                          "Áp dụng cho mọi file.", self.use["number"], self.touch)))
        self.build_water(self.stack(Card(body, "Watermark", "Chữ hoặc ảnh mờ in chìm trên trang. "
                                         "Áp dụng cho mọi file.", self.use["water"], self.touch)))
        self.ready = True
        self.load_row(None)
        self.show_columns()

    def build_symbol(self, card):
        f = card.inside
        self.old, self.new = tk.StringVar(), tk.StringVar()
        f.columnconfigure((0, 1), weight=1, uniform="half")
        self.symbol_for = ttk.Label(f, style="Muted.TLabel")
        self.symbol_for.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, px(6)))
        ttk.Label(f, text="Ký hiệu cũ").grid(row=1, column=0, sticky="w")
        ttk.Label(f, text="Ký hiệu mới").grid(row=1, column=1, sticky="w", padx=(px(10), 0))
        self.old_box = ttk.Combobox(f, textvariable=self.old)
        self.old_box.grid(row=2, column=0, sticky="ew")
        self.new_box = ttk.Entry(f, textvariable=self.new)
        self.new_box.grid(row=2, column=1, sticky="ew", padx=(px(10), 0))
        self.new_box.bind("<Return>", self.next_file)
        foot = ttk.Frame(f)
        foot.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(px(8), 0))
        ttk.Label(foot, text="Enter để sang file kế tiếp", style="Muted.TLabel").pack(side="left")
        self.same_button = ttk.Button(foot, text="Dùng ký hiệu mới này cho mọi file",
                                      style="Tiny.TButton", command=self.same_for_all)
        self.same_button.pack(side="right")
        area = ttk.Frame(f)
        area.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(px(10), 0))
        area.columnconfigure(0, weight=1)
        self.area_text = wrap(ttk.Label(area, style="Muted.TLabel"))
        self.area_text.grid(row=0, column=0, sticky="ew", padx=(0, px(8)))
        self.area_clear = ttk.Button(area, text="Bỏ vùng", style="Tiny.TButton", command=self.clear_areas)
        self.area_clear.grid(row=0, column=1, padx=(0, px(4)))
        self.area_button = ttk.Button(area, text="Khoanh vùng…", style="Tiny.TButton", command=self.mark_area)
        self.area_button.grid(row=0, column=2)
        self.loading = False
        self.old.trace_add("write", lambda *_: self.store_row("old", self.old))
        self.new.trace_add("write", lambda *_: self.store_row("new", self.new))

    def build_text(self, card):
        f, s = card.inside, self.app.settings
        self.pair_box = ttk.Frame(f)
        self.pair_box.grid(row=0, column=0, sticky="ew")
        self.pair_box.columnconfigure((0, 2), weight=1, uniform="pair")
        ttk.Label(self.pair_box, text="Tìm").grid(row=0, column=0, sticky="w")
        ttk.Label(self.pair_box, text="Thay bằng").grid(row=0, column=2, sticky="w")
        self.pairs: list[dict] = []
        for find, put in s.get("pairs", []) or [("", "")]:
            self.add_pair(find, put)
        ttk.Button(f, text="+ Thêm cặp", style="Tiny.TButton",
                   command=lambda: self.add_pair(focus=True)).grid(row=1, column=0, sticky="w", pady=px(8))
        self.ignore_case = tk.BooleanVar(value=s.get("ignore_case", True))
        self.keep_upper = tk.BooleanVar(value=s.get("keep_upper", True))
        ttk.Checkbutton(f, text="Không phân biệt chữ hoa, chữ thường", variable=self.ignore_case,
                        command=self.touch).grid(row=2, column=0, sticky="w")
        ttk.Checkbutton(f, text="Chỗ viết HOA toàn bộ thì chữ mới cũng viết HOA", variable=self.keep_upper,
                        command=self.touch).grid(row=3, column=0, sticky="w")

    def build_label(self, card):
        f, s = card.inside, self.app.settings
        pick = ttk.Frame(f)
        pick.grid(row=0, column=0, sticky="ew")
        pick.columnconfigure(0, weight=1)
        self.label_name = ttk.Label(pick)
        self.label_name.grid(row=0, column=0, sticky="ew")
        self.label_button = ttk.Button(pick, command=self.pick_label)
        self.label_button.grid(row=0, column=1, sticky="e")
        self.lockable.append(self.label_button)

        self.label_more = more = ttk.Frame(f)
        more.grid(row=1, column=0, sticky="ew", pady=(px(10), 0))
        more.columnconfigure(1, weight=1)

        def field(row, text):
            ttk.Label(more, text=text).grid(row=row, column=0, sticky="w", padx=(0, px(12)), pady=px(5))
            box = ttk.Frame(more)
            box.grid(row=row, column=1, sticky="ew", pady=px(5))
            box.columnconfigure(0, weight=1)
            return box
        self.align = tk.StringVar(value=s.get("align", "auto"))
        self.pos = tuple(s.get("pos", (0.5, 0.98)))
        Segments(field(0, "Vị trí"), self.align, [("auto", "Tự động"), ("left", "Trái"), ("center", "Giữa"),
                                                  ("right", "Phải"), ("custom", "Tự đặt")],
                 self.touch).grid(sticky="ew")
        self.align_hint = wrap(ttk.Label(field(1, ""), style="Muted.TLabel"))
        self.align_hint.grid(sticky="ew")
        box = field(2, "Bề rộng")
        self.width_mm = s.get("width_mm")  # None = tự tính
        self.slider = ttk.Scale(box, from_=10, to=200, command=self.slide)
        self.slider.grid(row=0, column=0, sticky="ew")
        self.width_text = ttk.Label(box, width=8, anchor="e")
        self.width_text.grid(row=0, column=1)
        self.auto_width = ttk.Button(box, text="Tự tính", style="Tiny.TButton", command=self.reset_width)
        self.auto_width.grid(row=0, column=2, padx=(px(6), 0))
        self.shown_width = None
        self.which = tk.StringVar(value=s.get("pages", PAGE_CHOICES[0]))
        box = field(3, "Dán vào trang")
        ttk.Combobox(box, textvariable=self.which, values=PAGE_CHOICES).grid(sticky="ew")
        self.which_hint = wrap(ttk.Label(box, style="Muted.TLabel"))
        self.which_hint.grid(sticky="ew", pady=(px(3), 0))
        box = field(4, "Riêng file này")
        self.own_pages = tk.StringVar()
        self.own_entry = ttk.Entry(box, textvariable=self.own_pages)
        self.own_entry.grid(sticky="ew")
        ttk.Label(box, text="Để trống nếu file đang chọn dùng lựa chọn chung ở trên.",
                  style="Muted.TLabel").grid(sticky="w", pady=(px(3), 0))
        box = field(5, "Cách đáy (mm)")
        self.bottom = tk.StringVar(value=s.get("bottom", "6"))
        self.bottom_entry = ttk.Entry(box, textvariable=self.bottom, width=8)
        self.bottom_entry.grid(sticky="w")
        self.own_pages.trace_add("write", lambda *_: self.store_row("pages", self.own_pages))
        for var in (self.which, self.bottom):
            var.trace_add("write", lambda *_: self.touch())
        self.show_label()

    def fields(self, parent, saved, defaults):
        """Bảng các dòng “tên: ô nhập”. Trả về (các biến theo tên, hàm tạo một dòng)."""
        parent.columnconfigure(1, weight=1)
        values = {}
        for key, default in defaults.items():
            kind = {bool: tk.BooleanVar, float: tk.DoubleVar}.get(type(default), tk.StringVar)
            value = saved.get(key, default) if isinstance(saved, dict) else default
            values[key] = kind(value=value if isinstance(value, type(default)) else default)
            values[key].trace_add("write", lambda *_: self.touch())

        def field(row, text):
            name = ttk.Label(parent, text=text)
            name.grid(row=row, column=0, sticky="w", padx=(0, px(12)), pady=px(5))
            box = ttk.Frame(parent)
            box.grid(row=row, column=1, sticky="ew", pady=px(5))
            box.columnconfigure(0, weight=1)
            box.name = name
            return box
        return values, field

    # -- số trang
    def build_number(self, card):
        f = card.inside
        saved = self.app.settings.get("number")
        if isinstance(saved, dict) and "range" not in saved and saved.get("pages", PAGE_CHOICES[0]) != PAGE_CHOICES[0]:
            saved = {**saved, "range": "pick"}  # lựa chọn lưu từ bản 1.1.0
        v, field = self.fields(f, saved, {
            "style": NUMBER_STYLES[0], "align": "center", "edge": "bottom", "first": "1", "size": "12",
            "margin": "10", "range": "all", "start": "2", "end": "", "pages": PAGE_CHOICES[0]})
        self.number = v
        if v["style"].get() not in NUMBER_STYLES:
            v["style"].set(NUMBER_STYLES[0])
        samples = [s.replace("{n}", "1").replace("{t}", "9") for s in NUMBER_STYLES]
        self.style_box = ttk.Combobox(field(0, "Kiểu số"), values=samples, state="readonly")
        self.style_box.grid(sticky="ew")
        self.style_box.current(NUMBER_STYLES.index(v["style"].get()))
        self.style_box.bind("<<ComboboxSelected>>",
                            lambda _e: v["style"].set(NUMBER_STYLES[self.style_box.current()]))
        Segments(field(1, "Vị trí"), v["edge"], [("top", "Đầu trang"), ("bottom", "Chân trang")],
                 self.touch).grid(sticky="ew")
        Segments(field(2, ""), v["align"], [("left", "Trái"), ("center", "Giữa"), ("right", "Phải")],
                 self.touch).grid(sticky="ew")
        Segments(field(3, "Đánh số ở"), v["range"], [("all", "Mọi trang"), ("from", "Từ trang…"),
                                                     ("pick", "Tự chọn")], self.touch).grid(sticky="ew")
        span = field(4, "Từ trang")
        span.columnconfigure(0, weight=0)
        ttk.Entry(span, textvariable=v["start"], width=6).grid(row=0, column=0)
        ttk.Label(span, text="đến trang").grid(row=0, column=1, padx=px(8))
        ttk.Entry(span, textvariable=v["end"], width=6).grid(row=0, column=2)
        ttk.Label(span, text="Để trống ô “đến trang” nếu đánh tới hết.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(px(3), 0))
        pick = field(5, "Các trang")
        ttk.Combobox(pick, textvariable=v["pages"], values=PAGE_CHOICES[1:]).grid(sticky="ew")
        ttk.Label(pick, text="Chọn sẵn hoặc tự nhập, ví dụ: 1,3,5-8", style="Muted.TLabel").grid(
            sticky="w", pady=(px(3), 0))
        self.number_rows = {"from": span, "pick": pick}
        box = field(6, "Bắt đầu từ số")
        ttk.Entry(box, textvariable=v["first"], width=8).grid(sticky="w")
        self.number_hint = wrap(ttk.Label(box, style="Muted.TLabel"))
        self.number_hint.grid(sticky="ew", pady=(px(3), 0))
        for row, key, text in ((7, "size", "Cỡ chữ"), (8, "margin", "Cách mép (mm)")):
            ttk.Entry(field(row, text), textvariable=v[key], width=8).grid(sticky="w")
        for key in ("range", "start", "end", "pages"):
            v[key].trace_add("write", lambda *_: self.show_first_numbered())
        self.show_number()

    def show_number(self):
        for name, box in self.number_rows.items():
            for w in (box, box.name):
                w.grid() if self.number["range"].get() == name else w.grid_remove()
        try:
            o = self.number_options()
            first = eng.parse_pages(o.pages, 100000)[0][0] + 1
            self.number_hint.configure(foreground=ui.MUTED, text=f"Trang {first} của file ghi số {o.first}, "
                                       "các trang sau tăng dần.")
        except (eng.PdfEditError, IndexError) as exc:
            self.number_hint.configure(foreground=ui.BAD, text=str(exc) or "Chưa chọn trang.")

    def numbered_pages(self) -> list[int]:
        """Các trang sẽ được đánh số của file đang chọn; trống nếu tắt hoặc đang nhập dở."""
        row = self.files.rows.get(self.files.current() or "")
        try:
            if row and row["count"] and self.use["number"].get():
                return eng.parse_pages(self.number_options().pages, row["count"])[0]
        except eng.PdfEditError:
            pass
        return []

    def show_first_numbered(self):
        """Đổi khoảng trang: đưa xem trước tới trang có số, để thấy ngay kết quả."""
        pages = self.numbered_pages()
        if self.ready and pages and self.app.preview.page_no not in pages:
            self.app.preview.page_no = pages[0]

    def number_options(self) -> PageNumbers:
        v = {k: var.get().strip() for k, var in self.number.items()}

        def amount(key, name, low, high, kind=float):
            try:
                value = kind(v[key].replace(",", "."))
                if low <= value <= high:
                    return value
            except ValueError:
                pass
            raise eng.PdfEditError(f"Đánh số trang: “{name}” phải là số từ {low} tới {high}.")
        pages = {"all": "", "pick": v["pages"]}.get(v["range"])
        if pages is None:
            start = amount("start", "Từ trang", 1, 99999, int)
            end = amount("end", "đến trang", 1, 99999, int) if v["end"] else ""
            if end and end < start:
                raise eng.PdfEditError(f"Đánh số trang: “đến trang” ({end}) phải từ {start} trở lên.")
            pages = f"{start}-{end}"
        eng.parse_pages(pages, 1)
        return PageNumbers(v["style"], v["align"], v["edge"] == "top", amount("first", "Bắt đầu từ số", 0, 99999, int),
                           amount("size", "Cỡ chữ", 5, 72), amount("margin", "Cách mép", 0, 200), pages=pages)

    # -- watermark
    def build_water(self, card):
        f = card.inside
        v, field = self.fields(f, self.app.settings.get("water"), {
            "kind": "text", "text": "TÀI LIỆU NỘI BỘ", "image": "", "cutout": True, "color": "gray",
            "opacity": 15.0, "size": 60.0, "angle": "45", "tile": "one", "pages": PAGE_CHOICES[0]})
        self.water = v
        Segments(field(0, "Loại"), v["kind"], [("text", "Chữ"), ("image", "Ảnh, logo")], self.touch).grid(sticky="ew")
        words = field(1, "Nội dung")
        ttk.Entry(words, textvariable=v["text"]).grid(sticky="ew")
        color = field(2, "Màu chữ")
        Segments(color, v["color"], [("gray", "Xám"), ("red", "Đỏ"), ("blue", "Xanh")], self.touch).grid(sticky="ew")
        pick = field(3, "Ảnh")
        self.water_name = ttk.Label(pick)
        self.water_name.grid(row=0, column=0, sticky="ew")
        self.water_button = ttk.Button(pick, command=self.pick_water)
        self.water_button.grid(row=0, column=1, sticky="e")
        self.lockable.append(self.water_button)
        ttk.Checkbutton(pick, text="Tự tách nền ảnh", variable=v["cutout"]).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        self.water_rows = {"text": (words, color), "image": (pick,)}
        self.water_shown = {}
        for row, key, text, low, high in ((4, "opacity", "Độ đậm", 5, 60), (5, "size", "Bề rộng", 15, 100)):
            box = field(row, text)
            ttk.Scale(box, from_=low, to=high, variable=v[key]).grid(row=0, column=0, sticky="ew")
            self.water_shown[key] = ttk.Label(box, width=6, anchor="e")
            self.water_shown[key].grid(row=0, column=1)
        Segments(field(6, "Hướng"), v["angle"], [("0", "Ngang"), ("45", "Chéo")], self.touch).grid(sticky="ew")
        Segments(field(7, "Kiểu dán"), v["tile"], [("one", "Giữa trang"), ("tile", "Lặp kín trang")],
                 self.touch).grid(sticky="ew")
        ttk.Combobox(field(8, "Dán vào trang"), textvariable=v["pages"], values=PAGE_CHOICES).grid(sticky="ew")
        self.show_water()

    def pick_water(self):
        types = " ".join("*" + t for t in IMAGE_TYPES)
        if p := filedialog.askopenfilename(title="Chọn ảnh watermark", filetypes=[("Ảnh, logo", types)]):
            self.water["image"].set(p)

    def show_water(self):
        kind, path = self.water["kind"].get(), self.water["image"].get()
        for name, boxes in self.water_rows.items():
            for box in boxes:
                for w in (box, box.name):
                    w.grid() if name == kind else w.grid_remove()
        missing = path and not Path(path).is_file()
        self.water_name.configure(text="Không tìm thấy ảnh đã chọn" if missing else Path(path).name if path else
                                  "Chưa chọn ảnh (PNG, JPG, SVG…)",
                                  foreground=ui.BAD if missing else ui.INK if path else ui.MUTED)
        self.water_button.configure(text="Đổi ảnh…" if path else "Chọn ảnh…",
                                    style="TButton" if path else "Accent.TButton")
        for key, label in self.water_shown.items():
            label.configure(text=f"{self.water[key].get():.0f}%")

    def water_options(self) -> Watermark:
        v = {k: var.get() for k, var in self.water.items()}
        picture = v["kind"] == "image"
        if picture and not v["image"]:
            raise eng.PdfEditError("“Watermark” đang bật nhưng chưa chọn ảnh. Hãy chọn ảnh, hoặc tắt mục này.")
        if not picture and not v["text"].strip():
            raise eng.PdfEditError("“Watermark” đang bật nhưng chưa nhập chữ. Hãy nhập, hoặc tắt mục này.")
        eng.parse_pages(v["pages"], 1)
        return Watermark("" if picture else v["text"].strip(), v["image"] if picture else "", v["cutout"], v["color"],
                         round(v["opacity"]) / 100, round(v["size"]) / 100, float(v["angle"]), v["tile"] == "tile",
                         v["pages"].strip())

    # -- ký hiệu của file đang chọn
    def inspect(self, iid, row):
        def work():
            with eng.open_pdf(row["file"], permission=0) as doc:
                scan = eng._is_scan(doc)
                try:
                    return len(doc), eng.detect_symbols(doc), scan, ""
                except eng.PdfEditError as exc:  # thiếu dữ liệu OCR: vẫn đóng được nhãn
                    return len(doc), [], scan, str(exc)

        def done(value):
            count, found, scan, trouble = value
            names = [name for name, _score in found]
            sure = len(found) == 1 or found and found[0][1] - found[1][1] >= 5
            note = (trouble if trouble else
                    "Bản scan: ký hiệu được đọc từ ảnh, hãy kiểm tra lại." if scan and sure else
                    "Bản scan: không đọc ra ký hiệu cũ, hãy nhập hoặc khoanh vùng cần thay."
                    if scan and not found else
                    "Không tự nhận ra ký hiệu cũ, hãy nhập nếu cần thay." if not found else
                    "" if sure else "Có nhiều ký hiệu, hãy chọn đúng ký hiệu cũ trong danh sách.")
            if row["label"]:
                note = f"{note} Dùng nhãn riêng: {Path(row['label']).name}.".strip()
            old = self.files.rows.get(iid, {}).get("old") or (names[0] if names else "")
            self.files.put(iid, count=count, found=names, old=old, note=note, tag="", state="", scan=scan)
            if self.files.current() == iid:
                self.load_row(iid)
                if not (self.use["label"].get() and self.label.get()):
                    self.show_first_numbered()  # giờ mới biết file có bao nhiêu trang
                self.app.preview.refresh_now()
        self.app.worker.submit(work, done, lambda exc: self.files.put(
            iid, note=str(exc), tag="bad", state="Lỗi"))

    def row_selected(self, iid):
        self.load_row(iid)
        super().row_selected(iid)

    def load_row(self, iid):
        row = self.files.rows.get(iid or "")
        self.loading = True
        self.old.set(row["old"] if row else "")
        self.new.set(row["new"] if row else "")
        self.own_pages.set(row["pages"] if row else "")
        self.old_box.configure(values=row["found"] if row else [])
        self.loading = False
        self.symbol_for.configure(text=f"Cho file: {Path(row['file']).name}" if row else
                                  "Hãy chọn một file trong danh sách")
        self.show_areas()
        for w in (self.old_box, self.new_box, self.own_entry):
            w.state(["!disabled" if row else "disabled"])
        self.same_button.state(["!disabled" if len(self.files.rows) > 1 else "disabled"])

    def store_row(self, key, var):
        iid = self.files.current()
        if not self.loading and iid:
            self.files.put(iid, **{key: var.get().strip()})
            self.touch()

    # -- vùng tự khoanh trên bản scan
    def show_areas(self):
        row = self.files.rows.get(self.files.current() or "")
        areas = row["patches"] if row else []
        self.area_text.configure(text="" if not row else f"Đã khoanh {len(areas)} vùng: " + ", ".join(
            f"“{p.text or 'xoá'}” ({'mọi trang' if p.page is None else f'trang {p.page + 1}'})" for p in areas)
            if areas else "Bản scan đọc không ra? Khoanh vùng chữ cũ rồi gõ chữ mới.")
        self.area_button.state(["!disabled" if row else "disabled"])
        self.area_clear.grid() if areas else self.area_clear.grid_remove()

    def mark_area(self):
        view = self.app.preview.view
        if not view:
            return
        if not view.scan:
            self.say("Trang này có chữ thật, không phải bản scan: hãy dùng ô ký hiệu hoặc “Tìm và thay chữ”.", "warn")
            return
        self.app.preview.start_marking()

    def area_marked(self, box, page):
        iid = self.files.current()
        if iid and (answer := AreaDialog(self, self.new.get().strip(), page).answer):
            text, everywhere = answer
            areas = self.files.rows[iid]["patches"] + [Patch(box, text, None if everywhere else page)]
            self.files.put(iid, patches=areas)
            self.show_areas()
        self.app.preview.mode.set("edited")
        self.touch(delay=1)

    def clear_areas(self):
        if iid := self.files.current():
            self.files.put(iid, patches=[])
            self.show_areas()
            self.touch(delay=1)

    def next_file(self, _event=None):
        items = self.files.tree.get_children()
        if (iid := self.files.current()) and self.files.tree.index(iid) + 1 < len(items):
            following = items[self.files.tree.index(iid) + 1]
            self.files.tree.selection_set(following)
            self.files.tree.see(following)
            self.after_idle(lambda: (self.new_box.focus_set(), self.new_box.select_range(0, "end")))

    def same_for_all(self):
        for iid in self.files.rows:
            self.files.put(iid, new=self.new.get().strip())
        self.say(f"Đã điền “{self.new.get().strip()}” cho {len(self.files.rows)} file.", "good")

    def import_csv(self):
        if path := filedialog.askopenfilename(title="Chọn danh sách CSV", filetypes=[("CSV", "*.csv")]):
            try:
                self.files.add(read_list(path))
            except eng.PdfEditError as exc:
                self.say(str(exc), "bad")

    # -- các cặp tìm/thay
    def add_pair(self, find="", put="", focus=False):
        pair = {"find": tk.StringVar(value=find), "put": tk.StringVar(value=put)}
        row = self.pair_box.grid_size()[1]
        a = ttk.Entry(self.pair_box, textvariable=pair["find"])
        arrow = ttk.Label(self.pair_box, text="→", style="Muted.TLabel")
        b = ttk.Entry(self.pair_box, textvariable=pair["put"])
        x = ttk.Button(self.pair_box, text="✕", style="Tiny.TButton", command=lambda: self.drop_pair(pair))
        for column, w in enumerate((a, arrow, b, x)):
            w.grid(row=row, column=column, sticky="ew", pady=px(3), padx=(0 if column == 0 else px(6), 0))
        pair["widgets"] = (a, arrow, b, x)
        self.pairs.append(pair)
        for var in (pair["find"], pair["put"]):
            var.trace_add("write", lambda *_: self.touch())
        if focus:
            a.focus_set()

    def drop_pair(self, pair):
        for w in pair["widgets"]:
            w.destroy()
        self.pairs.remove(pair)
        if not self.pairs:
            self.add_pair()
        self.touch()

    def text_pairs(self, strict=False):
        pairs = [(p["find"].get().strip(), p["put"].get().strip()) for p in self.pairs]
        if strict and any(put and not find for find, put in pairs):
            raise eng.PdfEditError("Có dòng “Thay bằng” chưa nhập nội dung cần tìm.")
        return [p for p in pairs if p[0]]

    # -- nhãn
    def pick_label(self):
        types = " ".join("*" + t for t in eng.LABEL_TYPES)
        if p := filedialog.askopenfilename(title="Chọn file nhãn", filetypes=[("Nhãn (PDF, PNG, JPG, SVG)", types)]):
            self.label.set(p)
            self.shown_width = None
            self.show_label()
            self.touch()

    def show_label(self):
        path = self.label.get()
        missing = path and not Path(path).is_file()
        self.label_name.configure(
            text="Không tìm thấy file nhãn đã chọn" if missing else
            Path(path).name if path else "Chưa chọn nhãn (PDF, PNG, JPG hoặc SVG)",
            foreground=ui.BAD if missing else ui.INK if path else ui.MUTED)
        self.label_button.configure(text="Đổi nhãn…" if path else "Chọn nhãn…",
                                    style="TButton" if path else "Accent.TButton")
        if path:
            self.label_more.grid()
        else:
            self.label_more.grid_remove()
        self.align_hint.configure(text={
            "auto": "Tự tìm chỗ trống ở chân trang, tránh số trang. Kéo nhãn trên trang để tự đặt.",
            "custom": "Kéo nhãn trên trang xem trước. Kéo ô vuông ở góc nhãn để đổi cỡ."}.get(
                self.align.get(), "Đặt ở chân trang. Kéo nhãn trên trang để tự đặt."))
        self.bottom_entry.state(["disabled" if self.align.get() == "custom" else "!disabled"])
        width = self.width_mm or self.shown_width
        self.width_text.configure(text=f"{width:.0f} mm" if width else "–")
        self.auto_width.state(["!disabled" if self.width_mm else "disabled"])
        try:
            eng.parse_pages(self.which.get(), 1)
            self.which_hint.configure(text="Chọn sẵn hoặc tự nhập, ví dụ: 1,3,5-8", foreground=ui.MUTED)
        except eng.PdfEditError as exc:
            self.which_hint.configure(text=str(exc), foreground=ui.BAD)

    def slide(self, value):
        if not self.setting_slider:
            self.width_mm = round(float(value))
            self.touch()

    setting_slider = False

    def reset_width(self):
        self.width_mm = None
        self.touch()

    def label_placed(self, pos, width_mm):
        self.pos = pos
        self.align.set("custom")
        if self.width_mm or abs(width_mm - (self.shown_width or 0)) > 0.2:
            self.width_mm = width_mm
        elif self.shown_width:
            self.width_mm = self.shown_width
        self.touch(delay=60)

    def label_options(self, row=None) -> eng.LabelOptions:
        try:
            bottom = float(self.bottom.get().replace(",", ".") or 6)
            if not 0 <= bottom <= 1000:
                raise ValueError
        except ValueError:
            raise eng.PdfEditError("“Cách đáy” phải là số milimét từ 0 trở lên.") from None
        return eng.LabelOptions(self.align.get(), self.width_mm, None, bottom, pos=self.pos,
                                pages=(row or {}).get("pages") or self.which.get())

    # -- xem trước
    ready = False  # đang dựng màn hình thì chưa phản ứng với thay đổi

    def touch(self, delay=250):
        if not self.ready:
            return
        self.show_label()
        self.show_number()
        self.show_water()
        self.show_columns()
        self.changed()
        self.app.preview.refresh(delay=delay)

    def show_columns(self):
        shown = ("name", "old", "new", "state") if self.use["symbol"].get() else ("name", "state")
        if tuple(self.files.tree["displaycolumns"]) != shown:
            self.files.tree.configure(displaycolumns=shown)
            self.files.fit_columns()

    def first_page(self):
        row = self.files.rows.get(self.files.current() or "")
        try:
            if row and row["count"] and self.use["label"].get() and self.label.get():
                pages, _ = eng.parse_pages(row["pages"] or self.which.get(), row["count"])
                return pages[0] if pages else 0
        except eng.PdfEditError:
            pass
        return next(iter(self.numbered_pages()), 0)

    def preview_request(self):
        row = self.files.rows.get(self.files.current() or "")
        if not row:
            return None
        r = Request(row["file"], ignore_case=self.ignore_case.get(), keep_upper=self.keep_upper.get())
        if self.use["symbol"].get():
            r.old, r.new, r.patches = row["old"], row["new"], list(row["patches"])
        if self.use["text"].get():
            # Cặp đang gõ dở (chưa có chữ thay) thì chưa áp dụng, tránh trông như bị xoá chữ
            r.texts = [p for p in self.text_pairs() if p[1]]
        if self.use["label"].get():
            try:
                r.label, r.options = row["label"] or self.label.get(), self.label_options(row)
                eng.parse_pages(r.options.pages, 1)
            except eng.PdfEditError:
                r.label = ""
        for key, name, options in (("number", "numbers", self.number_options), ("water", "watermark", self.water_options)):
            if self.use[key].get():
                try:
                    setattr(r, name, options())
                except eng.PdfEditError:
                    pass  # đang nhập dở; bấm Xử lý mới báo
        return r

    def preview_shown(self, view):
        if view.label_box:
            self.shown_width = (view.label_box[2] - view.label_box[0]) / eng.MM
            self.setting_slider = True
            self.slider.configure(to=max(20, view.paper[0] / eng.MM))
            self.slider.set(self.shown_width)
            self.setting_slider = False
            self.show_label()

    def preview_note(self, view):
        if self.app.preview.mode.get() == "original":
            return "Đang xem bản gốc." + (" Trang này là bản scan." if view.scan else "")
        parts = []
        if self.use["symbol"].get() or self.use["text"].get():
            parts.append(f"Trang này thay {view.changes} chỗ." if view.changes else
                         "Trang này không có chỗ nào cần thay.")
        if self.use["label"].get() and self.label.get():
            parts.append("Kéo nhãn để đổi chỗ, phím mũi tên để nhích 0,5 mm." if view.label_box
                         else "Trang này không dán nhãn.")
        if self.use["number"].get() and not view.numbered:
            pages = self.numbered_pages()
            parts.append("Trang này không đánh số." + (f" Số bắt đầu ở trang {pages[0] + 1}." if pages else ""))
        if self.use["water"].get() and not view.marked:
            parts.append("Trang này không có watermark.")
        return " ".join(view.notes + parts)

    # -- chạy
    def accept_missing(self, missing, total) -> bool:
        """Có file thiếu ký hiệu (ví dụ bản scan): hỏi có chạy tiếp mà không thay ký hiệu của chúng không."""
        iid, row = missing[0]
        names = "\n".join("• " + Path(r["file"]).name for _iid, r in missing[:8])
        if len(missing) > 8:
            names += f"\n… và {len(missing) - 8} file nữa"
        if len(missing) < total and messagebox.askyesno(
                "Thiếu ký hiệu", f"{len(missing)} file chưa có đủ ký hiệu cũ và mới:\n\n{names}\n\n"
                "Tiếp tục, và không thay ký hiệu trong những file này?", parent=self):
            return True
        self.files.tree.selection_set(iid)
        self.files.tree.see(iid)
        self.scroller.move_to(0)
        (self.new_box if row["old"] else self.old_box).focus_set()
        self.say(f"Hãy nhập ký hiệu {'mới' if row['old'] else 'cũ'} cho “{Path(row['file']).name}”, "
                 "hoặc tắt mục “Thay ký hiệu”.", "bad")
        return False

    def start(self):
        rows = [row for _iid, row in self.files.ordered()]
        symbol, label_on = self.use["symbol"].get(), self.use["label"].get()
        texts = self.text_pairs(strict=True) if self.use["text"].get() else []
        if self.use["text"].get() and not texts:
            raise eng.PdfEditError("“Tìm và thay chữ” đang bật nhưng chưa nhập chữ cần tìm. "
                                   "Hãy nhập, hoặc tắt mục này.")
        numbers = self.number_options() if self.use["number"].get() else None
        water = self.water_options() if self.use["water"].get() else None
        if water and water.image and not Path(water.image).is_file():
            raise eng.PdfEditError("Không tìm thấy ảnh watermark đã chọn, hãy chọn lại.")
        if not (symbol or texts or label_on or numbers or water):
            raise eng.PdfEditError("Hãy bật ít nhất một việc cần làm.")
        if any(row["state"] == "Đang đọc…" for row in rows) and symbol:
            raise eng.PdfEditError("Đang đọc ký hiệu trong các file vừa thêm, hãy đợi vài giây.")
        if symbol:
            missing = [(iid, row) for iid, row in self.files.ordered()
                       if not (row["new"] and row["old"]) and not row["patches"]]
            if missing and not self.accept_missing(missing, len(rows)):
                return
        if label_on and any(not (r["label"] or self.label.get()) for r in rows):
            raise eng.PdfEditError("“Đóng nhãn” đang bật nhưng chưa chọn file nhãn. "
                                   "Hãy chọn nhãn, hoặc tắt mục này.")
        options = {}
        for row in rows:
            options[row["file"]] = self.label_options(row)
            if label_on:
                eng.parse_pages(options[row["file"]].pages, 1)
        erased = [find for find, put in texts if not put]
        if erased and not messagebox.askyesno(
                "Xoá chữ?", "Ô “Thay bằng” đang trống, nên những chữ sau sẽ bị xoá khỏi tài liệu:\n\n"
                + "\n".join(erased) + "\n\nTiếp tục?", parent=self):
            return
        common, case, upper = self.label.get(), self.ignore_case.get(), self.keep_upper.get()
        results = []
        self.app.save_settings()

        def work(row, out):
            swap = symbol and row["new"] and row["old"]
            r = eng.process(row["file"], out, row["new"] if swap else "", row["old"] if swap else "",
                            (row["label"] or common) if label_on else "", options[row["file"]], "",
                            texts, case, upper, row["patches"] if symbol else (), numbers, water)
            results.append(r)
            if r.error:
                return "Lỗi", r.error, "bad", ""
            did = ([f"thay ký hiệu {r.replaced} chỗ"] * bool(swap)
                   + [f"sửa {r.patched} vùng tự khoanh"] * bool(r.patched)
                   + [f"“{a}” {n} chỗ" for a, _b, n in r.texts]
                   + [f"dán nhãn {r.stamped}/{r.pages} trang"] * bool(r.stamped)
                   + [f"đánh số {r.numbered}/{r.pages} trang"] * bool(r.numbered)
                   + [f"dán watermark {r.marked}/{r.pages} trang"] * bool(r.marked))
            note = "Đã " + ", ".join(did) + "."
            if r.warnings:
                return "Cần kiểm tra", note + "\n• " + "\n• ".join(r.warnings), "warn", r.output
            return "Đã xong", note, "good", r.output
        self.run_batch(work, lambda out: write_report(out, results) if results else None)

    def settings(self):
        return {"label": self.label.get(), "align": self.align.get(), "pos": list(self.pos),
                "width_mm": self.width_mm, "pages": self.which.get(), "bottom": self.bottom.get(),
                "pairs": self.text_pairs(), "ignore_case": self.ignore_case.get(),
                "keep_upper": self.keep_upper.get(), **{f"use_{k}": v.get() for k, v in self.use.items()},
                "number": {k: v.get() for k, v in self.number.items()},
                "water": {k: v.get() for k, v in self.water.items()}}


class AreaDialog(tk.Toplevel):
    """Hỏi chữ mới cho vùng vừa khoanh. answer = (chữ, áp dụng mọi trang) hoặc None."""

    def __init__(self, parent, text, page):
        super().__init__(parent, background=ui.CARD)
        self.title("Chữ mới cho vùng đã khoanh")
        self.answer = None
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        f = ttk.Frame(self, padding=px(18))
        f.pack()
        ttk.Label(f, text="Chữ mới").grid(row=0, column=0, sticky="w")
        self.value = tk.StringVar(value=text)
        entry = ttk.Entry(f, textvariable=self.value, width=42)
        entry.grid(row=1, column=0, sticky="ew", pady=(px(4), px(2)))
        ttk.Label(f, text="Font, cỡ, màu lấy theo chữ cũ. Để trống nếu chỉ muốn xoá.",
                  style="Muted.TLabel").grid(row=2, column=0, sticky="w")
        self.every = tk.BooleanVar(value=True)
        ttk.Radiobutton(f, text="Áp dụng cho mọi trang, cùng vị trí này", value=True,
                        variable=self.every).grid(row=3, column=0, sticky="w", pady=(px(10), 0))
        ttk.Radiobutton(f, text=f"Chỉ trang {page + 1}", value=False, variable=self.every).grid(
            row=4, column=0, sticky="w")
        row = ttk.Frame(f)
        row.grid(row=5, column=0, sticky="e", pady=(px(14), 0))
        ttk.Button(row, text="Bỏ qua", command=self.destroy).pack(side="left", padx=px(8))
        ttk.Button(row, text="Thay chữ", style="Accent.TButton", command=self.accept).pack(side="left")
        self.bind("<Return>", lambda _e: self.accept())
        self.bind("<Escape>", lambda _e: self.destroy())
        top = parent.winfo_toplevel()
        self.geometry(f"+{top.winfo_rootx() + top.winfo_width() // 3}+{top.winfo_rooty() + top.winfo_height() // 3}")
        entry.focus_set()
        entry.select_range(0, "end")
        self.grab_set()
        self.wait_window()

    def accept(self):
        self.answer = (self.value.get().strip(), self.every.get())
        self.destroy()


# ---------------------------------------------------------------- tách
class SplitPage(TaskPage):
    title = "Tách file"
    hint = "Chia một PDF thành nhiều file, hoặc lấy ra vài trang."
    verb = "Tách {n} file"
    folder_name = "DA_TACH"

    def build(self, body):
        self.files = self.stack(FileList(body, self, [
            ("name", "Tên file", 260, True), ("count", "Số trang", 75, False), ("state", "Kết quả", 110, False)]))
        f = self.stack(Card(body, "Cách tách")).inside
        self.how = tk.StringVar(value="each")
        self.values = {"every": tk.StringVar(value="5"), "ranges": tk.StringVar(), "pick": tk.StringVar()}
        for row, (mode, before, after) in enumerate((
                ("each", "Mỗi trang thành một file", ""), ("every", "Cứ mỗi", "trang thành một file"),
                ("ranges", "Chia theo khoảng", "ví dụ 1-3,4-6,7-"),
                ("pick", "Chỉ lấy các trang", "ví dụ 1,3,5-8"))):
            line = ttk.Frame(f)
            line.grid(row=row, column=0, sticky="ew", pady=px(2))
            ttk.Radiobutton(line, text=before, value=mode, variable=self.how,
                            command=self.changed).pack(side="left")
            if mode in self.values:
                e = ttk.Entry(line, textvariable=self.values[mode], width=5 if mode == "every" else 18)
                e.pack(side="left", padx=px(8))
                e.bind("<FocusIn>", lambda _e, m=mode: (self.how.set(m), self.changed()))
                self.values[mode].trace_add("write", lambda *_: self.changed())
                ttk.Label(line, text=after, style="Muted.TLabel" if mode != "every" else "TLabel").pack(side="left")
        self.plan = wrap(ttk.Label(f))
        self.plan.grid(row=9, column=0, sticky="ew", pady=(px(8), 0))

    def value(self):
        return self.values[self.how.get()].get() if self.how.get() in self.values else ""

    def row_selected(self, iid):
        super().row_selected(iid)
        self.changed()

    def changed(self):
        super().changed()
        if not hasattr(self, "plan"):
            return
        row = self.files.rows.get(self.files.current() or "")
        text, color = "", ui.ACCENT
        if row and row["count"]:
            try:
                groups, notes = pdf_tools.split_plan(row["count"], self.how.get(), self.value())
                shown = ", ".join(pdf_tools._name(g, 1).replace("_", "+") for g in groups[:6])
                text = (f"{Path(row['file']).name} ({row['count']} trang) sẽ thành {len(groups)} file: "
                        f"trang {shown}{'…' if len(groups) > 6 else ''}")
                if notes:
                    text, color = text + ". " + notes[0], ui.WARN
            except eng.PdfEditError as exc:
                text, color = str(exc), ui.WARN if self.value() else ui.MUTED
        self.plan.configure(text=text, foreground=color)

    def start(self):
        mode, value = self.how.get(), self.value()
        if mode != "each":
            if not value.strip() or mode == "every":
                pdf_tools.split_plan(1, mode, value)
            else:
                eng.parse_pages(value, 1)

        def work(row, out):
            files, notes = pdf_tools.split(row["file"], out, mode, value)
            note = "\n• ".join([f"Đã tạo {len(files)} file."] + notes)
            return ("Cần kiểm tra" if notes else f"{len(files)} file", note, "warn" if notes else "good",
                    files[0] if len(files) == 1 else str(out))
        self.run_batch(work)


# ---------------------------------------------------------------- gộp
class MergePage(TaskPage):
    title = "Gộp file"
    hint = "Ghép nhiều PDF thành một theo thứ tự trong danh sách. Dùng ↑ ↓ để đổi thứ tự."
    verb = "Gộp {n} file thành một"
    allow_repeat = True

    def build(self, body):
        self.files = self.stack(FileList(body, self, [
            ("name", "Tên file", 230, True), ("count", "Số trang", 75, False), ("pages", "Trang cần lấy", 120, False)],
            ordered=True))
        f = self.stack(Card(body, "Tuỳ chọn")).inside
        self.pages_for = ttk.Label(f)
        self.pages_for.grid(row=0, column=0, sticky="w")
        self.pages = tk.StringVar()
        self.pages_entry = ttk.Entry(f, textvariable=self.pages)
        self.pages_entry.grid(row=1, column=0, sticky="ew", pady=px(4))
        ttk.Label(f, text="Để trống là lấy hết. Ví dụ: 1,3,5-8", style="Muted.TLabel").grid(row=2, column=0, sticky="w")
        self.bookmarks = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="Tạo mục lục theo tên từng file", variable=self.bookmarks).grid(
            row=3, column=0, sticky="w", pady=(px(8), 0))
        self.plan = wrap(ttk.Label(f, foreground=ui.ACCENT))
        self.plan.grid(row=4, column=0, sticky="ew", pady=(px(8), 0))
        self.loading = False
        self.pages.trace_add("write", self.store)
        self.row_loaded(None)

    def store(self, *_):
        if not self.loading and (iid := self.files.current()):
            self.files.put(iid, pages=self.pages.get().strip())
            self.changed()

    def row_loaded(self, iid):
        row = self.files.rows.get(iid or "")
        self.loading = True
        self.pages.set(row["pages"] if row else "")
        self.loading = False
        self.pages_for.configure(text=f"Trang cần lấy của {Path(row['file']).name}" if row else "Trang cần lấy")
        self.pages_entry.state(["!disabled" if row else "disabled"])

    def row_selected(self, iid):
        self.row_loaded(iid)
        super().row_selected(iid)

    def out_path(self):
        if self.out:
            return Path(self.out)
        rows = self.files.ordered()
        return Path(rows[0][1]["file"]).parent / "DA_GOP.pdf" if rows else None

    def pick_out(self):
        # Kết quả không bao giờ ghi đè file có sẵn nên không cần hỏi thay thế
        if p := filedialog.asksaveasfilename(title="Lưu file gộp", defaultextension=".pdf",
                                             confirmoverwrite=False, filetypes=[("PDF", "*.pdf")]):
            self.out = p
            self.changed()

    def changed(self):
        super().changed()
        if not hasattr(self, "plan"):
            return
        text, color = "", ui.ACCENT
        try:
            total = sum(len(eng.parse_pages(r["pages"], r["count"])[0])
                        for r in self.files.rows.values() if r["count"])
            if total:
                text = f"File gộp sẽ có {total} trang."
        except eng.PdfEditError as exc:
            text, color = str(exc), ui.WARN
        self.plan.configure(text=text, foreground=color)

    def start(self):
        items = [(r["file"], r["pages"]) for _iid, r in self.files.ordered()]
        for _file, pages in items:
            eng.parse_pages(pages, 1)
        out, marks = self.out_path(), self.bookmarks.get()
        self.begin(1)
        self.go.state(["disabled"])
        self.go.configure(text="Đang gộp…")
        self.say("Đang gộp…")

        def done(value):
            path, count, notes = value
            self.finish("\n• ".join([f"Đã gộp thành {Path(path).name}, {count} trang."] + notes),
                        "warn" if notes else "good", Path(path).parent)
        self.app.worker.submit(lambda: pdf_tools.merge(items, out, marks), done,
                               lambda exc: self.finish(str(exc), "bad"))


# ---------------------------------------------------------------- sang Word
class WordPage(TaskPage):
    title = "Chuyển sang Word"
    hint = "Tạo file .docx sửa được từ PDF."
    verb = "Chuyển {n} file sang Word"
    folder_name = "DA_CHUYEN_WORD"

    def build(self, body):
        self.files = self.stack(FileList(body, self, [
            ("name", "Tên file", 260, True), ("count", "Số trang", 75, False), ("state", "Kết quả", 110, False)]))
        f = self.stack(Card(body, "Trang cần chuyển")).inside
        self.pages = tk.StringVar(value=PAGE_CHOICES[0])
        ttk.Combobox(f, textvariable=self.pages, values=PAGE_CHOICES).grid(sticky="ew")
        ttk.Label(f, text="Chọn sẵn hoặc tự nhập, ví dụ: 1,3,5-8", style="Muted.TLabel").grid(
            sticky="w", pady=(px(3), 0))
        self.read_scans = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="Bản scan: đọc ảnh thành chữ sửa được (OCR)", variable=self.read_scans).grid(
            sticky="w", pady=(px(8), 0))
        f = self.stack(Card(body, "Nên biết trước")).inside
        wrap(ttk.Label(f, style="Muted.TLabel", text="Bố cục có thể lệch so với PDF, nhất là bảng phức tạp hoặc "
                       "nhiều cột. Bản scan được đọc ngay trên máy này, mỗi trang mất vài "
                       "giây; trang bị ngược được tự xoay thẳng. Hãy đọc soát lại chữ, số và tên riêng.")).grid(sticky="ew")

    def start(self):
        pages, read = self.pages.get(), self.read_scans.get()
        eng.parse_pages(pages, 1)

        def work(row, out):
            path, notes = pdf_tools.to_word(row["file"], out, pages, read_scans=read)
            return ("Cần kiểm tra" if notes else "Đã xong", "\n• ".join([f"Đã tạo {Path(path).name}."] + notes),
                    "warn" if notes else "good", path)
        self.run_batch(work)


# ================================================================ cửa sổ chính
class App(tk.Tk):
    PAGES = [("edit", "Sửa tài liệu", EditPage), ("split", "Tách file", SplitPage),
             ("merge", "Gộp file", MergePage), ("word", "Chuyển sang Word", WordPage)]

    def __init__(self):
        super().__init__()
        self.withdraw()
        ui.setup(self)
        self.title("Công cụ PDF")
        self.working = False
        self.settings = self.load_settings()
        self.worker = Worker(self)
        self.columnconfigure(2, weight=1)
        self.rowconfigure(0, weight=1)
        side = tk.Frame(self, background=ui.SIDE)
        side.grid(row=0, column=0, sticky="ns")
        tk.Label(side, text="Công cụ PDF", background=ui.SIDE, foreground="#ffffff",
                 font=("Segoe UI Semibold", 13)).pack(anchor="w", padx=px(16), pady=(px(16), px(18)))
        self.preview = PreviewPane(self, self)
        self.preview.grid(row=0, column=2, sticky="nsew")
        self.pages, self.tabs = {}, {}
        holder = ttk.Frame(self, style="Page.TFrame", width=px(570))
        holder.grid(row=0, column=1, sticky="ns")
        holder.grid_propagate(False)
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        for key, text, kind in self.PAGES:
            self.pages[key] = kind(holder, self)
            self.pages[key].grid(row=0, column=0, sticky="nsew")
            self.pages[key].grid_remove()
            b = tk.Button(side, text="  " + text, image=ui.icon(key, ui.SIDE_TEXT), compound="left", anchor="w",
                          command=lambda k=key: self.open_page(k), borderwidth=0, relief="flat",
                          background=ui.SIDE, foreground=ui.SIDE_TEXT, activebackground=ui.SIDE_HOVER,
                          activeforeground="#ffffff", disabledforeground="#6f918a", font=("Segoe UI", 10),
                          padx=px(14), pady=px(9), width=px(170), cursor="hand2", highlightthickness=px(1),
                          highlightbackground=ui.SIDE, highlightcolor="#8fc4b8")
            b.pack(fill="x", padx=px(8), pady=px(1))
            self.tabs[key] = b
        self.open_page("edit")
        self.bind_all("<MouseWheel>", self.on_wheel)
        self.preview.canvas.bind("<Control-MouseWheel>", lambda e: (
            self.preview.set_zoom(1 if e.delta > 0 else -1), "break")[1])
        self.bind("<Control-o>", lambda _e: None if self.working else self.page.files.ask_files())
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        w = min(px(1320), int(self.winfo_screenwidth() * 0.94))
        h = min(px(860), int(self.winfo_screenheight() * 0.88))
        self.geometry(f"{w}x{h}+{(self.winfo_screenwidth() - w) // 2}+{max(0, (self.winfo_screenheight() - h) // 3)}")
        self.minsize(min(px(1100), w), min(px(600), h))
        self.deiconify()

    def open_page(self, key):
        if self.working:
            return
        for name, page in self.pages.items():
            on = name == key
            page.grid() if on else page.grid_remove()
            self.tabs[name].configure(background=ui.SIDE_ON if on else ui.SIDE,
                                      foreground="#ffffff" if on else ui.SIDE_TEXT)
        self.page = self.pages[key]
        self.preview.attach(self.page)

    def set_busy(self, busy):
        self.working = busy
        for page in self.pages.values():
            for w in page.lockable:
                w.state(["disabled" if busy else "!disabled"])
            if not busy:
                page.files.update_blank()
        for key, b in self.tabs.items():
            b.configure(state="disabled" if busy and self.pages[key] is not self.page else "normal")

    def on_wheel(self, event):
        w = self.winfo_containing(event.x_root, event.y_root)
        if w is None or isinstance(w, str):
            return
        while w is not None:
            if isinstance(w, ttk.Treeview) and w.yview() != (0.0, 1.0):
                return  # bảng tự cuộn
            if w is self.preview.canvas:
                return self.preview.wheel(event.delta)
            if isinstance(w, Scroller):
                return w.wheel(event.delta)
            w = w.master

    # -- ghi nhớ thiết lập
    @staticmethod
    def load_settings() -> dict:
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
            dataclasses.replace(eng.LabelOptions(), pos=tuple(map(float, data.get("pos", (0.5, 1)))))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def save_settings(self):
        try:
            SETTINGS.write_text(json.dumps(self.pages["edit"].settings(), ensure_ascii=False, indent=1),
                                encoding="utf-8")
        except OSError:
            pass  # thư mục chỉ đọc: vẫn dùng được, chỉ không nhớ thiết lập

    def on_close(self):
        if self.working and not messagebox.askyesno("Đang xử lý", "Vẫn còn file đang xử lý. Thoát ngay?"):
            return
        self.save_settings()
        self.destroy()

    showing_error = False

    def report_callback_exception(self, kind, value, trace):
        """Chạy bằng pythonw không có màn hình dòng lệnh, nên phải hiện lỗi ra hộp thoại."""
        if self.showing_error:  # lỗi khi rê chuột lặp lại liên tục: chỉ hiện một hộp thoại
            return
        self.showing_error = True
        try:
            messagebox.showerror("Lỗi phần mềm", "".join(
                traceback.format_exception(kind, value, trace))[-1500:])
        finally:
            self.showing_error = False


def main():
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # chữ nét trên màn hình phóng to
        except (AttributeError, OSError):
            pass
    App().mainloop()
