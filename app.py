"""Công cụ PDF: đóng nhãn, thay chữ, tách, gộp, chuyển sang Word.

Không có tham số: mở giao diện. Có tham số: chạy dòng lệnh (xem --help).
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

import pdf_engine as eng
from jobs import OUT_NAME, expand, read_list, write_report


# -------------------------------------------------------------------- dòng lệnh
def run_tool_cli(argv) -> int:
    """Các lệnh: tach, gop, word."""
    import pdf_tools
    ap = argparse.ArgumentParser(prog="app.py")
    commands = ap.add_subparsers(dest="command", required=True)
    p = commands.add_parser("tach", help="tách PDF")
    p.add_argument("--file", nargs="+", required=True)
    kind = p.add_mutually_exclusive_group()
    kind.add_argument("--moi-n", metavar="N", help="cứ N trang thành một file")
    kind.add_argument("--khoang", metavar="1-3,4-6", help="mỗi khoảng thành một file")
    kind.add_argument("--lay", metavar="1,3,5-8", help="lấy các trang này ra một file")
    p.add_argument("--ra")
    p = commands.add_parser("gop", help="gộp PDF theo thứ tự đã liệt kê")
    p.add_argument("--file", nargs="+", required=True)
    p.add_argument("--ra", required=True, help="file kết quả .pdf")
    p.add_argument("--khong-muc-luc", action="store_true")
    p = commands.add_parser("word", help="chuyển PDF sang Word")
    p.add_argument("--file", nargs="+", required=True)
    p.add_argument("--trang", default="")
    p.add_argument("--ra")
    p.add_argument("--khong-ocr", action="store_true", help="giữ trang scan dạng ảnh")
    for p in commands.choices.values():
        p.add_argument("--mat-khau", default="")
    a = ap.parse_args(argv)
    files, failed = expand(a.file), False
    if a.command == "gop":
        try:
            path, count, notes = pdf_tools.merge([(str(f), "") for f in files], a.ra,
                                                 not a.khong_muc_luc, a.mat_khau)
            print(f"Đã gộp {len(files)} file, {count} trang => {path}")
            print(*(f"    ! {n}" for n in notes), sep="\n", end="\n" if notes else "")
        except eng.PdfEditError as exc:
            print(f"LỖI: {exc}")
            failed = True
        return int(failed)
    for f in files:
        try:
            if a.command == "tach":
                mode, value = next(((m, v) for m, v in (("every", a.moi_n), ("ranges", a.khoang),
                                                        ("pick", a.lay)) if v is not None), ("each", ""))
                outputs, notes = pdf_tools.split(f, a.ra or f.parent / "DA_TACH", mode, value, a.mat_khau)
            else:
                path, notes = pdf_tools.to_word(f, a.ra or f.parent / "DA_CHUYEN_WORD",
                                                a.trang, a.mat_khau, not a.khong_ocr)
                outputs = [path]
            print(f"XONG: {f}")
            for line in [f"    ! {n}" for n in notes] + [f"    => {o}" for o in outputs]:
                print(line)
        except eng.PdfEditError as exc:
            print(f"LỖI: {f}\n    ! {exc}")
            failed = True
    return int(failed)


def run_cli(argv) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if argv[0] in ("tach", "gop", "word"):
        return run_tool_cli(argv)
    ap = argparse.ArgumentParser(description="Đóng nhãn footer và thay ký hiệu trong PDF",
                                 epilog="Lệnh khác: tach, gop, word (xem: app.py tach --help)")
    ap.add_argument("--file", nargs="+", default=[], help="file PDF hoặc thư mục cần sửa")
    ap.add_argument("--nhan", default="", help="file nhãn (PDF, PNG, JPG, SVG)")
    ap.add_argument("--moi", default="", help="ký hiệu mới")
    ap.add_argument("--cu", default="", help="ký hiệu cũ (bỏ trống để tự nhận diện)")
    ap.add_argument("--thay", nargs=2, action="append", default=[], metavar=("TIM", "THAY"),
                    help='tìm và thay văn bản, ví dụ: --thay "Công Ty A" "Bên A" (dùng được nhiều lần)')
    ap.add_argument("--phan-biet-hoa", action="store_true",
                    help="chỉ thay chỗ viết hoa/thường giống hệt")
    ap.add_argument("--khong-giu-hoa", action="store_true",
                    help="không tự viết hoa toàn bộ khi chữ gốc viết hoa toàn bộ")
    ap.add_argument("--ds", help="CSV: file;nhan;ky_hieu_cu;ky_hieu_moi;trang")
    ap.add_argument("--trang", default="",
                    help="trang cần dán nhãn: 1,3,5-8 | dau | cuoi | le | chan (mặc định: tất cả)")
    ap.add_argument("--ra", help=f"thư mục kết quả (mặc định: {OUT_NAME} cạnh file gốc)")
    ap.add_argument("--vi-tri", choices=["auto", "trai", "giua", "phai"], default="auto")
    ap.add_argument("--toa-do", nargs=2, type=float, metavar=("NGANG", "DOC"),
                    help="vị trí tuỳ ý theo %%: 0 0 = góc trên trái, 100 100 = góc dưới phải")
    ap.add_argument("--rong", type=float, help="chiều rộng nhãn (mm)")
    ap.add_argument("--cao", type=float, help="chiều cao nhãn (mm)")
    ap.add_argument("--cach-day", type=float, default=6.0, help="khoảng cách tới mép dưới (mm)")
    ap.add_argument("--mat-khau", default="", help="mật khẩu PDF (nếu có)")
    a = ap.parse_args(argv)
    try:
        jobs = read_list(a.ds) if a.ds else []
    except eng.PdfEditError as exc:
        ap.error(str(exc))
    jobs += [{"file": str(p), "label": "", "old": "", "new": "", "pages": ""}
             for p in expand(a.file)]
    if not jobs:
        ap.error("chưa có file PDF nào (--file hoặc --ds)")
    align = {"auto": "auto", "trai": "left", "giua": "center", "phai": "right"}[a.vi_tri]
    options = eng.LabelOptions(align, a.rong, a.cao, a.cach_day)
    if a.toa_do:
        if not all(0 <= v <= 100 for v in a.toa_do):
            ap.error("--toa-do phải nằm trong khoảng 0 đến 100")
        options.align, options.pos = "custom", (a.toa_do[0] / 100, a.toa_do[1] / 100)
    try:
        eng.parse_pages(a.trang, 1)
    except eng.PdfEditError as exc:
        ap.error(str(exc))
    results = []
    for i, job in enumerate(jobs, 1):
        out = a.ra or Path(job["file"]).parent / OUT_NAME
        r = eng.process(job["file"], out, job["new"] or a.moi, job["old"] or a.cu,
                        job["label"] or a.nhan,
                        dataclasses.replace(options, pages=job["pages"] or a.trang), a.mat_khau,
                        a.thay, not a.phan_biet_hoa, not a.khong_giu_hoa)
        results.append(r)
        print(f"[{i}/{len(jobs)}] {r.status}: {job['file']}")
        if r.new and not r.error:
            print(f"    {r.old} -> {r.new}: {r.replaced} chỗ; font: {', '.join(r.fonts)}")
        for find, put, n in r.texts:
            print(f"    “{find}” -> “{put}”: {n} chỗ")
        for note in [r.error] * bool(r.error) + r.warnings:
            print(f"    ! {note}")
        if r.stamped:
            print(f"    Dán nhãn {r.stamped}/{r.pages} trang")
        if r.output:
            print(f"    => {r.output}")
    print("Báo cáo:", write_report(a.ra or Path(jobs[0]["file"]).parent / OUT_NAME, results))
    return 1 if any(r.error for r in results) else 0


def run_gui() -> int:
    from gui import main
    main()
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--doc-chu"]:  # tiến trình đọc chữ của bản .exe
        import ocr
        ocr._serve(int(sys.argv[2]), int(sys.argv[3]))
        sys.exit(0)
    sys.exit(run_cli(sys.argv[1:]) if len(sys.argv) > 1 else run_gui())
