import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ocr  # noqa: E402
import pdf_engine as eng  # noqa: E402
import pdf_tools as tools  # noqa: E402
from preview import Previewer, Request  # noqa: E402
from scan_edit import Patch  # noqa: E402

SAMPLE = Path(__file__).with_name("mau_hop_dong.pdf")
OLD, NEW = "12/HĐ-ABC", "99/QĐ-XYZ"


def make_scan(path, turn=0, rotate=0, hidden="", seal=False, pen=False):
    """Giả lập máy scan: ảnh nhiễu, hơi nghiêng, có thể bị xoay."""
    rng = np.random.default_rng(1)
    with pymupdf.open(SAMPLE) as doc, pymupdf.open() as out:
        for page in doc:
            pix = page.get_pixmap(dpi=200)
            a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3)
            if seal:
                a = a.copy()
                cv2.circle(a, (1100, 1500), 120, (205, 40, 45), 6)
                cv2.putText(a, "DAU", (1050, 1515), 0, 1.5, (205, 40, 45), 4)
            if pen:  # ngày viết tay mực xanh, và bút dạ quang vàng tô lên một dòng chữ in
                a = a.copy()
                for stroke in ([(0, 12), (10, 0), (22, 6), (12, 26), (-4, 42), (20, 36)],
                               [(48, 4), (34, 10), (52, 26), (38, 40), (32, 28), (50, 12), (46, 2)],
                               [(84, -6), (66, 46)], [(94, 10), (104, 0), (98, 42)],
                               [(130, 2), (118, 20), (124, 40), (140, 24), (130, 0)], [(168, -4), (150, 46)],
                               [(178, 12), (190, 0), (198, 12), (174, 42), (204, 34)],
                               [(222, 0), (210, 24), (220, 42), (234, 18), (220, 2)],
                               [(244, 10), (256, 2), (260, 16), (240, 40), (268, 38)],
                               [(294, 0), (278, 26), (288, 42), (298, 30), (280, 28)]):
                    points = np.array([[x * 1.3 + 500, y * 1.3 + 1650] for x, y in stroke], np.int32)
                    cv2.polylines(a, [points], False, (60, 100, 180), 4, cv2.LINE_AA)
                line = page.search_for("có trách nhiệm cung cấp")[0] * (200 / 72)
                spot = a[int(line.y0):int(line.y1), int(line.x0):int(line.x1)]
                spot[:, :, 2] = np.minimum(spot[:, :, 2], 60)
            tilt = cv2.getRotationMatrix2D((pix.w / 2, pix.h / 2), 0.4, 1)
            a = cv2.warpAffine(a, tilt, (pix.w, pix.h), borderValue=(255, 255, 255))
            a = cv2.GaussianBlur(a, (0, 0), 0.6) * 0.9 + 15 + rng.normal(0, 4, a.shape)
            a = np.rot90(np.clip(a, 0, 255).astype(np.uint8), -turn // 90)
            _ok, data = cv2.imencode(".jpg", a[:, :, ::-1], [1, 80])
            w, h = page.rect.width, page.rect.height
            new = out.new_page(width=h if turn % 180 else w, height=w if turn % 180 else h)
            if hidden:
                new.insert_text((80, 60), hidden, render_mode=3)
            new.insert_image(new.rect, stream=data.tobytes())
            new.set_rotation(rotate)
        out.save(path)
    return path


@unittest.skipUnless(ocr.available(), "chưa có dữ liệu OCR")
class ScanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def read(self, path):
        with pymupdf.open(path) as doc:
            return ocr.read_pages(doc, [0])[0]

    def check_replaced(self, source):
        done = eng.process(source, self.dir / "ra", new=NEW, texts=[("Công Ty A", "Bên A")])
        self.assertEqual((done.error, done.old, done.replaced), ("", OLD, 1))
        self.assertGreaterEqual(done.texts[0][2], 14)
        text = self.read(done.output).text
        self.assertIn(NEW, text)
        self.assertNotIn(OLD, text)
        self.assertNotIn("Công Ty A ", text)
        self.assertIn("Công Ty An Bình", text)
        return done

    def test_upright(self):
        source = make_scan(self.dir / "a.pdf", hidden=f"Số {OLD} lớp chữ ẩn")
        before = source.read_bytes()
        done = self.check_replaced(source)
        self.assertEqual(before, source.read_bytes())
        view = Previewer().render(Request(str(source), edited=True, old=OLD, new=NEW))
        self.assertTrue(view.scan and not view.pending and view.changes == 1)
        with pymupdf.open(done.output) as doc:
            self.assertIn(NEW, doc[0].get_text())

    def test_upside_down(self):
        self.check_replaced(make_scan(self.dir / "b.pdf", turn=180))

    def test_sideways_with_page_rotation(self):
        self.check_replaced(make_scan(self.dir / "c.pdf", turn=90, rotate=270))

    def test_patch(self):
        source = make_scan(self.dir / "d.pdf")
        read = self.read(source)
        word = next(w for line in read.lines for w in line if w.text.startswith(OLD))
        box = ((word.x0 - 8) / read.width, (word.base - word.size) / read.height,
               (word.x1 + 8) / read.width, (word.base + 0.3 * word.size) / read.height)
        done = eng.process(source, self.dir / "ra", patches=[Patch(box, "77/QĐ-DEF")])
        self.assertEqual((done.error, done.patched), ("", 1))
        with pymupdf.open(done.output) as doc:
            self.assertEqual(doc[0].get_text().strip(), "77/QĐ-DEF")
        text = self.read(done.output).text
        self.assertIn("77/QĐ-D", text)
        self.assertNotIn(OLD, text)

    def test_patch_cut_short(self):
        """Khung kéo hụt đầu cuối vẫn xoá trọn ký hiệu, chữ mới đúng cỡ."""
        source = make_scan(self.dir / "f.pdf")
        read = self.read(source)
        word = next(w for line in read.lines for w in line if w.text.startswith(OLD))
        box = ((word.x0 + 6) / read.width, (word.base - 0.6 * word.size) / read.height,
               (word.x1 - 0.12 * (word.x1 - word.x0)) / read.width, word.base / read.height)
        done = eng.process(source, self.dir / "ra", patches=[Patch(box, "77/QĐ-DEF", 0)])
        with pymupdf.open(done.output) as doc:
            spans = [s for b in doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
        self.assertEqual([s["text"] for s in spans], ["77/QĐ-DEF"])
        with pymupdf.open(SAMPLE) as doc:
            real = next(s["size"] for b in doc[0].get_text("dict")["blocks"] for l in b.get("lines", [])
                        for s in l["spans"] if OLD in s["text"])
        self.assertAlmostEqual(spans[0]["size"], real, delta=0.08 * real)
        text = self.read(done.output).text
        self.assertIn("77/QĐ-DEF", text)
        self.assertNotIn("ABC. C", text)

    def test_misread_symbol(self):
        """OCR đọc thừa một chữ: vẫn thay nếu nét chữ khớp ký hiệu cũ; khác thật thì chỉ báo."""
        source = make_scan(self.dir / "g.pdf")
        read = self.read(source)
        for line in read.lines:
            for n, w in enumerate(line):
                if w.text.startswith(OLD):
                    line[n] = replace(w, text=w.text.replace("ABC", "AGBC"))
        done = eng.process(source, self.dir / "ra", old=OLD, new=NEW)
        self.assertEqual((done.error, done.replaced), ("", 1))
        near = eng.process(make_scan(self.dir / "h.pdf"), self.dir / "ra", old="12/HĐ-ABXC", new=NEW)
        self.assertEqual(near.replaced, 0)

    def test_word_upside_down(self):
        from docx import Document
        path, _notes = tools.to_word(make_scan(self.dir / "e.pdf", turn=180, seal=True), self.dir)
        document = Document(path)
        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("Công Ty A có trách nhiệm cung cấp đầy đủ hồ sơ", text)
        self.assertIn("ký kết hợp đồng này", text)
        self.assertEqual(document.tables[0].cell(1, 1).text.strip(), "Công Ty B")
        self.assertTrue(any("media/" in r.target_ref for r in document.part.rels.values()), "mất con dấu")

    def test_word_keeps_handwriting_as_picture(self):
        from docx import Document
        path, _notes = tools.to_word(make_scan(self.dir / "p.pdf", pen=True), self.dir)
        document = Document(path)
        text = "\n".join(p.text for p in document.paragraphs)
        self.assertTrue(text.strip().endswith("Người ký: Công Ty A"), text[-80:])  # không ra chữ vô nghĩa
        self.assertIn("Công Ty A có trách nhiệm cung cấp đầy đủ hồ sơ", text)  # dòng tô dạ quang
        self.assertIn("đại diện Công Ty A và", text)  # chữ in màu đỏ
        self.assertIn("ký kết hợp đồng này", text)
        pictures = [r for r in document.part.rels.values() if "media/" in r.target_ref]
        self.assertEqual(len(pictures), 1)


if __name__ == "__main__":
    unittest.main()
