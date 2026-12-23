"""Tìm và thay chữ trong PDF: giữ font, cỡ, màu và dồn lại chữ trong dòng."""
from __future__ import annotations

import hashlib
import io
import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pymupdf
from fontTools import subset
from fontTools.ttLib import TTCollection, TTFont


class PdfEditError(Exception):
    """Lỗi có thông báo dành cho người dùng."""


# --------------------------------------------------------------- chuẩn hoá chữ
_CHAR_MAP = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u2212": "-", "\u00ad": "-", "\u2215": "/", "\u2044": "/", "\u00d0": "Đ",
})


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_CHAR_MAP)


def squash(text: str) -> str:
    return re.sub(r"\s+", "", normalize(text))


def _line_units(line: dict) -> list[dict]:
    """Các ký tự của dòng; dấu tổ hợp được gộp vào ký tự đứng trước."""
    units: list[dict] = []
    for span in line["spans"]:
        for ch in span["chars"]:
            if units and unicodedata.combining(ch["c"][0]):
                units[-1]["raw"] += ch["c"]
                units[-1]["boxes"].append(pymupdf.Rect(ch["bbox"]))
            else:
                units.append({"raw": ch["c"], "rect": pymupdf.Rect(ch["bbox"]),
                              "boxes": [pymupdf.Rect(ch["bbox"])],
                              "origin": pymupdf.Point(ch["origin"]), "span": span})
    for u in units:
        u["c"] = normalize(u["raw"])
    return units


# ------------------------------------------------------------------------ font
_ALIASES = [
    (re.compile(r"^\.?vn(time|centur|book)", re.I), "timesnewroman"),
    (re.compile(r"^\.?vn(arial|helv|avant)", re.I), "arial"),
    (re.compile(r"^vni-?times", re.I), "timesnewroman"),
    (re.compile(r"^(times|nimbusrom|liberationserif|tinos|termes)", re.I), "timesnewroman"),
    (re.compile(r"^(helvetica|nimbussan|liberationsans|arimo|arialmt)", re.I), "arial"),
    (re.compile(r"^(courier|nimbusmono|liberationmono|cousine)", re.I), "couriernew"),
]
_STYLE_WORDS = re.compile(r"(bold|italic|oblique|regular|roman(?=$)|psmt|ps|mt|normal)", re.I)


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _family_key(name: str) -> str:
    base = name.split("+")[-1]
    for regex, target in _ALIASES:
        if regex.match(base):
            return target
    return _key(_STYLE_WORDS.sub("", re.split(r"[,]", base)[0]))


@lru_cache(maxsize=1)
def _system_fonts() -> dict:
    """Chỉ mục font đã cài: theo tên PostScript và theo (họ, đậm, nghiêng)."""
    by_ps: dict = {}
    by_family: dict = {}
    folders = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
               Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts",
               Path("/usr/share/fonts"), Path("/Library/Fonts")]
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if path.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                continue
            try:
                with open(path, "rb") as stream:
                    if path.suffix.lower() == ".ttc":
                        fonts = TTCollection(stream, lazy=True).fonts
                    else:
                        fonts = [TTFont(stream, lazy=True)]
                    for number, tt in enumerate(fonts):
                        names = tt["name"]
                        style = tt["OS/2"].fsSelection
                        entry = (str(path), number)
                        if ps := names.getDebugName(6):
                            by_ps.setdefault(_key(ps), entry)
                        if fam := names.getDebugName(1):
                            key = (_key(fam), bool(style & 32), bool(style & 1))
                            by_family.setdefault(key, entry)
            except Exception:
                continue  # font hỏng hoặc không hỗ trợ
    return {"ps": by_ps, "family": by_family}


# Chữ Latin, tiếng Việt và dấu câu. Không có gạch mềm, dấu cách cứng, Ð: chúng dùng chung
# hình với ký tự thường nên sẽ làm chữ mới không tìm kiếm/sao chép đúng được.
_COMMON = "".join(map(chr, range(0x20, 0x7F))) + "".join(
    v + v.upper() for v in "àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ"
) + "–—‘’“”…•°"


