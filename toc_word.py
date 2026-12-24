"""Mục lục khi chuyển sang Word: nhận ra trong PDF, rồi dựng lại thành mục lục thật của Word.

pdf2docx coi dãy chấm là chữ thường nên dồn các dòng mục lục vào một đoạn hoặc một bảng. Vì vậy
các dòng đó được lấy ra khỏi PDF trước khi chuyển, để lại một dấu mốc, và dựng lại sau.
"""
from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import pymupdf

MARK = "MUCLUCxq{}xq"
_ROW = re.compile(r"^(?P<title>.*?\w.*?)\s*(?P<dots>(?:[.·•_]\s*){6,}|(?:…\s*){3,}[.\s]*)(?P<number>[^.…]{0,9})$")
_NUMBER = re.compile(r"\d{1,4}(?:[-./]\d{1,4})?|[ivxlc]{1,7}|[IVXLC]{1,7}")
_MISREAD = str.maketrans({"s": "5", "š": "5", "S": "5", "Š": "5", "ş": "5", "l": "1", "I": "1", "|": "1", "i": "1",
                          "!": "1", "o": "0", "O": "0", "B": "8", "g": "9", "q": "9", "z": "2", "Z": "2", "b": "6"})
_LISTING = re.compile(r"\s*(hình|bảng|biểu|sơ đồ|đồ thị|figure|table)\b", re.I)


@dataclass
class Entry:
    title: str
    number: str
    page: int  # trang (trong PDF đem chuyển) chứa dòng mục lục này
    x0: float
    x1: float  # mép phải của số trang
    base: float
    size: float
    font: str
    bold: bool
    italic: bool
    color: int
    rects: list = field(default_factory=list)
    level: int = 1
    anchor: str = ""  # bookmark ở đề mục trong thân bài
    outlined: bool = False


@dataclass
class _Line:
    text: str
    x0: float
    x1: float
    base: float
    size: float
    chars: list


# ------------------------------------------------------------- nhận ra mục lục
def _lines(page) -> list[_Line]:
    """Các dòng chữ của trang; những mẩu cùng chân chữ được nối lại thành một dòng."""
    rows: list[list] = []
    for block in page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for line in block.get("lines", ()):
            if abs(line["dir"][1]) > 0.02 or line["dir"][0] < 0:
                continue
            for span in line["spans"]:
                for c in span["chars"]:
                    if not c["c"].isspace():
                        rows.append((c["origin"][1], c["bbox"][0], c["bbox"][2], c["c"], span))
    rows.sort(key=lambda c: c[0])
    groups: list[list] = []
    for c in rows:
        if groups and c[0] - groups[-1][-1][0] < 0.12 * c[4]["size"] and c[0] - groups[-1][0][0] < 0.4 * c[4]["size"]:
            groups[-1].append(c)
        else:
            groups.append([c])
    found = []
    for group in groups:
        group.sort(key=lambda c: c[1])
        size = Counter(round(c[4]["size"], 1) for c in group).most_common(1)[0][0]
        text, chars = "", []
        for k, c in enumerate(group):
            if k and c[1] - group[k - 1][2] > 0.13 * size:
                text += " "
                chars.append(None)
            text += c[3]
            chars += [c] * len(c[3])
        found.append(_Line(text, group[0][1], max(c[2] for c in group), group[0][0], size, chars))
    return found


def _entry(line: _Line, page: int, read_by_ocr: bool) -> Entry | None:
    m = _ROW.match(line.text)
    if not m:
        return None
    number = m["number"].strip()
    if read_by_ocr and not _NUMBER.fullmatch(number):
        number = number.translate(_MISREAD)
        if not number.isdigit():
            number = ""  # biết là có số nhưng đọc không ra; sẽ suy từ vị trí đề mục
    elif not _NUMBER.fullmatch(number):
        return None
    title = unicodedata.normalize("NFC", m["title"].strip())
    spans = Counter()
    for c in line.chars[:m.end("title")]:
        if c:
            spans[c[4]["font"], c[4]["flags"], c[4]["color"]] += 1
    (font, flags, color), _n = spans.most_common(1)[0]
    low = font.lower()
    return Entry(title, number, page, line.x0, line.x1, line.base, line.size, font,
                 bool(flags & 16) or "bold" in low, bool(flags & 2) or "italic" in low or "oblique" in low, color,
                 [_strip(line)])


