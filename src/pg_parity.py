"""So đầu ra dashboard giữa SQLite và PostgreSQL trên cùng dữ liệu (giai đoạn G, 08/12/2026).

    python -X utf8 -B src/pg_parity.py run --backend sqlite --out /tmp/a.json
    python -X utf8 -B src/pg_parity.py run --backend postgres --url-env MEDIREPORT_SHADOW_URL --out /tmp/b.json
    python -X utf8 -B src/pg_parity.py diff /tmp/a.json /tmp/b.json

`run` gọi các hàm mà API GET của dashboard dùng (dashboard_server.py, bảng route), mỗi hàm một mục; lỗi được ghi
thành `{"error": "<kiểu lỗi>: ..."}` để một bên lỗi mà bên kia không lỗi cũng tính là khác. Mỗi backend một tiến trình
(bộ đệm của dashboard_data không lẫn). Các trường giờ đọc/giờ dựng bị bỏ trước khi so. Chỉ đọc: không ghi DB, không
gửi gì. Kết quả `diff`: {"same": [...], "different": {mục: đường dẫn khác đầu tiên}}; mã thoát 1 khi có khác."""
import argparse
import json
import os
import sys
from pathlib import Path

VOLATILE = {"read_at", "generated_at", "built_at", "now", "elapsed_ms", "checked_at", "server_time"}
ADMIN = {"role": "admin", "email": None, "name": "parity"}


def calls():
    import dashboard_data as data
    import story_review
    import subscriptions
    import url_blocklist
    import watchlist
    periods = data.periods()
    latest = periods.get("latest") if isinstance(periods, dict) else None
    week = latest if isinstance(latest, str) else None
    out = {
        "periods": lambda: periods,
        "overview": lambda: data.overview(None),
        "sources": data.sources_view,
        "articles": data.articles,
        "recipients": data.recipients_view,
        "blocklist": url_blocklist.view,
        "runs": lambda: data.run_history_view(None, None),
        "runs_all": lambda: data.run_history_view(None, None, all_weeks=True),
        "pipeline": lambda: data.pipeline(None, compact=True),
        "country_trends": lambda: data.country_trends(None),
        "story_review": lambda: story_review.view({"week": week}),
        "watch": watchlist.overview,
        "subscriptions": lambda: subscriptions.list_view(ADMIN, None),
        "notifications": lambda: subscriptions.notifications(ADMIN),
    }
    for page in ("overview", "trends", "report", "sources", "articles", "pipeline", "review", "watch", "profiles"):
        out[f"bottlenecks_{page}"] = (lambda p: lambda: data.bottlenecks(p, week))(page)
    return out


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def run(backend, url_env):
    os.environ["MEDIREPORT_DB"] = backend
    os.environ["BC53_LANGFUSE"] = "0"
    if backend == "postgres" and url_env != "MEDIREPORT_DATABASE_URL":
        import store
        os.environ["MEDIREPORT_DATABASE_URL"] = store.database_url(url_env)
    result = {}
    for name, call in calls().items():
        try:
            result[name] = _clean(json.loads(json.dumps(call(), ensure_ascii=False, default=str)))
        except Exception as exc:  # một bên lỗi mà bên kia không lỗi cũng là khác
            result[name] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    return result


def first_difference(a, b, path="$"):
    if type(a) is not type(b):
        return f"{path}: {type(a).__name__} != {type(b).__name__}"
    if isinstance(a, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                return f"{path}.{key}: chỉ có ở {'B' if key not in a else 'A'}"
            found = first_difference(a[key], b[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: {len(a)} != {len(b)} phần tử"
        for i, (x, y) in enumerate(zip(a, b)):
            found = first_difference(x, y, f"{path}[{i}]")
            if found:
                return found
        return None
    return None if a == b else f"{path}: {str(a)[:80]!r} != {str(b)[:80]!r}"


def diff(a, b):
    same, different = [], {}
    for name in sorted(set(a) | set(b)):
        found = first_difference(a.get(name), b.get(name))
        (different.__setitem__(name, found) if found else same.append(name))
    return {"same": same, "different": different}


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    r = sub.add_parser("run")
    r.add_argument("--backend", choices=("sqlite", "postgres"), required=True)
    r.add_argument("--url-env", default="MEDIREPORT_DATABASE_URL")
    r.add_argument("--out", type=Path, required=True)
    d = sub.add_parser("diff")
    d.add_argument("a", type=Path)
    d.add_argument("b", type=Path)
    args = parser.parse_args(argv)
    if args.action == "run":
        result = run(args.backend, args.url_env)
        args.out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        errors = {k: v["error"] for k, v in result.items() if isinstance(v, dict) and set(v) == {"error"}}
        print(json.dumps({"backend": args.backend, "calls": len(result), "errors": errors}, ensure_ascii=False))
        return 0
    report = diff(*(json.loads(p.read_text(encoding="utf-8")) for p in (args.a, args.b)))
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 1 if report["different"] else 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
