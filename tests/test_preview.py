import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pdf_engine as eng  # noqa: E402
import pdf_tools as tools  # noqa: E402
from preview import Previewer, Request  # noqa: E402

SAMPLE = Path(__file__).with_name("mau_hop_dong.pdf")


class PreviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def shot(self, path, scale):
        with pymupdf.open(path) as doc:
            return doc[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("ppm")

    def test_preview_matches_output(self):
        before = SAMPLE.read_bytes()
        view = Previewer().render(Request(str(SAMPLE), edited=True, texts=[("Công Ty A", "Bên A")]))
        done = eng.process(SAMPLE, self.dir, texts=[("Công Ty A", "Bên A")])
        self.assertGreater(view.changes, 5)
        self.assertEqual(view.image, self.shot(done.output, view.scale))
        self.assertNotEqual(view.image, self.shot(SAMPLE, view.scale))
        self.assertEqual(before, SAMPLE.read_bytes())

    def test_label_box_matches_output(self):
        label = self.dir / "nhan.pdf"
        with pymupdf.open() as doc:
            doc.new_page(width=200, height=50).draw_rect((1, 1, 199, 49), fill=(1, 0, 0))
            doc.save(label)
        for options in (eng.LabelOptions(), eng.LabelOptions("custom", 50, pos=(0.2, 0.4))):
            view = Previewer().render(Request(str(SAMPLE), edited=True, label=str(label), options=options))
            done = eng.process(SAMPLE, self.dir, label_path=label, options=options)
            with pymupdf.open(done.output) as doc:
                pix = doc[0].get_pixmap(alpha=False)
            x0, y0, x1, y1 = view.label_box
            self.assertEqual(pix.pixel(int((x0 + x1) / 2), int((y0 + y1) / 2)), (255, 0, 0))
            for x, y in ((x0 + 3, y0 + 3), (x1 - 3, y1 - 3)):
                self.assertEqual(pix.pixel(int(x), int(y)), (255, 0, 0))
            for x, y in ((x0 - 3, y0), (x1 + 3, y1)):
                self.assertNotEqual(pix.pixel(int(x), int(y)), (255, 0, 0))
        off = Previewer().render(Request(str(SAMPLE), label=str(label)))
        self.assertIsNone(off.label_box)

    def test_split_plan(self):
        self.assertEqual(tools.split_plan(5, "every", "2")[0], [[0, 1], [2, 3], [4]])
        self.assertEqual(tools.split_plan(5, "ranges", "1-2,4-")[0], [[0, 1], [3, 4]])
        with self.assertRaises(eng.PdfEditError):
            tools.split_plan(5, "every", "0")


if __name__ == "__main__":
    unittest.main()