def _strip(line: _Line) -> pymupdf.Rect:
    """Dải hẹp ngang thân chữ: chạm mọi chữ của dòng mà không chạm dòng trên, dòng dưới."""
    return pymupdf.Rect(line.x0 - 1, line.base - 0.4 * line.size, line.x1 + 1, line.base - 0.15 * line.size)


def find(doc, scans=()) -> list[list[Entry]]:
    """Các khối mục lục, mỗi trang tối đa một khối. scans: các trang có chữ do OCR đọc."""
    blocks = []
    for page in doc:
        if page.rotation or not re.search(r"(?:[.·•_]\s*){6,}|…\s*…\s*…", page.get_text()):
            continue
        lines, block, pending = _lines(page), [], []
        for line in lines:
            entry = _entry(line, page.number, page.number in scans)
            if entry:
                near = [w for w in pending if block and entry.base - w.base < 6 * entry.size]
                if near and len(near) == len(pending) <= 3:  # tên mục dài, xuống dòng
                    entry.title = " ".join([w.text for w in near] + [entry.title])
                    entry.x0, entry.rects = near[0].x0, [_strip(w) for w in near] + entry.rects
                block.append(entry)
                pending = []
            elif block:
                pending.append(line)
        if not block:
            continue
        # Dòng mục lục có số trang thẳng hàng bên phải; dòng chấm để điền tay thì không
        edge = Counter(round(e.x1 / 6) for e in block if e.number).most_common(1)
        if not edge:
            continue
        right = edge[0][0] * 6
        block = [e for e in block if abs(e.x1 - right) < 14]
        numbered = sum(bool(e.number) for e in block)
        after = bool(blocks) and blocks[-1][0].page == page.number - 1
        if numbered >= (2 if after else 3) and numbered >= 0.5 * len(block):
            if page.number in scans:
                _fix_counts(block)
            blocks.append(block)
    starts = sorted({round(e.x0, 1) for b in blocks for e in b})
    steps: list[float] = []
    for x in starts:
        if not steps or x - steps[-1] > 5:
            steps.append(x)
    for block in blocks:
        for e in block:
            e.level = min(sum(e.x0 >= s - 0.1 for s in steps), 9)
    return blocks


_ROMAN = "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX".split()


def _fix_counts(block) -> None:
    """OCR hay đếm sai số nét của I, II, III và lẫn 1 với I: sửa theo thứ tự các chương, điều."""
    chapter = 0
    marks = Counter(m[1] for e in block if (m := re.match(r"(?:chương|phần) [IVXl|1]+([:.])", e.title, re.I)))
    for e in block:
        e.title = re.sub(r"^(Điều|ĐIỀU) [Il|]([.:])", r"\1 1\2", e.title)
        if m := re.match(r"(chương|phần) ([IVXl|1]+)([:.]?)(?= )", e.title, re.I):
            chapter += 1
            seen = re.sub("[l|1]", "I", m[2])
            if chapter <= len(_ROMAN) and set(seen) == {"I"} and set(_ROMAN[chapter - 1]) == {"I"}:
                seen = _ROMAN[chapter - 1]
            elif seen in _ROMAN:
                chapter = _ROMAN.index(seen) + 1
            sign = m[3] or (marks.most_common(1)[0][0] if sum(marks.values()) > 1 else "")
            e.title = f"{m[1]} {seen}{sign}{e.title[m.end():]}"


