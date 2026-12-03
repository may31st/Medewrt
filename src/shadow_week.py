"""Chạy bóng (giai đoạn F, X12): cắt tuần và dựng báo cáo từ cùng một dữ liệu trên SQLite và PostgreSQL, rồi so.

    python -X utf8 -B src/shadow_week.py --week 2026-11-23 --out <thư mục> [--load] [--url-env MEDIREPORT_SHADOW_URL]

- PostgreSQL đích là database bóng (--url-env, mặc định MEDIREPORT_DATABASE_URL). Mặc định chỉ kiểm nó khớp SQLite
  (sqlite_to_pg.check); --load nạp lại app, delivery, collection bằng `load --replace` trước (X12). Đừng trỏ --load vào
  database đang chạy thật.
- Với mỗi backend: (1) cắt tuần như `collect.py export --window-from .. --exclude-reported` với snapshot_at cố định
  (mặc định snapshot_at và previous_cutoff của manifest tuần đó trong data/weekly), (2) dựng báo cáo như
  `weekly_report.py build` (variant chính thức, history và gated_counts đọc từ DB) từ snapshot vừa cắt, và (3) dựng lại
  từ snapshot đã chốt trong data/weekly. Jev và Luna ghim vào bộ đệm (bench.models): không gọi mô hình, câu thiếu
  đệm đếm vào pinned_misses ở cả hai bên. Tra OpenAlex/YouTube chỉ đọc bộ đệm.
- So từng cặp: snapshot (từng byte), manifest (bỏ trường giờ, chi phí, số lượt gọi), decisions.json, merges.json, mọi ô
  của BC53.xlsx, thân email. Sau cùng kiểm lại SQLite vẫn khớp PostgreSQL (dữ liệu không đổi giữa chừng).
Không gửi email; không ghi vào data/ hay reports/: mọi file ra nằm trong --out. Kết quả: <out>/shadow.json.
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path

import store

ROOT = Path(__file__).resolve().parents[1]
WEEKLY = ROOT / "data" / "weekly"
DOMAINS = ("app", "delivery", "collection")
VOLATILE = {"built_at", "langfuse", "cost_usd", "calls", "stage_ms", "stage_calls", "elapsed_ms", "snapshot_dir"}  # mọi tầng


def snapshot_name(monday):
    return f"items-{monday}_{monday + timedelta(days=6)}"


def cut(monday, out_dir, snapshot_at, previous_cutoff):
    """collect.py export của lịch thứ Hai, ghi vào out_dir, với giờ chụp cố định."""
    import collect

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return snapshot_at.astimezone(tz) if tz else snapshot_at

    out_dir.mkdir(parents=True, exist_ok=True)
    argv = ["collect.py", "export", "--window-from", str(monday), "--window-through", str(monday + timedelta(days=6)),
            "--exclude-reported", "--output", str(out_dir / (snapshot_name(monday) + ".jsonl"))]
    if previous_cutoff:
        argv[4:4] = ["--previous-cutoff", previous_cutoff.isoformat()]
    saved = sys.argv, collect.datetime
    sys.argv, collect.datetime = argv, Fixed
    try:
        code = collect.main()
    finally:
        sys.argv, collect.datetime = saved
    if code not in (0, None):
        raise RuntimeError(f"cắt tuần trả mã {code}")
    return out_dir


def build(monday, snapshot_dir, out_dir):
    """weekly_report.build như bản chính thức, mô hình ghim vào bộ đệm, tra quốc gia chỉ đọc bộ đệm."""
    import bench
    import screen
    import weekly_report as W

    def offline(*_):
        raise OSError("chạy bóng: không tra mạng")
    jev, luna, pinned_jev, pinned_luna = bench.models(False)
    _, manifest = W.build(monday, jev=jev, luna=luna, out_dir=out_dir, snapshot_dir=snapshot_dir, cache=screen.Cache(),
                          variant=W.OFFICIAL_VARIANT, scope_jev=jev, selective_scope=True, sjf_only=True, detail_jev=jev,
                          author_country=W.AuthorCountry(fetch=offline),
                          channel_country=W.YouTubeChannels(fetch=offline, key="offline"))
    return dict(in_file=manifest["in_file"], routes=manifest["routes"],
                pinned_misses=dict(jev=dict(pinned_jev.misses), luna=dict(pinned_luna.misses)))


def _stable(value):
    """Bỏ các trường đổi theo giờ chạy ở mọi tầng (scope_routing.elapsed_ms...)."""
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_stable(v) for v in value]
    return value


def _manifest(path):
    return _stable(json.loads(path.read_text(encoding="utf-8-sig")))


def _xlsx(path):
    from io import BytesIO
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(path) if isinstance(path, bytes) else path, read_only=True)
    return {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)] for sheet in book.worksheets}


def _eml(path):
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    def content(part):
        if part.get_content_maintype() == "text":
            return part.get_content()
        data = part.get_payload(decode=True)
        return _xlsx(data) if part.get_content_subtype().endswith("spreadsheetml.sheet") else data  # zip mang giờ ghi
    parts = [(p.get_content_type(), content(p)) for p in message.walk() if not p.is_multipart()]
    return dict(subject=message["Subject"], parts=parts)


def compare_dirs(a, b):
    """{file: True/False hoặc mô tả lệch} cho mọi file hai thư mục có."""
    out = {}
    names = sorted({p.name for p in a.iterdir()} | {p.name for p in b.iterdir()})
    for name in names:
        pa, pb = a / name, b / name
        if not (pa.exists() and pb.exists()):
            out[name] = f"chỉ có ở {'SQLite' if pa.exists() else 'PostgreSQL'}"
            continue
        if name.endswith("manifest.json"):
            x, y = _manifest(pa), _manifest(pb)
            out[name] = True if x == y else sorted(k for k in set(x) | set(y) if x.get(k) != y.get(k))
        elif name.endswith(".xlsx"):
            x, y = _xlsx(pa), _xlsx(pb)
            out[name] = True if x == y else sorted(s for s in set(x) | set(y) if x.get(s) != y.get(s))
        elif name.endswith(".eml"):
            out[name] = _eml(pa) == _eml(pb)
        else:
            out[name] = pa.read_bytes() == pb.read_bytes()
    return out


def run(monday, out, url, load=False, snapshot_at=None, previous_cutoff=None):
    import sqlite_to_pg
    frozen = WEEKLY / (snapshot_name(monday) + ".manifest.json")
    if snapshot_at is None:
        if not frozen.exists():
            raise SystemExit(f"thiếu {frozen.name}: truyền --snapshot-at")
        meta = json.loads(frozen.read_text(encoding="utf-8-sig"))
        snapshot_at = datetime.fromisoformat(meta["snapshot_at"])
        previous_cutoff = previous_cutoff or (datetime.fromisoformat(meta["previous_cutoff"])
                                              if meta.get("previous_cutoff") else None)
    report = dict(week=str(monday), snapshot_at=snapshot_at.isoformat(), previous_cutoff=previous_cutoff and
                  previous_cutoff.isoformat(), sync={}, runs={}, compare={})
    for schema in DOMAINS:
        files = sqlite_to_pg.sources(schema)
        rep = (sqlite_to_pg.load(url, schema, files, replace=True) if load else sqlite_to_pg.check(url, schema, files))
        report["sync"][schema] = rep["ok"]
        if not rep["ok"]:
            raise SystemExit(f"PostgreSQL chưa khớp SQLite ở miền {schema}: chạy lại với --load (database bóng)")
    saved = {k: os.environ.get(k) for k in ("MEDIREPORT_DB", "MEDIREPORT_DATABASE_URL", "BC53_LANGFUSE")}
    try:
        os.environ["BC53_LANGFUSE"] = "0"
        for backend in ("sqlite", "postgres"):
            os.environ["MEDIREPORT_DB"] = backend
            os.environ["MEDIREPORT_DATABASE_URL"] = url
            base = out / backend
            cut(monday, base / "weekly", snapshot_at, previous_cutoff)
            report["runs"][backend] = dict(cut=build(monday, base / "weekly", base / "report-cut"),
                                           frozen=build(monday, WEEKLY, base / "report-frozen"))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    for part in ("weekly", "report-cut", "report-frozen"):
        report["compare"][part] = compare_dirs(out / "sqlite" / part, out / "postgres" / part)
    report["sync_after"] = {schema: sqlite_to_pg.check(url, schema, sqlite_to_pg.sources(schema))["ok"]
                            for schema in DOMAINS}
    report["ok"] = (all(v is True for part in report["compare"].values() for v in part.values())
                    and report["runs"]["sqlite"] == report["runs"]["postgres"] and all(report["sync_after"].values()))
    (out / "shadow.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--week", type=date.fromisoformat, required=True, help="thứ Hai của tuần báo cáo")
    parser.add_argument("--out", type=Path, required=True, help="thư mục ra (không nằm trong data/ hay reports/)")
    parser.add_argument("--load", action="store_true", help="nạp lại app, delivery, collection vào database bóng")
    parser.add_argument("--url-env", default="MEDIREPORT_DATABASE_URL", help="tên biến chứa chuỗi kết nối database bóng")
    parser.add_argument("--snapshot-at", type=datetime.fromisoformat, help="giờ chụp; mặc định lấy từ manifest tuần")
    parser.add_argument("--previous-cutoff", type=datetime.fromisoformat)
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if args.week.weekday():
        parser.error("--week phải là thứ Hai")
    if any(out.is_relative_to(ROOT / d) for d in ("data", "reports")):
        parser.error("--out không được nằm trong data/ hay reports/")
    report = run(args.week, out, store.database_url(args.url_env), args.load, args.snapshot_at, args.previous_cutoff)
    print(json.dumps({k: v for k, v in report.items() if k != "runs"}, ensure_ascii=False, indent=1))
    print(json.dumps(report["runs"], ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
