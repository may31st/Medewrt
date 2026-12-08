"""Mục Theo dõi và Lịch theo dõi: nhận loại link, đọc giá, so bản chụp, bài đăng, Excel, Lịch riêng."""
import json
from datetime import date, datetime, timedelta

import pytest

import subscriptions as sub
import watchlist as w

NOW = datetime.fromisoformat("2026-12-03T06:00:00+07:00")  # thứ Năm


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "DATABASE", tmp_path / "watch.sqlite3")
    monkeypatch.setattr(w, "mentions", lambda t, limit=20: [])


# ---------------------------------------------------------------- nhận loại link
@pytest.mark.parametrize("raw, kind, url, warned", [
    ("https://www.facebook.com/benhvientamanh?ref=page&fbclid=x", "facebook", "https://facebook.com/benhvientamanh", False),
    ("m.facebook.com/benhvientamanh/about", "facebook", "https://facebook.com/benhvientamanh", False),
    ("https://www.facebook.com/benhvientamanh/posts/pfbid0abc", "facebook_post", None, True),
    ("https://www.facebook.com/groups/mebimsua", "facebook_group", None, True),
    ("https://www.facebook.com/share/1AbC", "short", None, True),
    ("https://www.tiktok.com/@fvhospitaltv?lang=vi", "tiktok", "https://tiktok.com/@fvhospitaltv", False),
    ("https://www.tiktok.com/@fvhospitaltv/video/7300000000000000000", "tiktok_video", None, True),
    ("https://vt.tiktok.com/ZS123/", "short", None, True),
    ("https://bit.ly/abc", "short", None, True),
    ("https://shopee.vn/shop/123", "marketplace", None, True),
    ("https://www.youtube.com/@tamanh", "youtube", None, True),
    # website giữ www. và dấu / cuối (FV trả 404 khi thiếu www.), chỉ bỏ tham số theo dõi
    ("https://www.fvhospital.com/khoa-san/cac-goi-sinh/?utm_source=fb", "website",
     "https://www.fvhospital.com/khoa-san/cac-goi-sinh/", False),
    ("hfh.com.vn", "website", "https://hfh.com.vn/", False),
])
def test_classify(raw, kind, url, warned):
    info = w.classify(raw)
    assert info["kind"] == kind
    if url:
        assert info["url"] == url
    assert bool(info["warning"]) == warned


def test_classify_rejects_non_web():
    for raw in ("", "mailto:a@b.com", "javascript:alert(1)", "https://localhost"):
        with pytest.raises(ValueError):
            w.classify(raw)


# ---------------------------------------------------------------- đọc giá
def page(html):
    parsed = w._Page()
    parsed.feed(html)
    parsed.close()
    return parsed


def test_table_prices_expand_rowspan_and_colspan():
    html = """<h3>1. Các gói thai sản</h3><table>
      <tr><th rowspan=2>Hình thức</th><th colspan=2>Thai đơn</th></tr>
      <tr><th>Phòng 1 giường</th><th>Phòng 2 giường</th></tr>
      <tr><td>Sinh thường</td><td>43,080,000</td><td>38,140,000</td></tr>
      <tr><td>Sinh mổ</td><td>53,000,000</td><td>48,000,000</td></tr></table>"""
    prices = w.table_prices(page(html).tables)
    assert prices["1. Các gói thai sản · Thai đơn · Phòng 1 giường · Sinh thường"] == "43,080,000"
    assert prices["1. Các gói thai sản · Thai đơn · Phòng 2 giường · Sinh mổ"] == "48,000,000"
    assert len(prices) == 4


def test_table_prices_skip_description_rows_of_rotated_table():
    rows = "".join(f"<tr><td>Mục {i}</td><td>{i} lần</td><td>{i + 1} lần</td></tr>" for i in range(6))
    html = (f"<table><tr><th>Gói</th><th>12 tuần</th><th>22 tuần</th></tr>{rows}"
            "<tr><td>Giá gói (VNĐ)</td><td>52.800.000</td><td>46.800.000</td></tr></table>")
    prices = w.table_prices(page(html).tables)
    assert prices == {"12 tuần · Giá gói (VNĐ)": "52.800.000", "22 tuần · Giá gói (VNĐ)": "46.800.000"}


