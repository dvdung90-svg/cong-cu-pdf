import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pdf_engine as eng  # noqa: E402
import pdf_tools as tools  # noqa: E402
from test_engine import OLD, make_doc  # noqa: E402


def numbers(path):
    """Số trang in ở chân trang, để biết trang nào nằm ở đâu."""
    with pymupdf.open(path) as doc:
        return [int(eng.normalize(p.get_text()).replace("\xa0", " ").split("Trang ")[1].split()[0])
                for p in doc]


class ToolsTest(unittest.TestCase):
    def setUp(self):
        keep = os.environ.get("GIU_KET_QUA")
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(keep or self.tmp.name)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.src = self.dir / "Tài liệu.pdf"

        def edit(doc):
            doc.set_toc([[1, "Mở đầu", 1], [2, "Mục con", 3], [1, "Kết", 6]])
        make_doc(self.src, pages=7, edit=edit)
        self.before = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.before, self.src.read_bytes(), "file gốc bị thay đổi")

    def test_split_modes(self):
        def run(mode, value=""):
            files, notes = tools.split(self.src, self.dir / "tach" / mode, mode, value)
            return [numbers(f) for f in files], [Path(f).name for f in files], notes
        self.assertEqual(run("each")[0], [[i] for i in range(1, 8)])
        self.assertEqual(run("every", "3")[0], [[1, 2, 3], [4, 5, 6], [7]])
        got, names, notes = run("ranges", "1-3,5,6-")
        self.assertEqual((got, notes), ([[1, 2, 3], [5], [6, 7]], []))
        self.assertEqual(names[0], "Tài liệu_trang_1-3.pdf")
        self.assertEqual(run("pick", "1,3,5-6")[0], [[1, 3, 5, 6]])
        self.assertTrue(run("ranges", "6-9")[2])
        for mode, bad in (("every", "0"), ("every", "x"), ("ranges", ""), ("pick", "abc"), ("pick", "9")):
            with self.assertRaises(eng.PdfEditError):
                run(mode, bad)

    def test_split_drops_other_pages(self):
        """File tách không được giấu nội dung trang khác bên trong, và mục lục phải khớp."""
        [path], _ = tools.split(self.src, self.dir / "tach", "pick", "3-4")
        with pymupdf.open(path) as doc:
            self.assertEqual([t[1:3] for t in doc.get_toc() if t[2] > 0], [["Mục con", 1]])
            pages = [x for x in range(1, doc.xref_length())
                     if doc.xref_get_key(x, "Type")[1] == "/Page"]
            self.assertEqual(len(pages), 2)

    def test_merge(self):
        items = [(str(self.src), "6-7"), (str(self.src), ""), (str(self.src), "cuối")]
        path, count, notes = tools.merge(items, self.dir / "gop")
        self.assertEqual((count, notes), (10, []))
        self.assertEqual(numbers(path), [6, 7, 1, 2, 3, 4, 5, 6, 7, 7])
        with pymupdf.open(path) as doc:
            toc = doc.get_toc()
        self.assertEqual([t for t in toc if t[0] == 1],
                         [[1, "Tài liệu", 1], [1, "Tài liệu", 3], [1, "Tài liệu", 10]])
        self.assertIn([3, "Mục con", 5], toc)
        again, *_ = tools.merge(items, self.dir / "gop.pdf")
        self.assertNotEqual(path, again)
        with self.assertRaisesRegex(eng.PdfEditError, "khongco.pdf"):
            tools.merge([(str(self.dir / "khongco.pdf"), "")], self.dir / "x.pdf")

    def test_to_word(self):
        from docx import Document
        path, notes = tools.to_word(self.src, self.dir / "word", "2-3")
        self.assertEqual(notes, [])
        document = Document(path)
        body = "\n".join(p.text for p in document.paragraphs)
        cells = " ".join(c.text for t in document.tables for r in t.rows for c in r.cells)
        self.assertIn(f"Theo {OLD}", body)  # dấu gạch phải là gạch thường
        self.assertIn("Dòng phía dưới ĐẶNG ẤP Ồ", body)
        self.assertIn(OLD, cells)
        self.assertIn("Trang 2", body)
        self.assertNotIn("Trang 1", body)

    def test_word_reports_scan_and_page_errors(self):
        scan = self.dir / "scan.pdf"
        with pymupdf.open(self.src) as doc, pymupdf.open() as out:
            out.new_page().insert_image((0, 0, 595, 842), pixmap=doc[0].get_pixmap(dpi=80))
            out.save(scan)
        self.assertIn("scan", tools.to_word(scan, self.dir / "word")[1][0])
        catcher = tools._PageErrors()
        catcher.handle(logging.LogRecord("x", logging.ERROR, "", 0,
                                         "Ignore page %d due to parsing page error: %s", (4, "e"), None))
        self.assertIn("Trang 4", catcher.messages[0])


if __name__ == "__main__":
    unittest.main()
