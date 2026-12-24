"""Mục lục khi chuyển sang Word: PDF thường và bản scan."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf

import ocr
import pdf_tools as tools
import toc_word
from scan_edit import _font_for

ITEMS = [("CHƯƠNG I: QUY ĐỊNH CHUNG", 1, 0), ("Điều 1. Phạm vi áp dụng", 1, 1), ("Điều 2. Đối tượng áp dụng", 1, 1),
         ("CHƯƠNG II: TỔ CHỨC THỰC HIỆN", 2, 0), ("Điều 3. Trách nhiệm của các đơn vị trong việc quản lý tài liệu", 2, 1),
         ("Điều 4. Hiệu lực thi hành", 3, 1)]


def make(path, scan=False, orphan=False):
    """Bìa, mục lục, 3 trang nội dung. Trang bìa không tính số nên trang thứ 3 của file ghi số 1."""
    font = _font_for(("Times New Roman", 4), "Điều")
    with pymupdf.open() as doc:
        def page():
            p = doc.new_page(width=595, height=842)
            p.insert_font(fontname="F", fontbuffer=font.buffer)
            return p

        def put(p, x, y, text, size=13):
            p.insert_text((x, y), text, fontname="F", fontsize=size)
        put(page(), 200, 300, "QUY CHẾ THỬ NGHIỆM", 18)
        p = page()
        put(p, 260, 90, "MỤC LỤC")
        items = ITEMS + [("Phụ lục không có trong thân bài", 3, 0)] * orphan
        for k, (title, number, level) in enumerate(items):
            x, y = 80 + 14 * level, 125 + 22 * k
            put(p, x, y, title)
            start, right = x + font.text_length(title, 13) + 3, 520
            wide = font.text_length(str(number), 13)
            put(p, start, y, "." * int((right - wide - 3 - start) / font.text_length(".", 13)))
            put(p, right - wide, y, str(number))
        for n in (1, 2, 3):
            p, y = page(), 90
            for title, number, _level in ITEMS:
                if number == n:
                    put(p, 80, y, title)
                    for line in range(3):
                        put(p, 80, y + 22 * (line + 1), "Các đơn vị có trách nhiệm thực hiện đúng quy định này trong công việc.")
                    y += 110
            if n == 3:
                put(p, 80, 300, "Họ và tên: " + "." * 60)
        if scan:
            with pymupdf.open() as flat:
                for p in doc:
                    flat.new_page(width=595, height=842).insert_image(
                        p.rect, stream=p.get_pixmap(dpi=200).tobytes("jpg"))
                flat.save(path)
        else:
            doc.save(path)
    return path


class TocTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def read(self, path):
        from docx import Document
        body = Document(path).element.body
        value = "{%s}val" % body.nsmap["w"]
        rows, heads = [], []
        for p in body.iter("{*}p"):
            style = p.find("{*}pPr/{*}pStyle")
            text = "".join((n.text or "") if n.tag.endswith("}t") else "\t" if n.tag.endswith("}tab")
                           and n.getparent().tag.endswith("}r") else "" for n in p.iter()).strip()
            if style is not None and style.get(value).startswith("TOC"):
                rows.append((text, int(style.get(value)[3:]), p.find("{*}hyperlink") is not None))
            elif style is not None and style.get(value).startswith("Heading"):
                heads.append((text, int(style.get(value)[7:])))
        codes = [n.text for n in body.iter("{*}instrText")]
        starts = [n.get("{%s}start" % body.nsmap["w"]) for n in body.iter("{*}pgNumType")]
        return rows, heads, codes, starts, "".join(n.text or "" for n in body.iter("{*}t"))

    def test_digital(self):
        path, notes = tools.to_word(make(self.dir / "a.pdf"), self.dir)
        rows, heads, codes, starts, text = self.read(path)
        self.assertEqual(rows, [(f"{t}\t{n}", level + 1, True) for t, n, level in ITEMS])
        self.assertEqual(heads, [(t, level + 1) for t, _n, level in ITEMS])
        self.assertTrue(any("TOC" in c for c in codes))
        self.assertEqual(starts, ["1"])  # Word đếm lại từ trang nội dung đầu tiên
        self.assertNotIn("MUCLUC", text)
        self.assertIn("Họ và tên: ......", text)  # dòng chấm để điền tay được giữ nguyên
        self.assertEqual(notes, [])

    def test_missing_heading_keeps_every_row(self):
        """Có mục không tìm được đề mục: vẫn đủ dòng, nhưng không gói thành trường để khỏi mất khi cập nhật."""
        path, _notes = tools.to_word(make(self.dir / "b.pdf", orphan=True), self.dir)
        rows, _heads, codes, _starts, _text = self.read(path)
        self.assertEqual(len(rows), 7)
        self.assertEqual([linked for _t, _l, linked in rows], [True] * 6 + [False])
        self.assertFalse(any("TOC \\o" in c for c in codes))

    def test_forms_are_not_contents(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            for k in range(5):
                page.insert_text((80, 100 + 30 * k), "Muc can dien: " + "." * (40 + 9 * k))
            self.assertEqual(toc_word.find(doc), [])

    @unittest.skipUnless(ocr.available(), "chưa có dữ liệu OCR")
    def test_scan(self):
        path, _notes = tools.to_word(make(self.dir / "c.pdf", scan=True), self.dir)
        rows, _heads, _codes, _starts, _text = self.read(path)
        self.assertEqual([(t.split("\t")[1], level, linked) for t, level, linked in rows],
                         [(str(n), level + 1, True) for _t, n, level in ITEMS])
        for (row, _l, _k), (title, _n, _level) in zip(rows, ITEMS):
            self.assertTrue(toc_word._same(title, row.split("\t")[0]), (title, row))


if __name__ == "__main__":
    unittest.main()
