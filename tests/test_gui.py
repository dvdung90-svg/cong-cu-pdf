import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gui  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