def test_block_prices_and_offer_lines_ignore_phone_numbers():
    parsed = page("<h4>Sinh thường</h4><p>Phòng Tiêu Chuẩn 45,000,000</p><p>Hotline 1900 2345 67</p>")
    assert w.block_prices(parsed.blocks) == {"Sinh thường · Phòng Tiêu Chuẩn": "45,000,000"}
    lines = ["Gọi 0901 234 567 để được tư vấn",
             "Ưu đãi giảm 20% gói sinh đến hết tháng",
             "Hơn 60.000 em bé chào đời tại bệnh viện",
             "Gói sinh thường chỉ từ 39 triệu đồng"]
    assert w.offer_lines(lines) == [lines[1], lines[3]]


def html_page(price="45,000,000", extra=""):
    body = "".join(f"<p>Đoạn giới thiệu số {i} về dịch vụ chăm sóc mẹ và bé tại bệnh viện.</p>" for i in range(12))
    return 200, "https://bv.example.vn/goi-sinh/", f"<title>Gói sinh</title>{body}<h4>Sinh thường</h4><p>Phòng đơn {price}</p>{extra}"


def test_read_website_levels():
    allow = lambda url: True
    assert w.read_website("https://a.vn/", lambda u: html_page(), allow)["level"] == "full"
    assert w.read_website("https://a.vn/", lambda u: (404, u, "Not found"), allow)["level"] == "blocked"
    blocked = w.read_website("https://a.vn/", lambda u: (403, u, "<title>Just a moment...</title>"), allow)
    assert blocked["level"] == "blocked" and "chặn bot" in blocked["reason"]
    assert "robots" in w.read_website("https://a.vn/", lambda u: html_page(), lambda u: False)["reason"]
    js = w.read_website("https://a.vn/", lambda u: (200, u, "<div id=app></div>" + "x" * 30000), allow)
    assert js["level"] == "blocked" and "JavaScript" in js["reason"]


def test_website_events_first_snapshot_is_baseline():
    first = w.read_website("https://a.vn/", lambda u: html_page(), lambda u: True)["content"]
    assert w.website_events(None, first) == []
    changed = w.read_website("https://a.vn/", lambda u: html_page("47,000,000", "<p>Tặng 10% gói sinh cho mẹ đăng ký sớm</p>"),
                             lambda u: True)["content"]
    events = w.website_events(first, changed)
    assert ("price_changed", "Sinh thường · Phòng đơn", "45,000,000", "47,000,000") in events
    assert any(e[0] == "offer_new" and "Tặng 10%" in e[1] for e in events)


def test_post_events_need_scope_and_recent_date():
    base = "https://facebook.com/bva/posts/"
    def post(text, days, slug):
        return dict(text=text, url=base + slug, time=(NOW - timedelta(days=days)).isoformat(),
                    relevant=w.relevant(text, ["confinement", "postpartum_care"]))
    posts = [post("Ưu đãi 20% phí phẫu thuật cột sống", 1, "u1"),      # có ưu đãi nhưng ngoài phạm vi
             post("Ra mắt gói thai sản VIP mới", 1, "u2"),
             post("Giảm 10% gói sinh thường tháng 12", 2, "u3"),
             post("Gói thai sản cũ", 30, "u4"),
             post("Gói thai sản đã thấy", 1, "u5")]
    events = w.post_events({"posts": [dict(url=base + "u5")]}, posts, ["confinement"], NOW)
    assert [(e[0], e[4]) for e in events] == [("post_new", base + "u2"), ("offer_new", base + "u3")]


def test_relevance_keeps_diacritics():
    assert w.relevant("Dịch vụ ở cữ tại nhà", ["confinement"])
    assert not w.relevant("Giá tăng 50% từ tháng sau", ["confinement"])  # “tăng” không phải “tặng”, không khớp ở cữ
    assert w.relevant("Trầm cảm sau sinh", ["postpartum_care"]) and not w.relevant("Trầm cảm sau sinh", ["confinement"])


def test_apify_post_omits_decorative_icons_without_losing_prices():
    post = w._post({"text": "🌈 Gói thai sản ⭐ 1️⃣: 21.000.000 ₫ 👩🏽‍⚕️ → 20.000.000 ₫ 🇻🇳",
                    "url": "https://facebook.com/bva/posts/1"}, "facebook")
    assert post["text"] == "Gói thai sản 1: 21.000.000 ₫ → 20.000.000 ₫"