def take_out(doc, blocks) -> None:
    """Xoá các dòng mục lục khỏi PDF, đặt dấu mốc ở dòng đầu và dòng cuối để giữ khoảng cách trên, dưới."""
    for k, block in enumerate(blocks):
        page = doc[block[0].page]
        for link in page.get_links():
            if any(link["from"].intersects(r) for e in block for r in e.rects):
                page.delete_link(link)
        for e in block:
            for r in e.rects:
                page.add_redact_annot(r, fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        for e in (block[0], block[-1]):
            page.insert_text((min(e.x0 for e in block), e.base), MARK.format(k), fontsize=e.size)


# ------------------------------------------------------------ dựng lại trong Word
def _bare(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in text if c.isalnum())


def _same(title: str, text: str) -> float:
    """Độ giống nhau (0 tới 1), 0 nếu không phải cùng một đề mục."""
    a, b = _bare(title), _bare(text)
    if not a or not b or abs(len(a) - len(b)) > 0.2 * len(a) + 1:
        return 0.0
    if a == b:
        return 1.0
    # Số thứ tự phải trùng: “Điều 5” và “Điều 6” chỉ khác một ký tự
    if re.findall(r"\d+", title.split(".")[0]) != re.findall(r"\d+", text.split(".")[0]):
        return 0.0
    score = SequenceMatcher(None, a, b, autojunk=False).ratio() if len(a) >= 6 else 0.0
    return score if score >= 0.86 else 0.0


def _node(tag, text=None, **attributes):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    node = OxmlElement(tag)
    for key, value in attributes.items():
        node.set(qn("w:" + key), str(value))
    if text is not None:
        node.text = text
        node.set(qn("xml:space"), "preserve")
    return node


def _pieces(p) -> list[tuple[str, list]]:
    """Các dòng (ngăn bởi ngắt dòng) của một đoạn: (chữ, các run). Mỗi ngắt dòng được tách thành run riêng."""
    from docx.oxml.ns import qn
    for run in list(p.findall(qn("w:r"))):
        inner = [c for c in run if c.tag != qn("w:rPr")]
        if len(inner) > 1 and any(c.tag == qn("w:br") for c in inner):
            for c in inner:
                alone = _node("w:r")
                if (look := run.find(qn("w:rPr"))) is not None:
                    alone.append(copy.deepcopy(look))
                alone.append(c)
                run.addprevious(alone)
            p.remove(run)
    found = [("", [])]
    for child in p:
        if child.tag == qn("w:pPr"):
            continue
        if child.tag == qn("w:r") and child.find(qn("w:br")) is not None:
            found[-1][1].append(child)
            found.append(("", []))
            continue
        text = "".join(t.text or "" for t in child.iter(qn("w:t")))
        found[-1] = (found[-1][0] + text, found[-1][1] + [child])
    return found


def _break(nodes, at: int) -> None:
    """Chèn ngắt dòng trước ký tự thứ at của các run cho trước."""
    from docx.oxml.ns import qn
    seen = 0
    for t in [t for node in nodes for t in node.iter(qn("w:t"))]:
        value = t.text or ""
        if seen + len(value) > at:
            run = t.getparent()
            rest = copy.deepcopy(run)
            rest.find(qn("w:t")).text = value[at - seen:]
            t.text = value[:at - seen]
            stop = _node("w:r")
            stop.append(_node("w:br"))
            run.addnext(stop)
            stop.addnext(rest)
            return
        seen += len(value)


def _unglue(p, title: str, following: str) -> None:
    """Hai đề mục liền nhau bị nối vào một dòng: chèn ngắt dòng vào giữa."""
    for text, nodes in _pieces(p):
        if len(text) > 4 * len(title + following):
            continue
        cuts = [(a + b, space.end()) for space in re.finditer(" +", text)
                if (a := _same(title, text[:space.start()])) and (b := _same(following, text[space.end():]))]
        if cuts:
            _break(nodes, max(cuts)[1])
            return


def _cut(p, first: int, last: int):
    """Tách các dòng first..last của đoạn thành một đoạn riêng (đề mục hay bị dính với nội dung)."""
    from docx.oxml.ns import qn
    pieces = _pieces(p)
    parts = [x for x in (pieces[:first], pieces[first:last + 1], pieces[last + 1:]) if any(r for _t, r in x)]
    if len(parts) == 1:
        return p
    look = p.find(qn("w:pPr"))
    ends = look.find(qn("w:sectPr")) if look is not None else None
    made = []
    for k, part in enumerate(parts):
        new = _node("w:p")
        if look is not None:
            own = copy.deepcopy(look)
            for old in own.findall(qn("w:sectPr")):
                own.remove(old)
            if (space := own.find(qn("w:spacing"))) is not None:
                if k:
                    space.set(qn("w:before"), "0")
                if k < len(parts) - 1:
                    space.set(qn("w:after"), "0")
            if k == len(parts) - 1 and ends is not None:
                own.append(copy.deepcopy(ends))
            new.append(own)
        runs = [r for _text, group in part for r in group]
        if runs and runs[-1].find(qn("w:br")) is not None and k < len(parts) - 1:
            runs.pop()
        for r in runs:
            new.append(r)
        p.addprevious(new)
        made.append(new)
    p.getparent().remove(p)
    return made[1 if first else 0]


def _set_outline(p, level: int) -> None:
    from docx.oxml.ns import qn
    look = p.find(qn("w:pPr"))
    if look is None:
        look = _node("w:pPr")
        p.insert(0, look)
    for old in look.findall(qn("w:outlineLvl")):
        look.remove(old)
    node = _node("w:outlineLvl", val=level - 1)
    later = [c for c in look if c.tag in {qn("w:" + t) for t in ("divId", "cnfStyle", "rPr", "sectPr", "pPrChange")}]
    later[0].addprevious(node) if later else look.append(node)


def _join(paragraphs, i: int, title: str) -> None:
    """Đề mục dài xuống dòng hay bị chuyển thành nhiều đoạn: nối lại thành một."""
    from docx.oxml.ns import qn

    def words(p):
        return "".join(t.text or "" for t in p.iter(qn("w:t")))
    first, goal = paragraphs[i], _bare(title)
    text = words(first)
    if len(_bare(text)) < 12 or _same(title, text) or not goal.startswith(_bare(text)[:12]):
        return
    for count in range(1, 4):
        more = paragraphs[i + 1:i + 1 + count]
        before = [first, *more[:-1]]
        if len(more) < count or more[-1] is not before[-1].getnext() or more[-1].find(".//" + qn("w:sectPr")) is not None:
            return
        text += " " + words(more[-1])
        if _same(title, text) == 1.0:
            for p in more:
                if not words(first).endswith(" "):
                    gap = _node("w:r")
                    gap.append(_node("w:t", " "))
                    first.append(gap)
                for node in list(p):
                    if node.tag != qn("w:pPr"):
                        first.append(node)
                p.getparent().remove(p)
            del paragraphs[i + 1:i + 1 + count]
            return


def _link(body, blocks, scans=()) -> None:
    """Tìm đề mục trong thân bài của từng mục, đặt bookmark để mục lục nhảy tới được."""
    from docx.oxml.ns import qn
    paragraphs = list(body.iter(qn("w:p")))
    serial, position = 0, 0
    for block in blocks:
        listing = sum(bool(_LISTING.match(e.title)) for e in block) > len(block) / 2
        if listing:
            position = 0
        for k, e in enumerate(block):
            hit = None
            for i in range(position, len(paragraphs)):
                if k + 1 < len(block):
                    _unglue(paragraphs[i], e.title, block[k + 1].title)
                _join(paragraphs, i, e.title)
                pieces = _pieces(paragraphs[i])
                texts = [t.strip() for t, _r in pieces]
                for a in range(len(texts)):
                    scores = [(_same(e.title, " ".join(texts[a:b + 1])), -b)
                              for b in range(a, min(a + 5, len(texts)))] if texts[a] else []
                    if scores and max(scores)[0]:
                        hit = i, a, -max(scores)[1]
                        break
                if hit:
                    break
            if not hit:
                continue
            i, a, b = hit
            before, after = paragraphs[i].getprevious(), paragraphs[i].getnext()
            parent = paragraphs[i].getparent()
            heading = _cut(paragraphs[i], a, b)
            nodes = list(parent)
            start = nodes.index(before) + 1 if before is not None else 0
            stop = nodes.index(after) if after is not None else len(nodes)
            fresh = [n for n in nodes[start:stop] if n.tag == qn("w:p")]
            paragraphs[i:i + 1] = fresh
            position = i + fresh.index(heading) + (0 if listing else 1)
            if e.page in scans:  # số chương La Mã trong thân bài cũng hay bị đọc sai
                want = re.match(r"(?:chương|phần) ([IVX]+[:.]?)", e.title, re.I)
                first = next((t for t in heading.iter(qn("w:t")) if (t.text or "").strip()), None)
                if want and first is not None:
                    first.text = re.sub(r"^((?:chương|phần) )[A-Zl1|]{1,5}[:.]?(?= )", rf"\g<1>{want[1]}", first.text,
                                        flags=re.I)
            serial += 1
            e.anchor = f"_Toc{770000000 + serial}"
            at = 1 if heading.find(qn("w:pPr")) is not None else 0
            heading.insert(at, _node("w:bookmarkStart", id=9000 + serial, name=e.anchor))
            heading.append(_node("w:bookmarkEnd", id=9000 + serial))
            if not listing:
                _set_outline(heading, e.level)
                e.outlined = True


def check_numbers(doc, blocks, scans=()) -> int | None:
    """Đối chiếu số trang với chỗ đề mục thật sự nằm. Trả về độ lệch (số ghi − thứ tự trang), None = không rõ.

    Số do OCR đọc mà không khớp thì lấy theo vị trí thật.
    """
    last = max(b[0].page for b in blocks)
    texts = {}
    for page in doc:
        if page.number not in {b[0].page for b in blocks}:
            rows = [line.text for line in _lines(page)]
            texts[page.number] = rows + [f"{a} {b}" for a, b in zip(rows, rows[1:])]
    where = {}
    for block in blocks:
        current = last + 1
        for k, e in enumerate(block):
            for n in range(current, len(doc)):
                if any(_same(e.title, text) for text in texts.get(n, ())):
                    where[id(e)] = current = n
                    break
    shifts = Counter(int(e.number) - (where[id(e)] + 1) for b in blocks for e in b
                     if id(e) in where and e.number.isdigit())
    if not shifts:
        return None
    shift, votes = shifts.most_common(1)[0]
    if votes < 3 or votes < 0.7 * sum(shifts.values()):
        return None
    for block in blocks:
        if block[0].page in scans:
            for e in block:
                if id(e) in where:
                    e.number = str(where[id(e)] + 1 + shift)
    return shift


def _family(font: str) -> str:
    name = re.split(r"[-,]", font.split("+")[-1])[0]
    name = re.sub(r"(PS)?(MT)?$", "", name)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name) or "Times New Roman"