@lru_cache(maxsize=256)
def _subset_font(source: str | bytes, number: int, text: str) -> bytes | None:
    """Cắt font còn các ký tự bắt buộc (text) và bộ chữ thường dùng; None nếu thiếu text."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    font = TTFont(io.BytesIO(data), fontNumber=number)
    cmap = font.getBestCmap() or {}
    if any(ord(c) not in cmap for c in text):
        return None
    text += "".join(c for c in _COMMON if ord(c) in cmap)
    opts = subset.Options(notdef_outline=True, layout_features=[], name_IDs=["*"])
    opts.drop_tables += ["GSUB", "GPOS", "GDEF", "DSIG", "meta"]
    worker = subset.Subsetter(opts)
    worker.populate(text=text)
    worker.subset(font)
    out = io.BytesIO()
    font.flavor = None
    font.save(out)
    return out.getvalue()


def _pick_font(doc, page, span: dict, new: str):
    """Trả về (font, có đúng font gốc không, mô tả)."""
    name = span["font"].split("+")[-1]
    low = name.lower()
    bold = bool(span["flags"] & 16) or "bold" in low
    italic = bool(span["flags"] & 2) or "italic" in low or "oblique" in low
    index = _system_fonts()
    needed = "".join(sorted(set(new)))

    def system(entry):
        if not entry:
            return None
        data = _subset_font(*entry, needed)
        return pymupdf.Font(fontbuffer=data) if data else None

    # 1. Đúng font đó đang cài trên máy
    if font := system(index["ps"].get(_key(name))):
        return font, True, name
    family = _family_key(name)
    if font := system(index["family"].get((family, bold, italic))):
        return font, True, name
    # 2. Font nhúng trong PDF, nếu đủ ký tự
    for xref in {f[0]: None for f in page.get_fonts(full=True)}:
        try:
            basename, _ext, _kind, data = doc.extract_font(xref)
            if not data:
                continue
            inner = TTFont(io.BytesIO(data), lazy=True)
            ps = inner["name"].getDebugName(6) if "name" in inner else ""
            if _key(name) not in (_key(basename.split("+")[-1]), _key(ps or "")):
                continue
            if font := system((data, 0)):
                return font, True, f"{name} (nhúng trong PDF)"
        except Exception:
            continue  # font nhúng không phải TrueType/OpenType hoặc thiếu bảng mã
    # 3. Font gần giống
    substitute = ("couriernew" if span["flags"] & 8 else
                  "timesnewroman" if span["flags"] & 4 else "arial")
    for fam in (substitute, "arial"):
        if font := system(index["family"].get((fam, bold, italic))):
            return font, False, f"{name} → {fam}"
    raise PdfEditError(f"Không có font nào hiển thị được chữ mới (font gốc: {name}).")


# ------------------------------------------------------------- quy tắc tìm/thay
@dataclass
class Rule:
    """Một cặp tìm/thay. symbol=True: ký hiệu tài liệu, khớp cả khi PDF chèn thừa khoảng trắng."""
    old: str
    new: str
    symbol: bool = False
    ignore_case: bool = True
    keep_upper: bool = True  # CÔNG TY A -> BÊN A
    count: int = 0

    def __post_init__(self):
        self.old = re.sub(r"\s+", " ", normalize(self.old)).strip()
        self.new = re.sub(r"\s+", " ", normalize(self.new)).strip()
        if not self.old:
            raise PdfEditError("Nội dung cần tìm không được để trống.")
        if self.symbol:
            self.ignore_case = self.keep_upper = False
        self.needle = _fold(squash(self.old), self.ignore_case)
        # Ký tự thứ i có khoảng trắng đứng trước hay không
        self.gaps = [m.start() > 0 and self.old[m.start() - 1] == " "
                     for m in re.finditer(r"\S", self.old)]

    def text_for(self, matched: str) -> str:
        letters = [c for c in matched if c.isalpha()]
        if (self.keep_upper and len(letters) > 1 and all(c.isupper() for c in letters)
                and not self.old.isupper()):
            return self.new.upper()
        return self.new

    def pattern(self) -> re.Pattern:
        if self.symbol:
            body = r"\s*".join(re.escape(c) for c in squash(self.old))
        else:
            body = r"\s+".join(re.escape(w) for w in self.old.split())
        left = r"(?<![^\W_])" if self.old[0].isalnum() else ""
        right = r"(?![^\W_])" if self.old[-1].isalnum() else ""
        return re.compile(left + body + right, re.I if self.ignore_case else 0)


def _fold(text: str, ignore_case: bool) -> str:
    """Chữ thường từng ký tự, giữ nguyên độ dài chuỗi."""
    return "".join(low if len(low := c.lower()) == 1 else c for c in text) if ignore_case else text


# ------------------------------------------------------------------ bố cục trang
class _Edges(list):
    """Nét kẻ dọc (x, trên, dưới); thuộc tính rows chứa nét ngang (y, trái, phải)."""

    def __init__(self):
        super().__init__()
        self.rows: list[tuple[float, float, float]] = []

    def between(self, a, b) -> bool:
        """Có nét ngang của bảng nằm giữa hai dòng chữ không."""
        top, bottom = sorted((a, b), key=lambda line: line.y)
        # Nét rộng hơn hẳn dòng chữ mới là đường kẻ bảng, không phải gạch chân
        return any(top.y < y < bottom.y and left < min(a.x0, b.x0) - 1 and right > max(a.x1, b.x1) + 1
                   for y, left, right in self.rows)


def _read_edges(page) -> _Edges:
    """Các nét kẻ, dùng để nhận ra ô bảng."""
    edges = _Edges()
    for d in page.get_drawings():
        for item in d["items"]:
            if item[0] == "l":
                p, q = item[1], item[2]
                if abs(p.x - q.x) < 1 and abs(p.y - q.y) > 4:
                    edges.append((p.x, min(p.y, q.y), max(p.y, q.y)))
                elif abs(p.y - q.y) < 1 and abs(p.x - q.x) > 4:
                    edges.rows.append((p.y, min(p.x, q.x), max(p.x, q.x)))
            elif item[0] == "re":
                r = item[1]
                if r.height > 4:
                    edges += [(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)]
                if r.width > 4:
                    edges.rows += [(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)]
    edges.rows = _join_rows(edges.rows)
    return edges


def _join_rows(rows):
    """Word vẽ đường kẻ bảng thành nhiều đoạn; nối các đoạn cùng độ cao."""
    joined: list[list[float]] = []
    for y, left, right in sorted((round(y), left, right) for y, left, right in rows):
        if joined and joined[-1][0] == y and left <= joined[-1][2] + 1.5:
            joined[-1][2] = max(joined[-1][2], right)
        else:
            joined.append([y, left, right])
    return [tuple(j) for j in joined]


@dataclass
class _Line:
    units: list
    dir: tuple
    block: int

    def __post_init__(self):
        ink = [u for u in self.units if u["c"].strip()]
        self.size = max((u["span"]["size"] for u in ink), default=0)
        self.x0 = min((u["rect"].x0 for u in ink), default=0)
        self.x1 = max((u["rect"].x1 for u in ink), default=0)
        self.y = ink[0]["origin"].y if ink else 0
        self.horizontal = abs(self.dir[0] - 1) < 0.01


def _crosses_edge(edges, a: float, b: float, y: float) -> bool:
    return any(a - 0.5 <= x <= b + 0.5 and top <= y <= bottom for x, top, bottom in edges)


def _read_lines(page, edges) -> list[_Line]:
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES
    lines: list[_Line] = []
    for number, block in enumerate(page.get_text("rawdict", flags=flags)["blocks"]):
        for raw in block.get("lines", []):
            line = _Line(_line_units(raw), raw["dir"], number)
            if not line.size:
                continue
            last = lines[-1] if lines else None
            # MuPDF hay cắt một dòng thành nhiều khúc khi khoảng trắng rộng: nối lại
            if (last and last.horizontal and line.horizontal and abs(last.y - line.y) < 0.5
                    and -0.5 < line.x0 - last.x1 < 1.5 * line.size
                    and not _crosses_edge(edges, last.x1, line.x0, line.y - line.size * 0.3)):
                space = []
                if line.x0 - last.x1 > 0.12 * line.size:
                    box = pymupdf.Rect(last.x1, line.y - 1, line.x0, line.y)
                    space = [{"raw": " ", "c": " ", "rect": box, "boxes": [],
                              "origin": pymupdf.Point(last.x1, line.y),
                              "span": last.units[-1]["span"]}]
                lines[-1] = _Line(last.units + space + line.units, last.dir, last.block)
            else:
                lines.append(line)
    return lines


def _continues(a: _Line, b: _Line, edges) -> bool:
    """b có phải dòng kế tiếp của cùng một đoạn văn với a không."""
    return (a.horizontal and b.horizontal and abs(a.size - b.size) < 0.6
            and 0.5 * a.size < b.y - a.y < 2.3 * a.size
            and b.x0 < a.x1 and b.x1 > a.x0
            and not _crosses_edge(edges, min(a.x0, b.x0) + 1, max(a.x0, b.x0) - 1, a.y - 2)
            and (a.block == b.block or b.x0 <= a.x0 + 0.5)
            and not edges.between(a, b))


def _find(lines: list[_Line], rules: list[Rule], edges) -> dict[int, list]:
    """Tìm mọi quy tắc trong một lượt. Trả về {dòng: [(đầu, cuối, chữ thay)]}."""
    hay: list[str] = []
    where: list = []
    gap: list[int] = []  # 0 liền nhau, 1 có khoảng trắng, 2 xuống dòng
    for i, line in enumerate(lines):
        state = 2
        if i and not _continues(lines[i - 1], line, edges):
            hay.append("\0")
            where.append(None)
            gap.append(0)
        for j, u in enumerate(line.units):
            for c in u["c"]:
                if c.isspace():
                    state = max(state, 1)
                else:
                    hay.append(c)
                    where.append((i, j))
                    gap.append(state)
                    state = 0
    text = {flag: _fold("".join(hay), flag) for flag in {r.ignore_case for r in rules}}
    taken: set[int] = set()
    edits: dict[int, list] = {}
    # Cụm dài được ưu tiên; chữ vừa thay không bị quy tắc khác thay tiếp
    for rule in sorted(rules, key=lambda r: -len(r.needle)):
        size, start = len(rule.needle), 0
        while (pos := text[rule.ignore_case].find(rule.needle, start)) >= 0:
            end = pos + size
            start = pos + 1
            if pos and gap[pos] == 0 and hay[pos].isalnum() and hay[pos - 1].isalnum():
                continue
            if end < len(hay) and gap[end] == 0 and hay[end].isalnum() and hay[end - 1].isalnum():
                continue
            if not rule.symbol and any(bool(gap[pos + k]) != rule.gaps[k] for k in range(1, size)):
                continue
            if any(k in taken for k in range(pos, end)):
                continue
            taken.update(range(pos, end))
            start = end
            rule.count += 1
            new = rule.text_for("".join(hay[pos:end]))
            for i in sorted({where[k][0] for k in range(pos, end)}):
                spots = [where[k][1] for k in range(pos, end) if where[k][0] == i]
                edits.setdefault(i, []).append((min(spots), max(spots), new))
                new = ""  # phần nằm ở dòng sau chỉ xoá đi
    return edits


@dataclass
class _Piece:
    """Một từ (hoặc mẩu từ cùng kiểu chữ) trong dòng."""
    text: str
    span: dict
    x0: float  # vị trí cũ
    y: float
    width: float
    gap: float  # khoảng cách tới từ đứng trước
    elastic: bool  # khoảng cách đó là dấu cách, co giãn được
    font: object = None
    stretch: float = 1.0
    new: bool = False
    x: float = 0.0  # vị trí mới
    tail: str = ""  # dấu cách thật, vì MuPDF không tự nhận ra khoảng trống sau chữ như “ủ”


def _clean(units) -> str:
    text = unicodedata.normalize("NFC", "".join(u["raw"] for u in units))
    return text.replace("\u00ad", "-")


def _core(first, last) -> pymupdf.Rect:
    """Dải hẹp giữa thân chữ, từ ký tự first tới last, không chạm ký tự hay dòng bên cạnh."""
    # Dấu tổ hợp có thể rộng bằng 0 nên cần bề rộng tối thiểu
    a = (first.x0 + first.x1) / 2 - max(first.width * 0.2, 0.2)
    b = (last.x0 + last.x1) / 2 + max(last.width * 0.2, 0.2)
    y, h = (first.y0 + first.y1) / 2, max(first.height * 0.12, 0.2)
    return pymupdf.Rect(a, y - h, b, y + h)


def _bands(boxes) -> list[pymupdf.Rect]:
    """Gộp các ký tự liền nhau thành một dải: xoá từng ký tự rất chậm trên trang nhiều chữ."""
    runs: list[list] = []
    for box in sorted(boxes, key=lambda b: (round(b.y0, 1), round(b.y1, 1), b.x0, b.x1)):
        last = runs[-1][1] if runs else None
        if (last and abs(last.y0 - box.y0) < 0.2 and abs(last.y1 - box.y1) < 0.2
                and box.x0 - last.x1 < 0.3):
            if box.x1 >= last.x1:
                runs[-1][1] = box
        else:
            runs.append([box, box])
    return [_core(a, b) for a, b in runs]


class PageReplacer:
    """Thay chữ trên từng trang của một tài liệu, nhớ lại font đã chọn giữa các trang."""

    def __init__(self, doc, rules: list[Rule], warnings: list[str], fonts: list[str]):
        self.doc, self.rules = doc, rules
        self.warnings, self.fonts = warnings, fonts
        self.cache: dict = {}
        self.ordered = sorted(rules, key=lambda r: -len(r.needle))
        self.merged = re.compile("|".join(
            f"(?P<r{i}>{f'(?i:{r.pattern().pattern})' if r.ignore_case else r.pattern().pattern})"
            for i, r in enumerate(self.ordered)))

    def font(self, page, span, needed: str):
        key = (span["font"], span["flags"], "".join(sorted(set(needed) - set(_COMMON))))
        if key not in self.cache:
            self.cache[key] = _pick_font(self.doc, page, span, needed)
        return self.cache[key]

    def warn(self, page, text: str) -> None:
        self.warnings.append(f"Trang {page.number + 1}: {text}")

    # -- một trang
    def run(self, page) -> None:
        plain = page.get_text()
        flat = _fold(squash(plain), True)
        if not any(_fold(r.needle, True) in flat for r in self.rules):
            return
        edges = _read_edges(page)
        lines = _read_lines(page, edges)
        before = sum(r.count for r in self.rules)
        edits = _find(lines, self.rules, edges)
        missed = len(self.merged.findall(normalize(plain))) - (sum(r.count for r in self.rules) - before)
        if missed > 0:
            self.warn(page, f"{missed} chỗ cần thay bị ngắt dòng hoặc nằm rời nhau, chưa thay")
        if not edits:
            return
        erase, tilted, draw = [], [], []
        for i, changes in edits.items():
            line = lines[i]
            changes.sort()
            if line.horizontal:
                for s, e in self.segments(line, edges):
                    inside = [c for c in changes if s <= c[0] <= e]
                    if inside:
                        self.rewrite(page, lines, i, s, e, inside, edges, erase, draw)
            else:
                self.replace_tilted(page, line, changes, tilted, draw)
        for r in _bands(erase) + [_core(t, t) for t in tilted]:
            page.add_redact_annot(r, fill=False, cross_out=False)
        links = page.get_links()
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        self.restore_links(page, links)
        self.draw(page, draw)

    @staticmethod
    def segments(line: _Line, edges) -> list[tuple[int, int]]:
        """Chia dòng tại khoảng trống lớn (tab) hoặc nét kẻ bảng; chữ chỉ dồn trong từng khúc."""
        ink = [k for k, u in enumerate(line.units) if u["c"].strip()]
        parts, start = [], ink[0]
        for a, b in zip(ink, ink[1:]):
            left, right = line.units[a]["rect"].x1, line.units[b]["rect"].x0
            if right - left > 2 * line.size or (
                    right - left > 1 and _crosses_edge(edges, left, right, line.y - line.size * 0.3)):
                parts.append((start, a))
                start = b
        return parts + [(start, ink[-1])]

    # -- một khúc chữ nằm ngang
    def pieces(self, page, units, s, e, changes) -> list[_Piece]:
        out: list[_Piece] = []
        starts = {c[0]: c for c in changes}
        end_x, spaced, run = units[s]["rect"].x0, False, []
        lost = None  # khoảng cách trước một cụm bị xoá hẳn

        def flush():
            nonlocal end_x, spaced, run, lost
            if run:
                x0, x1 = run[0]["rect"].x0, run[-1]["rect"].x1
                gap, elastic = x0 - end_x, spaced
                if lost is not None:
                    gap, elastic, lost = max(gap, lost[0]), elastic or lost[1], None
                out.append(_Piece(_clean(run), run[0]["span"], x0, run[0]["origin"].y,
                                  x1 - x0, gap, elastic))
                end_x, spaced, run = x1, False, []

        k = s
        while k <= e:
            u = units[k]
            if k in starts:
                flush()
                a, b, new = starts[k]
                b = min(b, e)
                if new:
                    out += self.new_pieces(page, units[a:b + 1], new, u["rect"].x0 - end_x, spaced)
                else:
                    lost = (u["rect"].x0 - end_x, spaced)
                end_x, spaced, k = units[b]["rect"].x1, False, b + 1
                continue
            if not u["c"].strip():
                flush()
                spaced = True
            else:
                if run and run[-1]["span"] is not u["span"]:
                    flush()
                run.append(u)
            k += 1
        flush()
        return out

    def new_pieces(self, page, old_units, new, gap, elastic) -> list[_Piece]:
        first = old_units[0]
        span, size = first["span"], first["span"]["size"]
        font, exact, label = self.font(page, span, new)
        if label not in self.fonts:
            self.fonts.append(label)
            if not exact:
                self.warnings.append(f"Máy không có font gốc, dùng font gần giống: {label}")
        stretch, old = 1.0, _clean(old_units)
        if exact and all(font.has_glyph(ord(c)) for c in old if not c.isspace()):
            natural = font.text_length(old, size)
            ratio = (old_units[-1]["rect"].x1 - first["rect"].x0) / natural if natural else 1
            # Có dấu cách thì độ rộng còn phụ thuộc căn đều, không phải do chữ co giãn
            if 0.6 < ratio < 1.6 and abs(ratio - 1) > 0.01 and " " not in old:
                stretch = ratio
        out = []
        for word in new.split():
            out.append(_Piece(word, span, first["rect"].x0, first["origin"].y,
                              font.text_length(word, size) * stretch, gap, elastic,
                              font, stretch, True))
            gap, elastic = font.text_length(" ", size) * stretch, True
        return out

    def rewrite(self, page, lines, i, s, e, changes, edges, erase, draw) -> None:
        line = lines[i]
        units = line.units
        x0, x1 = units[s]["rect"].x0, units[e]["rect"].x1
        gone = [box for a, b, _ in changes for u in units[a:b + 1] for box in u["boxes"]]
        pieces = self.pieces(page, units, s, e, changes)
        if not pieces:
            erase += gone
            return
        align, left, right = _layout(page.cropbox.width, lines, i, s, e, edges, len(pieces))
        first = next((k for k, p in enumerate(pieces) if p.new), 0)
        # Nhãn ngắn như “Ký hiệu:” giữ nguyên cỡ; câu văn thì thu đều cả dòng cho cân
        kept = sum(not p.new for p in pieces)
        start = 0 if align in ("center", "right", "justify") or kept > 2 else first
        gaps = [0.0] + [p.gap for p in pieces[1:]]
        widths = [p.width for p in pieces]
        elastic = [k for k in range(1, len(pieces)) if pieces[k].elastic]
        total = sum(widths) + sum(gaps)
        if align == "center":
            middle = (x0 + x1) / 2
            room = 2 * min(middle - left, right - middle)
        elif align == "right":
            room = x1 - left
        elif align == "justify":
            room = x1 - x0
        else:
            room = right - x0
        if align == "justify" and total < room and elastic:
            extra = min((room - total) / len(elastic), 0.6 * line.size)
            for k in elastic:
                gaps[k] += extra
        elif total > room + 0.01:  # chật: thu dấu cách trước, rồi mới thu chữ
            usable = [k for k in elastic if k >= start]
            slack = sum(gaps[k] * 0.35 for k in usable)
            if slack > 0:
                share = min(1.0, (total - room) / slack)
                for k in usable:
                    gaps[k] *= 1 - 0.35 * share
        fit = 1.0
        total = sum(widths) + sum(gaps)
        if total > room + 0.01:
            fixed = sum(widths[:start]) + sum(gaps[:start + 1])
            fit = max(room - fixed, 1) / (total - fixed)
            if fit < 0.5:
                fit = 0.5
                self.warn(page, "nội dung mới quá dài so với chỗ trống, có thể đè chữ")
            elif fit < 0.97:
                self.warn(page, "nội dung mới dài hơn chỗ trống, đã thu nhỏ chữ cho vừa"
                          + (" (thu nhiều, nên xem lại)" if fit < 0.75 else ""))
            for k in range(start, len(pieces)):
                widths[k] *= fit
                gaps[k] *= fit if k > start else 1
            total = sum(widths) + sum(gaps)
        x = {"center": (x0 + x1 - total) / 2, "right": x1 - total}.get(align, x0)
        for p, gap, width in zip(pieces, gaps, widths):
            x += gap
            p.x = x
            x += width
        moved = [k for k, p in enumerate(pieces)
                 if not p.new and (abs(p.x - p.x0) > 0.05 or (fit < 1 and k >= start))]
        if moved:  # viết lại trọn khúc để chữ trong dòng vẫn liền mạch khi sao chép
            moved = [k for k, p in enumerate(pieces) if not p.new]
        if all(self.can_redraw(page, pieces[k]) for k in moved):
            for p, after in zip(pieces, pieces[1:]):
                p.tail = " " if after.elastic else ""
            for k, p in enumerate(pieces):
                if p.new or k in moved:
                    draw.append((p, fit if k >= start else 1.0))
            for k in moved:
                p = pieces[k]
                gone += [box for u in units[s:e + 1] for box in u["boxes"]
                         if p.x0 - 0.01 <= (box.x0 + box.x1) / 2 <= p.x0 + p.width + 0.01]
            if moved:  # xoá cả dấu cách cũ để sao chép chữ không bị lẫn
                low = min(pieces[k].x0 for k in moved)
                gone += [box for u in units[s:e + 1] if not u["c"].strip()
                         for box in u["boxes"] if box.x0 > low]
        else:
            self.keep_rest(page, pieces, right, draw)
        erase += gone

    def can_redraw(self, page, p: _Piece) -> bool:
        """Chỉ viết lại chữ cũ khi có đúng font gốc, để không làm đổi kiểu chữ."""
        try:
            font, exact, _label = self.font(page, p.span, "")
        except PdfEditError:
            return False
        if not exact or not all(font.has_glyph(ord(c)) for c in p.text):
            return False
        natural = font.text_length(p.text, p.span["size"])
        if not natural or not 0.75 < p.width / natural < 1.3:
            return False
        ratio = p.width / natural
        p.font, p.stretch = font, ratio if abs(ratio - 1) > 0.005 else 1.0
        return True

    def keep_rest(self, page, pieces, right, draw) -> None:
        """Không dịch được chữ xung quanh: đặt chữ mới vào đúng chỗ của chữ cũ."""
        self.warn(page, "không có font gốc nên chữ phía sau không dồn lại, có thể hở hoặc chật")
        k = 0
        while k < len(pieces):
            if not pieces[k].new:
                k += 1
                continue
            group = [pieces[k]]
            while k + 1 < len(pieces) and pieces[k + 1].new and pieces[k + 1].x0 == group[0].x0:
                k += 1
                group.append(pieces[k])
            k += 1
            limit = pieces[k].x0 - max(pieces[k].gap, 0) if k < len(pieces) else right
            total = sum(p.width for p in group) + sum(p.gap for p in group[1:])
            fit = min(1.0, max(0.5, (limit - group[0].x0) / total))
            x = group[0].x0
            for n, p in enumerate(group):
                x += p.gap * fit if n else 0
                p.x = x
                x += p.width * fit
                draw.append((p, fit))

    def replace_tilted(self, page, line, changes, erase, draw) -> None:
        """Chữ xoay: chỉ thay tại chỗ."""
        for a, b, new in changes:
            units = line.units[a:b + 1]
            erase += [box for u in units for box in u["boxes"]]
            if new:
                [p, *_] = self.new_pieces(page, units, new.split()[0], 0, False)
                font, _exact, _label = self.font(page, p.span, new)
                p.text, p.font, p.stretch = new, font, 1.0
                origin = units[0]["origin"]
                draw.append((p, 1.0, origin, line.dir))

    # -- ghi lên trang
    def draw(self, page, items) -> None:
        shape, ready = page.new_shape(), {}
        for p, fit, *tilt in items:
            origin, (dx, dy) = tilt or (pymupdf.Point(p.x, p.y), (1, 0))
            squeeze = max(fit, 0.85)  # nén ngang tối đa 85%, phần còn lại giảm cỡ chữ
            matrix = (pymupdf.Matrix(p.stretch * squeeze, 0, 0, 1, 0, 0)
                      * pymupdf.Matrix(dx, -dy, dy, dx, 0, 0))
            if id(p.font) not in ready:
                # Không dùng TextWriter: nó đặt sai vị trí trên trang có CropBox
                name = "KH" + hashlib.md5(p.font.buffer).hexdigest()[:8]
                page.insert_font(fontname=name, fontbuffer=p.font.buffer)
                ready[id(p.font)] = name
            shape.insert_text(origin, p.text + p.tail, fontname=ready[id(p.font)],
                              fontsize=p.span["size"] * fit / squeeze,
                              color=pymupdf.sRGB_to_pdf(p.span["color"]),
                              fill_opacity=p.span.get("alpha", 255) / 255,
                              morph=(origin, matrix))
        if items:
            shape.commit()

    def restore_links(self, page, before) -> None:
        """Xoá chữ có thể làm mất liên kết chồng lên nó; thêm lại các liên kết đó."""
        def key(link):
            return (link["kind"], tuple(round(v) for v in link["from"]))

        remaining = {key(link) for link in page.get_links()}
        for link in before:
            if key(link) not in remaining:
                try:
                    page.insert_link({k: v for k, v in link.items() if k not in ("xref", "id")})
                except Exception:
                    self.warn(page, "mất một liên kết tại chỗ thay chữ")

    # -- thuộc tính file và mục lục
    def run_properties(self) -> None:
        def swap(text):
            return self.merged.sub(
                lambda m: self.ordered[int(m.lastgroup[1:])].text_for(m.group()), normalize(text))

        def hit(text):
            return bool(text and self.merged.search(normalize(text)))

        meta = dict(self.doc.metadata or {})
        changed = {k: swap(meta[k]) for k in ("title", "subject", "keywords") if hit(meta.get(k))}
        if changed:
            meta.update(changed)
            self.doc.set_metadata({k: v for k, v in meta.items() if k not in ("format", "encryption")})
            self.doc.del_xml_metadata()  # bản XMP vẫn còn chữ cũ
        for i, item in enumerate(self.doc.get_toc()):
            if hit(item[1]):
                self.doc.set_toc_item(i, title=swap(item[1]))


def _layout(width, lines, n, s, e, edges, words) -> tuple[str, float, float]:
    """(kiểu căn lề, giới hạn trái, giới hạn phải) của khúc chữ s..e trên dòng n."""
    line = lines[n]
    x0, x1 = line.units[s]["rect"].x0, line.units[e]["rect"].x1
    size = line.size
    y = line.y - size * 0.3
    left, right = 10.0, width - 10.0

    def near(distance):
        return min(max(distance, 0), size * 0.25)

    for i, other in enumerate(lines):
        for j, u in enumerate(other.units):
            if (i == n and s <= j <= e) or not u["c"].strip():
                continue
            r = u["rect"]
            if r.y0 < y < r.y1:
                if r.x0 >= x1 - 0.5:
                    right = min(right, r.x0 - near(r.x0 - x1))
                elif r.x1 <= x0 + 0.5:
                    left = max(left, r.x1 + near(x0 - r.x1))
    cell_l = max((x for x, t, b in edges if t <= y <= b and x <= x0 + 0.5), default=None)
    cell_r = min((x for x, t, b in edges if t <= y <= b and x >= x1 - 0.5), default=None)
    if cell_l is not None:
        left = max(left, cell_l + 2)
    if cell_r is not None:
        right = min(right, cell_r - 2)

    others = [o for i, o in enumerate(lines) if i != n and o.horizontal]
    margin_l = min([x0] + [o.x0 for o in others])
    margin_r = max([x1] + [o.x1 for o in others])
    if words > 3 and len(others) > 2:  # câu văn: không vượt lề của trang
        left, right = max(left, margin_l), min(right, margin_r)

    # Các dòng lân cận cho biết đoạn văn được căn thế nào
    around = [o for i, o in enumerate(lines) if i != n and o.horizontal
              and abs(o.y - line.y) < 5 * size and not edges.between(o, line) and o.x0 < x1 and o.x1 > x0
              and (cell_l is None or o.x0 >= cell_l - 1) and (cell_r is None or o.x1 <= cell_r + 1)]
    same_left = any(abs(o.x0 - x0) < 1.5 for o in around)
    flush = [o for o in around if abs(o.x1 - x1) < 1.5]
    if words > 1 and flush and (same_left or any(
            abs(f.x0 - o.x0) < 1.5 for f in flush for o in around if o is not f)):
        return "justify", left, right
    if cell_l is not None and cell_r is not None:
        lead, trail = x0 - cell_l, cell_r - x1
        if abs(lead - trail) < 4 and not (same_left and words > 1):
            return "center", left, right
        return ("right" if trail < 8 < lead else "left"), left, right
    if abs((x0 + x1) / 2 - width / 2) < 4 and not same_left:
        return "center", left, right
    if (flush or abs(x1 - margin_r) < 1.5 and x0 - margin_l > 0.25 * width) and not same_left:
        return "right", left, right
    return "left", left, right
