"""Danh sách file cần xử lý và báo cáo, dùng chung cho giao diện và dòng lệnh."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import pdf_engine as eng

OUT_NAME = "DA_SUA"


def expand(paths) -> list[Path]:
    """Nhận file hoặc thư mục, trả về danh sách PDF."""
    found: list[Path] = []
    for p in map(Path, paths):
        found += sorted(p.glob("*.pdf")) if p.is_dir() else [p]
    return list(dict.fromkeys(found))


def read_list(path) -> list[dict]:
    """Đọc CSV có các cột: file, nhan, ky_hieu_cu, ky_hieu_moi, trang."""
    base = Path(path).resolve().parent
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise eng.PdfEditError("File danh sách phải lưu dạng CSV UTF-8.") from None
    except OSError as exc:
        raise eng.PdfEditError(f"Không đọc được danh sách: {exc}") from exc
    header = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=header.count)
    rows = []
    for raw in csv.DictReader(text.splitlines(), delimiter=delimiter):
        row = {(k or "").strip().lower(): (v or "").strip()
               for k, v in raw.items() if isinstance(v, (str, type(None)))}
        if row.get("file"):
            rows.append({"file": str(base / row["file"]),
                         "label": str(base / row["nhan"]) if row.get("nhan") else "",
                         "old": row.get("ky_hieu_cu", ""), "new": row.get("ky_hieu_moi", ""),
                         "pages": row.get("trang", "")})
    if not rows:
        raise eng.PdfEditError("Danh sách trống hoặc thiếu cột “file”.")
    return rows


def write_report(folder, results) -> Path:
    path = eng.free_path(Path(folder) / f"bao_cao_{datetime.now():%Y%m%d_%H%M%S}.csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Trạng thái", "File gốc", "File kết quả", "Ký hiệu cũ", "Ký hiệu mới",
                    "Số chỗ thay", "Thay văn bản", "Số trang", "Số trang dán nhãn", "Font", "Ghi chú",
                    "Số trang đánh số", "Số trang có watermark"])
        for r in results:
            w.writerow([r.status, r.source, r.output, r.old, r.new, r.replaced,
                        "; ".join(f"{a} → {b}: {n}" for a, b, n in r.texts), r.pages, r.stamped,
                        "; ".join(r.fonts), " | ".join([r.error] * bool(r.error) + r.warnings),
                        r.numbered, r.marked])
    return path