# ---------------------------------------------------------------- lưu, Excel
def test_save_target_validates_and_keeps_scope_codes():
    saved = w.save_target(dict(name="Bệnh viện A", aliases="BV A, A Hospital", scopes=["Ở cữ"],
                               links=[dict(url="https://www.facebook.com/bva"), dict(url="https://bva.vn/"),
                                      dict(url="https://facebook.com/bva/")]), now=NOW)
    assert saved["scopes"] == ["confinement"] and saved["scope_labels"] == ["Ở cữ"]
    assert saved["aliases"] == ["BV A", "A Hospital"]
    assert sorted(l["kind"] for l in saved["links"]) == ["facebook", "website"]  # trùng link trang bị gộp
    assert all(l["level"] == "pending" for l in saved["links"])
    with pytest.raises(ValueError, match="cùng tên"):
        w.save_target(dict(name="bệnh viện a"))
    with pytest.raises(ValueError, match="Phạm vi"):
        w.save_target(dict(name="B", scopes=["Không có"]))
    with pytest.raises(ValueError):
        w.save_target(dict(name="C", links=["mailto:a@c.vn"]))
    group = w.save_target(dict(name="Nhóm", links=["https://facebook.com/groups/x"]))
    assert group["links"][0]["level"] == "unsupported"
    assert w.save_target(dict(name="D"))["scopes"] == ["confinement", "postpartum_care"]  # trống là mọi phạm vi


def test_excel_import_groups_rows_and_only_adds_links():
    rows = [("Bệnh viện A", "BV A", "Việt Nam", "Ở cữ, Chăm sóc sau sinh", "https://bva.vn/", ""),
            ("Bệnh viện A", "", "", "", "https://facebook.com/bva", ""),
            ("", "", "", "", "https://khong-ten.vn", ""),
            ("Bệnh viện B", "", "", "", "javascript:alert(1)", "")]
    result = w.import_excel(w.template(rows), now=NOW)
    assert (result["created"], result["updated"], result["links"]) == (2, 0, 2)
    assert any("thiếu tên" in p for p in result["problems"]) and any("Bệnh viện B" in p for p in result["problems"])
    again = w.import_excel(w.template([("bệnh viện a", "", "", "", "https://tiktok.com/@bva", "")]), now=NOW)
    assert (again["created"], again["updated"], again["links"]) == (0, 1, 1)
    a = next(t for t in w.overview()["targets"] if t["name"] == "Bệnh viện A")
    assert len(a["links"]) == 3 and a["scope_labels"] == ["Ở cữ", "Chăm sóc sau sinh"]


# ---------------------------------------------------------------- Lịch theo dõi
def setup_target():
    return w.save_target(dict(name="Bệnh viện A", links=["https://bva.vn/goi-sinh/", "https://facebook.com/bva",
                                                          "https://tiktok.com/@bva"]), now=NOW)


def social(posts_by_kind):
    def fetch(links):
        return {l["id"]: posts_by_kind.get(l["kind"], []) for l in links if posts_by_kind.get(l["kind"])}, []
    return fetch


def test_run_baseline_then_changes(monkeypatch):
    t = setup_target()
    posted = NOW - timedelta(hours=6)
    fb_post = dict(text="Gói thai sản mới cho mẹ bầu", url="https://facebook.com/bva/posts/1", time=posted.isoformat(), page="")
    first = w.run(now=NOW, fetcher=lambda u: html_page(), robots=lambda u: True,
                  social_fetch=social({"facebook": [fb_post]}), log=lambda *a: None)
    assert first["status"] == "partial" and first["errors"] == 1  # TikTok không trả bài
    kinds = [e["kind"] for e in w.overview()["events"]]
    assert kinds == ["post_new"]  # website lần đầu chỉ làm mốc
    later = NOW + timedelta(days=4)
    w.run(now=later, fetcher=lambda u: html_page("47,000,000"), robots=lambda u: True,
          social_fetch=social({"facebook": [fb_post]}), log=lambda *a: None)
    events = w.target(t["id"])["events"]
    assert [e["kind"] for e in events] == ["price_changed", "post_new"]  # bài đã thấy không lặp
    assert events[0]["published_at"] is None
    assert events[1]["published_at"] == w.now_iso(posted)
    assert events[1]["detected_at"] == w.now_iso(NOW)
    with w.closing(w.connect()) as db, db:
        db.execute("DELETE FROM watch_event_publications")  # dữ liệu từ phiên bản cũ
    assert w.overview()["targets"][0]["latest_event"]["published_at"] is None
    assert w.overview()["events"][1]["published_at"] == w.now_iso(posted)
    assert events[0]["before"] == "45,000,000" and events[0]["after"] == "47,000,000"
    links = {l["kind"]: l for l in w.target(t["id"])["links"]}
    assert links["website"]["level"] == "full" and links["facebook"]["level"] == "full"
    assert links["tiktok"]["level"] == "blocked"


