"""Chạy: .venv\\Scripts\\python.exe -m unittest discover tests
Đặt biến môi trường GIU_KET_QUA=<thư mục> để giữ lại các PDF mà xem bằng mắt.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pdf_engine as eng  # noqa: E402
import text_replace as rep  # noqa: E402

FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
OLD, NEW = "QT-01/ABC", "QĐ-2025/XYZ-HN"


def count_in(text, symbol):
    return len(rep.Rule(symbol, "", symbol=True).pattern().findall(eng.normalize(text)))


def put(page, x, y, text, file="times.ttf", size=12, color=(0, 0, 0), align="left", **kw):
    font = pymupdf.Font(fontfile=str(FONTS / file))
    if align == "center":
        x -= font.text_length(text, size) / 2
    tw = pymupdf.TextWriter(page.rect, color=color)
    tw.append((x, y), text, font=font, fontsize=size)
    tw.write_text(page, **kw)


def make_doc(path, pages=3, old=OLD, edit=None):
    doc = pymupdf.open()
    for i in range(pages):
        p = doc.new_page(width=595, height=842)
        for x in (50, 170, 400, 545):
            p.draw_line((x, 40), (x, 90))
        for y in (40, 90):
            p.draw_line((50, y), (545, y))
        p.draw_line((400, 65), (545, 65))
        put(p, 110, 70, "CÔNG TY", "timesbd.ttf", 13, align="center")
        put(p, 285, 70, "QUY TRÌNH KIỂM SOÁT", "timesbd.ttf", 14, align="center")
        put(p, 405, 57, "Ký hiệu:", size=11)
        put(p, 450, 57, old, "timesbd.ttf", 11, (0.8, 0, 0))
        put(p, 472.5, 82, old, "arialbi.ttf", 10, align="center")
        put(p, 60, 130, "Dòng phía trên có dấu: Ỹ Ỷ gjpqy", size=13)
        put(p, 60, 143, f"Theo {old}", size=13)
        put(p, 60, 156, "Dòng phía dưới ĐẶNG ẤP Ồ", size=13)
        put(p, 60, 200, f"Mã khác {old}2 giữ nguyên", size=13)
        put(p, 297, 815, f"Trang {i + 1}", size=10, align="center")
    if edit:
        edit(doc)
    doc.save(path)
    doc.close()


def make_label(path):
    """Nhãn thiết kế trên giấy A4, phần lớn là lề trắng."""
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.draw_rect((200, 400, 380, 424), color=(0.8, 0, 0), width=1.5)
    put(p, 290, 417, "NỘI BỘ - BẢO MẬT", "arialbd.ttf", 13, (0.8, 0, 0), align="center")
    doc.save(path)


def spans(page):
    return [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keep = os.environ.get("GIU_KET_QUA")
        cls.tmp = None if keep else tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.dir = Path(keep or cls.tmp.name)
        cls.dir.mkdir(parents=True, exist_ok=True)
        cls.label = cls.dir / "nhan.pdf"
        make_label(cls.label)

    @classmethod
    def tearDownClass(cls):
        if cls.tmp:
            cls.tmp.cleanup()

    def run_doc(self, name, new=NEW, old="", label=True, make=None, **kw):
        src = self.dir / f"{name}.pdf"
        (make or make_doc)(src, **kw)
        before = src.read_bytes()
        res = eng.process(src, self.dir / "ra", new, old, self.label if label else "")
        self.assertEqual(before, src.read_bytes(), "file gốc bị thay đổi")
        if res.output and res.replaced:
            self.check_position(src, res)
        return res

    def check_position(self, src, res):
        """Chữ mới phải nằm trên đúng đường chân chữ và đúng cỡ của chữ cũ."""
        def marks(path, symbol):
            return [sorted((round(s["origin"][1]), round(s["size"], 1)) for s in spans(page)
                           if count_in(s["text"], eng.squash(symbol)))
                    for page in pymupdf.open(path)]
        self.assertEqual(marks(src, res.old), marks(res.output, res.new))

    def test_replace_and_label(self):
        res = self.run_doc("thuong")
        self.assertEqual((res.error, res.old, res.replaced), ("", OLD, 9))
        doc = pymupdf.open(res.output)
        for i, page in enumerate(doc):
            text = eng.normalize(page.get_text()).replace("\xa0", " ")
            self.assertEqual(count_in(text, OLD), 0)
            self.assertIn(OLD + "2", text)
            for keep in ("Dòng phía trên có dấu: Ỹ Ỷ gjpqy", "Dòng phía dưới ĐẶNG ẤP Ồ",
                         "Ký hiệu:", f"Trang {i + 1}", "NỘI BỘ - BẢO MẬT"):
                self.assertIn(keep, text)
            fresh = [s for s in spans(page) if NEW in s["text"]]
            self.assertEqual(sorted(s["font"].split("+")[-1] for s in fresh),
                             ["Arial-BoldItalicMT", "TimesNewRomanPS-BoldMT", "TimesNewRomanPSMT"])
            red = next(s for s in fresh if "Times" in s["font"] and "Bold" in s["font"])
            self.assertEqual(red["color"] >> 16, 0xCC)
            body = next(s for s in fresh if s["font"].endswith("TimesNewRomanPSMT"))
            self.assertAlmostEqual(body["size"], 13, delta=0.1)
            self.assertAlmostEqual(body["origin"][1], 143, delta=0.1)
            centered = next(s for s in fresh if "Arial" in s["font"])
            self.assertAlmostEqual((centered["bbox"][0] + centered["bbox"][2]) / 2, 472.5, delta=1)
        self.assertFalse([w for w in res.warnings if "Nhãn" in w], res.warnings)

    def _label_in_footer(self, res):
        for page in pymupdf.open(res.output):
            hit = page.search_for("BẢO")
            self.assertEqual(len(hit), 1)
            seen = pymupdf.Rect(hit[0]) * page.rotation_matrix
            self.assertGreater(seen.y0, page.rect.height * 0.93)
            self.assertLess(seen.y1, page.rect.height)
            for b in page.get_text("dict")["blocks"]:
                for l in b.get("lines", []):
                    if "BẢO" in "".join(s["text"] for s in l["spans"]):
                        turn = pymupdf.Matrix(page.rotation_matrix)
                        turn.e = turn.f = 0
                        d = pymupdf.Point(l["dir"]) * turn
                        self.assertAlmostEqual(d.x, 1, delta=0.01, msg="nhãn không xuôi chiều đọc")
    
    def test_rotated_pages(self):
        for angle in (90, 180, 270):
            with self.subTest(angle=angle):
                res = self.run_doc(f"xoay{angle}", edit=lambda d: [p.set_rotation(angle) for p in d])
                self.assertEqual((res.error, res.replaced), ("", 9))
                self._label_in_footer(res)

    def test_cropbox(self):
        res = self.run_doc("cropbox", edit=lambda d: [
            p.set_cropbox(pymupdf.Rect(20, 30, 575, 830)) for p in d])
        self.assertEqual((res.error, res.replaced), ("", 9))
        self._label_in_footer(res)

    def test_vertical_text(self):
        def edit(doc):
            pt = pymupdf.Point(30, 500)
            put(doc[0], 30, 500, OLD, morph=(pt, pymupdf.Matrix(90)))
        res = self.run_doc("chu_doc", edit=edit, pages=1)
        self.assertEqual(res.replaced, 4)
        page = pymupdf.open(res.output)[0]
        lines = [l for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
                 if any(NEW in s["text"] for s in l["spans"]) and abs(l["dir"][0]) < 0.01]
        self.assertEqual(len(lines), 1)
        self.assertAlmostEqual(lines[0]["dir"][1], -1, delta=0.01)
        self.assertAlmostEqual(lines[0]["spans"][0]["origin"][0], 30, delta=0.5)

    def test_decomposed_vietnamese(self):
        res = self.run_doc("to_hop", old="QĐ–05/BẢO", make=lambda p, old=None: make_doc(
            p, old="QĐ–05/BA\u0309O"))
        self.assertEqual((res.error, res.replaced), ("", 9))
        for page in pymupdf.open(res.output):  # chỉ còn dấu của dòng “Mã khác …”
            self.assertEqual(page.get_text().count("\u0309"), 1)

    def test_scan_and_missing(self):
        def scan(path):
            make_doc(self.dir / "tam.pdf", pages=1)
            pix = pymupdf.open(self.dir / "tam.pdf")[0].get_pixmap(dpi=100)
            doc = pymupdf.open()
            doc.new_page(width=595, height=842).insert_image((0, 0, 595, 842), pixmap=pix)
            doc.save(path)
        self.assertIn("scan", self.run_doc("scan", make=scan).error)
        res = self.run_doc("scan_nhan", new="", make=scan)
        self.assertEqual((res.error, res.warnings), ("", []))
        res = self.run_doc("khong_thay", old="ZZ-99")
        self.assertEqual((res.replaced, res.status), (0, "CẦN KIỂM TRA"))

    def test_wrapped_symbol_is_reported(self):
        def edit(doc):
            put(doc[0], 400, 300, "theo QT-01/")
            put(doc[0], 60, 314, "ABC ban hành")
        res = self.run_doc("ngat_dong", edit=edit, pages=1)
        self.assertTrue(any("ngắt dòng" in w for w in res.warnings), res.warnings)

    def test_link_bookmark_metadata(self):
        def edit(doc):
            doc[0].insert_link({"kind": pymupdf.LINK_URI, "uri": "https://example.com",
                                "from": pymupdf.Rect(60, 130, 200, 147)})
            doc.set_toc([[1, f"Quy trình {OLD}", 1]])
            doc.set_metadata({"title": f"{OLD} v1"})
        res = self.run_doc("lien_ket", edit=edit)
        doc = pymupdf.open(res.output)
        self.assertEqual(len(doc[0].get_links()), 1)
        self.assertEqual(doc.get_toc()[0][1], f"Quy trình {NEW}")
        self.assertEqual(doc.metadata["title"], f"{NEW} v1")
        doc.close()

    def test_unknown_font_falls_back(self):
        span = {"font": "ABCDEF+KhongTonTai", "flags": 4}
        doc = pymupdf.open()
        font, exact, label = rep._pick_font(doc, doc.new_page(), span, NEW)
        self.assertFalse(exact)
        self.assertIn("timesnewroman", label)

    def test_embedded_font_not_installed(self):
        """Font chỉ có trong PDF, không cài trên máy: dùng lại chính font nhúng."""
        full = rep._system_fonts
        rep._system_fonts = lambda: {"ps": {}, "family": {}}
        try:
            res = self.run_doc("nhung", label=False)
        finally:
            rep._system_fonts = full
        self.assertEqual((res.error, res.replaced), ("", 9))
        self.assertTrue(all("nhúng" in f for f in res.fonts), res.fonts)

    def test_custom_position(self):
        src = self.dir / "tu_dat.pdf"
        make_doc(src, edit=lambda d: d[1].set_rotation(90))
        o = eng.LabelOptions("custom", width_mm=50, pos=(1.0, 0.5))
        res = eng.process(src, self.dir / "ra", "", "", self.label, o)
        self.assertEqual(res.error, "")
        for page in pymupdf.open(res.output):
            seen = pymupdf.Rect(page.search_for("BẢO")[0]) * page.rotation_matrix
            self.assertAlmostEqual((seen.y0 + seen.y1) / 2, page.rect.height / 2, delta=3)
            self.assertGreater(seen.x0, page.rect.width - 50 * eng.MM)

    def test_parse_pages(self):
        for spec, want in {"": [0, 1, 2, 3, 4, 5], "Tất cả": [0, 1, 2, 3, 4, 5], "2": [1],
                           "1, 3,5-6": [0, 2, 4, 5], "5-": [4, 5], "-2": [0, 1], "4-cuối": [3, 4, 5],
                           "Trang đầu": [0], "1,cuối": [0, 5], "Trang lẻ": [0, 2, 4],
                           "chẵn": [1, 3, 5], "3,3,2": [1, 2], "trang 2": [1], "2–3": [1, 2]}.items():
            self.assertEqual(eng.parse_pages(spec, 6), (want, False), spec)
        self.assertEqual(eng.parse_pages("5-9", 6), ([4, 5], True))
        self.assertEqual(eng.parse_pages("9", 6), ([], True))
        for bad in ("abc", "5-3", "0", "1-2-3", "-", ",", "1 2", "1.5"):
            with self.assertRaises(eng.PdfEditError, msg=bad):
                eng.parse_pages(bad, 6)

    def test_label_on_chosen_pages(self):
        src = self.dir / "chon_trang.pdf"
        make_doc(src, pages=6)

        def run(spec):
            res = eng.process(src, self.dir / "ra", NEW, "", self.label, eng.LabelOptions(pages=spec))
            if res.error:
                return res, None
            with pymupdf.open(res.output) as doc:
                for page in doc:  # ký hiệu vẫn thay ở mọi trang
                    self.assertEqual(count_in(page.get_text(), OLD), 0)
                return res, [i + 1 for i, p in enumerate(doc) if p.search_for("BẢO")]
        res, pages = run("1,3-4,cuối")
        self.assertEqual((pages, res.stamped, res.warnings), ([1, 3, 4, 6], 4, []))
        res, pages = run("5-9")
        self.assertEqual((pages, res.status), ([5, 6], "CẦN KIỂM TRA"))
        self.assertIn("6 trang", run("8")[0].error)

    def replace_text(self, pairs, **kw):
        src = Path(__file__).with_name("mau_hop_dong.pdf")  # xuất từ Microsoft Word
        res = eng.process(src, self.dir / "ra", texts=pairs, **kw)
        self.assertEqual(res.error, "")
        with pymupdf.open(res.output) as doc:
            return res, " ".join(eng.normalize(doc[0].get_text()).split()), rep._read_lines(
                doc[0], rep._read_edges(doc[0]))

    def test_find_and_replace_in_contract(self):
        res, text, lines = self.replace_text([("công ty A", "Bên A"), ("Công Ty B", "Bên B")])
        self.assertEqual(([n for *_, n in res.texts], res.warnings), ([15, 8], []))
        for want in ("HỢP ĐỒNG DỊCH VỤ GIỮA BÊN A VÀ BÊN B", "cung cấp đầy đủ hồ sơ, tài liệu cho Bên B",
                     "Công Ty An Bình và Công Ty ABC không liên quan tới Bên A theo hợp",
                     "(gọi chung là “Bên A”)", "Bên A chịu trách", "12/HĐ-ABC"):
            self.assertIn(want, text)
        self.assertNotRegex(text, r"(?i)công ty [ab]\b")
        ends = {"".join(u["c"] for u in l.units).split()[0]: l.x1 for l in lines}
        for word in ("trong", "quyền", "Người"):  # căn đều và căn phải: giữ nguyên lề phải
            self.assertAlmostEqual(ends[word], ends["Hôm"], delta=1, msg=word)

    def test_replace_longer_swap_and_options(self):
        res, text, lines = self.replace_text([("Công Ty A", "Tổng Công Ty A Việt Nam")])
        self.assertEqual(res.texts[0][2], 15)
        self.assertLess(max(l.x1 for l in lines), 541)  # không vượt lề phải
        _, text, _ = self.replace_text([("Công Ty A", "Công Ty B"), ("Công Ty B", "Công Ty A")])
        self.assertIn("đại diện Công Ty B và Công Ty A cùng", text)
        res, text, _ = self.replace_text([("Công Ty A", "Bên A")], ignore_case=False)
        self.assertEqual(res.texts[0][2], 13)
        self.assertIn("GIỮA CÔNG TY A", text)
        _, text, _ = self.replace_text([("Công Ty A", "Bên A")], keep_upper=False)
        self.assertIn("GIỮA Bên A VÀ", text)
        _, text, _ = self.replace_text([("tạm dừng", "")])
        self.assertIn("quyền công việc cho", text)
        res, _, _ = self.replace_text([("không có đâu", "x")])
        self.assertEqual(res.status, "CẦN KIỂM TRA")

    def test_text_symbol_and_label_together(self):
        src = self.dir / "chung.pdf"
        make_doc(src)
        res = eng.process(src, self.dir / "ra", NEW, "", self.label, texts=[("QUY TRÌNH", "QUY CHẾ")])
        self.assertEqual((res.error, res.replaced, res.texts), ("", 9, [("QUY TRÌNH", "QUY CHẾ", 3)]))

    def test_image_label_and_rerun(self):
        png = self.dir / "nhan.png"
        pymupdf.open(self.label)[0].get_pixmap(dpi=200, alpha=True).save(png)
        src = self.dir / "png.pdf"
        make_doc(src)
        a = eng.process(src, self.dir / "ra", "", "", png)
        b = eng.process(src, self.dir / "ra", "", "", png)
        self.assertEqual((a.error, a.warnings), ("", []))
        self.assertNotEqual(a.output, b.output)
        self.assertTrue(all(len(p.get_images()) >= 1 for p in pymupdf.open(a.output)))


if __name__ == "__main__":
    unittest.main()
