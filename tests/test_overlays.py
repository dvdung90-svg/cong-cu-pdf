"""Đánh số trang, watermark và tách nền ảnh."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2
import numpy as np
import pymupdf

import overlays as ov
import pdf_engine as eng
from preview import Previewer, Request


def pixels(page, dpi=72):
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3).astype(int)


class Overlays(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def pdf(self, rotations=(0, 0, 0, 0), name="a.pdf", size=(595, 842), scan=False, footer=""):
        path = self.dir / name
        with pymupdf.open() as doc:
            for turn in rotations:
                # Trang có /Rotate: nội dung được đặt sao cho người đọc vẫn thấy khổ `size`
                page = doc.new_page(width=size[turn % 180 != 0], height=size[turn % 180 == 0])
                page.set_rotation(turn)
                if scan:
                    paper = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80))
                    paper.set_rect(paper.irect, (250, 250, 250))
                    page.insert_image(page.rect * page.derotation_matrix, pixmap=paper, keep_proportion=False)
                page.insert_text(pymupdf.Point(80, 100) * page.derotation_matrix, "Noi dung tai lieu",
                                 fontsize=12, rotate=turn)
                if footer:
                    page.insert_text(pymupdf.Point(290, 810) * page.derotation_matrix, footer, rotate=turn)
            doc.save(path)
        return path

    def logo(self, name="Lô gô.jpg", back=(255, 255, 255)):
        image = np.full((300, 500, 3), back, np.uint8)
        cv2.circle(image, (150, 150), 100, (150, 70, 10), -1, cv2.LINE_AA)
        cv2.circle(image, (150, 150), 55, back, -1, cv2.LINE_AA)
        cv2.rectangle(image, (300, 90), (440, 210), (30, 30, 210), -1)
        path = self.dir / name
        cv2.imencode(path.suffix, image)[1].tofile(path)
        return path

    def run_ok(self, source, **options):
        r = eng.process(source, self.dir / "ra", **options)
        self.assertEqual(r.error, "")
        return r, pymupdf.open(r.output)

    def test_numbers_on_rotated_pages(self):
        for align, top in (("left", False), ("center", True), ("right", False)):
            r, doc = self.run_ok(self.pdf((0, 90, 180, 270)),
                                 numbers=ov.PageNumbers("Trang {n}/{t}", align, top))
            with doc:
                self.assertEqual((r.numbered, r.warnings), (4, []))
                for i, page in enumerate(doc):
                    box = page.search_for(f"Trang {i + 1}/4")[0]  # toạ độ trước khi xoay
                    box = box * page.rotation_matrix
                    self.assertGreater(box.width, box.height, "số trang phải nằm ngang khi đọc")
                    middle = (box.x0 + box.x1) / 2
                    self.assertTrue({"left": 50 < box.x0 < 62, "center": abs(middle - 297.5) < 2,
                                     "right": 533 < box.x1 < 545}[align], (align, box))
                    self.assertTrue(box.y1 < 60 if top else 790 < box.y0, (top, box))

    def test_cover_is_skipped(self):
        r, doc = self.run_ok(self.pdf(), numbers=ov.PageNumbers("{n}/{t}", pages="2-", first=1))
        with doc:
            tails = [page.get_text().split("lieu")[1].strip() for page in doc]
        self.assertEqual((tails, r.numbered), (["", "1/3", "2/3", "3/3"], 3))

    def test_middle_range_and_odd_pages(self):
        for pages, first, expected in (("2-3", 1, ["", "1/2", "2/2", ""]), ("3-", 3, ["", "", "3/4", "4/4"]),
                                       ("lẻ", 1, ["1/4", "", "3/4", ""])):
            _r, doc = self.run_ok(self.pdf(), numbers=ov.PageNumbers("{n}/{t}", pages=pages, first=first))
            with doc:
                self.assertEqual([p.get_text().split("lieu")[1].strip() for p in doc], expected)

    def test_warns_about_existing_number_and_label_avoids_new_one(self):
        r, doc = self.run_ok(self.pdf(footer="1"), numbers=ov.PageNumbers())
        doc.close()
        self.assertIn("số trang có thể đè", " ".join(r.warnings))
        # Nhãn tự động phải tránh số trang vừa đánh, cả ở kết quả và ở xem trước
        logo, source = self.logo(), self.pdf(name="b.pdf")
        r, doc = self.run_ok(source, label_path=logo, numbers=ov.PageNumbers())
        with doc:
            self.assertEqual(r.warnings, [])
            number = doc[0].search_for("1")[-1]
        view = Previewer().render(Request(str(source), edited=True, label=str(logo), numbers=ov.PageNumbers()))
        self.assertFalse(pymupdf.Rect(view.label_box).intersects(number))
        self.assertTrue(view.numbered)

    def test_cutout(self):
        for back in ((255, 255, 255), (60, 210, 245), (12, 12, 12)):
            image, _note = ov.remove_background(ov._read(str(self.logo(back=back))))
            alpha = image[:, :, 3]
            for y, x in ((5, 5), (295, 495), (150, 150), (150, 270)):  # cả lỗ giữa vòng tròn
                self.assertEqual(alpha[y, x], 0, (back, y, x))
            self.assertGreater(alpha[150, 370], 210)
            self.assertGreater(alpha[150, 75], 210)
            if back[0] == 255:  # đặt lại lên giấy trắng phải giống ảnh gốc
                a = alpha[:, :, None] / 255
                again = image[:, :, :3] * a + 255 * (1 - a)
                self.assertLess(np.abs(again - ov._read(str(self.logo()))[:, :, :3]).mean(), 1.5)

    def test_transparent_picture_is_kept(self):
        image = np.zeros((100, 100, 4), np.uint8)
        image[20:80, 20:80] = (255, 255, 255, 255)
        done, note = ov.remove_background(image)
        self.assertTrue((done == image).all())
        self.assertEqual(note, "")

    def test_watermark_upright_and_shows_on_scans(self):
        logo = str(self.logo())
        for scan in (False, True):
            r, doc = self.run_ok(self.pdf((0, 90, 180, 270), scan=scan),
                                 watermark=ov.Watermark(image=logo, opacity=0.5, angle=0))
            with doc:
                self.assertEqual(r.marked, 4)
                for page in doc:
                    a = pixels(page)
                    self.assertGreater(a[421, 180, 0], 235)  # lỗ giữa vòng tròn: không còn ô nền
                    ring, box = a[421, 143], a[421, 415]
                    self.assertGreater(ring[2] - ring[0], 40, f"vòng xanh bên trái, xoay {page.rotation}")
                    self.assertGreater(box[0] - box[2], 40, f"ô đỏ bên phải, xoay {page.rotation}")
                    self.assertIn("Noi dung", page.get_text())

    def test_tiled_picture_is_stored_once(self):
        source = self.pdf((0,) * 20)
        r, doc = self.run_ok(source, watermark=ov.Watermark("BẢO MẬT", tile=True, pages="2-"))
        with doc:
            images = {i[0] for page in doc for i in page.get_images()}
            pictures = [x for x in images if doc.xref_get_key(x, "SMask")[0] == "xref"]
            self.assertEqual((len(pictures), r.marked), (1, 19))
            self.assertTrue((pixels(doc[0]) == pixels(pymupdf.open(source)[0])).all())
            self.assertLess(pixels(doc[1])[:120, 300:].min(), 245)
        self.assertLess(Path(r.output).stat().st_size, 400_000)

    def test_preview_matches_output(self):
        source = self.pdf((0, 90))
        numbers, mark = ov.PageNumbers("- {n} -"), ov.Watermark("NỘI BỘ", color="red", opacity=0.3)
        _r, doc = self.run_ok(source, numbers=numbers, watermark=mark)
        with doc:
            for n in (0, 1):
                view = Previewer().render(Request(str(source), n, 595, 842, edited=True,
                                                  numbers=numbers, watermark=mark))
                self.assertTrue(view.numbered and view.marked)
                shown = pymupdf.Pixmap(view.image)
                a = np.frombuffer(shown.samples, np.uint8).reshape(shown.h, shown.w, 3).astype(int)
                self.assertLess(np.abs(a - pixels(doc[n])).max(), 12)

    def test_mistakes_are_explained(self):
        source, bad = self.pdf(), self.dir / "hong.png"
        bad.write_bytes(b"khong phai anh")
        for options, words in (({"watermark": ov.Watermark()}, "Chưa nhập chữ"),
                               ({"watermark": ov.Watermark(image=str(bad))}, "không phải ảnh"),
                               ({"watermark": ov.Watermark(image="khong/co.png")}, "Không tìm thấy"),
                               ({"numbers": ov.PageNumbers(pages="9")}, "không có trang")):
            r = eng.process(source, self.dir / "ra", **options)
            self.assertIn(words, r.error)
            self.assertEqual(r.output, "")


if __name__ == "__main__":
    unittest.main()