def test_watch_run_rejects_unverifiable_and_future_post_dates():
    target = setup_target()
    posts = [
        dict(text="Thông tin gói sinh", url=f"https://facebook.com/bva/posts/{i}", time=stamp)
        for i, stamp in enumerate(("2026-12-03T05:00:00", "2026-12-03T05:00:00+07:00",
                                   "2026-12-04T05:00:00+07:00", "không rõ ngày"))
    ]
    w.run(now=NOW, fetcher=lambda u: html_page(), robots=lambda u: True,
          social_fetch=social({"facebook": posts}), log=lambda *args: None)
    events = w.target(target["id"])["events"]
    assert [e["url"].rsplit("/", 1)[-1] for e in events] == ["1"]


def test_watch_run_does_not_reannounce_a_post_after_actor_omits_it():
    target = setup_target()
    article = dict(text="Thông tin gói sinh", url="https://facebook.com/bva/posts/1", time=NOW.isoformat())
    def scan(offset, posts):
        return w.run(now=NOW + timedelta(days=offset), fetcher=lambda u: html_page(), robots=lambda u: True,
                     social_fetch=social({"facebook": posts}), log=lambda *args: None)
    variant = dict(article, url=article["url"] + "?utm_source=facebook")
    assert scan(0, [article, variant])["events"] == 1
    assert scan(1, [dict(article, url="https://facebook.com/bva/posts/2", text="Tin thể thao")])["events"] == 0
    assert scan(2, [variant])["events"] == 0
    assert len(w.target(target["id"])["events"]) == 1


def test_run_records_link_error_after_two_failures():
    t = setup_target()
    ok = dict(fetcher=lambda u: html_page(), robots=lambda u: True, social=False, log=lambda *a: None)
    w.run(now=NOW, **ok)
    gone = dict(ok, fetcher=lambda u: (404, u, ""))
    w.run(now=NOW + timedelta(days=1), **gone)
    assert w.target(t["id"])["links"][0]["level"] == "full"  # một lần lỗi chưa đổi mức
    w.run(now=NOW + timedelta(days=2), **gone)
    target = w.target(t["id"])
    website = next(l for l in target["links"] if l["kind"] == "website")
    assert website["level"] == "blocked" and [e["kind"] for e in target["events"]] == ["link_error"]


def test_paused_target_is_not_read():
    t = setup_target()
    w.set_active(t["id"], False)
    seen = []
    w.run(now=NOW, fetcher=lambda u: seen.append(u) or html_page(), robots=lambda u: True, social=False, log=lambda *a: None)
    assert seen == []


def test_events_for_week_window():
    t = setup_target()
    w.run(now=NOW, fetcher=lambda u: html_page(), robots=lambda u: True, social=False, log=lambda *a: None)
    monday = datetime.fromisoformat("2026-12-07T06:00:00+07:00")
    w.run(now=monday, fetcher=lambda u: html_page("47,000,000"), robots=lambda u: True, social=False, log=lambda *a: None)
    # lượt thứ Hai 06:00 thuộc kỳ báo cáo tuần trước (thứ Hai 30/11), gửi cùng báo cáo tuần đó
    assert [e["kind"] for e in w.events_for_week(date(2026, 11, 30), ["*"])] == ["price_changed"]
    assert w.events_for_week(date(2026, 11, 30), [t["id"]]) and not w.events_for_week(date(2026, 11, 30), ["khac"])
    assert w.events_for_week(date(2026, 12, 7), ["*"]) == []
    assert w.watch_week(monday.isoformat()) == date(2026, 11, 30)