def _look(e: Entry):
    look = _node("w:rPr")
    name = _family(e.font)
    look.append(_node("w:rFonts", ascii=name, hAnsi=name, eastAsia=name, cs=name))
    if e.bold:
        look.append(_node("w:b"))
    if e.italic:
        look.append(_node("w:i"))
    if e.color:
        look.append(_node("w:color", val=f"{e.color:06X}"))
    look.append(_node("w:sz", val=round(e.size * 2)))
    look.append(_node("w:szCs", val=round(e.size * 2)))
    return look


def _run(e: Entry, node):
    run = _node("w:r")
    run.append(_look(e))
    run.append(node)
    return run


def _code(e, text) -> list:
    return [_run(e, _node("w:fldChar", fldCharType="begin")), _run(e, _node("w:instrText", text)),
            _run(e, _node("w:fldChar", fldCharType="separate"))]


def _shape(e: Entry, left: float, width: float, pitch: float) -> list:
    """Tab, giãn dòng, thụt lề của một dòng mục lục (dùng cho cả đoạn và style)."""
    tabs = _node("w:tabs")
    tabs.append(_node("w:tab", val="right", leader="dot", pos=round((e.x1 - left) * 20)))
    inner = e.rects[1].y0 - e.rects[0].y0 if len(e.rects) > 1 else 1.15 * e.size  # giữa các dòng của một mục
    inner = max(min(inner, pitch), 1.05 * e.size)
    # Số trang có thể nằm hơi ra ngoài lề phải mà bộ chuyển ước lượng
    return [tabs, _node("w:spacing", before=0, after=max(round((pitch - inner) * 20), 0), line=round(inner * 20),
                                lineRule="exact"),
            _node("w:ind", left=max(round((e.x0 - left) * 20), 0), right=round((width - (e.x1 - left)) * 20)),
            _node("w:jc", val="left")]


