import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gui  # noqa: E402
import pymupdf  # noqa: E402
import ocr  # noqa: E402
from test_scan import make_scan  # noqa: E402


@unittest.skipUnless(ocr.available(), "chưa có dữ liệu OCR")
class MarkAreaTest(unittest.TestCase):
    def test_mark_without_label(self):
        """Khoanh vùng trên trang không dán nhãn từng làm phần mềm báo lỗi."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
                mock.patch.object(gui, "SETTINGS", Path(tmp) / "cai_dat.json"), \
                mock.patch.object(gui.messagebox, "showerror") as failed, \
                mock.patch.object(gui, "AreaDialog") as dialog:
            dialog.return_value.answer = ("Chữ thử", False)
            try:
                app = gui.App()
            except tk.TclError as error:
                if "display" not in str(error):
                    raise
                self.skipTest(str(error))
            try:
                source = make_scan(Path(tmp) / "a.pdf")
                page, pane = app.page, app.preview
                page.use["label"].set(False)
                page.files.add([{"file": str(source)}])
                end = time.time() + 20
                while time.time() < end and not (pane.view and pane.view.scan and not pane.view.pending):
                    app.update()
                    time.sleep(0.02)
                self.assertIsNone(pane.view.label_box)
                page.area_button.invoke()
                app.update()
                for name, x, y in (("<Button-1>", 100, 60), ("<B1-Motion>", 150, 70),
                                   ("<B1-Motion>", 200, 80), ("<ButtonRelease-1>", 200, 80)):
                    pane.canvas.event_generate(name, x=int(x * pane.view.scale + pane.left),
                                               y=int(y * pane.view.scale + pane.top))
                app.update()
                failed.assert_not_called()
                dialog.assert_called_once()
                self.assertIn("Chữ thử", page.area_text.cget("text"))
            finally:
                app.destroy()


class NumberCardTest(unittest.TestCase):
    def test_every_style_and_any_start_page(self):
        """Chọn kiểu số từng báo lỗi; phải thử qua chính ô chọn trên màn hình."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
                mock.patch.object(gui, "SETTINGS", Path(tmp) / "cai_dat.json"), \
                mock.patch.object(gui.messagebox, "showerror") as failed:
            source = Path(tmp) / "a.pdf"
            with pymupdf.open() as doc:
                for _ in range(5):
                    doc.new_page().insert_text((80, 100), "Noi dung")
                doc.save(source)
            try:
                app = gui.App()
            except tk.TclError as error:
                if "display" not in str(error):
                    raise
                self.skipTest(str(error))
            try:
                page, pane = app.page, app.preview

                def settle(until):
                    end = time.time() + 15
                    while time.time() < end and not until():
                        app.update()
                        time.sleep(0.02)
                    self.assertTrue(until())
                for key in page.use:
                    page.use[key].set(key == "number")
                page.files.add([{"file": str(source)}])
                settle(lambda: pane.view and page.files.rows[page.files.current()]["count"] == 5)
                page.number["range"].set("from")
                page.number["start"].set("3")
                settle(lambda: pane.view.page == 2 and pane.view.numbered)  # tự nhảy tới trang có số
                shown = ["1", "1/3", "Trang 1", "Trang 1/3", "- 1 -"]
                for i, text in enumerate(shown):
                    page.style_box.current(i)
                    page.style_box.event_generate("<<ComboboxSelected>>")
                    app.update()
                    r = gui.eng.process(source, tmp, numbers=page.preview_request().numbers)
                    with pymupdf.open(r.output) as doc:
                        self.assertEqual(doc[2].get_text().split("dung")[1].strip(), text)
                        self.assertEqual(doc[1].get_text().strip(), "Noi dung")
                page.number["end"].set("2")
                with self.assertRaises(gui.eng.PdfEditError):
                    page.number_options()
                failed.assert_not_called()
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()