# ---------------------------------------------------------------- Lịch riêng
@pytest.fixture
def subs(tmp_path, monkeypatch):
    monkeypatch.setattr(sub, "DATABASE", tmp_path / "subscriptions.sqlite3")
    monkeypatch.setattr(sub, "enabled_recipients", lambda: {"reader@gmail.com"})
    monkeypatch.setattr(sub, "report_rows", lambda week: [])
    return {"role": "staff", "email": "reader@gmail.com"}


def test_subscription_watch_filter_and_email(subs, tmp_path, monkeypatch):
    import screen
    import watch_report
    from test_report_phase import FakeJev, FakeLuna

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(watch_report.telemetry, "configure", lambda: None)
    t = setup_target()
    w.run(now=NOW, fetcher=lambda u: html_page(), robots=lambda u: True, social=False, log=lambda *a: None)
    monday = datetime.fromisoformat("2026-12-07T06:00:00+07:00")
    scan = w.run(now=monday, fetcher=lambda u: html_page("47,000,000"), robots=lambda u: True, social=False,
                 log=lambda *a: None)
    watch_report.build(scan["run_id"], model_options=lambda _: dict(jev=FakeJev(), luna=FakeLuna(), cache=screen.Cache(None)))
    with pytest.raises(ValueError, match="mục Theo dõi"):
        sub.clean_filters({"watch_only": True})
    with pytest.raises(ValueError):
        sub.clean_filters({"watch": ["khong-co"]})
    assert sub.clean_filters({"watch": [t["id"], "*"]}) == {"watch": ["*"]}
    created = datetime.fromisoformat("2026-11-26T12:00:00+07:00")
    item = sub.change(subs, {"action": "create", "name": "Đối thủ", "send_empty": False,
                             "filters": {"watch": [t["id"]], "watch_only": True}}, now=created)
    preview = sub.preview({"filters": item["filters"], "week": "2026-11-30"})
    assert preview["watch"] == 1 and preview["matched"] == 0
    sent = []
    due = datetime.fromisoformat("2026-12-07T11:30:00+07:00")
    sub.dispatch(due, send=lambda *args: sent.append(args) or "sent")
    assert len(sent) == 1
    text = sent[0][2].get_body(preferencelist=("plain",)).get_content()
    assert "Thay đổi trong mục Theo dõi (1)" in text and "45,000,000 → 47,000,000" in text
    assert "Không có tin mới khớp bộ lọc" not in text


def test_subscription_watch_only_without_events_stays_quiet(subs):
    t = setup_target()
    created = datetime.fromisoformat("2026-11-26T12:00:00+07:00")
    sub.change(subs, {"action": "create", "name": "Đối thủ", "send_empty": False,
                      "filters": {"watch": [t["id"]], "watch_only": True}}, now=created)
    sent = []
    sub.dispatch(datetime.fromisoformat("2026-12-07T11:30:00+07:00"), send=lambda *args: sent.append(args) or "sent")
    assert sent == []


def test_http_staff_reads_but_cannot_edit():
    from email.message import Message
    from io import BytesIO
    from types import SimpleNamespace

    from dashboard_server import Dashboard

    setup_target()

    def request(path, user, body=None):
        h = object.__new__(Dashboard)
        h.path, h.headers = path, Message()
        h.headers["Host"] = "localhost:8768"
        h.server = SimpleNamespace(server_port=8768)
        h.guard = lambda *args: user
        captured = []
        h.send_json = lambda payload, status=200: captured.append((status, payload))
        h.send_error = lambda status: captured.append((status, {}))
        if body is None:
            h.do_GET()
        else:
            encoded = json.dumps(body).encode()
            h.rfile = BytesIO(encoded)
            h.headers["Origin"] = "http://localhost:8768"
            h.headers["Content-Type"] = "application/json"
            h.headers["Content-Length"] = str(len(encoded))
            h.do_POST()
        return captured[0]

    staff, admin = {"role": "staff", "email": "reader@gmail.com"}, {"role": "admin", "email": "admin"}
    status, view = request("/api/watch", staff)
    assert status == 200 and view["counts"]["targets"] == 1
    assert request("/api/watch", staff, {"action": "save", "target": {"name": "X"}})[0] == 403
    status, saved = request("/api/watch", admin, {"action": "save", "target": {"name": "X", "links": ["x.vn"]}})
    assert status == 200 and saved["links"][0]["url"] == "https://x.vn/"
    assert request("/api/watch", admin, {"action": "nope"})[0] == 400
    assert request("/api/watch", admin, {"action": "delete", "id": "khong-co"})[0] == 404