def put_back(document, blocks, shift: int | None, scans=()) -> list[str]:
    """Thay các dấu mốc bằng mục lục thật. Trả về cảnh báo."""
    from docx.oxml.ns import qn
    body, warnings = document.element.body, []
    marks: dict = {}
    for k in range(len(blocks)):
        # Dấu mốc có thể dính vào đoạn phía trên (tiêu đề “MỤC LỤC”): tách riêng ra
        for p in list(body.iter(qn("w:p"))):
            for text, nodes in _pieces(p):
                if (at := text.find(MARK.format(k))) > 0:
                    _break(nodes, at)
            texts = [text for text, _runs in _pieces(p)]
            own = [i for i, text in enumerate(texts) if MARK.format(k) in text]
            if own:
                marks.setdefault(k, []).append(_cut(p, own[0], own[-1]))
    if len(marks) < len(blocks):
        raise ValueError("mất dấu mốc của mục lục")
    _link(body, blocks, scans)
    _heading_styles(document, blocks)
    main = [b for b in blocks if sum(e.outlined for e in b)]
    # Chỉ gói thành trường mục lục khi mọi mục đều có đề mục, để bấm cập nhật không làm mất mục nào
    whole = len(blocks) == 1 and all(e.outlined for e in blocks[0])
    styles = document.styles.element
    for k, block in enumerate(blocks):
        mark = marks[k][0]
        _drop_between(mark, marks[k][-1])
        section = next((s for s in body.iter(qn("w:sectPr")) if _comes_after(body, mark, s)), body.find(qn("w:sectPr")))
        size, margin = section.find(qn("w:pgSz")), section.find(qn("w:pgMar"))
        left = int(margin.get(qn("w:left"))) / 20
        width = int(size.get(qn("w:w"))) / 20 - left - int(margin.get(qn("w:right"))) / 20
        if any(a.tag == qn("w:tc") for a in mark.iterancestors()):
            left = min(e.x0 for e in block)
            width = max(e.x1 for e in block) - left
        right = max(e.x1 for e in block)
        gaps = sorted(b.base - a.base for a, b in zip(block, block[1:]) if len(b.rects) == 1)
        pitch = gaps[len(gaps) // 2] if gaps else 1.3 * block[0].size
        made = []
        for n, e in enumerate(block):
            e.x1 = right
            name = f"TOC{e.level}"
            if not any(s.get(qn("w:styleId")) == name for s in styles.findall(qn("w:style"))):
                style = _node("w:style", type="paragraph", styleId=name)
                style.append(_node("w:name", val=f"toc {e.level}"))
                style.append(_node("w:uiPriority", val=39))
                shape = _node("w:pPr")
                shape.extend(_shape(e, left, width, pitch))
                style.extend([shape, _look(e)])
                styles.append(style)
            p, look = _node("w:p"), _node("w:pPr")
            look.append(_node("w:pStyle", val=name))
            look.extend(_shape(e, left, width, pitch))
            p.append(look)
            if whole and n == 0:
                p.extend(_code(e, f' TOC \\o "1-{max(x.level for x in block)}" \\h \\z \\u '))
            holder = _node("w:hyperlink", anchor=e.anchor, history=1) if e.anchor else p
            holder.append(_run(e, _node("w:t", e.title)))
            holder.append(_run(e, _node("w:tab")))
            if e.anchor and shift is not None and e.number.isdigit():
                holder.extend(_code(e, f" PAGEREF {e.anchor} \\h "))
                holder.append(_run(e, _node("w:t", e.number)))
                holder.append(_run(e, _node("w:fldChar", fldCharType="end")))
            else:
                holder.append(_run(e, _node("w:t", e.number)))
            if holder is not p:
                p.append(holder)
            if whole and n == len(block) - 1:
                p.append(_run(e, _node("w:fldChar", fldCharType="end")))
            made.append(p)
        old = mark.find(qn("w:pPr"))
        if old is not None and (space := old.find(qn("w:spacing"))) is not None:
            made[0].find(qn("w:pPr")).find(qn("w:spacing")).set(qn("w:before"), space.get(qn("w:before")) or "0")
        if old is not None and (ends := old.find(qn("w:sectPr"))) is not None:
            made[-1].find(qn("w:pPr")).append(ends)
        for p in made:
            mark.addprevious(p)
        rest = [t for t in mark.iter(qn("w:t"))]
        for t in rest:
            t.text = (t.text or "").replace(MARK.format(k), "")
        if not "".join(t.text for t in rest).strip():
            mark.getparent().remove(mark)
        blank = [e.title for e in block if not e.number]
        if blank:
            warnings.append(f"Mục lục: không đọc được số trang của “{blank[0]}”"
                            + (f" và {len(blank) - 1} mục khác" if len(blank) > 1 else ""))
    if shift and any(e.outlined and e.number.isdigit() for b in main for e in b):
        # Bìa, mục lục không tính số trang: để Word đếm giống bản gốc khi cập nhật mục lục
        section, start = next(iter(body.iter(qn("w:sectPr")))), 1 + shift
        if start < 0:  # đếm lại từ trang có đề mục đầu tiên (mỗi trang PDF là một phần riêng)
            e = next(e for b in main for e in b if e.outlined and e.number.isdigit())
            heading = next(n for n in body.iter(qn("w:bookmarkStart")) if n.get(qn("w:name")) == e.anchor).getparent()
            section = next(n for n in body.iter(qn("w:sectPr")) if _comes_after(body, heading, n))
            start = int(e.number)
        for old in section.findall(qn("w:pgNumType")):
            section.remove(old)
        node, spot = _node("w:pgNumType", start=start), section.find(qn("w:cols"))
        spot.addprevious(node) if spot is not None else section.append(node)
    return warnings


_LOOK_ORDER = ("rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof "
               "snapToGrid vanish webHidden color spacing w kern position sz szCs").split()


def _heading_styles(document, blocks) -> None:
    """Đưa định dạng của đề mục vào kiểu Heading 1, 2…, để Word cập nhật mục lục theo đúng kiểu chữ mục lục."""
    from docx.oxml.ns import qn
    body, styles = document.element.body, document.styles.element
    levels = {e.anchor: e.level for b in blocks for e in b if e.outlined}
    groups: dict[int, list] = {}
    for start in body.iter(qn("w:bookmarkStart")):
        if start.get(qn("w:name")) in levels:
            groups.setdefault(levels[start.get(qn("w:name"))], []).append(start.getparent())

    def props(run) -> dict:
        look = run.find(qn("w:rPr"))
        return {} if look is None else {c.tag: tuple(sorted(c.attrib.items())) for c in look}
    kept = [qn("w:" + t) for t in ("rFonts", "b", "i", "color", "sz")]
    for level, headings in groups.items():
        runs = [r for p in headings for r in p.iter(qn("w:r")) if r.find(qn("w:t")) is not None]
        votes: Counter = Counter()
        for r in runs:
            have = props(r)
            votes[tuple((t, have[t]) for t in kept if t in have)] += len(r.find(qn("w:t")).text or "")
        shared = dict(votes.most_common(1)[0][0])
        name = f"Heading{level}"
        for old in [s for s in styles.findall(qn("w:style")) if s.get(qn("w:styleId")) == name]:
            styles.remove(old)
        style = _node("w:style", type="paragraph", styleId=name)
        style.append(_node("w:name", val=f"heading {level}"))
        style.append(_node("w:basedOn", val="Normal"))
        style.append(_node("w:next", val="Normal"))
        style.append(_node("w:uiPriority", val=9))
        style.append(_node("w:qFormat"))
        shape, look = _node("w:pPr"), _node("w:rPr")
        shape.append(_node("w:outlineLvl", val=level - 1))
        for tag, values in shared.items():
            node = _node("w:" + tag.split("}")[1])
            for key, value in values:
                node.set(key, value)
            look.append(node)
        style.extend([shape, look])
        styles.append(style)
        for r in runs:
            have, own = props(r), r.find(qn("w:rPr"))
            for tag in kept:
                if tag in have and have[tag] == shared.get(tag):
                    own.remove(own.find(tag))
                elif tag in shared and tag not in have and tag in (qn("w:b"), qn("w:i"), qn("w:color")):
                    if own is None:
                        r.insert(0, own := _node("w:rPr"))
                    short = tag.split("}")[1]
                    node = _node("w:" + short, val="auto" if short == "color" else "0")
                    later = {qn("w:" + t) for t in _LOOK_ORDER[_LOOK_ORDER.index(short) + 1:]}
                    spot = next((c for c in own if c.tag in later), None)
                    spot.addprevious(node) if spot is not None else own.append(node)
        for p in headings:
            shape = p.find(qn("w:pPr"))
            for old in shape.findall(qn("w:pStyle")) + shape.findall(qn("w:outlineLvl")):
                shape.remove(old)
            shape.insert(0, _node("w:pStyle", val=name))


def _drop_between(first, last) -> None:
    """Bỏ khoảng trống và dấu mốc thứ hai; giữ lại ngắt phần nếu có."""
    from docx.oxml.ns import qn
    if first is last or first.getparent() is not last.getparent():
        return
    while (node := first.getnext()) is not None:
        ends = node.find(qn("w:pPr") + "/" + qn("w:sectPr"))
        if ends is not None:
            if node is not last:
                return
            if (look := first.find(qn("w:pPr"))) is None:
                first.insert(0, look := _node("w:pPr"))
            look.append(ends)
        node.getparent().remove(node)
        if node is last:
            return


def _comes_after(body, mark, section) -> bool:
    """section là phần chứa mark: sectPr đầu tiên đứng từ mark trở đi."""
    top = mark
    while top.getparent() is not body:
        top = top.getparent()
    other = section
    while other.getparent() is not body:
        other = other.getparent()
    return body.index(other) >= body.index(top)