def test_offer_needs_a_promotion_not_a_statistic():
    # W3 (08/12/2026): a WHO statistic and "trao tặng con" were reported as offers.
    who = "Sàng lọc sơ sinh giúp giảm tới 70% nguy cơ tử vong; món quà cha mẹ có thể trao tặng cho con yêu."
    assert not w.PROMO.search(who) and w.offer_lines([who]) == []
    for text in ("Giảm 20% gói sinh thường tháng 12", "Ưu đãi cho mẹ bầu đăng ký sớm", "Tặng kèm voucher chụp ảnh"):
        assert w.PROMO.search(text), text


def test_post_events_skip_same_post_under_a_new_link():
    # W2: Facebook gave the same post another pfbid on the next read; it was announced twice.
    now = datetime(2026, 12, 7, 6, tzinfo=w.VN)
    text = "HỘI THẢO “PHÒNG BỆNH HÔ HẤP CHO TRẺ” cho mẹ sau sinh và các em bé, sáng ngày 28/11/2026 tại bệnh viện"
    before = {"posts": [dict(url="https://www.facebook.com/bv/posts/pfbid0AAA", text="⭐ " + text, time=now.isoformat())]}
    post = dict(url="https://www.facebook.com/bv/posts/pfbid0BBB", text=text, time=(now - timedelta(days=1)).isoformat(),
                relevant=True)
    assert w.post_events(before, [post], ["postpartum_care"], now) == []
    assert w.post_events(None, [post], ["postpartum_care"], now, [("https://x/1", "⭐ " + text[:200])]) == []
    assert len(w.post_events(None, [post], ["postpartum_care"], now)) == 1


def test_website_content_new_only_in_scope():
    # W1: home page news (cúm A, nội soi) was reported as new content of a maternity competitor.
    before = dict(prices={}, offers=[], lines=["Giới thiệu bệnh viện và các chuyên khoa đang hoạt động"])
    after = dict(prices={}, offers=[], lines=before["lines"] + [
        "Cúm A giao mùa: cảnh giác biến chứng nguy hiểm ở người trưởng thành",
        "Gói chăm sóc mẹ và bé sau sinh tại nhà mới ra mắt tháng 12"])
    events = w.website_events(before, after, ["postpartum_care"])
    assert [e[1] for e in events] == ["Gói chăm sóc mẹ và bé sau sinh tại nhà mới ra mắt tháng 12"]
    assert len(w.website_events(before, after)) == 2  # without scopes nothing is filtered


def test_dedupe_prices_drops_table_repeated_under_a_heading():
    # W4: HFH repeats its price table; the copy got the heading "Bác sĩ Sản Phụ khoa của chúng tôi" as caption.
    prices = {"12 tuần · Sinh thường – Thai đơn": "52.800.000", "Chuyển dạ · Sinh mổ – Thai đơn": "58.200.000",
              "Bác sĩ Sản Phụ khoa của chúng tôi · 12 tuần · Sinh thường – Thai đơn": "52.800.000",
              "Bác sĩ Sản Phụ khoa của chúng tôi · chuyển dạ · Sinh mổ – Thai đơn": "58.200.000",
              "Gói VIP · 12 tuần · Sinh thường – Thai đơn": "99.000.000"}
    assert w.dedupe_prices(prices) == {"12 tuần · Sinh thường – Thai đơn": "52.800.000",
                                       "Chuyển dạ · Sinh mổ – Thai đơn": "58.200.000",
                                       "Gói VIP · 12 tuần · Sinh thường – Thai đơn": "99.000.000"}
    # A snapshot stored before the fix compares equal to the new one: no "price_removed" storm.
    assert w.website_events(dict(prices=prices, offers=[], lines=[]), dict(prices=w.dedupe_prices(prices), offers=[], lines=[])) == []
