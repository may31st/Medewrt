/* BC53 dashboard (rebuilt 20/11/2026). Hash routes: #/overview, #/report, #/sources, #/articles, #/accounts,
   #/schedules, #/runs, #/history. Every figure links to the rows or the file it was counted from. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const main = document.getElementById("main");
  const nf = new Intl.NumberFormat("vi-VN");
  const usd = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  const MISSING = "[Chưa có thông tin]";
  const countryLabel = (country) => !country || country === MISSING || country === "Chưa có thông tin" ? "Chưa rõ" : country;
  const PAGES = Object.fromEntries([...document.querySelectorAll("#nav a[data-page]")].map((link) => {
    const groupId = link.closest("ul").getAttribute("aria-labelledby");
    return [link.dataset.page, [document.getElementById(groupId).textContent, link.querySelector(".nav-label").textContent]];
  }));
  let periodsCache = null;
  let pollTimer = null;
  let renderToken = 0;
  let lastPage = null;
  let pendingEvidence = false;
  const evidence = (el) => { el.dataset.evidence = "1"; return el; };
  function focusEvidence() {
    pendingEvidence = false;
    const target = main.querySelector("[data-evidence]") || main.children[2] || main.lastElementChild;
    if (!target) return;
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    target.classList.remove("flash"); void target.offsetWidth; target.classList.add("flash");
  }

  /* ---------- tiny DOM helpers ---------- */
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === "style" && typeof v === "object") for (const [sk, sv] of Object.entries(v)) { if (sk.startsWith("--")) n.style.setProperty(sk, sv); else n.style[sk] = sv; }
      else n.setAttribute(k, v === true ? "" : v);
    }
    append(n, kids);
    return n;
  }
  function append(n, kids) {
    for (const k of kids.flat(Infinity)) {
      if (k == null || k === false) continue;
      n.append(k instanceof Node ? k : document.createTextNode(String(k)));
    }
    return n;
  }
  function icon(name, cls = "ic") {
    const s = document.createElementNS(NS, "svg");
    s.setAttribute("class", cls); s.setAttribute("aria-hidden", "true");
    const u = document.createElementNS(NS, "use"); u.setAttribute("href", `#i-${name}`); s.append(u);
    return s;
  }
  const pageHeading = (page) => h("h1", { text: PAGES[page][1] });
  const sheet = (...kids) => h("section", { class: "sheet glass" }, ...kids);
  // 12-column layout helpers: span(n, card) sets the width, stack(n, ...) piles cards in one column slot
  const span = (n, el) => { if (el) el.classList.add(`span-${n}`); return el; };
  const bento = (...kids) => h("div", { class: "bento" }, ...kids);
  const stack = (n, ...kids) => h("div", { class: `stack span-${n}` }, ...kids);
  const num = (v) => (v == null ? "—" : nf.format(v));
  // 09/12/2026 (UX review 4, 5): decimals in vi-VN style, raw pipeline labels in words
  const nf2 = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const dec = (v) => (v == null ? "—" : nf2.format(v));
  const SCORE_HINT = "Điểm xếp hạng. Cùng điểm thì tin có nhiều nguồn độc lập hơn, rồi tin đăng mới hơn đứng trước; "
    + "sau đó gộp tin cùng sự kiện và đưa tin cũ hoặc đã gửi ở email trước xuống dưới top email.";
  const ROUTE_LABEL = {
    "Mức high": "Giữ: từ khóa ở đầu bài (mức cao)", "Mức medium": "Mức từ khóa vừa", "Mức low": "Mức từ khóa thấp",
    "Jev giữ": "Jev xác nhận thuộc phạm vi", "Jev giữ mục low": "Jev xác nhận (từ khóa mức thấp)",
    "Jev chưa chắc": "Giữ, Jev chưa chắc về phạm vi", "Mức high nhưng Jev chấm phạm vi thấp": "Từ khóa mức cao, Jev chấm phạm vi thấp",
  };
  const routeLabel = (r) => (r ? ROUTE_LABEL[r] || r.replace(/([Mm])ức (high|medium|low)\b/g, (m, M, k) => `${M}ức từ khóa ${({ high: "cao", medium: "vừa", low: "thấp" })[k]}`) : "—");
  const VERIFIED_LABEL = { jev: "Jev đã kiểm", luna: "Luna đã kiểm", "luna (unsure)": "Luna: chưa chắc", "luna (error)": "Luna: lỗi khi kiểm, giữ bản tóm tắt", none: "Chưa kiểm" };
  const verifiedLabel = (v) => (v ? VERIFIED_LABEL[v] || v : "—");
  const BASIS_LABEL = {
    admin_review: "admin xác nhận", unknown: "chưa xác định", search_market: "theo thị trường của truy vấn tìm kiếm",
    text_model: "suy từ nội dung bài", text_body: "nêu trong thân bài", text_title: "nêu trong tiêu đề", domain: "tên miền quốc gia",
    language: "theo ngôn ngữ bài", affiliation: "theo đơn vị của tác giả", publisher: "theo nơi xuất bản", author: "theo tác giả",
    platform: "theo nền tảng", multiple: "nhiều quốc gia",
  };
  const vnDate = (iso) => { if (!iso) return "—"; const d = String(iso).slice(0, 10).split("-"); return `${d[2]}/${d[1]}/${d[0]}`; };
  const shortWeek = (iso) => { const d = String(iso).split("-"); return `${d[2]}/${d[1]}`; };
  const shortDay = (iso) => { const d = String(iso).slice(0, 10).split("-"); return `${d[2]}/${d[1]}/${d[0]}`; };
  const vnTime = (iso) => { if (!iso) return "—"; const t = new Date(iso); return isNaN(t) ? iso : t.toLocaleString("vi-VN", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit", year: "numeric" }); };
  const host = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url || ""; } };
  function relTime(iso) {
    if (!iso) return "";
    const diff = (new Date(iso) - Date.now()) / 60000;
    const abs = Math.abs(diff);
    const txt = abs < 60 ? `${Math.round(abs)} phút` : abs < 48 * 60 ? `${Math.round(abs / 60)} giờ` : `${Math.round(abs / 1440)} ngày`;
    return diff >= 0 ? `còn ${txt}` : `${txt} trước`;
  }
  /* GET responses are cached for a short while so moving between pages and filters is instant;
     any write (POST) clears the cache. Jobs are never cached. */
  const cache = new Map();
  const TTL = { "/api/jobs": 0, "/api/email": 0, "/api/schedules": 30000, "/api/chat-history": 0, "/api/subscriptions": 0, "/api/blocklist": 0, "/api/watch": 0, "/api/watch/target": 0,
    "/api/subscriptions/runs": 0, "/api/subscriptions/notifications": 15000, "/api/pipeline": 0, "/api/runs": 0,
    "/api/story-review": 0, "/api/story-review/detail": 0 };
  async function fetchJson(path, options) {
    const sessionUser = me;
    const res = await fetch(path, options);
    let body = null;
    try { body = await res.json(); } catch { /* not json */ }
    if (res.status === 401 && body?.login && sessionUser && sessionUser === me && !path.startsWith("/api/login")) showLogin();
    if (!res.ok) throw new Error((body && body.error) || `Máy chủ trả lỗi ${res.status}`);
    return body;
  }
  function api(path, options) {
    if (options && options.method && options.method !== "GET") { cache.clear(); periodsCache = null; return fetchJson(path, options); }
    const ttl = TTL[path.split("?")[0]] ?? 120000;
    const hit = cache.get(path);
    if (ttl && hit && Date.now() - hit.at < ttl) return hit.promise;
    const promise = fetchJson(path, options);
    if (ttl) { cache.set(path, { at: Date.now(), promise }); promise.catch(() => cache.delete(path)); }
    return promise;
  }
  const post = (path, payload) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  async function periods() { if (!periodsCache) periodsCache = await api("/api/periods"); return periodsCache; }

  /* ---------- routing ---------- */
  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "") || "overview";
    const [page, query] = raw.split("?");
    const params = Object.fromEntries(new URLSearchParams(query || ""));
    return { page: PAGES[page] ? page : "overview", params };
  }
  function go(page, params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== "")).toString();
    const next = `#/${page}${q ? "?" + q : ""}`;
    if (location.hash === next) render(); else location.hash = next;
  }
  function link(page, params, ...kids) {
    const q = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v != null && v !== "")).toString();
    return h("a", { href: `#/${page}${q ? "?" + q : ""}` }, ...kids);
  }

  const filterFocusSelector = [
    "select[aria-label]", "input[aria-label]", ".segmented button[aria-pressed]",
    ".filters input", ".result-line button",
  ].join(", ");

  function filterFocusKey(control) {
    const label = control.getAttribute("aria-label") || control.labels?.[0]?.textContent || control.textContent;
    const group = control.closest("[role='group']")?.getAttribute("aria-label") || "";
    return [control.tagName, control.getAttribute("type"), group, label.trim()].join("|");
  }

  async function render() {
    const { page, params } = parseHash();
    if (!me) return;
    const token = ++renderToken;
    clearInterval(pollTimer);
    Charts.hideTip();
    hideLabelTip();
    document.querySelectorAll("#nav a").forEach((a) => (a.dataset.page === page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    const [group, name] = PAGES[page];
    document.getElementById("crumb-group").textContent = group;
    document.getElementById("crumb-page").textContent = name;
    document.title = name;
    closeNav();
    // Keep the current page on screen while the next one loads; only a slow load (> 200 ms) shows a hint.
    const samePage = page === lastPage;
    // A story drawer belongs to the page that opened it: Back or a link to another page must not leave it on top.
    if (!samePage && lastPage !== null && !drawer.hidden) closeDrawer();
    const keepScroll = samePage ? scrollY : 0;
    const slow = setTimeout(() => {
      if (token !== renderToken) return;
      // Same page (filter change): dim it. Another page: show placeholders, so the old page never looks frozen.
      if (samePage) main.classList.add("busy");
      else main.replaceChildren(h("div", { class: "skeleton", style: { minHeight: "90px" } }), h("div", { class: "skeleton", style: { minHeight: "320px" } }));
    }, 200);
    try {
      const view = blocked(page) ? forbidden(name) : await VIEWS[page](params, token);
      if (token !== renderToken) return;
      clearTimeout(slow);
      main.classList.remove("busy");
      // Charts draw one frame later, so the new page is briefly shorter and the browser would clamp the scroll
      // to the top. Hold the old height, restore the scroll after the charts are drawn, then let go.
      if (samePage) main.style.minHeight = `${main.offsetHeight}px`;
      // Read focus at replacement time so an in-flight request does not steal it.
      const active = document.activeElement;
      const focusedFilter = samePage && main.contains(active) && active.matches(filterFocusSelector);
      const focusKey = focusedFilter ? filterFocusKey(active) : null;
      Charts.resetMotion(!samePage);
      main.replaceChildren(...[view].flat(Infinity).filter(Boolean));
      tidyHead();
      if (focusKey) {
        const matching = [...main.querySelectorAll(filterFocusSelector)]
          .filter((control) => filterFocusKey(control) === focusKey && !control.disabled && control.getClientRects().length);
        const target = matching.length === 1 ? matching[0] : main;
        target.focus({ preventScroll: true });
      }
      scrollTo(0, keepScroll);
      if (!samePage) Charts.revealKpis(main);
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (token !== renderToken) return;
        scrollTo(0, keepScroll);
        main.style.minHeight = "";
      }));
      lastPage = page;
      showBottleneck(page, token).then(() => { if (pendingEvidence && token === renderToken) focusEvidence(); });
    } catch (err) {
      clearTimeout(slow);
      main.classList.remove("busy");
      main.style.minHeight = "";
      if (token !== renderToken) return;
      main.replaceChildren(sheet(h("h1", { text: name }), h("p", { class: "error", text: `Không tải được dữ liệu: ${err.message}` }),
        h("p", { class: "hint" }, "Kiểm tra máy chủ dashboard (dashboard_server.py) còn chạy, rồi ", h("button", { class: "linkish", type: "button", onclick: render }, "tải lại"), ".")));
    }
  }

  /* Every page: the head sheet becomes a compact bar; a KPI strip inside it moves out as separate tiles. */
  function tidyHead() {
    const first = main.firstElementChild;
    if (!first || !first.querySelector(":scope > .page-head")) return;
    first.classList.add("page-bar");
    const k = first.querySelector(":scope > .kpis");
    if (!k) return;
    k.classList.add("kpi-row");
    k.style.marginTop = "";
    k.querySelectorAll(".kpi").forEach((x) => x.classList.add("glass"));
    first.after(k);
  }

  /* ---------- bottleneck strip: one line (the worst spot); "Chi tiết" opens the reason ---------- */
  const LEVEL = { bad: ["bad", "Nghẽn"], warn: ["warn", "Cần theo dõi"], good: ["good", "Ổn"] };
  function evidenceLink(target) {
    const a = link(target.page, target.params, "Xem bằng chứng →");
    a.addEventListener("click", (e) => {
      e.preventDefault();
      closeNotify();
      pendingEvidence = true;
      const next = a.getAttribute("href");
      if (location.hash === next || decodeURIComponent(location.hash) === decodeURIComponent(next)) focusEvidence();
      else location.hash = next;
    });
    return a;
  }
  /* Bottlenecks live behind the bell in the toolbar: a badge with the count, a list of titles,
     and a small detail window for the one you pick. */
  const notify = {
    btn: document.getElementById("notify-btn"), badge: document.getElementById("notify-badge"),
    panel: document.getElementById("notify-panel"), list: document.getElementById("notify-list"),
    detail: document.getElementById("notify-detail"), items: [],
  };
  function closeNotify() {
    notify.panel.hidden = true; notify.detail.hidden = true;
    notify.btn.setAttribute("aria-expanded", "false");
  }
  function openNotifyDetail(item) {
    notify.panel.hidden = true;
    const [cls, word] = item.notice ? [item.level === "good" ? "accent" : "warn", "Lịch riêng"] : LEVEL[item.level];
    document.getElementById("notify-detail-level").replaceChildren(h("span", { class: `chip ${cls}` }, h("span", { class: "dot" }), word));
    document.getElementById("notify-detail-title").textContent = item.where;
    document.getElementById("notify-detail-body").replaceChildren(
      h("p", { text: item.why }),
      item.fix ? h("p", null, h("b", { text: "Hướng khắc phục: " }), item.fix) : null,
      item.link ? h("p", null, evidenceLink(item.link)) : null);
    notify.detail.hidden = false;
    document.getElementById("notify-detail-close").focus();
  }
  notify.btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = notify.panel.hidden;
    closeNotify();
    if (open) {
      notify.panel.hidden = false; notify.btn.setAttribute("aria-expanded", "true");
      markNoticesSeen();
      if (lastPage) showBottleneck(lastPage, renderToken);
    }
  });
  document.getElementById("notify-detail-close").addEventListener("click", () => { closeNotify(); notify.btn.focus(); });
  document.addEventListener("click", (e) => { if (!e.target.closest(".notify")) closeNotify(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeNotify(); });

  /* The bell follows the week on screen (08/12/2026): Report/Overview "period=week:…", Trends and Review "week=…". */
  function bellWeek() {
    const { params } = parseHash();
    const period = params.period || "";
    return period.startsWith("week:") ? period.slice(5) : params.week || "";
  }
  async function showBottleneck(page, token) {
    let b, digests;
    const week = bellWeek();
    try {
      [b, digests] = await Promise.all([api("/api/bottlenecks?page=" + page + (week ? "&week=" + week : "")),
        api("/api/subscriptions/notifications").catch(() => [])]);
    } catch { return; }
    if (token !== renderToken) return;
    const issues = b.items.filter((i) => i.level !== "good");
    const notices = digests.map((d) => Object.assign({ notice: true }, d));
    notify.items = [...issues, ...notices];
    notify.notices = notices;
    document.getElementById("notify-page").textContent = PAGES[page][1];
    paintBadge(issues);
    const row = (it) => h("li", null,
      h("button", { type: "button", class: `notify-item${it.notice && !seenNotice(it) ? " unread" : ""}`,
        onclick: (e) => { e.stopPropagation(); openNotifyDetail(it); } },
        h("span", { class: `notify-dot ${it.notice ? (it.level === "good" ? "info" : "warn") : it.level}`, "aria-hidden": "true" }),
        h("span", null, h("span", { class: "notify-title", text: it.where }),
          h("span", { class: "notify-sub", text: it.notice ? noticeLabel(it) : LEVEL[it.level][1] }))));
    const pageGroup = issues.length ? issues.map(row)
      : b.checks === false ? [h("li", { class: "notify-empty", text: "Trang này không có kiểm tra điểm nghẽn riêng." })]
      : [h("li", { class: "notify-empty" }, h("span", { class: "chip good" }, h("span", { class: "dot" }), "Ổn"), " Không thấy điểm nghẽn ở trang này.")];
    notify.list.replaceChildren(
      h("li", { class: "notify-section", text: "Điểm nghẽn của trang" }), ...pageGroup,
      ...(notices.length ? [h("li", { class: "notify-section", text: "Lịch riêng" }), ...notices.map(row)] : []));
  }
  const SEEN_KEY = "medireport-seen-notices";
  const seenIds = () => { try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]")); } catch { return new Set(); } };
  const seenNotice = (it) => !it.id || seenIds().has(it.id);
  const noticeLabel = (it) => it.level === "good" ? (seenNotice(it) ? "Lịch riêng · đã gửi" : "Lịch riêng · mới") : "Lịch riêng · cần kiểm tra";
  function paintBadge(issues) {
    const fresh = (notify.notices || []).filter((n) => n.level !== "good" || !seenNotice(n));
    const count = issues.length + fresh.length;
    const cls = issues.length ? issues[0].level : fresh.some((n) => n.level !== "good") ? "warn" : "info";
    notify.badge.hidden = !count;
    notify.badge.textContent = String(count);
    notify.badge.className = `notify-badge ${cls}`;
    notify.btn.setAttribute("aria-label", count ? `${count} thông báo và điểm nghẽn` : "Không có thông báo mới");
  }
  function markNoticesSeen() {
    const ids = seenIds();
    (notify.notices || []).forEach((n) => { if (n.id && n.level === "good") ids.add(n.id); });
    localStorage.setItem(SEEN_KEY, JSON.stringify([...ids].slice(-200)));
    paintBadge(notify.items.filter((i) => !i.notice));
  }

  /* ---------- period control (shared by Overview and Report) ---------- */
  function periodControl(current, info, onChange) {
    const latestWeek = info.latest || info.weeks[0]?.monday;
    const selected = !current || current === "latest" ? `week:${latestWeek || ""}` : current;
    const mode = selected.split(":")[0];
    const wrap = h("div", { class: "head-tools" });
    const seg = h("div", { class: "segmented", role: "group", "aria-label": "Kỳ dữ liệu" });
    const options = [["week", "Theo tuần"], ["month", "Theo tháng"], ["all", "Toàn bộ"]];
    for (const [key, label] of options) {
      seg.append(h("button", {
        type: "button", "aria-pressed": String(mode === key),
        onclick: () => {
          if (key === "all") onChange("all");
          else if (key === "week") onChange("latest");
          else onChange(`month:${info.months[0]}`);
        },
      }, label));
    }
    wrap.append(seg);
    if (mode === "week") {
      const sel = h("select", { "aria-label": "Chọn tuần", onchange: (e) => onChange(`week:${e.target.value}`) },
        // 09/12/2026 (UX review 8): official and rebuilt weeks in their own groups on every page
        [["official", "Chính thức"], ["rebuilt", "Dựng lại từ dữ liệu lịch sử"]].map(([kind, label]) => {
          const list = info.weeks.filter((w) => (w.kind === "rebuilt") === (kind === "rebuilt"));
          return list.length ? h("optgroup", { label }, list.map((w) => h("option", { value: w.monday, selected: selected === `week:${w.monday}` },
            `${vnDate(w.monday)} – ${vnDate(w.sunday)}${w.kind === "rebuilt" ? " · dựng lại" : ""}`))) : null;
        }));
      wrap.append(sel);
    }
    if (mode === "month") {
      const sel = h("select", { "aria-label": "Chọn tháng", onchange: (e) => onChange(`month:${e.target.value}`) },
        info.months.map((m) => h("option", { value: m, selected: current === `month:${m}` }, `Tháng ${Number(m.slice(5))}/${m.slice(0, 4)}`)));
      wrap.append(sel);
    }
    return wrap;
  }
  function kindChip(kinds) {
    if (!kinds || !kinds.length) return null;
    if (kinds.includes("rebuilt") && kinds.includes("official")) return h("span", { class: "chip warn", title: "Kỳ này gộp tuần chạy chính thức và tuần dựng lại từ dữ liệu lịch sử" }, "Gồm tuần dựng lại");
    // Official weeks carry no chip (owner 26/11); only rebuilt weeks are flagged.
    return kinds[0] === "official" ? null
      : h("span", { class: "chip warn", title: "Dựng lại từ dữ liệu thu thập bổ sung, không phải lượt chạy tuần thật" }, "Dựng lại từ dữ liệu lịch sử");
  }
  function periodToReport(period, filter) { return Object.assign({ period: period || "latest" }, filter || {}); }
  const reportScopeLabels = {
    "Chỉ ở cữ": "Chỉ ở cữ", "Chỉ chăm sóc sau sinh": "Chỉ chăm sóc sau sinh", "Cả hai": "Cả hai", "Chưa rõ": "Chưa rõ",
  };

  /* ---------- evidence popover ---------- */
  let openPop = null;
  function evidenceButton(title, note, action) {
    const btn = h("button", { type: "button", class: "evidence-btn", "aria-label": `Nguồn số liệu: ${title}`, "aria-expanded": "false" }, icon("info"));
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      closePop();
      const pop = h("div", { class: "pop glass-strong", role: "dialog", "aria-label": `Nguồn số liệu: ${title}` },
        h("b", { text: "Lấy từ đâu" }), h("span", { text: note }), action ? h("br") : null, action);
      document.body.append(pop);
      const r = btn.getBoundingClientRect();
      pop.style.left = `${Math.min(innerWidth - pop.offsetWidth - 12, r.left + scrollX)}px`;
      pop.style.top = `${r.bottom + scrollY + 6}px`;
      btn.setAttribute("aria-expanded", "true");
      openPop = { pop, btn };
    });
    return btn;
  }
  function closePop() { if (openPop) { openPop.pop.remove(); openPop.btn.setAttribute("aria-expanded", "false"); openPop = null; } }
  document.addEventListener("click", (e) => { if (openPop && !openPop.pop.contains(e.target)) closePop(); });

  /* ---------- drawer ---------- */
  const drawer = document.getElementById("drawer");
  const scrim = document.getElementById("scrim");
  let lastFocus = null;
  // Mở khung mới từ bên trong khung đang mở (vd. bấm nguồn trong danh sách) thì giữ khung cũ để quay lại;
  // giữ nguyên các nút cũ nên danh sách quay về đúng chỗ cuộn, bộ lọc và nút vẫn chạy.
  const drawerStack = [];
  const drawerBody = document.getElementById("drawer-body");
  const drawerBack = h("button", { type: "button", class: "ghost icon-only drawer-back", "aria-label": "Quay lại", hidden: true,
    onclick: () => {
      const prev = drawerStack.pop();
      if (!prev) return;
      document.getElementById("drawer-title").textContent = prev.title;
      drawerBody.replaceChildren(...prev.nodes);
      drawerBody.scrollTop = prev.scroll;
      drawer.classList.toggle("drawer-wide", prev.wide);
      drawerBack.hidden = !drawerStack.length;
      drawerBack.setAttribute("aria-label", drawerStack.length ? "Quay lại: " + drawerStack.at(-1).title : "Quay lại");
      (prev.focus?.isConnected ? prev.focus : drawerBack.hidden ? document.getElementById("drawer-close") : drawerBack).focus();
    } }, "←");
  document.getElementById("drawer-title").before(drawerBack);
  function openDrawer(title, ...body) {
    if (!drawer.hidden && drawer.contains(document.activeElement)) {
      drawerStack.push({ title: document.getElementById("drawer-title").textContent, nodes: [...drawerBody.childNodes],
        scroll: drawerBody.scrollTop, focus: document.activeElement, wide: drawer.classList.contains("drawer-wide") });
    } else {
      lastFocus = document.activeElement;
      drawerStack.length = 0;
    }
    drawer.classList.remove("drawer-wide");
    drawerBack.hidden = !drawerStack.length;
    if (drawerStack.length) drawerBack.setAttribute("aria-label", "Quay lại: " + drawerStack.at(-1).title);
    document.getElementById("drawer-title").textContent = title;
    drawerBody.replaceChildren(...body.flat().filter(Boolean));
    drawerBody.scrollTop = 0;
    drawer.hidden = false; scrim.hidden = false;
    (drawerStack.length ? drawerBack : document.getElementById("drawer-close")).focus();
  }
  function closeDrawer() {
    const wasOpen = !drawer.hidden;
    drawer.hidden = true; scrim.hidden = true; drawerStack.length = 0; drawerBack.hidden = true;
    drawer.classList.remove("drawer-wide");
    drawerBody.replaceChildren();
    document.getElementById("drawer-title").textContent = "Chi tiết";
    if (me && wasOpen) (lastFocus?.isConnected ? lastFocus : main).focus();
    lastFocus = null;
  }
  document.getElementById("drawer-close").addEventListener("click", closeDrawer);
  scrim.addEventListener("click", () => { closeDrawer(); closeNav(); });
  document.addEventListener("keydown", (e) => {
    if (document.getElementById("confirm").open) return;
    if (e.key === "Escape") { closePop(); if (!drawer.hidden) closeDrawer(); closeNav(); }
    if (e.key !== "Tab" || drawer.hidden) return;
    const focusable = [...drawer.querySelectorAll("a[href], button, input, select, textarea, summary, [tabindex]")]
      .filter((node) => node.tabIndex >= 0 && !node.matches(":disabled") && node.getClientRects().length);
    const first = focusable[0], last = focusable.at(-1);
    const active = document.activeElement;
    if (!focusable.includes(active) || active === (e.shiftKey ? first : last)) {
      e.preventDefault();
      (e.shiftKey ? last : first)?.focus();
    }
  });

  function meter(value) {
    if (value == null) return h("span", { class: "muted", text: "—" });
    return h("div", { class: "meter" }, h("span", null, h("i", { style: { "--w": `${Math.round(value * 100)}%` } })), h("b", { text: dec(value) }));
  }
  function storyDrawer(s, week) {
    const e = s.evidence || {};
    const kv = (pairs) => h("dl", { class: "kv" }, pairs.filter(Boolean).map(([k, v]) => [h("dt", { text: k }), h("dd", null, v)]));
    openDrawer(s.title,
      h("div", { class: "lede" }, h("span", { class: "chip accent" }, `#${s.rank} tuần ${shortWeek(week)}`), h("span", { class: "chip" }, s.dimension),
        s.scopes.map((x) => h("span", { class: "chip" }, x)), h("span", { class: "chip" }, countryLabel(s.country))),
      h("section", null, h("h3", { text: "Tóm tắt" }), h("p", { text: s.review_pending_summary ? "Tóm tắt đang chờ kiểm chứng" : s.summary })),
      s.specifications ? h("section", null, h("h3", { text: "Thông số" }), h("p", { text: s.specifications })) : null,
      s.feedback ? h("section", null, h("h3", { text: "Phản hồi nổi bật" }), h("p", { text: s.feedback })) : null,
      h("section", null, h("h3", { text: "Nguồn gốc" }),
        h("ul", { class: "links" },
          h("li", null, h("a", { href: s.url, target: "_blank", rel: "noopener noreferrer" }, icon("link"), s.url)),
          s.links.map((u) => h("li", null, h("a", { href: u, target: "_blank", rel: "noopener noreferrer" }, icon("link"), u)))),
        e.original_title ? h("p", { class: "hint", style: { marginTop: "8px" } }, "Tiêu đề gốc: ", e.original_title) : null),
      h("section", null, h("h3", { text: "Bằng chứng" }),
        kv([
          ["Phạm vi ở cữ (Jev)", meter(e.scope_confinement)],
          ["Phạm vi sau sinh (Jev)", meter(e.scope_postpartum)],
          ["Độ hữu ích", e.usefulness == null ? "—" : `${e.usefulness}/3 (độ chắc ${dec(e.usefulness_confidence)})`],
          ["Là tin sự kiện", meter(e.news_event)],
          ["Cách giữ", routeLabel(e.route_reason)],
          ["Kiểm chứng tóm tắt", verifiedLabel(e.verified_by)],
          ["Điểm xếp hạng", dec(s.score)],
          ...(s.released_rank && s.released_rank !== s.rank ? [["Hạng đã phát hành", num(s.released_rank)]] : []),
          ["Nguồn độc lập", `${s.independent ?? "—"} (gộp ${e.members ?? 1} bài)`],
          ["Quốc gia", `${countryLabel(s.country)}${e.country_basis ? ` · căn cứ: ${BASIS_LABEL[e.country_basis] || e.country_basis}` : ""}`],
          ["Ngày đăng · thu thập", `${vnDate(s.published)} · ${vnDate(s.observed)}`],
          ["Luồng thu thập", s.groups.join(", ") || "—"],
          e.duplicate_of ? ["Trùng sự kiện với", e.duplicate_of.slice(0, 12)] : null,
        ])),
      s.check.length ? h("section", null, h("h3", { text: "Cần kiểm tra" }), h("ul", { class: "checks" }, s.check.map((c) => h("li", { text: c })))) : null,
      h("div", { class: "inline-form" }, h("button", { type: "button", class: "button primary", onclick: () => {
        closeDrawer();
        resetKiteChat();
        go("kite", { item: s.id, week, analysis: s.analysis ? "1" : null });
      } },
        icon("kite"), "Hỏi Kite về tin này")),
      me?.role === "admin" ? h("p", { class: "hint source" }, `Nguồn: BC53.xlsx và decisions.json tuần ${vnDate(week)} · mã tin ${s.id.slice(0, 12)}`) : null);
  }

  /* ---------- charts helpers ---------- */
  function chartCard(title, hint, build) {
    const box = h("div");
    const card = sheet(h("div", { class: "chart-card" }, h("h2", { text: title }), hint ? h("p", { class: "hint", text: hint }) : null, box));
    requestAnimationFrame(() => build(box));
    return card;
  }
  function trendBreaks(mondays) {
    const out = [];
    for (let i = 0; i < mondays.length - 1; i++) {
      if ((new Date(mondays[i + 1]) - new Date(mondays[i])) / 86400000 > 7) out.push(i);
    }
    return out;
  }
  function delta(value, prev, unitLabel) {
    if (prev == null) return h("span", { class: "delta" }, "Không có kỳ trước để so");
    const d = value - prev;
    if (!d) return h("span", { class: "delta" }, `Bằng ${unitLabel}`);
    return h("span", { class: `delta ${d > 0 ? "up" : "down"}` }, icon(d > 0 ? "up" : "down"), `${d > 0 ? "+" : "−"}${num(Math.abs(d))} so với ${unitLabel}`);
  }

  /* ================= Overview ================= */
  async function overview(params) {
    const period = params.period || "latest";
    const [info, o] = await Promise.all([periods(), api(`/api/overview?period=${encodeURIComponent(period)}`)]);
    const prevLabel = o.key && o.key[0] === "month" ? "tháng trước" : "tuần trước";
    const change = (p) => go("overview", { period: p === "latest" ? null : p });
    const head = sheet(h("div", { class: "page-head" },
      h("div", null, pageHeading("overview")),
      periodControl(period, info, change)));
    head.classList.add("page-bar");
    const kpis = h("div", { class: "kpis kpi-row overview-kpis" }, o.kpis.map((k) => h("div", { class: "kpi glass" },
        h("div", { class: "kpi-label", text: k.label }),
        h("div", { class: "kpi-value tabular", text: num(k.value) }),
        delta(k.value, k.prev, prevLabel))));

    let lastWeek = null;
    const top = sheet(h("div", { class: "section-head" }, h("h2", { text: o.mondays.length === 1 ? "Top 5 của tuần" : "Tin đứng đầu mỗi tuần" }),
      link("report", periodToReport(period), "Toàn bộ →")),
      h("ul", { class: "stories" }, o.top.map((s) => {
        const tag = o.mondays.length > 1 && s.week !== lastWeek ? h("li", { class: "week-tag", text: `Tuần ${vnDate(s.week)}` }) : null;
        lastWeek = s.week;
        return [tag, h("li", null, h("button", { type: "button", class: "story", onclick: () => storyDrawer(s, s.week) },
          h("span", { class: "story-rank", text: String(s.rank) }),
          h("span", null, h("span", { class: "story-title", text: s.title }),
            h("span", { class: "story-meta" }, h("span", { text: countryLabel(s.country) }), h("span", { text: s.dimension }), h("span", { text: host(s.url) }))),
          h("span", { class: "story-score", title: SCORE_HINT, text: s.score != null ? dec(s.score) : "" })))];
      })));

    const fitWeek = o.mondays.length === 1 && o.top.length > 0;
    const trend = trendCard(o, fitWeek);
    if (fitWeek) trend.classList.add("fit-week-trend");

    const pick = (key) => (d) => go("report", periodToReport(period, { [key]: d.name }));
    const mix = chartCard("Cơ cấu tin", "Cùng số tin, chia theo chiều thông tin và theo phạm vi. Bấm một phần để xem các tin.", (box) => Charts.shares(box, {
      summary: "Tỷ trọng tin theo chiều thông tin và theo phạm vi",
      groups: [
        { label: "Chiều thông tin", items: o.dimensions, onPick: pick("dimension") },
        { label: "Phạm vi", items: o.scopes.map((d) => ({ ...d, scopeKind: d.name, name: reportScopeLabels[d.name] || d.name })),
          onPick: (d) => go("report", periodToReport(period, { scope_kind: d.scopeKind })) },
      ],
    }));
    const ctry = chartCard("Quốc gia nhiều tin nhất", o.unknown_country ? `${num(o.unknown_country)} tin chưa rõ quốc gia không nằm trong biểu đồ.` : "Top 10 quốc gia.", (box) =>
      Charts.bars(box, { items: o.countries, source: `Nguồn: cột “Quốc gia”, ${o.evidence_note}`, summary: "Số tin theo quốc gia", onPick: pick("country"), colorIndex: 3 }));
    const rates = o.groups.filter((g) => g.collected).map((g) => ({ name: g.name, rate: g.kept / g.collected }));
    rates.sort((a, b) => b.rate - a.rate);
    const groupHint = rates.length > 1 ? `Giữ lại nhiều nhất: ${rates[0].name} (${Math.round(rates[0].rate * 100)}% bài). Ít nhất: ${rates[rates.length - 1].name} (${Math.round(rates[rates.length - 1].rate * 100)}%).` : null;
    const groups = chartCard("Nhóm nguồn", groupHint, (box) =>
      Charts.columns(box, {
        labels: o.groups.map((g) => g.name),
        series: [{ name: o.analysis ? "Bài đầu vào" : "Bài thu được", values: o.groups.map((g) => g.collected) }, { name: "Còn lại sau sàng lọc", values: o.groups.map((g) => g.kept) }],
        source: "Nguồn: manifest.json → overview.groups",
        summary: o.groups.map((g) => `${g.name}, thu được ${num(g.collected)} bài, còn lại ${num(g.kept)} bài`).join(". "),
      }));
    // 12-column bento: trend 8 + top stories 4 · story mix 4 + source groups 4 + countries 4
    return [head, kpis, bento(span(8, trend), span(4, top), span(4, mix), span(4, groups), span(4, ctry))];
  }

  /* Trend chart with options: by week or month (default follows the period), line or columns, and which series. */
  const TREND_SERIES = [
    { key: "in_file", name: "Tin trong báo cáo", slot: 0 },
    { key: "confinement", name: "Tin có ở cữ (gồm Cả hai)", slot: 2 },
    { key: "postpartum", name: "Tin có chăm sóc sau sinh (gồm Cả hai)", slot: 3 },
    { key: "stories", name: "Tin sau gộp trùng", slot: 1 },
    { key: "collected", name: "Bài thu được", slot: 4 },
  ];
  function trendCard(o, fitWeek) {
    const saved = storage(() => {
      return JSON.parse(localStorage.getItem("bc53-trend4") || localStorage.getItem("bc53-trend3") || "{}");
    }) || {};
    const savedKeys = new Set(Array.isArray(saved.series) ? saved.series : []);
    if (savedKeys.delete("backfill_collected")) savedKeys.add("collected");
    const savedSeries = TREND_SERIES.filter((t) => savedKeys.has(t.key)).map((t) => t.key);
    const opts = {
      grain: o.key && (o.key[0] === "month" || o.key[0] === "all") ? "month" : "week",
      type: saved.type === "column" ? "column" : "line",
      series: savedSeries.length ? savedSeries : ["in_file", "confinement", "postpartum", "collected"],
    };
    const title = h("h2");
    const box = h("div");
    const seg = (label, key, choices) => h("div", { class: "segmented seg-sm", role: "group", "aria-label": label }, choices.map(([v, l]) =>
      h("button", { type: "button", "aria-pressed": String(opts[key] === v), onclick: (e) => {
        if (opts[key] === v) return;
        opts[key] = v;
        [...e.currentTarget.parentNode.children].forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget)));
        draw((key === "grain" && v === "month") || (key === "type" && v === "column"));
      } }, l)));
    const chips = h("div", { class: "series-chips", role: "group", "aria-label": "Chuỗi số liệu" }, TREND_SERIES.map((t) => {
      const sw = h("i", { class: "sw" }); sw.style.background = t.slot > 4 ? "var(--ink-3)" : `var(--s${t.slot + 1})`;
      return h("button", { type: "button", class: "series-chip", "aria-pressed": String(opts.series.includes(t.key)), onclick: (e) => {
        const on = opts.series.includes(t.key);
        if (on && opts.series.length === 1) return; // keep at least one series
        opts.series = on ? opts.series.filter((k) => k !== t.key) : TREND_SERIES.map((x) => x.key).filter((k) => k === t.key || opts.series.includes(k));
        e.currentTarget.setAttribute("aria-pressed", String(!on));
        draw(false);
      } }, sw, t.name);
    }));
    function draw(motion) {
      storage(() => localStorage.setItem("bc53-trend4", JSON.stringify({ type: opts.type, series: opts.series })));
      const monthly = opts.grain === "month";
      const rows = monthly ? o.trend_months : o.trend;
      const keys = rows.map((r) => (monthly ? r.month : r.monday));
      const ticks = rows.map((r) => {
        if (monthly) return `${r.month.slice(5)}/${r.month.slice(2, 4)}`;
        return r.start !== r.monday ? `${r.start.slice(8)}–${shortWeek(r.sunday)}` : shortWeek(r.start);
      });
      const series = TREND_SERIES.filter((t) => opts.series.includes(t.key)).map((t) => ({ name: t.name, slot: t.slot,
        values: rows.map((r) => r[t.key]) }));
      const breaks = [];
      for (let i = 0; i < keys.length - 1; i++) {
        const gap = monthly ? (Number(keys[i + 1].slice(0, 4)) * 12 + Number(keys[i + 1].slice(5))) - (Number(keys[i].slice(0, 4)) * 12 + Number(keys[i].slice(5)))
          : (new Date(keys[i + 1]) - new Date(keys[i])) / 86400000 / 7;
        if (gap > 1) breaks.push(i);
      }
      const highlight = rows.map((r, i) => (r.selected ? i : -1)).filter((i) => i >= 0);
      title.textContent = monthly ? "Số tin theo tháng" : "Số tin theo tuần";
      if (!rows.length) {
        box.replaceChildren(h("p", { class: "hint", text: "Chưa có dữ liệu trong biểu đồ." }));
        return;
      }
      const canPick = (i) => rows[i].in_file != null;
      const onPick = (i) => go("overview", { period: monthly ? `month:${keys[i]}` : `week:${keys[i]}` });
      const source = opts.series.includes("collected")
        ? "Nguồn: báo cáo BC53 và dữ liệu thu bù 01/09–08/11. Các bài trùng URL trong giai đoạn này tính một lần."
        : "Nguồn: manifest.json và BC53.xlsx mỗi tuần";
      const common = { labels: ticks, series, highlight, onPick, canPick, source, motion,
        summary: `${title.textContent}: ${series.map((x) => x.name).join(", ")}` };
      const height = fitWeek
        ? (plot) => matchMedia("(width > 980px)").matches ? plot.clientHeight : 300
        : 300;
      if (opts.type === "column") Charts.columns(box, { ...common, height });
      else Charts.line(box, { ...common, tickLabels: ticks, breaks, height, endLabels: true, labels: keys });
    }
    requestAnimationFrame(() => draw());
    return sheet(h("div", { class: "chart-card trend-card" },
      h("div", { class: "chart-head" }, title,
        h("div", { class: "chart-tools" }, seg("Gom theo", "grain", [["week", "Tuần"], ["month", "Tháng"]]), seg("Kiểu biểu đồ", "type", [["line", "Đường"], ["column", "Cột"]]))),
      chips, box));
  }

  /* ================= Report ================= */
  function analysisChip(single) {
    return h("span", { class: "chip accent" }, single ? "Bản phân tích cập nhật" : "Có kỳ đã phân tích lại");
  }

  async function report(params) {
    const info = await periods();
    const period = params.period || "latest";
    let mondays;
    if (period === "latest") mondays = [info.latest || info.weeks[0]?.monday].filter(Boolean);
    else if (period.startsWith("week:")) mondays = [period.slice(5)];
    else if (period.startsWith("month:")) mondays = info.weeks.filter((w) => w.monday.startsWith(period.slice(6))).map((w) => w.monday);
    else mondays = info.weeks.map((w) => w.monday);
    const query = new URLSearchParams();
    for (const key of ["q", "dimension", "country", "scope", "scope_kind", "group", "theme", "flag"]) {
      if (params[key]) query.set(key, params[key]);
    }
    if (params.follow) query.set("filters", params.follow);
    const tabs = [["list", "Danh sách tin"], ["funnel", "Phễu sàng lọc"], ["email", "Email"]];
    const tab = mondays.length === 1 && tabs.some(([key]) => key === params.tab) ? params.tab : "list";
    const request = new URLSearchParams(query);
    request.set("weeks", mondays.join(","));
    if (tab !== "list") request.set("tab", tab);
    else if (params.page) request.set("page", params.page);
    const result = await api("/api/report-list?" + request);
    const single = result.weeks.length === 1 ? { ...result, meta: result.weeks[0] } : null;
    const follow = digestFiltersFromHash(params.follow);
    const code = result.countries?.[params.country];
    const seed = { ...follow, ...Object.fromEntries(Object.entries({
      scopes: params.scope_kind || params.scope, dimensions: params.dimension, source_groups: params.group,
      countries: code, themes: params.theme, keywords: params.q,
    }).filter(([, value]) => value).map(([key, value]) => [key, [value]])) };
    const watch = query.size ? h("button", { type: "button", class: "button", onclick: () =>
      go("subscriptions", { new: "1", seed: JSON.stringify(seed), week: single?.meta.monday }) }, "Tạo lịch từ bộ lọc này") : null;
    const setParams = (patch) => go("report", Object.assign({}, params, patch));
    const label = single ? null : `${result.weeks.length} tuần · ${period === "all" ? "toàn bộ" : "tháng " + period.slice(6)}`;
    const kind = kindChip([...new Set(result.weeks.map((week) => week.kind))]);
    const analyzing = !!single?.meta.analysis;
    const downloadQuery = single ? `week=${single.meta.monday}&reviewed=1${analyzing ? "&analysis=1" : ""}` : "";
    const head = sheet(h("div", { class: "page-head report-head" },
      h("div", null, pageHeading("report"), label || kind ? h("p", { class: "lede" },
        label ? h("strong", { text: label }) : null, kind,
        !single && result.weeks.some((week) => week.analysis) ? analysisChip(false) : null) : null),
      h("div", { class: "head-tools" }, periodControl(period, info, (p) => go("report", { period: p === "latest" ? null : p })), watch,
        single && !blocked("review") ? link("review", { week: single.meta.monday }, h("span", { class: "button" }, "Kiểm tra tin")) : null,
        single ? h("div", { class: "head-tools" },
          h("a", { class: "button", href: `/download?${downloadQuery}&file=BC53.xlsx` }, icon("download"), "Excel"),
          single?.meta.has_eml ? h("a", { class: "button", href: `/download?${downloadQuery}&file=BC53.eml` }, icon("download"), "Email") : null) : null)),
      single ? h("dl", { class: "facts report-facts" }, [
        [analyzing ? "Tin trong bản phân tích" : "Tin trong báo cáo", num(single.meta.in_file)],
        ["Tin sau gộp trùng", num(single.meta.stories)],
        [analyzing ? "Bài đầu vào phân tích" : "Bài thu được", num(single.meta.collected)],
      ].map(([k, v]) => h("div", null, h("dt", { text: k }), h("dd", { text: v })))) : null,
      single ? h("div", { class: "tabs", role: "tablist" }, tabs.map(([k, l]) =>
        h("button", { role: "tab", type: "button", "aria-selected": String(tab === k), onclick: () => setParams({ tab: k === "list" ? null : k }) }, l))) : null);
    if (tab === "funnel") { const f = funnel(single); evidence(f[0]); return [head, f]; }
    if (tab === "email") return [head, await emailView(single)];
    return [head, evidence(storyList(result, params, setParams, !single))];
  }

  function storyList(result, params, setParams, multi) {
    const { rows, page, pages, matched, total } = result;
    const sort = (values) => [...values].sort((a, b) => a.localeCompare(b, "vi"));
    // values: strings, or [value, shown text] pairs
    const select = (key, label, values) => h("select", { "aria-label": label, onchange: (e) => setParams({ [key]: e.target.value || null, page: null }) },
      h("option", { value: "" }, label), values.map((v) => {
        const [value, text] = Array.isArray(v) ? v : [v, v];
        return h("option", { value, selected: params[key] === value }, text);
      }));
    const searchBox = h("form", { class: "search", onsubmit: (e) => { e.preventDefault(); setParams({ q: e.target.q.value || null, page: null }); } },
      icon("search"), h("input", { name: "q", type: "search", value: params.q || "", placeholder: "Tìm trong tiêu đề, tóm tắt, link…", "aria-label": "Tìm tin trong báo cáo" }));
    const active = ["dimension", "country", "scope", "scope_kind", "group", "q", "flag", "theme", "follow"].some((k) => params[k]);
    const scopeOptions = Object.entries(reportScopeLabels);
    if (params.scope && !params.scope_kind && !reportScopeLabels[params.scope]) {
      scopeOptions.unshift([params.scope, `Có phạm vi ${params.scope}`]);
    }
    const scopePicker = h("select", { "aria-label": "Phạm vi", onchange: (e) =>
      setParams({ scope_kind: e.target.value || null, scope: null, page: null }) },
    h("option", { value: "" }, "Phạm vi"),
    scopeOptions.map(([value, text]) => h("option", { value, selected: (params.scope_kind || params.scope) === value }, text)));
    return sheet(
      h("div", { class: "filters" }, searchBox,
        select("dimension", "Chiều thông tin", sort(result.dimensions)),
        scopePicker,
        select("country", "Quốc gia", sort(Object.keys(result.countries)).map((country) => [country, countryLabel(country)])),
        select("group", "Nhóm nguồn", sort(result.groups)),
        h("label", { class: "chip" }, h("input", { type: "checkbox", checked: !!params.flag, onchange: (e) => setParams({ flag: e.target.checked ? "1" : null, page: null }) }), "Chỉ tin cần kiểm tra")),
      h("div", { class: "result-line" }, h("span", null, `${num(matched)} / ${num(total)} tin`,
        params.theme ? ` · chủ đề: ${THEME_LABEL[params.theme] || params.theme}` : ""),
        active ? h("button", { type: "button", class: "linkish", onclick: () => go("report", { period: params.period, tab: params.tab }) }, "Bỏ mọi bộ lọc") : null),
      rows.length ? h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, h("th", { class: "num", text: "#" }), h("th", { text: "Tin" }), multi ? h("th", { text: "Tuần" }) : null,
          h("th", { text: "Quốc gia" }), h("th", { text: "Chiều" }), h("th", { text: "Phạm vi" }), h("th", { class: "num", title: SCORE_HINT, text: "Điểm" }), h("th", null, h("span", { class: "sr", text: "Nguồn" })))),
        h("tbody", null, rows.map((s) => h("tr", { class: "rowlink", tabindex: "0", onclick: (e) => { if (!e.target.closest("a")) openStory(s.week, s.id, s.analysis); }, onkeydown: (e) => { if (e.key === "Enter") openStory(s.week, s.id, s.analysis); } },
          h("td", { class: "num", text: String(s.rank) }),
          h("td", null, h("div", { class: "cell-title", text: s.title }), h("div", { class: "cell-sub", text: s.review_pending_summary ? "Tóm tắt đang chờ kiểm chứng" : s.summary }),
            s.check.length ? h("span", { class: "chip warn", style: { marginTop: "6px" } }, `${s.check.length} điểm cần kiểm tra`) : null),
          multi ? h("td", { text: shortWeek(s.week) }) : null,
          h("td", { text: countryLabel(s.country) }), h("td", { text: s.dimension }), h("td", { text: s.scopes.join(", ") || "—" }),
          h("td", { class: "num", title: SCORE_HINT, text: dec(s.score) }),
          h("td", null, h("a", { href: s.url, target: "_blank", rel: "noopener noreferrer", title: host(s.url), "aria-label": `Mở nguồn gốc: ${host(s.url)}` }, icon("link"))))))))
        : h("div", { class: "empty" }, h("b", { text: "Không có tin khớp bộ lọc" }), "Thử bỏ bớt bộ lọc hoặc đổi kỳ."),
      pages > 1 ? h("div", { class: "pager" },
        h("button", { class: "button", type: "button", disabled: page <= 1, onclick: () => setParams({ page: page - 1 }) }, "Trước"),
        h("span", { text: `Trang ${page}/${pages}` }),
        h("button", { class: "button", type: "button", disabled: page >= pages, onclick: () => setParams({ page: page + 1 }) }, "Sau")) : null);
  }

  function funnel(b) {
    const m = b.meta;
    const steps = [
      { name: m.analysis ? "Bài đầu vào phân tích" : "Bài thu được trong tuần", value: m.collected },
      { name: "Tin sau gộp trùng", value: m.stories },
      { name: "Giữ sau sàng lọc", value: (m.routes || {}).keep || 0 },
      { name: "Trong báo cáo", value: m.in_file },
    ];
    const groups = Object.entries(m.groups);
    const reasons = Object.entries(m.drop_reasons).map(([name, value]) => ({ name: routeLabel(name), value }));
    return [
      h("div", { class: "grid-2-even" },
        chartCard("Phễu sàng lọc", m.analysis ? "Từ đầu vào đến danh sách tin của bản phân tích." : "Từ bài thu được đến tin trong báo cáo.", (box) => Charts.bars(box, { items: steps, source: me?.role === "admin" ? "Nguồn: manifest.json (overview.groups, stories, routes, in_file)" : "Nguồn: nhật ký dựng báo cáo của kỳ", summary: "Phễu sàng lọc", colorIndex: 0, unit: "bài" })),
        chartCard("Lý do bị loại", "Mỗi tin bị loại ghi một lý do.", (box) => {
          Charts.bars(box, { items: reasons, source: me?.role === "admin" ? "Nguồn: decisions.json → route_reason" : "Nguồn: nhật ký sàng lọc của kỳ", summary: "Số tin theo lý do bị loại", colorIndex: 2 });
          for (const label of box.querySelectorAll(".hbar-name")) {
            label.addEventListener("pointerenter", () => showLabelTip(label, label.textContent));
            label.addEventListener("pointerleave", hideLabelTip);
          }
        })),
      chartCard("Theo nhóm nguồn", m.analysis ? "Đầu vào, số bị loại và số còn lại trong bản phân tích." : "Bài thu được, bị loại và còn lại của từng nhóm.", (box) => Charts.columns(box, {
        labels: groups.map(([g]) => g),
        series: [{ name: m.analysis ? "Đầu vào" : "Thu được", values: groups.map(([, c]) => c.collected) }, { name: "Bị loại", values: groups.map(([, c]) => c.dropped) }, { name: "Còn lại", values: groups.map(([, c]) => c.kept) }],
        source: "Nguồn: manifest.json → overview.groups", summary: "Bài theo nhóm nguồn",
      })),
    ];
  }

  async function emailView(b) {
    const heading = h("h2", { text: b.meta.review_revision ? "Nội dung email đã duyệt" : b.meta.analysis ? "Nội dung email phân tích" : "Nội dung email" });
    if (!b.meta.has_eml) return sheet(heading, h("p", { class: "hint", text: "Tuần này chưa có email báo cáo." }));
    const email = await api("/api/email?" + new URLSearchParams({
      week: b.meta.monday, reviewed: "1", ...(b.meta.analysis ? { analysis: "1" } : {}),
    }));
    let body = email.body;
    const groupLine = /^Số tin theo nhóm:/m;
    const addScope = Object.keys(b.scope_counts).length > 0 && groupLine.test(body) && !/^Số tin theo phạm vi:/m.test(body);
    if (addScope) {
      const counts = { "Chỉ ở cữ": 0, "Chỉ chăm sóc sau sinh": 0, "Cả hai": 0, "Chưa rõ": 0 };
      for (const [scope, count] of Object.entries(b.scope_counts)) {
        counts[Object.hasOwn(counts, scope) ? scope : "Chưa rõ"] += count;
      }
      const breakdown = Object.entries(counts).filter(([scope, count]) => scope !== "Chưa rõ" || count)
        .map(([scope, count]) => scope + " " + count).join(" · ");
      body = body.replace(groupLine, (marker) => "Số tin theo phạm vi: " + breakdown + ".\n" + marker);
    }
    return sheet(h("div", { class: "report-email" },
      h("div", { class: "section-head" }, heading),
      h("dl", { class: "kv" }, h("dt", { text: "Tiêu đề" }), h("dd", { text: email.subject })),
      addScope ? h("p", { class: "hint", text: "Dòng số tin theo phạm vi được bổ sung từ danh sách tin của kỳ để đối chiếu với thư đã lưu." }) : null,
      h("pre", { class: "quote report-email-body", text: body })));
  }

  /* ================= Story review ================= */
  const REVIEW_ACTIONS = { apply: "Đã cập nhật", keep: "Giữ nguyên", edit: "Đã lưu kết quả", exclude: "Đề xuất loại", pending: "Để sau" };

  async function reviewPage(params) {
    const info = await periods();
    const week = params.week || info.latest || info.weeks[0]?.monday;
    if (!week) return sheet(pageHeading("review"), h("div", { class: "empty", text: "Chưa có kỳ báo cáo." }));
    const update = (patch) => go("review", { week, status: params.status, group: params.group, kind: params.kind, ...patch });
    const kind = params.kind || "action";
    // 08/12/2026: the auto queue is already decided by the system, so it has no pending/done split; show it whole.
    const status = kind === "auto" ? "all" : params.status || "pending";
    const query = new URLSearchParams({ week, status, kind, ...(params.group ? { group: params.group } : {}), page: params.page || 1 });
    const result = await api(`/api/story-review?${query}`);
    const choice = h("select", { "aria-label": "Kỳ cần kiểm tra", onchange: (event) => update({ week: event.target.value, group: null }) },
      info.weeks.map((item) => h("option", { value: item.monday, selected: week === item.monday },
        `${vnDate(item.monday)} – ${vnDate(item.sunday)}`)));
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("review"),
      h("p", { class: "lede", text: result.analysis ? "Xét duyệt tin gắn cờ trong bản phân tích của kỳ." : "Xét duyệt tin gắn cờ trong báo cáo của kỳ." })),
      h("div", { class: "head-tools" }, choice,
        link("report", { period: `week:${week}`, flag: "1" }, h("span", { class: "button" }, "Xem trong Báo cáo")))));
    const labels = { pending: "Chờ duyệt", done: "Đã xử lý", all: "Tất cả" };
    // 08/12/2026: three queues. Penalties already applied and countries no text names on global platforms leave
    // the default queue, so it holds only what a reviewer can act on, highest rank first.
    const kindHints = {
      action: "Cờ cần người đối chiếu, tin xếp hạng cao ở trên.",
      auto: "Hệ thống đã trừ điểm hoặc hạ hạng; chỉ cần xem khi muốn đổi quyết định.",
      unknown: "Bài trên nền tảng toàn cầu (Reddit, YouTube, Instagram…) chưa có quốc gia; thường bài không nêu nơi đăng. Mở tin để gán nếu tìm được căn cứ.",
    };
    const queues = h("div", { class: "segmented", role: "group", "aria-label": "Hàng chờ" }, [...result.kinds]
      .sort((x, y) => ["action", "unknown", "auto"].indexOf(x.value) - ["action", "unknown", "auto"].indexOf(y.value)).map((item) =>
      h("button", { type: "button", "aria-pressed": String(kind === item.value), onclick: () => update({ kind: item.value, page: null }) },
        `${item.label} · ${num(item.stories)}`)));
    const filters = h("div", { class: "filters review-filters" }, queues,
      kind === "auto" ? null : h("div", { class: "segmented", role: "group", "aria-label": "Trạng thái xét duyệt" }, Object.entries(labels).map(([value, label]) =>
        h("button", { type: "button", "aria-pressed": String(status === value), onclick: () => update({ status: value }) },
          `${label} · ${num(result.counts[value])}`))),
      h("select", { class: "review-group", "aria-label": "Nhóm cờ", onchange: (event) => update({ group: event.target.value }) },
        h("option", { value: "", text: "Tất cả nhóm cờ" }),
        result.groups.map(([value, text]) => h("option", { value, text, selected: params.group === value }))),
      h("p", { class: "hint review-hint", text: kindHints[kind] || "" }));
    const rows = result.rows.length ? h("div", { class: "table-scroll" }, h("table", { class: "data review-table" },
      h("thead", null, h("tr", null,
        h("th", { scope: "col", text: "Tin" }),
        ["Nhóm cờ · khâu", "Tiến độ"].map((text) => h("th", { scope: "col", class: "review-wide-cell", text })))),
      h("tbody", null, result.rows.map((row) => {
        const groups = row.reasons.join(" · ");
        const stages = (row.stages || []).join(" · ");
        const badge = () => h("span", { class: `chip ${row.remaining ? "warn" : "good"}` },
          row.remaining ? `${num(row.remaining)} / ${num(row.flag_count)} cờ chờ` : "Đã xử lý");
        return h("tr", null,
          h("td", null, h("button", { type: "button", class: "linkish review-title", onclick: () => openReviewStory(week, row.id) }, row.title),
            h("span", { class: "cell-sub" }, row.rank ? `${row.rank <= 5 ? "Top 5 · " : ""}Hạng ${row.rank} · ` : "", countryLabel(row.country)),
            h("div", { class: "review-mobile-meta" }, h("span", { text: groups }), badge())),
          h("td", { class: "review-wide-cell" }, groups, stages ? h("span", { class: "cell-sub", text: stages }) : null),
          h("td", { class: "review-wide-cell" }, badge()));
      })))) :
      h("div", { class: "empty", text: result.counts.all ? "Không có tin khớp bộ lọc." : "Kỳ này chưa có tin gắn cờ." });
    const pager = result.pages > 1 ? h("div", { class: "pager" },
      h("button", { type: "button", class: "button", disabled: result.page <= 1, onclick: () => update({ page: result.page - 1 }) }, "Trước"),
      h("span", { text: `Trang ${result.page}/${result.pages}` }),
      h("button", { type: "button", class: "button", disabled: result.page >= result.pages, onclick: () => update({ page: result.page + 1 }) }, "Sau")) : null;
    return [head, sheet(filters, rows, pager)];
  }

  async function openReviewStory(week, id) {
    const token = renderToken;
    try {
      const story = await api(`/api/story-review/detail?${new URLSearchParams({ week, id })}`);
      if (token !== renderToken) return;
      const quote = (source, label) => h("div", null,
        h("a", { href: source.url, target: "_blank", rel: "noopener noreferrer", text: label }),
        h("p", { class: "quote", text: source.quote }));
      const hasConflict = story.flags.some((flag) => /mâu thuẫn|các nguồn nêu giá trị khác nhau/i.test(flag.reason));
      const comparison = story.source_conflict?.length ? story.source_conflict : story.comparison_sources;
      const country = story.country_diagnosis;
      const countryState = { verified: "Có căn cứ trực tiếp", estimated: "Ước tính", multiple: "Nhiều thị trường", unknown: "Chưa đủ căn cứ" };
      const countryReason = { no_code: "Mô hình để trống quốc gia", invalid_code: "Mã quốc gia không hợp lệ",
        no_quote: "Thiếu trích dẫn", quote_not_found: "Trích dẫn không khớp nguồn", place_mismatch: "Địa danh không khớp mã nước",
        multiple_places: "Trích đoạn nhắc tới nhiều nước", indirect_role: "Nguồn chỉ nêu tín hiệu gián tiếp",
        model_unavailable: "Chưa chạy xong lượt đối chiếu", weak_place: "Địa danh chưa được xác minh" };
      const hasCountryFlag = story.flags.some((flag) => /quốc gia/i.test(flag.reason));
      openDrawer(story.title, h("div", { class: "review-detail" },
        h("section", null, h("h3", { text: "Tóm tắt trong báo cáo" }), h("p", { text: story.summary })),
        h("section", null, h("h3", { text: "Căn cứ từ nguồn" }),
          story.excerpt ? h("p", { class: "quote", text: story.excerpt }) : h("p", { class: "hint", text: "Chưa có trích đoạn lưu cho tin này." }),
          story.url ? h("a", { href: story.url, target: "_blank", rel: "noopener noreferrer" }, "Mở nguồn gốc") : null),
        story.country_hints?.length || story.country_source || (hasCountryFlag && country?.status) ? h("section", null,
          h("h3", { text: "Căn cứ quốc gia" }),
          country?.status ? h("p", { class: "hint", text: [countryState[country.status], countryReason[country.reason],
            country.previous ? `Bản trước ghi ${country.previous}` : null,
            country.suggested && country.status !== "verified" ? `Mô hình đề xuất ${country.suggested}` : null].filter(Boolean).join(" · ") }) : null,
          story.country_source ? quote(story.country_source, "Nguồn xác định quốc gia") : null,
          !story.country_source && country?.source ? quote(country.source, "Nguồn cần đối chiếu") : null,
          story.country_hints?.length ? h("p", { class: "hint", text: "Gợi ý để đối chiếu" },
            ...story.country_hints.map((hint) => h("span", { class: "chip", text: `${hint.country} · ${hint.basis}` }))) : null) : null,
        story.quote_rejects?.length ? h("section", null, h("h3", { text: "Câu trích bị loại" }),
          story.quote_rejects.map((item) => h("div", null,
            h("p", { class: "hint", text: [item.step === "repair" ? "Lần sửa nháp" : "Bản nháp đầu",
              item.step === "repair" && item.id_known === false ? `mã câu ${item.evidence_id || "trống"} không có trong nguồn` : null,
              item.loose_match ? "khớp nguồn nếu bỏ qua dấu câu và chữ hoa" : "không tìm thấy trong nguồn"].filter(Boolean).join(" · ") }),
            item.quote ? h("p", { class: "quote", text: item.quote }) : null))) : null,
        story.draft_source && !hasConflict ? h("section", null, h("h3", { text: "Trích dẫn của bản nháp" }),
          quote(story.draft_source, "Mở bài được trích dẫn")) : null,
        hasConflict && comparison?.length ? h("section", null,
          h("h3", { text: story.source_conflict?.length ? "Giá trị theo từng nguồn" : "Nguồn để đối chiếu" }),
          h("div", { class: "review-source-pair" }, comparison.map((source, i) => quote(source, `Mở nguồn ${i + 1}`)))) : null,
        story.country_choices?.length ? h("datalist", { id: "review-country-choices" },
          story.country_choices.map((name) => h("option", { value: name }))) : null,
        h("section", null, h("h3", { text: "Cờ cần kiểm tra" }),
          story.flags.map((flag, index) => reviewFlagForm(story, flag, index === 0)))));
    } catch (error) {
      if (token === renderToken) openDrawer("Không tải được tin", h("p", { class: "error", text: error.message }));
    }
  }

  function reviewAnswerInput(field, value) {
    if (field.kind === "country") {
      return h("input", { type: "text", list: "review-country-choices", maxlength: 1500, value,
        placeholder: "Gõ tên hoặc chọn quốc gia" });
    }
    if (field.kind === "select") {
      const choices = field.choices.slice();
      if (value && !choices.includes(value)) choices.push(value);
      return h("select", null, h("option", { value: "", text: "Chọn kết quả" }),
        choices.map((choice) => h("option", { value: choice, text: choice, selected: choice === value })));
    }
    return h("textarea", { rows: 3, maxlength: 1500 }, value);
  }

  function reviewFlagForm(story, flag, open) {
    let revision = flag.revision;
    let saving = false;
    const history = [...flag.history];
    const latest = history[0];
    const badge = h("span", { class: "chip" });
    const timeline = h("div", { class: "review-log" });
    const answerField = flag.answer_field || { kind: "text", label: "Kết quả kiểm tra" };
    const correction = reviewAnswerInput(answerField, latest?.correction || "");
    const correctionRow = h("label", { class: "field" }, answerField.label, correction);
    const message = h("p", { class: "hint", role: "status" });
    const save = h("button", { class: "button primary", type: "submit" });
    const exclude = h("button", { type: "button", class: "button", onclick: () => submit("exclude") }, "Đề xuất loại");
    const outsideScope = () => answerField.apply === "scopes" && correction.value === "Ngoài phạm vi";
    correction.required = true;
    correction.addEventListener("input", sync);
    function sync() {
      save.textContent = outsideScope() ? "Đề xuất loại" : answerField.button || "Lưu kết quả";
      exclude.hidden = outsideScope();
    }
    function drawHistory() {
      const state = history[0]?.action;
      badge.textContent = REVIEW_ACTIONS[state] || "Chờ duyệt";
      badge.className = `chip ${["apply", "keep"].includes(state) ? "good" : state === "pending" || !state ? "warn" : ""}`;
      timeline.replaceChildren(...history.map((event) => h("div", null,
        h("b", { text: REVIEW_ACTIONS[event.action] }),
        h("p", { class: "hint", text: `${event.actor} · ${vnTime(event.decided_at)}` }),
        event.note ? h("p", { text: event.note }) : null,
        event.correction ? h("p", { class: "quote", text: event.correction }) : null)));
    }
    sync();
    drawHistory();
    async function submit(action, reviewNote = "") {
      if (saving) return;
      saving = true;
      save.disabled = true;
      message.className = "hint";
      message.textContent = "Đang lưu…";
      try {
        const result = await post("/api/story-review", { week: story.week, story_id: story.id, version: story.version,
          flag_id: flag.id, revision, action, note: reviewNote, correction: correction.value });
        revision = result.revision;
        history.unshift(result);
        drawHistory();
        message.textContent = action === "apply" ? "Đã cập nhật trên dashboard." : "Đã lưu quyết định.";
        if (parseHash().page === "review") render();
      } catch (error) {
        message.textContent = error.message;
        message.className = "error";
      } finally {
        saving = false;
        save.disabled = false;
      }
    }
    const form = h("form", { class: "review-form", onsubmit: (event) => {
      event.preventDefault();
      if (outsideScope()) submit("exclude", "Ngoài phạm vi");
      else submit(answerField.apply ? "apply" : "edit");
    } }, correctionRow,
    h("div", { class: "inline-form" }, save, h("button", { type: "button", class: "button", onclick: () => submit("keep") }, "Giữ nguyên"),
      h("button", { type: "button", class: "button", onclick: () => submit("pending") }, "Để sau"), exclude), message);
    return h("details", { class: "review-flag", open }, h("summary", null, h("span", { text: flag.reason }), badge,
        flag.stage_label ? h("span", { class: "cell-sub", text: [flag.stage_label, flag.kind !== "action" ? flag.kind_label : null].filter(Boolean).join(" · ") }) : null), form,
      h("details", { class: "review-history" }, h("summary", { text: "Lịch sử quyết định" }), timeline));
  }

  /* ================= Trending ================= */
  const THEME_LABEL = { centres: "Trung tâm ở cữ & cơ sở chăm sóc sau sinh", public: "Ở cữ công lập, trợ cấp & miễn phí", policy: "Chính sách, luật & đề xuất",
    price: "Giá & chi phí dịch vụ", pump: "Máy hút sữa & thiết bị", feeding: "Cho con bú & sữa mẹ", mental: "Sức khỏe tinh thần sau sinh",
    recovery: "Phục hồi cơ thể sau sinh", food: "Dinh dưỡng & món ăn ở cữ", custom: "Tập tục & kiêng cữ", premium: "Khách sạn & dịch vụ cao cấp",
    homecare: "Hộ sinh, doula & chăm sóc tại nhà", nanny: "Bảo mẫu & người chăm ở cữ", research: "Nghiên cứu khoa học",
    complication: "Biến chứng & sức khỏe người mẹ", leave: "Nghỉ thai sản & việc làm" };
  const STATUS = { up: ["good", "Tăng"], new: ["accent", "Mới xuất hiện"], down: ["bad", "Giảm"], steady: ["", "Ổn định"] };
  async function openStory(week, id, analysis = false) {
    const token = renderToken;
    const params = new URLSearchParams({ week, id });
    if (analysis) params.set("analysis", "1");
    try {
      const story = await api("/api/report-story?" + params);
      if (token === renderToken) storyDrawer(story, week);
    } catch (error) {
      if (token === renderToken) openDrawer("Không tải được chi tiết tin", h("p", { text: error.message }));
    }
  }
  const storyButton = (s, rank) => h("button", { type: "button", class: "story", onclick: () => openStory(s.week, s.id, s.analysis) },
    h("span", { class: "story-rank", text: rank != null ? String(rank) : String(s.rank) }),
    h("span", null, h("span", { class: "story-title", text: s.title }),
      h("span", { class: "story-meta" }, h("span", { text: countryLabel(s.country) }), h("span", { text: s.dimension }), h("span", { text: `tuần ${shortWeek(s.week)}` }))),
    h("span"));

  async function trendsPage(params) {
    const t = await api(`/api/trends${params.week ? `?week=${params.week}` : ""}`);
    const baseText = t.base_weeks.length ? `${t.base_weeks.length} tuần có dữ liệu trước đó (${t.base_weeks.map(shortWeek).join(", ")})` : "không có tuần trước để so";
    const head = sheet(h("div", { class: "page-head" },
      h("div", null, pageHeading("trends"),
        h("p", { class: "lede" }, h("strong", { text: `Tuần ${vnDate(t.week)}` }), h("span", { class: "muted", text: `${num(t.stories)} tin, so với ${baseText}` }), t.analysis ? analysisChip(true) : null)),
      h("div", { class: "head-tools" }, h("select", { "aria-label": "Chọn tuần", onchange: (e) => go("trends", { week: e.target.value }) },
        t.weeks.map((w) => h("option", { value: w, selected: w === t.week }, `Tuần ${vnDate(w)}`))))));
    const period = `week:${t.week}`;
    const findings = sheet(h("div", { class: "section-head" }, h("h2", { text: "Nhận định" }), h("p", { text: "Tính từ dữ liệu tuần này, không do AI viết" })),
      t.findings.length ? h("ol", { class: "findings" }, t.findings.map((f, i) => h("li", null,
        h("span", { class: "finding-mark", "aria-hidden": "true", text: String(i + 1) }),
        h("div", null, h("p", { text: f.text }),
          h("div", { class: "meta" }, link("report", periodToReport(period, f.filter), "Xem các tin làm bằng chứng →")))))) :
        h("div", { class: "empty" }, h("b", { text: "Chưa có nhận định" }), "Tuần này chưa có tin nào trong báo cáo."));
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Tất cả chủ đề" }), h("p", { text: `${num(t.untagged)} tin không khớp chủ đề nào` })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Chủ đề", "Tin tuần này", "Tỷ trọng", "Trước đó", "Thay đổi", "Xu hướng"].map((x, i) => h("th", { class: i && i < 5 ? "num" : null, text: x })))),
        h("tbody", null, t.themes.map((r) => h("tr", { class: "rowlink", tabindex: "0", onclick: () => go("report", { period: `week:${t.week}`, theme: r.key }), onkeydown: (e) => { if (e.key === "Enter") go("report", { period: `week:${t.week}`, theme: r.key }); } },
          h("th", { text: r.name }), h("td", { class: "num", text: num(r.count) }), h("td", { class: "num", text: `${r.share.toLocaleString("vi-VN")}%` }),
          h("td", { class: "num", text: r.base_share != null ? `${r.base_share.toLocaleString("vi-VN")}%` : "—" }),
          h("td", { class: "num", text: r.delta != null ? `${r.delta > 0 ? "+" : ""}${r.delta.toLocaleString("vi-VN")} điểm` : "—" }),
          h("td", null, h("span", { class: `chip ${STATUS[r.status][0]}` }, STATUS[r.status][1]))))))));
    const top8 = [...t.themes].sort((a, b) => b.count - a.count).slice(0, 8);
    const compare = chartCard("Tỷ trọng chủ đề: tuần này và trước đó (%)", "8 chủ đề nhiều tin nhất tuần này. Một tin có thể thuộc nhiều chủ đề.", (box) => Charts.columns(box, {
      labels: top8.map((r) => r.name.split(" & ")[0].split(",")[0]),
      series: [{ name: "Tuần này", values: top8.map((r) => r.share) }, { name: "TB các tuần trước", values: top8.map((r) => r.base_share || 0), slot: 2 }],
      format: (v) => `${(Math.round(v * 10) / 10).toLocaleString("vi-VN")}%`, source: "Nguồn: BC53.xlsx các tuần", summary: "So sánh tỷ trọng chủ đề",
      onPick: (i) => go("report", { period: `week:${t.week}`, theme: top8[i].key }),
    }));
    const ts = t.theme_series;
    const lines = chartCard("5 chủ đề lớn qua 12 tuần có dữ liệu (% tin mỗi tuần)", "Vạch đứt là khoảng trống không có dữ liệu.", (box) => Charts.line(box, {
      labels: ts.weeks, tickLabels: ts.weeks.map(shortWeek), series: ts.series.map((x) => ({ name: x.name, values: x.values })),
      breaks: trendBreaks(ts.weeks), highlight: [ts.weeks.indexOf(t.week)].filter((i) => i >= 0),
      format: (v) => `${v.toLocaleString("vi-VN")}%`, source: "Nguồn: BC53.xlsx các tuần", summary: "Tỷ trọng 5 chủ đề lớn theo tuần",
    }));
    const dims = chartCard("Chiều thông tin: tuần này và trước đó (%)", null, (box) => Charts.columns(box, {
      labels: t.dimensions.map((d) => d.name), series: [{ name: "Tuần này", values: t.dimensions.map((d) => d.now) }, { name: "TB các tuần trước", values: t.dimensions.map((d) => d.base), slot: 2 }],
      format: (v) => `${(Math.round(v * 10) / 10).toLocaleString("vi-VN")}%`, source: "Nguồn: BC53.xlsx → cột “Chiều thông tin”", summary: "Chiều thông tin tuần này so với trước",
    }));
    const countries = chartCard("Quốc gia tăng tỷ trọng nhiều nhất", "Điểm % tăng so với các tuần trước. Bấm để xem xu hướng nước đó.", (box) => Charts.bars(box, {
      items: t.rising_countries.filter((c) => c.delta > 0).map((c) => ({ name: c.name, value: c.delta })), colorIndex: 3, unit: "điểm %",
      source: "Nguồn: BC53.xlsx → cột “Quốc gia”", summary: "Quốc gia tăng tỷ trọng", onPick: (d) => go("countries", { country: d.name }),
    }));
    return [head, bento(span(6, findings), span(6, compare), span(6, lines), span(3, dims), span(3, countries), span(12, evidence(table)))];
  }

  async function countriesPage(params) {
    const d = await api(`/api/country-trends${params.country ? `?country=${encodeURIComponent(params.country)}` : ""}`);
    const c = d.detail;
    const head = sheet(h("div", { class: "page-head" },
      h("div", null, pageHeading("countries"), h("p", { class: "lede" }, `Xu hướng theo quốc gia. Tỷ trọng tin tuần ${vnDate(d.latest)} so với ${d.base_weeks.length} tuần có dữ liệu trước đó gộp lại, vì số tin mỗi tuần thay đổi theo nguồn thu thập. `
          + "Số tin đếm trên bản phân tích của từng kỳ (đã áp sửa của admin); Hồ sơ quốc gia đếm trên báo cáo đã phát hành nên có thể khác.",
        d.analysis ? analysisChip(false) : null)),
      h("div", { class: "head-tools" }, h("select", { "aria-label": "Chọn quốc gia", title: "Số trong ngoặc: tin trong bản phân tích của các kỳ", onchange: (e) => go("countries", { country: e.target.value }) },
        d.countries.map((x) => h("option", { value: x.name, selected: c && x.name === c.name }, `${x.name} (${num(x.total)})`))),
        c ? link("profiles", { country: c.name }, h("span", { class: "button" }, "Hồ sơ quốc gia →")) : null)));
    if (!c) return [head, sheet(h("div", { class: "empty" }, h("b", { text: "Chưa có dữ liệu quốc gia" })))];
    const weekly = c.weekly;
    const detail = bento(
      span(8, chartCard(`${c.name}: số tin mỗi tuần`, `Tổng ${num(c.total)} tin trong bản phân tích, ${weekly.filter((w) => w.count).length} tuần có tin. Bấm một điểm để xem tin của tuần đó.`, (box) => Charts.line(box, {
        labels: weekly.map((w) => w.monday), tickLabels: weekly.map((w) => shortWeek(w.monday)), series: [{ name: "Số tin", values: weekly.map((w) => w.count) }],
        breaks: trendBreaks(weekly.map((w) => w.monday)), highlight: [weekly.length - 1], source: "Nguồn: BC53.xlsx các tuần", summary: `Số tin của ${c.name} theo tuần`,
        onPick: (i) => go("report", { period: `week:${weekly[i].monday}`, country: c.name }),
      }))),
      stack(4,
        chartCard("Chiều thông tin", null, (box) => Charts.donut(box, { items: c.dimensions, source: "Nguồn: cột “Chiều thông tin”", summary: "Chiều thông tin" })),
        chartCard("Phạm vi", null, (box) => Charts.donut(box, { items: c.scopes, source: "Nguồn: cột “Phạm vi”", summary: "Phạm vi" }))),
      span(8, sheet(h("div", { class: "section-head" }, h("h2", { text: "Tin gần đây" }), link("report", { period: "all", country: c.name }, "Tin của nước này →")),
        h("ul", { class: "stories" }, c.recent.slice(0, 5).map((s, i) => h("li", null, storyButton(s, i + 1)))))),
      span(4, chartCard("Chủ đề nhiều nhất", null, (box) => Charts.bars(box, { items: c.themes, colorIndex: 1, source: "Nguồn: từ khóa trên tiêu đề và tóm tắt", summary: "Chủ đề" }))));
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Tất cả quốc gia" }), h("p", { text: "Bấm để xem xu hướng của nước đó" })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Quốc gia", "Tin tuần mới nhất", "Tỷ trọng", "Tỷ trọng trước đó", "Thay đổi", "Tổng", "Tin về ở cữ", "Chủ đề chính"].map((x, i) => h("th", { class: i && i < 7 ? "num" : null, text: x })))),
        h("tbody", null, d.countries.map((x) => h("tr", { class: "rowlink", tabindex: "0", "aria-current": c && x.name === c.name ? "true" : null, onclick: () => go("countries", { country: x.name }), onkeydown: (e) => { if (e.key === "Enter") go("countries", { country: x.name }); } },
          h("th", { text: x.name }), h("td", { class: "num", text: num(x.latest) }), h("td", { class: "num", text: `${x.share.toLocaleString("vi-VN")}%` }),
          h("td", { class: "num", text: x.base_share != null ? `${x.base_share.toLocaleString("vi-VN")}%` : "—" }),
          h("td", { class: "num" }, x.change == null ? "—" : h("span", { class: `delta ${x.change > 0 ? "up" : x.change < 0 ? "down" : ""}` }, `${x.change > 0 ? "+" : ""}${x.change.toLocaleString("vi-VN")} điểm`)),
          h("td", { class: "num", text: num(x.total) }), h("td", { class: "num", text: num(x.confinement) }), h("td", { text: x.top_theme || "—" })))))));
    detail.classList.add("country-detail");
    return [head, detail, evidence(table)];
  }

  let profileNotice = null;
  const profileReviewFilters = new Map();
  let profileFooterOpen = null;
  let profileFooterReopen = null;

  /* Hồ sơ quốc gia (bố cục 03/12/2026): đầu trang → ô dữ kiện → thay đổi 4 tuần → danh mục theo nhóm → nguồn;
     phần biên tập (cập nhật, tin chờ xác nhận) nằm riêng ở cuối và chỉ admin thấy. Mọi số do mã tính, không nhận định. */
  const PROFILE_RECENT_DAYS = 28;
  const NO_PRICE = /không (?:nêu|cung cấp|có)[^.;]*giá/i;
  const GENERIC_NAME = /^(bài (viết|đăng|chia sẻ)|chia sẻ|vlog|review|một |các |người đăng|hỏi )/i;
  const profileDate = (pt) => pt.changed_at || pt.last_seen || "";
  const daysBefore = (iso, days) => {
    const d = new Date(`${iso}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() - days);
    return d.toISOString().slice(0, 10);
  };

  // Các mục cùng một bộ nguồn trong một nhóm là cùng một tin bị tách ra (ví dụ “Restimom và Rimamd”, “Restimom”, “Rimamd”):
  // gộp thành một dòng, mục có tên dài nhất đứng đầu, các mục còn lại thành dòng phụ.
  function mergeProfileRows(points) {
    const groups = new Map();
    for (const pt of points) {
      const key = [...pt.sources].sort().join("|") || pt.id;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(pt);
    }
    return [...groups.values()].map((rows) => {
      const [main, ...rest] = [...rows].sort((a, b) => (b.name || "").length - (a.name || "").length);
      return { ...main, merged: rest };
    });
  }

  async function profilesPage(params) {
    const list = await api("/api/country-trends");
    const fallback = list.countries.filter((c) => c.total >= 3).sort((a, b) => b.total - a.total);
    const country = params.country || (fallback[0] && fallback[0].name);
    if (!country) return sheet(pageHeading("profiles"), h("div", { class: "empty" }, h("b", { text: "Chưa có quốc gia nào đủ dữ liệu" })));
    const p = await api("/api/profile?country=" + encodeURIComponent(country));
    const admin = me?.role === "admin";
    const trend = list.countries.find((c) => c.name === p.name);
    const pr = p.profile;
    const err = h("p", { class: "error", role: "alert" });
    const build = async (btn, review, feedback = err) => {
      const label = btn.textContent;
      feedback.textContent = "";
      btn.disabled = true;
      btn.textContent = "Đang xử lý…";
      try {
        const result = await post("/api/profile", { country, review });
        const unchanged = p.profile?.digest === result.profile?.digest;
        profileNotice = { country, text: review ? "Đã xử lý tin chờ xác nhận." :
          unchanged ? "Không có tin mới để cập nhật." : "Đã cập nhật danh mục." };
        profileFooterOpen = "editor";
        await render();
        if (parseHash().page === "profiles" && profileFooterReopen) {
          drawer.hidden = true;
          profileFooterReopen();
          profileFooterReopen = null;
          const nextFocus = drawer.querySelector(".profile-review select") || drawer.querySelector(".profile-update");
          nextFocus?.focus({ preventScroll: true });
        }
      } catch (e) {
        feedback.textContent = e.message;
        btn.disabled = false;
        btn.textContent = label;
      }
    };

    // ---- đầu trang: một dòng tên nước, thuật ngữ, phạm vi dữ liệu; bên phải nhãn hồ sơ cũ và đổi nước
    const choices = (p.choices || []).some((c) => c.name === p.name) ? p.choices : [...(p.choices || []), { name: p.name, total: p.stats.total }];
    // Đầu trang: khung như trang Quốc gia; nội dung một dòng tên nước, thuật ngữ, số tin, khoảng tuần; bên phải đổi nước
    const meta = [...p.terms.slice(0, 1), `${num(p.stats.total)} tin trong báo cáo đã phát hành`, `${vnDate(p.stats.first).slice(0, 5)}–${vnDate(p.stats.last)}`].join(" · ");
    const head = sheet(h("div", { class: "page-head profile-head" },
      h("div", null, h("p", { class: "eyebrow", text: "Hồ sơ quốc gia" }),
        h("h1", null, p.name, h("span", { class: "profile-head-meta", text: " · " + meta }))),
      h("div", { class: "head-tools" }, pr?.stale ? h("span", { class: "chip warn", text: "Có tin mới chưa vào hồ sơ" }) : null,
        h("select", { "aria-label": "Đổi nước", title: "Số trong ngoặc: tin trong báo cáo đã phát hành (trang Quốc gia đếm trên bản phân tích)", onchange: (e) => go("profiles", { country: e.target.value }) },
          choices.map((c) => h("option", { value: c.name, selected: c.name === p.name }, `${c.name} (${num(c.total)})`))))));

    if (!p.enough) return [head, sheet(h("div", { class: "empty" }, h("b", { text: "Chưa đủ dữ liệu để lập hồ sơ" }), "Cần ít nhất 3 tin về nước này."))];
    if (!pr) {
      const btn = h("button", { type: "button", class: "button primary profile-update profile-create", onclick: (e) => build(e.currentTarget) }, "Lập hồ sơ từ dữ liệu");
      return [head, sheet(h("div", { class: "empty" }, h("b", { text: "Chưa có hồ sơ cho nước này" }),
        admin ? [h("p", { text: "Rà " + num(p.inputs) + " tin trong các báo cáo đã có và gắn nguồn cho từng mục." }), btn, err]
          : h("p", { text: "Quản trị viên chưa lập danh mục cho nước này." })))];
    }

    // ---- nguồn: đánh số theo thứ tự xuất hiện trên trang
    const refNo = new Map();
    const refOf = { ...Object.fromEntries([...(p.prices || []), ...(p.service_prices || [])].map((row) => [row.id, row.ref])), ...pr.refs };
    const registerRef = (id) => { if (refOf[id] && !refNo.has(id)) refNo.set(id, refNo.size + 1); };
    const cite = (id) => {
      const r = refOf[id];
      if (!r) return null;
      registerRef(id);
      const n = refNo.get(id);
      return h("button", { type: "button", class: "cite", title: r.title, "aria-label": "Mở nguồn " + n + ": " + r.title, onclick: () => openStory(r.week, id) }, "[" + n + "]");
    };
    const pointText = (pt) => [pt.text, " ", pt.sources.map(cite),
      pt.sources.some((id) => refOf[id]) ? null : h("span", { class: "hint", text: "Nguồn chưa khả dụng." })];
    const rowName = (pt) => pt.name || pr.refs[pt.sources.find((id) => pr.refs[id])]?.title || "Chưa rõ tên";
    const nameCell = (pt, label = rowName(pt)) => GENERIC_NAME.test(rowName(pt))
      ? h("span", { class: "profile-generic", title: "Chưa có tên riêng; đang hiện tiêu đề tin" }, label) : label;
    const seenOf = (pt) => pt.last_seen || pt.sources.map((id) => pr.refs[id]?.week).filter(Boolean).sort().at(-1);
    const placeOf = (pt) => (pt.context || "").replace(/^[^:]+:\s*/, "");
    const clip = (text, n) => (text.length > n ? text.slice(0, n - 1).replace(/\s+\S*$/, "") + "…" : text);
    const SEC = { services: "Dịch vụ ở cữ & giá", policy: "Chính sách & hỗ trợ của nhà nước", practices: "Tập tục & nhu cầu của người mẹ", products: "Sản phẩm & công nghệ" };
    const pointsOf = (name) => pr.sections.find((sec) => sec.name === name)?.points || [];
    const catalogRows = pr.sections.flatMap((sec) => sec.points.map((pt) => ({ ...pt, section: sec.name })));
    const policyRows = mergeProfileRows(pointsOf(SEC.policy)).sort((a, b) => (seenOf(b) || "").localeCompare(seenOf(a) || ""));
    const serviceRows = mergeProfileRows(pointsOf(SEC.services));
    const productRows = mergeProfileRows(pointsOf(SEC.products)).sort((a, b) => (seenOf(b) || "").localeCompare(seenOf(a) || ""));
    const scrollTo = (id) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });

    // Bảng giá dịch vụ: các tin cùng một mức giá và gói (một sự kiện được nhiều bài nhắc lại) gộp thành một dòng.
    const servicePrices = [];
    for (const row of p.service_prices || []) {
      const key = row.amounts.join("|") + "|" + row.duration;
      const same = servicePrices.find((x) => x.key === key);
      if (same) same.more.push(row);
      else servicePrices.push({ ...row, key, more: [] });
    }
    const facilityOf = (row) => serviceRows.find((pt) => pt.sources.includes(row.id) && pt.name && !GENERIC_NAME.test(pt.name));
    const named = new Set([...serviceRows, ...productRows].filter((pt) => pt.name && !GENERIC_NAME.test(pt.name)).map((pt) => pt.name.toLowerCase()));

    // ---- 4 ô dữ kiện
    const kpi = (label, value, note) => h("div", { class: "kpi" }, h("div", { class: "kpi-label", text: label }),
      h("div", { class: "kpi-value tabular", text: value }), note ? h("div", { class: "kpi-note" }, note) : null);
    const latestPrice = servicePrices.find((row) => row.duration) || servicePrices[0];
    const support = pr.support;
    const tiles = h("div", { class: "kpis profile-kpis" },
      latestPrice ? kpi("Giá gần nhất được nêu", latestPrice.amounts.join(" · "),
        [[latestPrice.duration, vnDate(latestPrice.date)].filter(Boolean).join(" · "), " ", cite(latestPrice.id),
          h("span", { class: "muted", text: ` · ${num(p.service_prices.length)} câu nêu giá` })])
        : kpi("Giá dịch vụ được nêu", "—", "Chưa có tin nêu giá dịch vụ"),
      support ? kpi("Hỗ trợ của nhà nước", "Tối đa " + support.amount, [`${num(support.places)} nơi có mức hỗ trợ `, cite(support.source)])
        : kpi("Hỗ trợ của nhà nước", policyRows.length ? `${num(policyRows.length)} chính sách` : "—",
          policyRows.length ? "Chưa nêu mức hỗ trợ" : "Chưa ghi nhận chính sách nào"),
      trend ? kpi(`Tin tuần ${shortWeek(list.latest)}`, `${num(trend.latest)} · ${(trend.share ?? 0).toLocaleString("vi-VN")}%`,
        link("countries", { country: p.name }, trend.change == null ? "Xem xu hướng"
          : `${trend.change > 0 ? "+" : ""}${trend.change.toLocaleString("vi-VN")} điểm so với ${list.base_weeks.length} tuần trước`))
        : kpi(`Tin tuần ${shortWeek(list.latest)}`, "0", "Không có tin trong báo cáo tuần này"),
      kpi("Cơ sở, thương hiệu được nhắc", num(named.size),
        named.size ? h("button", { type: "button", class: "linkish", onclick: () => scrollTo("profile-services") }, "xem danh sách") : "Chưa có tên riêng trong danh mục"));

    // ---- thay đổi trong 4 tuần: mỗi mục một dòng
    const since = daysBefore(p.stats.last, PROFILE_RECENT_DAYS - 7);
    const isPolicy = (pt) => pt.section === SEC.policy;
    const recent = mergeProfileRows(catalogRows.filter((pt) => profileDate(pt) >= since && !NO_PRICE.test(pt.text)))
      .sort((a, b) => (isPolicy(b) - isPolicy(a)) || profileDate(b).localeCompare(profileDate(a))).slice(0, 6)
      .sort((a, b) => profileDate(b).localeCompare(profileDate(a)));
    const chipOf = (pt) => pt.section === SEC.policy ? (/^(đề xuất|dự thảo|dự kiến)/i.test(pt.status || "") ? ["", "Đề xuất"] : ["good", "Chính sách"])
      : pt.section === SEC.services ? (pt.amounts?.length ? ["accent", "Giá"] : ["", "Dịch vụ"])
      : pt.section === SEC.products ? ["", "Sản phẩm"] : ["", "Nhu cầu"];
    const lineOf = (pt) => {
      const place = placeOf(pt);
      const name = GENERIC_NAME.test(rowName(pt)) ? null : rowName(pt);
      const head = name ? name + (place ? ` (${place})` : "") : null;
      const tail = pt.amounts?.length ? pt.amounts.join(" · ") : clip(pt.text, head ? 90 : 130);
      return head ? `${head}: ${tail}` : tail;
    };
    const changes = sheet(h("h2", { class: "card-title", text: "Thay đổi trong 4 tuần" }),
      recent.length ? h("ol", { class: "profile-changes" }, recent.map((pt) => {
        const [tone, label] = chipOf(pt);
        return h("li", null, h("span", { class: "profile-changes-date tabular", text: shortWeek(profileDate(pt)) }),
          h("span", { class: `chip ${tone}`, text: label }),
          h("span", { class: "profile-changes-text", title: pt.text }, lineOf(pt), " ", pt.sources.slice(0, 2).map(cite)));
      })) : h("p", { class: "muted", text: `Không có mục mới từ ${vnDate(since)}.` }));

    // ---- 4 khung cùng cỡ: 5 dòng tiêu biểu; "Xem tất cả" ở góc trên phải mở danh sách đầy đủ trong khung bên phải
    const CARD_ROWS = 5;
    const card = (title, total, rows, drawerTitle, drawerBody, empty) => {
      const more = total > CARD_ROWS ? h("button", { type: "button", class: "linkish profile-card-more",
        "aria-label": `Xem tất cả ${num(total)} mục: ${title}`, onclick: () => openDrawer(drawerTitle, drawerBody()) }, `Xem tất cả (${num(total)})`) : null;
      return sheet(h("div", { class: "profile-card-head" }, h("h2", { class: "card-title", text: title }), more),
        rows.length ? h("ul", { class: "profile-card-rows" }, rows.slice(0, CARD_ROWS)) : h("p", { class: "muted", text: empty }));
    };
    const cardRow = (main, side, title) => h("li", { title }, h("span", { class: "profile-card-main" }, main), h("span", { class: "profile-card-side tabular" }, side));
    const drawerItem = (head, meta, body) => h("li", null, h("div", { class: "drawer-item-head" }, head),
      meta ? h("p", { class: "hint", text: meta }) : null, body ? h("p", null, body) : null);
    const drawerList = (items) => h("ul", { class: "drawer-list" }, items);
    const goClosing = (page, params, label) => h("a", { href: "#", onclick: (e) => { e.preventDefault(); closeDrawer(); go(page, params); } }, label);

    // Dịch vụ và giá
    const serviceLabel = (row) => {
      const facility = facilityOf(row);
      return facility ? [facility.name, placeOf(facility) ? h("span", { class: "muted", text: " · " + placeOf(facility) }) : null]
        : h("span", { class: "profile-generic", text: row.ref.title });
    };
    const noPriceServices = serviceRows.filter((pt) => !pt.amounts?.length);
    const servicesCard = card("Dịch vụ và giá", servicePrices.length,
      servicePrices.map((row) => cardRow(serviceLabel(row), [row.duration ? h("span", { class: "muted", text: row.duration + " · " }) : null, row.amounts.join(" · "), " ", cite(row.id)],
        row.ref.title)),
      `Dịch vụ và giá · ${p.name}`, () => [
        h("p", { class: "hint", text: "Số giữ nguyên như trong tin, không quy đổi; bỏ các câu về bảo hiểm, thuế, khảo sát. Các tin nêu cùng mức giá và gói gộp một dòng." }),
        drawerList(servicePrices.map((row) => drawerItem([serviceLabel(row), " ", cite(row.id), row.more.map((m) => cite(m.id))],
          [row.amounts.join(" · "), row.duration, vnDate(row.date), row.more.length ? `${num(row.more.length + 1)} tin` : null].filter(Boolean).join(" · "), row.text))),
        noPriceServices.length ? h("section", null, h("h3", { text: `Dịch vụ không nêu giá (${num(noPriceServices.length)})` }),
          drawerList(noPriceServices.map((pt) => drawerItem([nameCell(pt), " ", pt.sources.map(cite)], [placeOf(pt), vnDate(seenOf(pt))].filter(Boolean).join(" · "), pt.text)))) : null,
      ], "Chưa có tin nào nêu giá dịch vụ.");
    servicesCard.querySelector("h2").id = "profile-services";

    // Chính sách và hỗ trợ
    const policyStatus = (pt) => pt.status ? h("span", { class: `chip ${chipOf({ ...pt, section: SEC.policy })[0]}`, text: pt.status }) : null;
    const policyCard = card("Chính sách và hỗ trợ", policyRows.length,
      policyRows.map((pt) => cardRow([h("strong", { text: (placeOf(pt) || "Chưa rõ nơi") + " · " }), rowName(pt), pt.amounts?.length ? ": " + pt.amounts.join(" · ") : null, " ", cite(pt.sources[0])],
        policyStatus(pt) || h("span", { class: "muted", text: "—" }), pt.text)),
      `Chính sách và hỗ trợ · ${p.name}`, () => drawerList(policyRows.map((pt) => drawerItem(
        [h("strong", { text: rowName(pt) }), " ", policyStatus(pt), " ", pt.sources.map(cite)],
        [placeOf(pt), pt.amounts?.join(" · "), vnDate(seenOf(pt))].filter(Boolean).join(" · "), pt.text))),
      `Chưa có chính sách nào trong danh mục, đã rà ${num(pr.inputs)} tin.`);

    // Người mẹ quan tâm
    const demand = p.demand || [];
    const demandParams = (d) => ({ period: "all", country: p.name, dimension: "Nhu cầu khách hàng", theme: d.key });
    const demandCard = card("Người mẹ quan tâm", demand.length,
      demand.map((d) => cardRow(link("report", demandParams(d), d.name), num(d.value), `${num(d.value)} trong ${num(p.demand_total || 0)} tin “Nhu cầu khách hàng”`)),
      `Người mẹ quan tâm · ${p.name}`, () => [
        h("p", { class: "hint", text: `Chủ đề của ${num(p.demand_total || 0)} tin “Nhu cầu khách hàng”; một tin có thể thuộc nhiều chủ đề. Mỗi dòng mở danh sách tin.` }),
        h("ul", { class: "profile-counts" }, demand.map((d) => h("li", null, goClosing("report", demandParams(d), d.name), h("span", { class: "tabular", text: num(d.value) })))),
      ], "Chưa có tin nhu cầu khách hàng khớp chủ đề.");

    // Sản phẩm
    const productsCard = card("Sản phẩm", productRows.length,
      productRows.map((pt) => cardRow([nameCell(pt), " ", cite(pt.sources[0])], pt.amounts?.length ? pt.amounts[0] : h("span", { class: "muted", text: "—" }), pt.text)),
      `Sản phẩm · ${p.name}`, () => drawerList(productRows.map((pt) => drawerItem([h("strong", null, nameCell(pt)), " ", pt.sources.map(cite)],
        [placeOf(pt), pt.amounts?.join(" · "), vnDate(seenOf(pt))].filter(Boolean).join(" · "), pt.text))),
      "Chưa có sản phẩm nào trong danh mục.");

    // ---- chân trang: các phần mở thêm (danh mục đầy đủ, câu nêu số tiền, nguồn, thông tin kho, biên tập)
    const rowsTable = (name, points) => h("table", { class: "data profile-table", "aria-label": name },
      h("thead", null, h("tr", null, ["Tên", "Nội dung", "Ghi nhận gần nhất"].map((text) => h("th", { scope: "col", text })))),
      h("tbody", null, points.map((pt) => {
        const version = (entry) => [entry.status ? h("strong", { class: "profile-entry-status", text: entry.status }) : null, pointText(entry)];
        const revisions = pt.history?.length ? h("div", { class: "profile-entry-history", hidden: true },
          h("strong", { text: "Lịch sử thay đổi" }),
          pt.history.map((entry) => h("div", { class: "profile-entry-history" },
            entry.changed_at ? h("p", { class: "hint", text: vnDate(entry.changed_at) }) : null, version(entry)))) : null;
        const nameLabel = revisions ? h("button", { type: "button", class: "linkish", "aria-expanded": "false", onclick: (e) => {
          revisions.hidden = !revisions.hidden;
          e.currentTarget.setAttribute("aria-expanded", String(!revisions.hidden));
        } }, nameCell(pt)) : nameCell(pt);
        const merged = pt.merged?.length ? h("ul", { class: "profile-merged" }, pt.merged.map((m) =>
          h("li", null, m.name ? h("strong", { text: m.name + ": " }) : null, m.text))) : null;
        return h("tr", null,
          h("th", { scope: "row" }, nameLabel, pt.context ? h("div", { class: "hint", text: pt.context }) : null),
          h("td", null, version(pt), merged, revisions),
          h("td", null, h("span", { class: "profile-date-label" }, "Ghi nhận gần nhất · "), vnDate(seenOf(pt))));
      })));
    const catalogueCount = pr.sections.reduce((n, sec) => n + mergeProfileRows(sec.points).length, 0);
    const cataloguePanel = h("div", null,
      h("p", { class: "hint", text: `${num(catalogueCount)} mục từ ${num(pr.inputs)} tin đã rà. Bấm tên để xem lịch sử thay đổi (nếu có).` }),
      pr.sections.map((sec) => {
        const rows = mergeProfileRows(sec.points).sort((a, b) => (seenOf(b) || "").localeCompare(seenOf(a) || ""));
        return h("section", { class: "profile-sec", id: "sec-" + sec.name }, h("h3", { text: `${sec.name} (${num(rows.length)})` }),
          rows.length ? rowsTable(sec.name, rows) : h("p", { class: "muted", text: "Chưa có mục nào." }));
      }),
      pr.gaps ? h("section", { class: "profile-sec" }, h("h3", { text: "Dữ liệu còn thiếu" }), h("p", { class: "hint", text: pr.gaps })) : null);
    const prices = p.prices || [];
    const pricesPanel = h("div", null,
      h("p", { class: "hint", text: "Mọi câu có số tiền trong tóm tắt và thông số đã kiểm chứng (25 câu mới nhất), gồm cả hỗ trợ và ngân sách. Số giữ nguyên như trong tin." }),
      prices.length ? h("div", { class: "table-scroll" }, h("table", { class: "data profile-table profile-prices", "aria-label": "Câu nêu số tiền" },
        h("thead", null, h("tr", null, ["Ngày", "Loại", "Số tiền", "Câu trong tin"].map((text) => h("th", { scope: "col", text })))),
        h("tbody", null, prices.map((row) => h("tr", null, h("td", { class: "tabular" }, vnDate(row.date)), h("td", null, h("span", { class: "chip", text: row.kind })),
          h("th", { scope: "row", class: "tabular" }, row.amounts.join(" · "), row.duration ? h("div", { class: "hint", text: row.duration }) : null),
          h("td", null, row.text, " ", cite(row.id), h("div", { class: "hint", text: row.ref.title })))))))
        : h("p", { class: "muted", text: "Chưa có câu nào nêu số tiền." }));
    const factsPanel = h("div", null,
      h("p", { class: "hint", text: "Từ tuần " + vnDate(p.stats.first) + " đến tuần " + vnDate(p.stats.last) + ". Một tin có thể thuộc cả hai phạm vi." }),
      h("dl", { class: "facts" }, [
        ["Tin có ở cữ (gồm Cả hai)", num(p.stats.confinement)], ["Tin có chăm sóc sau sinh (gồm Cả hai)", num(p.stats.postpartum)],
        ["Thuật ngữ địa phương", p.terms.join(" · ") || "—"], ["Ngôn ngữ tìm kiếm", p.language || "—"],
      ].map(([k, v]) => h("div", null, h("dt", { text: k }), h("dd", { text: v })))),
      h("div", { class: "profile-dims" }, chartCard("Cơ cấu tin trong kho", null, (box) => Charts.donut(box, { items: p.dimensions, source: "Nguồn: cột “Chiều thông tin”", summary: "Chiều thông tin" }))));

    const readerRefs = [...refNo.keys()];  // nguồn của phần người đọc; tin chờ biên tập không vào danh sách nguồn
    let editorPanel = null;
    if (admin) {
      let reviewPanel = null;
      if (pr.pending.length) {
        const filter = h("select", { "aria-label": "Lọc tin chờ theo nhóm" },
          h("option", { value: "all", text: "Mọi nhóm" }),
          pr.sections.map(({ name }) => h("option", { value: name, text: name })),
          h("option", { value: "", text: "Chưa rõ nhóm" }));
        filter.value = profileReviewFilters.get(country) ?? "all";
        const results = h("ul", { class: "profile-review-list" });
        const more = h("button", { type: "button", class: "button", onclick: () => showMore() }, "Xem thêm tin");
        let visible = [];
        let shown = 0;
        const showMore = () => {
          for (const item of visible.slice(shown, shown + 12)) {
            const title = refOf[item.sources[0]]?.title || item.name || "Tin chưa xác định";
            const handle = h("button", { type: "button", class: "linkish", onclick: () => {
              const form = profileReviewForm(item, pr, catalogRows, build);
              handle.after(form);
              handle.hidden = true;
              form.querySelector("select").focus();
            } }, "Xem và xác nhận");
            results.append(h("li", null, h("strong", { text: title }),
              h("p", { class: "hint", text: [item.section || "Chưa rõ nhóm", vnDate(item.last_seen)].join(" · ") }),
              h("p", null, pointText(item)), handle));
          }
          shown += 12;
          more.hidden = shown >= visible.length;
        };
        const filterPending = () => {
          profileReviewFilters.set(country, filter.value);
          shown = 0;
          visible = pr.pending.filter((item) => filter.value === "all" || item.section === filter.value);
          results.replaceChildren();
          if (!visible.length) results.append(h("li", { class: "hint", text: "Không có tin chờ trong nhóm này." }));
          showMore();
        };
        filter.addEventListener("change", filterPending);
        filterPending();
        reviewPanel = h("div", { class: "profile-sec profile-review" },
          h("p", { class: "hint", text: `${num(pr.pending.length)} tin chưa đủ căn cứ để tự thêm hoặc gộp vào danh mục.` }), filter, results, more);
      }
      const btn = h("button", { type: "button", class: "button primary profile-update", onclick: (e) => build(e.currentTarget) }, "Cập nhật hồ sơ");
      editorPanel = h("div", null, h("div", { class: "section-head" }, h("p", { class: "hint", text: `Đã rà ${num(pr.inputs)} tin` + (pr.stale ? " · có tin mới chưa rà." : ".") }), btn),
        h("p", { class: "hint", role: "status", text: profileNotice?.country === country ? profileNotice.text : "" }), err,
        reviewPanel || h("p", { class: "muted", text: "Không có tin chờ xác nhận." }));
    }
    const refsPanel = h("ol", { class: "profile-refs" }, readerRefs.map((id) => {
      const r = refOf[id];
      return h("li", null, h("button", { type: "button", class: "linkish", onclick: () => openStory(r.week, id) }, r.title + " · tuần " + shortWeek(r.week)));
    }));

    const panels = [
      ["refs", `Nguồn (${num(readerRefs.length)})`, "ti-list", refsPanel],
      ["catalogue", `Danh mục đầy đủ (${num(catalogueCount)})`, "ti-table", cataloguePanel],
      ["prices", `Câu nêu số tiền (${num(prices.length)})`, "ti-coin", pricesPanel],
      ["facts", "Thông tin kho", "ti-database", factsPanel],
      ...(editorPanel ? [["editor", `Biên tập hồ sơ · ${num(pr.pending.length)} tin chờ`, "ti-edit", editorPanel]] : []),
    ];
    // Chân trang: một hàng nút trong khung kính; mỗi nút mở phần tương ứng ở khung bên phải
    const WIDE = new Set(["catalogue", "prices", "editor"]);
    const openPanel = (key) => {
      const [, label, , body] = panels.find(([k]) => k === key);
      openDrawer(`${label} · ${p.name}`, body);
      drawer.classList.toggle("drawer-wide", WIDE.has(key));
    };
    const footerLinks = (list) => list.map(([key, label]) => h("button", { type: "button", class: "linkish", "aria-haspopup": "dialog", onclick: () => openPanel(key) }, label));
    const reader = panels.filter(([key]) => key !== "editor");
    const footer = h("footer", { class: "sheet glass profile-foot" },
      h("div", { class: "profile-foot-links" }, footerLinks(reader).flatMap((b, i) => (i ? [h("span", { class: "muted", "aria-hidden": "true", text: " · " }), b] : [b]))),
      editorPanel ? h("div", null, footerLinks(panels.filter(([key]) => key === "editor"))) : null);
    profileFooterReopen = profileFooterOpen && panels.some(([k]) => k === profileFooterOpen) ? ((key) => () => openPanel(key))(profileFooterOpen) : null;
    profileFooterOpen = null;

    return [h("div", { class: "profile-page" },
      head, tiles, changes,
      h("div", { class: "profile-grid" }, evidence(servicesCard), evidence(policyCard), evidence(demandCard), evidence(productsCard)),
      footer)];
  }

  function profileReviewForm(item, pr, catalogRows, build) {
    const action = h("select", null, [["add", "Thêm mục mới"], ["update", "Ghi thay đổi"], ["source", "Bổ sung nguồn"],
      ["dismiss", "Bỏ qua tin"]].map(([value, text]) => h("option", { value, text, disabled: !catalogRows.length && ["update", "source"].includes(value) })));
    const group = h("select", null, h("option", { value: "", text: "Chọn nhóm" }),
      pr.sections.map(({ name }) => h("option", { value: name, text: name, selected: name === item.section })));
    const target = h("select", null, h("option", { value: "", text: "Chọn mục trong danh mục" }),
      catalogRows.filter((pt) => pt.id).map((pt) => h("option", { value: pt.id,
        text: [pt.name, pt.context, pt.section].filter(Boolean).join(" · ") })));
    const name = h("input", { type: "text", maxlength: 180, value: item.name || "" });
    const context = h("input", { type: "text", maxlength: 240, value: item.context || "", placeholder: "Địa phương, đơn vị hoặc phiên bản" });
    const status = h("input", { type: "text", maxlength: 120, value: item.status || "" });
    const label = (caption, input) => {
      input.setAttribute("aria-label", caption);
      return h("label", null, h("span", { text: caption }), input);
    };
    const newFields = [label("Nhóm", group), label("Tên", name), label("Phạm vi", context)];
    const targetField = label("Mục đã có", target);
    const statusField = label("Trạng thái theo nguồn (nếu có)", status);
    const feedback = h("p", { class: "error", role: "alert" });
    const btn = h("button", { type: "submit", class: "button primary" }, "Lưu xác nhận");
    const form = h("form", { class: "profile-review-form", onsubmit: (e) => {
      e.preventDefault();
      build(btn, { id: item.id, action: action.value, section: group.value, target: target.value,
        name: name.value, context: context.value, status: statusField.hidden ? "" : status.value }, feedback);
    } }, label("Cách xử lý", action), newFields, targetField, statusField,
    h("div", { class: "profile-review-actions" }, btn,
      h("button", { type: "button", class: "button", onclick: () => {
        const toggle = form.previousElementSibling;
        form.remove();
        toggle.hidden = false;
        toggle.focus();
      } }, "Hủy")), feedback);
    const toggleFields = () => {
      newFields.forEach((field) => { field.hidden = action.value !== "add"; });
      targetField.hidden = !["update", "source"].includes(action.value);
      statusField.hidden = !["add", "update"].includes(action.value);
      name.required = group.required = action.value === "add";
      target.required = !targetField.hidden;
    };
    action.addEventListener("change", toggleFields);
    toggleFields();
    return form;
  }

  /* ================= Kite (chatbot, 26/11/2026) =================
     Tra cứu các tin đã vào báo cáo. Mỗi ý có số nguồn bấm được; ý không có nguồn thì không hiện.
     Máy chủ lưu các lượt đã trả lời và lấy ngữ cảnh theo mã hội thoại. */
  const kite = { log: [], conv: null, busy: false };
  function resetKiteChat() {
    kite.log = [];
    kite.conv = null;
    kite.busy = false;
  }
  const KITE_QUESTIONS = ["nói về việc gì?", "nhắc đến những ai hoặc tổ chức nào?", "có những chi tiết nào đáng chú ý?"];
  const kiteSuggestions = (item) => KITE_QUESTIONS.map((question) =>
    (item ? "Tin này " : "Tin số 1 toàn cầu kỳ mới nhất ") + question);
  const DROP_REASON = {
    no_source: "không có nguồn", unsupported: "nguồn không nói điều này", contradicts: "trái với nguồn",
    quote_not_in_source: "câu trích không có trong bài",
  };
  const secs = (ms) => (ms == null ? "—" : `${(ms / 1000).toFixed(1).replace(".", ",")} giây`);

  function kiteAnswer(o) {
    const parts = [];
    const it = o.interpreted;
    if (it && o.intent !== "item_question") {
      const chips = [["Thời gian", it.period], ["Nước", it.countries.map(countryLabel).join(", ")], ["Phạm vi", it.scopes.join(", ")],
        ["Chiều", it.dimensions.join(", ")], ["Chủ đề", it.themes.join(", ")]].filter(([, v]) => v);
      parts.push(h("div", { class: "kite-chips" }, h("span", { class: "hint", text: "Kite hiểu là:" }),
        chips.map(([k, v]) => h("span", { class: "chip" }, `${k}: ${v}`))));
    }
    if (o.follow_filters && Object.values(o.follow_filters).some((v) => Array.isArray(v) && v.length)) {
      parts.push(h("button", { type: "button", class: "button", onclick: () =>
        go("subscriptions", { new: "1", seed: JSON.stringify(o.follow_filters) }) }, "Tạo lịch từ bộ lọc này"));
    }
    if (o.notice) parts.push(h("p", { class: o.intent === "out_of_scope" ? "kite-notice warn" : "kite-notice", text: o.notice }));
    const refs = new Map((o.refs || []).map((r) => [r.n, r]));
    const cite = (n) => {
      const r = refs.get(n);
      return h("button", { type: "button", class: "cite", title: r ? r.title : "", onclick: () => r && openStory(r.week, r.id, r.analysis) }, `[${n}]`);
    };
    const a = o.answer;
    if (a && a.summary) parts.push(h("p", { class: "kite-summary", text: a.summary }));
    if (a && a.points.length) parts.push(h("ul", { class: "profile-points" }, a.points.map((p) => h("li", null, p.text, " ", p.refs.map(cite)))));
    if (o.quotes && o.quotes.length) parts.push(h("div", { class: "kite-quotes" }, h("h3", { text: "Câu gốc trong bài" }),
      o.quotes.map((q) => h("blockquote", null, h("p", { class: "kite-orig", text: q.quote }), h("p", { class: "hint", text: q.translation })))));
    if (a && a.missing) parts.push(h("p", { class: "hint" }, h("b", { text: "Các tin chưa có: " }), a.missing));
    if (o.stats) {
      const st = o.stats;
      parts.push(h("p", { class: "kite-summary" }, h("strong", { text: `${num(st.total)} tin` }), " khớp yêu cầu."));
      if (st.by_country.length) parts.push(h("table", { class: "data kite-table" },
        h("thead", null, h("tr", null, h("th", { text: "Quốc gia" }), h("th", { class: "num", text: "Số tin" }))),
        h("tbody", null, st.by_country.slice(0, 10).map((c) => h("tr", null, h("td", { text: countryLabel(c.name) }), h("td", { class: "num tabular", text: num(c.value) }))))));
      if (st.vietnam) parts.push(h("p", { class: "kite-notice", text: st.vietnam.note }));
    }
    if (o.compare) {  // 02/12/2026: so sánh hai kỳ — số liệu và danh sách tính bằng mã, không nhận định
      const c = o.compare;
      const pct = (v) => `${String(v).replace(".", ",")}%`;
      const table = (title, rows, label) => rows.length ? h("table", { class: "data kite-table kite-compare" },
        h("thead", null, h("tr", null, h("th", { text: title }), h("th", { class: "num", text: c.a.label }), h("th", { class: "num", text: c.b.label }))),
        h("tbody", null, rows.map((r) => h("tr", null, h("td", { text: label ? label(r.name) : r.name }),
          h("td", { class: "num tabular", text: `${num(r.a)} · ${pct(r.share_a)}` }),
          h("td", { class: "num tabular", text: `${num(r.b)} · ${pct(r.share_b)}` }))))) : null;
      parts.push(h("p", { class: "kite-summary", text: c.summary }));
      [table("Quốc gia", c.by_country, countryLabel), table("Chiều thông tin", c.by_dimension), table("Phạm vi", c.by_scope)]
        .filter(Boolean).forEach((t) => parts.push(t));
      parts.push(h("p", { class: "kite-notice", text: c.note }));
      const list = (title, items) => items.length ? h("div", { class: "kite-compare-list" }, h("h3", { text: title }),
        h("ul", { class: "profile-points" }, items)) : null;
      const line = (n) => { const r = refs.get(n); return h("li", null, r ? r.title : "", " ", cite(n)); };
      [list(`Sự kiện mới ở ${c.b.label}`, c.new.map(line)),
       list(`Tiếp diễn từ ${c.a.label}`, c.continuing.map((p) => h("li", null, refs.get(p.b) ? refs.get(p.b).title : "", " ", cite(p.b), " ← ", cite(p.a)))),
       list(`Tin đầu ${c.a.label} không thấy ở kỳ mới`, c.earlier_top.map(line))]
        .filter(Boolean).forEach((x) => parts.push(x));
      parts.push(h("p", { class: "hint", text: `Xét ${c.new.length + c.continuing.length} tin đầu kỳ mới; “cùng sự kiện” do ${c.same_event_by} quyết. “Tin đầu kỳ cũ không thấy ở kỳ mới” chỉ xét trong các tin vừa nêu.` }));
    }
    if (o.prices && o.prices.length) {  // 02/12/2026: bảng giá — câu nguyên văn trong tóm tắt/thông số đã kiểm chứng
      parts.push(h("div", { class: "kite-compare-list" }, h("h3", { text: "Bảng giá có nguồn" }),
        h("table", { class: "data kite-table kite-prices" },
          h("thead", null, h("tr", null, h("th", { text: "Số tiền" }), h("th", { text: "Thời lượng" }), h("th", { text: "Loại" }),
            h("th", { text: "Câu trong tin" }), h("th", { text: "Nước" }), h("th", { text: "Tuần" }), h("th", { text: "Nguồn" }))),
          h("tbody", null, o.prices.map((p) => h("tr", null, h("td", { class: "tabular", text: p.amounts.join(" · ") }),
            h("td", { text: p.duration || "—" }), h("td", { text: p.kind }), h("td", { text: p.text }),
            h("td", { text: countryLabel(p.country) }), h("td", { class: "tabular", text: shortWeek(p.week) }), h("td", null, cite(p.n))))))),
        h("p", { class: "hint", text: "Số tiền giữ đúng đơn vị trong tin, không quy đổi. Bấm số nguồn để xem bài gốc." }));
    }
    if (o.timeline && o.timeline.rows.length) {  // 02/12/2026: dòng thời gian — tin xếp theo ngày, không mô hình viết thêm
      const t = o.timeline;
      parts.push(h("div", { class: "kite-compare-list" }, h("h3", { text: `Dòng thời gian (${t.rows.length} tin, ${t.span})` }),
        h("ol", { class: "kite-timeline" }, t.rows.map((r) => h("li", null,
          h("span", { class: "tabular kite-day", text: shortDay(r.day) }), " ",
          h("strong", { text: r.title }), " ", cite(r.n),
          r.continues ? h("span", { class: "chip", style: { marginLeft: "6px" } }, `tiếp diễn từ [${r.continues}]`) : null,
          r.text ? h("div", { class: "hint", text: `${r.text} · ${countryLabel(r.country)}` }) : null)))));
    }
    if (o.export) parts.push(h("p", null, h("a", { class: "button primary", href: `/chat-download?file=${encodeURIComponent(o.export.file)}` },
      icon("download"), `Tải file Excel (${num(o.export.rows)} tin)`)));
    if (o.refs && o.refs.length) parts.push(h("details", { class: "kite-refs", open: !o.stats && !o.compare },
      h("summary", { text: o.stats ? `Xem ${o.refs.length} tin mới nhất` : `Nguồn (${o.refs.length})` }),
      h("ol", { class: "profile-refs" }, o.refs.map((r) => h("li", null,
        h("button", { type: "button", class: "linkish", onclick: () => openStory(r.week, r.id, r.analysis) }, `${r.title} · ${countryLabel(r.country)} · tuần ${shortWeek(r.week)}`),
        r.flags.length ? h("span", { class: "chip warn", style: { marginLeft: "6px" } }, "Cần kiểm tra") : null)))));
    const checked = a ? a.points.length : 0, dropped = (o.dropped || []).length;
    parts.push(h("p", { class: "kite-meta" }, [o.coverage && o.coverage.note, o.cached ? "trả từ bộ nhớ đệm" : secs(o.elapsed_ms),
      o.cost_usd ? `${usd.format(o.cost_usd)} USD` : null,
      (checked || dropped) ? `${checked} ý đã kiểm chứng${dropped ? `, bỏ ${dropped} ý không qua kiểm` : ""}` : null].filter(Boolean).join(" · ")));
    if (dropped) parts.push(h("details", { class: "kite-dropped" }, h("summary", { text: "Các ý bị bỏ và lý do" }),
      h("ul", null, o.dropped.map((d) => h("li", null, d.text, " — ", h("span", { class: "muted",
        text: d.reason === "number_not_in_source" ? `số không có trong nguồn (${(d.numbers || []).join(", ")})` : DROP_REASON[d.reason] || d.reason }))))));
    return parts;
  }

  async function kitePage(params) {
    let item = null;
    if (params.item && params.week) {
      try { item = await api("/api/report-story?" + new URLSearchParams({ week: params.week, id: params.item, analysis: params.analysis === "1" ? "1" : "" })); } catch { item = null; }
    }
    let history;
    try { history = await api("/api/chat-history"); } catch { /* history is optional: the chat still works */ }
    if (kite.conv && history && !history.conversations.some((c) => c.id === kite.conv) && !kite.busy) { kite.conv = null; kite.log = []; }
    history ||= { conversations: [] };
    const logBox = h("div", { class: "kite-log", "aria-live": "polite" });
    const input = h("textarea", { rows: 2, maxlength: 600, placeholder: item ? "Hỏi về tin này…" : "Hỏi Kite về các tin đã vào báo cáo…", "aria-label": "Câu hỏi cho Kite" });
    const sendBtn = h("button", { type: "submit", class: "button primary" }, "Hỏi");
    const err = h("p", { class: "error", role: "alert" });
    const histList = h("ul", { class: "kite-hist-list" });
    const histErr = h("p", { class: "error", role: "alert" });
    const clearBtn = h("button", { type: "button", class: "linkish danger-link" }, "Xoá tất cả");
    const paint = () => {
      // Every conversation opens with Kite's greeting (display only, not saved).
      logBox.replaceChildren(...[h("div", { class: "kite-msg bot kite-hello" }, h("div", { class: "kite-who" }, icon("kite"), h("b", { text: "Kite" })),
          h("p", { text: item ? "Xin chào! Mình đã đọc tin này. Bạn muốn biết điều gì về nó?"
            : "Xin chào! Mình là Kite. Mình có thể giúp gì cho bạn?" }))], ...kite.log.map((m) => m.role === "user"
        ? h("div", { class: "kite-msg user" }, h("p", { text: m.text }), m.item ? h("p", { class: "hint", text: `Về tin: ${m.item}` }) : null)
        : h("div", { class: "kite-msg bot" }, h("div", { class: "kite-who" }, icon("kite"), h("b", { text: "Kite" })), m.pending
          ? h("p", { class: "hint", text: "Đang đọc các tin và kiểm chứng… (thường 3–15 giây)" }) : kiteAnswer(m.data))));
      logBox.scrollTop = logBox.scrollHeight;
    };
    function paintHistory() {
      clearBtn.hidden = !history.conversations.length;
      histList.replaceChildren(...(history.conversations.length ? history.conversations.map((c) => h("li", { class: "kite-hist-item", "aria-current": c.id === kite.conv ? "true" : null },
        h("button", { type: "button", class: "kite-hist-open", onclick: () => openConv(c.id) },
          h("span", { class: "kite-hist-title", text: c.title }),
          h("span", { class: "kite-hist-meta", text: `${vnTime(c.updated_at)} · ${num(c.questions)} câu` })),
        h("button", { type: "button", class: "ghost icon-only kite-hist-del", "aria-label": `Xoá hội thoại: ${c.title}`, title: "Xoá hội thoại", onclick: () => removeConv(c) }, icon("close"))))
        : [h("li", { class: "kite-hist-empty", text: "Chưa có hội thoại nào. Câu hỏi của bạn sẽ được lưu ở đây." })]));
    }
    const newChat = () => { resetKiteChat(); sendBtn.disabled = false; err.textContent = ""; paint(); paintHistory(); input.focus(); };
    const startNewChat = () => {
      item = null;
      input.value = "";
      newChat();
      if (params.item) go("kite");
    };
    async function openConv(id) {
      if (kite.busy) return;
      histErr.textContent = "";
      const log = kite.log;
      try {
        const c = await api(`/api/chat-history?id=${id}`);
        if (kite.log !== log || kite.busy || !histList.isConnected) return;
        kite.conv = c.id;
        kite.log = c.messages.map((m) => (m.role === "user" ? { role: "user", text: m.text, item: m.item } : { role: "bot", data: m.data }));
        err.textContent = ""; paint(); paintHistory();
      } catch (e) { histErr.textContent = e.message; }
    }
    async function removeConv(c) {
      const ok = await confirmBox("Xoá hội thoại?", [
        h("p", null, "Bạn có chắc chắn muốn xoá hội thoại ", h("b", { text: `“${c.title}”` }), ` (${num(c.questions)} câu hỏi)?`),
        h("p", { text: "Hội thoại bị xoá khỏi máy chủ và không khôi phục được." })], "Xoá");
      if (!ok) return;
      try {
        history = await post("/api/chat-history", { delete: c.id });
        if (kite.conv === c.id) newChat(); else paintHistory();
      } catch (e) { histErr.textContent = e.message; }
    }
    clearBtn.addEventListener("click", async () => {
      const n = history.conversations.length;
      const ok = await confirmBox("Xoá toàn bộ lịch sử?", [
        h("p", null, "Bạn có chắc chắn muốn xoá ", h("b", { text: `tất cả ${num(n)} hội thoại` }), " của Kite?"),
        h("p", { text: "Lịch sử bị xoá khỏi máy chủ và không khôi phục được." })], "Xoá tất cả");
      if (!ok) return;
      try { history = await post("/api/chat-history", { clear: true }); newChat(); } catch (e) { histErr.textContent = e.message; }
    });
    const ask = async (text) => {
      text = (text || "").trim();
      if (!text || kite.busy) return;
      err.textContent = ""; kite.busy = true; sendBtn.disabled = true;
      const log = kite.log;
      const turn = { role: "user", text };
      log.push(turn);
      const pending = { role: "bot", pending: true };
      log.push(pending); paint(); input.value = "";
      try {
        const o = await post("/api/chat", { message: text, item: item ? item.id : null, item_title: item ? item.title : null,
          item_week: item ? params.week : null,
          conversation: kite.conv });
        if (o.intent === "item_question" || o.intent === "explain_rank") turn.item = item?.title;
        pending.pending = false; pending.data = o;
        if (kite.log !== log) return;
        if (o.conversation) kite.conv = o.conversation;
        paint();
        try { history = await api("/api/chat-history"); paintHistory(); } catch { /* list refresh is best effort */ }
      } catch (e) {
        log.splice(log.indexOf(pending), 1);
        if (kite.log === log) err.textContent = e.message;
      } finally {
        if (kite.log === log) {
          kite.busy = false; sendBtn.disabled = false;
          if (!pending.data) paint();
          if (input.isConnected) input.focus();
        }
      }
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); } });
    const form = h("form", { class: "kite-form", onsubmit: (e) => { e.preventDefault(); ask(input.value); } }, input, sendBtn);
    const suggestions = h("div", { class: "kite-suggest" }, kiteSuggestions(item).map((q) =>
      h("button", { type: "button", class: "chip", onclick: () => ask(q) }, q)));
    const head = sheet(h("div", { class: "page-head" },
      h("div", null, pageHeading("kite"),
        h("p", { class: "lede", text: "Tra cứu các tin đã vào báo cáo MediReport: hỏi về một tin, tìm tin theo vấn đề, đếm, so sánh theo nước, so sánh hai kỳ, xuất file Excel." }))),
      item ? h("div", { class: "kite-context" }, h("span", { class: "chip accent" }, "Đang hỏi về tin"),
        h("button", { type: "button", class: "linkish", onclick: () => openStory(params.week, item.id, item.analysis) }, item.title),
        h("button", { type: "button", class: "linkish", onclick: () => go("kite") }, "Bỏ chọn tin")) : null);
    const historyCard = sheet(h("div", { class: "section-head kite-hist-head" }, h("h2", { text: "Lịch sử" }), clearBtn),
      h("button", { type: "button", class: "button primary kite-new", onclick: startNewChat }, h("span", { "aria-hidden": "true", text: "+" }), "Cuộc trò chuyện mới"),
      histList, histErr);
    historyCard.classList.add("kite-history");
    paint(); paintHistory();
    return [head, h("div", { class: "kite-layout" }, historyCard, sheet(logBox, suggestions, form, err,
      h("p", { class: "hint", text: "Câu trả lời do AI viết từ các tin đã thu, có thể sai. Bấm số nguồn để đối chiếu với bài gốc trước khi dùng." })))];
  }

  /* ================= Lịch riêng (trước gọi Lịch cá nhân; đổi tên 04/12/2026) ================= */
  const DIGEST_FIELDS = {
    scopes: "Phạm vi", dimensions: "Chiều thông tin", source_groups: "Nhóm nguồn", platforms: "Nền tảng",
    countries: "Quốc gia", themes: "Chủ đề", languages: "Ngôn ngữ", watch: "Mục Theo dõi",
  };
  const DIGEST_DAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật"];
  const DIGEST_STATUS = {
    sent: "Đã gửi", empty: "Không có tin mới", pending: "Chờ gửi", sending: "Đang xác nhận gửi",
    retry: "Gmail lỗi, chờ thử lại", unknown: "Chưa rõ kết quả gửi", paused: "Đã dừng",
    watch_unavailable: "Chưa gửi vì thiếu báo cáo Theo dõi",
  };
  const digestRunLabel = (run) => [DIGEST_STATUS[run.status],
    run.matched || !run.watch_count ? num(run.matched) + " tin mới" : null,
    run.watch_count ? num(run.watch_count) + " thay đổi theo dõi" : null].filter(Boolean).join(" · ");

  function digestFiltersFromHash(raw) {
    try {
      const filters = JSON.parse(raw || "{}");
      return filters && typeof filters === "object" && !Array.isArray(filters) ? filters : {};
    } catch { return {}; }
  }

  function digestSummary(filters, options) {
    const parts = Object.entries(DIGEST_FIELDS).flatMap(([key, label]) => (filters[key] || []).length ?
      [label + ": " + filters[key].map((v) => options[key]?.[v] || v).join(", ")] : []);
    if (filters.keywords?.length) parts.push("Từ khóa: " + filters.keywords.join(", "));
    if (filters.min_level) parts.push("Mức hữu ích từ " + filters.min_level);
    if (filters.exclude_flagged) parts.push("Bỏ tin bị cờ");
    if (filters.watch_only) parts.push("Chỉ gửi thay đổi của mục Theo dõi");
    return parts.join(" · ") || "Tất cả tin đã xử lý";
  }

  async function subscriptionsPage(params) {
    const d = await api("/api/subscriptions");
    const isAdmin = me.role === "admin";
    const item = d.subscriptions.find((s) => s.id === params.id);
    const error = h("p", { class: "error", role: "alert" });
    const button = (label, fn, cls = "button") => h("button", { type: "button", class: cls, onclick: fn }, label);
    const change = async (action, s, active) => {
      error.textContent = "";
      try {
        await post("/api/subscriptions", { action, id: s.id, active });
        go("subscriptions");
      } catch (e) { error.textContent = e.message; }
    };
    const toggle = (s) => change("toggle", s, !s.active);
    const disable = async (s) => {
      if (await confirmBox("Tắt lịch riêng?", [h("p", { text: s.name })], "Tắt lịch")) await change("toggle", s, false);
    };
    const remove = async (s) => {
      const ok = await confirmBox("Xoá lịch riêng?", [
        h("p", { text: "Lịch “" + s.name + "” và lịch sử gửi của lịch này sẽ bị xoá." })], "Xoá lịch");
      if (ok) await change("delete", s);
    };
    const head = sheet(h("div", { class: "page-head" },
      h("div", null, pageHeading("subscriptions"),
        h("p", { class: "lede", text: "Nhận tin phù hợp từ báo cáo tuần. Mỗi người có tối đa " + d.limit + " lịch." })),
      h("div", { class: "head-tools" }, button("+ Tạo lịch", () => go("subscriptions", { new: "1" }), "button primary"))));
    const statusChip = (s) => h("span", { class: "chip " + (!s.eligible ? "warn" : s.active ? "good" : "") },
      !s.eligible ? "Gmail đã tắt" : s.active ? "Đang bật" : "Đã tắt");
    const recipientFilter = isAdmin && d.subscriptions.length ? h("select", {
      "aria-label": "Lọc theo người nhận", onchange: (e) => go("subscriptions", { owner: e.target.value })
    }, h("option", { value: "" }, "Mọi người nhận"),
    [...new Set(d.subscriptions.map((s) => s.owner_email))].sort().map((v) =>
      h("option", { value: v, selected: params.owner === v }, v))) : null;
    const shown = params.owner && isAdmin ? d.subscriptions.filter((s) => s.owner_email === params.owner) : d.subscriptions;
    const listing = sheet(error, recipientFilter ? h("div", { class: "filters" }, recipientFilter) : null,
      !shown.length ? h("div", { class: "empty" }, h("b", { text: "Chưa có lịch riêng" }),
        params.owner && isAdmin ? "Chọn người nhận khác để xem lịch." : "Tạo lịch để chọn chủ đề và thời điểm nhận tin.") :
        h("div", { class: "table-scroll" }, h("table", { class: "data digest-table" },
          h("thead", null, h("tr", null, h("th", { text: "Lịch" }),
            isAdmin ? h("th", { text: "Người nhận" }) : null, h("th", { text: "Thời điểm" }),
            h("th", { text: "Kỳ gần nhất" }), h("th", { text: "Thao tác" }))),
          h("tbody", null, shown.map((s) => h("tr", null,
            h("td", null, button(s.name, () => go("subscriptions", { id: s.id }), "linkish digest-name"),
              h("div", { class: "cell-sub", text: digestSummary(s.filters, d.options) })),
            isAdmin ? h("td", { text: s.owner_email }) : null,
            h("td", null, h("div", { text: DIGEST_DAYS[s.weekday] + " " + s.time }), statusChip(s)),
            h("td", null, s.last ? button(vnDate(s.last.period_key), () => go("subscriptions", { id: s.id, view: "runs" }), "linkish") : "—",
              s.last ? h("div", { class: "cell-sub", text: digestRunLabel(s.last) }) : null),
            h("td", null, h("div", { class: "head-tools" },
              button(s.active ? "Tắt" : "Bật", () => toggle(s), "linkish"),
              button("Xoá", () => remove(s), "linkish danger-link")))))))));
    if (params.id && !item) return [head, sheet(h("p", { text: "Không tìm thấy lịch riêng." })), listing];
    if (item && params.view === "runs") {
      const runs = await api("/api/subscriptions/runs?id=" + item.id);
      const sentCount = runs.filter((r) => r.status === "sent").length;
      return [head, sheet(
        h("div", { class: "section-head" }, h("h2", { text: "Lịch sử · " + item.name }),
          button("Sửa lịch", () => go("subscriptions", { id: item.id }))),
        h("p", { class: "lede", text: sentCount + " kỳ đã gửi · " +
          num(runs.filter((r) => r.status === "sent").reduce((sum, r) => sum + r.items.length, 0)) + " tin" }),
        runs.length ? runs.map((r) => h("details", { class: "digest-run" },
          h("summary", { text: "Tuần " + vnDate(r.period_key) + " · " + digestRunLabel(r) }),
          r.status === "sent" ? h("a", { class: "button", href: "/api/subscriptions/export?id=" + item.id + "&week=" + r.period_key },
            icon("download"), "Tải Excel") : null,
          r.items.length ? h("ul", null, r.items.map((s) => h("li", null, s.url ?
            h("a", { href: s.url, target: "_blank", rel: "noopener noreferrer" }, s.title) : s.title))) : null)
        ) : h("div", { class: "empty" }, h("b", { text: "Lịch này chưa chạy" }))), listing];
    }
    if (!item && !params.new) return [head, listing];
    const seed = item?.filters || digestFiltersFromHash(params.seed);
    const wrap = (label, field) => h("label", { class: "digest-field" }, h("strong", { text: label }), field);
    const select = (entries, selected) => h("select", null, entries.map(([value, label]) =>
      h("option", { value, selected: String(value) === String(selected) }, label)));
    const name = h("input", { type: "text", required: true, maxlength: "100", value: item?.name || "" });
    const weekday = select(DIGEST_DAYS.map((v, i) => [i, v]), item?.weekday ?? 0);
    const times = Array.from({ length: 48 }, (_, i) => {
      const t = String(Math.floor(i / 2)).padStart(2, "0") + (i % 2 ? ":30" : ":00");
      return [t, t];
    });
    const time = select(times, item?.time || "11:00");
    const max = h("input", { type: "number", required: true, min: "1", max: "30", value: item?.max_items ?? 20 });
    const sender = !item && isAdmin ? select([["", "Chọn Gmail đang bật"], ...d.recipients.map((v) => [v, v])], "") : null;
    if (sender) sender.required = true;
    const keywords = h("input", { type: "text", maxlength: "810", value: (Array.isArray(seed.keywords) ? seed.keywords : []).join(", "),
      placeholder: "Ví dụ: máy hút sữa, breast pump" });
    const level = select([[0, "Tất cả mức"], [1, "1 · Thông tin nền"], [2, "2 · Tín hiệu thị trường"],
      [3, "3 · Cần biết ngay"]], seed.min_level || 0);
    const exclude = h("input", { type: "checkbox", checked: seed.exclude_flagged === true });
    const empty = h("input", { type: "checkbox", checked: item?.send_empty ?? true });
    const watchOnly = h("input", { type: "checkbox", checked: seed.watch_only === true });
    const chips = {};
    const groups = Object.entries(DIGEST_FIELDS).map(([key, label]) => {
      const count = h("span", { class: "muted" });
      chips[key] = Object.entries(d.options[key] || {}).map(([value, text]) => {
        const input = h("input", { type: "checkbox", value, checked: Array.isArray(seed[key]) && seed[key].includes(value) });
        return [input, h("label", { class: "chip" }, input, text)];
      });
      const update = () => {
        const n = chips[key].filter(([input]) => input.checked).length;
        count.textContent = n ? " · " + n + " đã chọn" : "";
      };
      update();
      return h("details", { class: "digest-options", onchange: update }, h("summary", null, label, count),
        h("div", { class: "digest-chips" }, chips[key].map(([, element]) => element)));
    });
    const filters = () => {
      const draft = Object.fromEntries(Object.entries(chips).map(([k, pairs]) => [k, pairs.filter(([input]) => input.checked).map(([i]) => i.value)]));
      draft.keywords = keywords.value.split(",").map((v) => v.trim()).filter(Boolean);
      draft.min_level = Number(level.value);
      draft.exclude_flagged = exclude.checked;
      draft.watch_only = watchOnly.checked;
      return draft;
    };
    const week = select([["", "Kỳ gần nhất"], ...d.weeks.map((v) => [v, "Tuần " + vnDate(v)])], params.week || "");
    week.setAttribute("aria-label", "Tuần xem trước");
    const results = h("div", { "aria-live": "polite", class: "digest-preview" });
    let pending, version = 0;
    const refresh = () => {
      const request = ++version;
      clearTimeout(pending);
      results.replaceChildren(h("p", { class: "muted", text: "Đang đối chiếu báo cáo…" }));
      pending = setTimeout(async () => {
        try {
          const selectedFilters = filters();
          const p = await fetchJson("/api/subscriptions/preview", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ filters: selectedFilters, week: week.value || undefined }),
          });
          if (request !== version) return;
          if (!p.available) {
            const text = p.missing === "watch" ? "Chưa có báo cáo Theo dõi đã sàng lọc để xem trước."
              : "Chưa có báo cáo tuần để xem trước.";
            results.replaceChildren(h("p", { class: "muted", text }));
            return;
          }
          const watchBlock = selectedFilters.watch.length ? [h("p", { class: "digest-total", text: num(p.watch) + " thay đổi trong mục Theo dõi" }),
            p.watch_events.length ? h("ul", { class: "drawer-list" }, p.watch_events.map((e) => watchEventItem(e, true)))
              : h("p", { class: "muted", text: "Lịch theo dõi chưa ghi thay đổi nào của các mục đã chọn trong tuần này." })] : [];
          if (selectedFilters.watch_only) { results.replaceChildren(...watchBlock); return; }
          results.replaceChildren(...watchBlock, h("p", { class: "digest-total", text: num(p.matched) + " tin khớp" }),
            ...(p.stories.length ? [h("ol", null, p.stories.map((s) => h("li", null,
              button(s.title, () => openStory(p.week, s.id, s.analysis), "linkish"),
              h("div", { class: "cell-sub", text: [countryLabel(s.country), ...s.platforms].filter(Boolean).join(" · ") }))))] : []),
            link("report", { period: "week:" + p.week, follow: JSON.stringify(selectedFilters) }, "Mở bộ lọc trong Báo cáo"));
        } catch (e) {
          if (request === version) results.replaceChildren(h("p", { class: "error", text: e.message }));
        }
      }, 250);
    };
    const formError = h("p", { class: "error", role: "alert" });
    const status = h("p", { role: "status", class: "muted" });
    const save = h("button", { class: "button primary", type: "submit" }, item ? "Lưu thay đổi" : "Lưu lịch");
    const sendTest = async () => {
      const label = isAdmin ? "Gmail gửi báo cáo" : me.email;
      if (!await confirmBox("Gửi email thử?", [h("p", { text: "Bản xem thử sẽ gửi tới " + label + "." })], "Gửi thử")) return;
      formError.textContent = ""; status.textContent = "Đang gửi email thử…";
      try {
        await post("/api/subscriptions/test", { id: item.id, confirmed: true });
        status.textContent = "Gmail đã nhận email thử.";
      } catch (e) { status.textContent = ""; formError.textContent = e.message; }
    };
    const form = h("form", { class: "digest-form", onsubmit: async (e) => {
      e.preventDefault(); save.disabled = true; formError.textContent = "";
      try {
        await post("/api/subscriptions", { action: item ? "update" : "create", id: item?.id, owner_email: sender?.value,
          name: name.value, weekday: Number(weekday.value), time: time.value, max_items: Number(max.value),
          send_empty: empty.checked, filters: filters() });
        go("subscriptions");
      } catch (err) { formError.textContent = err.message; }
      finally { save.disabled = false; }
    } }, wrap("Tên lịch", name), sender ? wrap("Người nhận", sender) : null,
      h("div", { class: "digest-timing" }, wrap("Ngày trong tuần", weekday), wrap("Giờ Việt Nam", time), wrap("Số tin tối đa", max)),
      h("fieldset", { class: "digest-filters", oninput: refresh }, h("legend", { text: "Bộ lọc tin" }), groups,
        wrap("Từ khóa, mỗi cụm cách nhau bằng dấu phẩy", keywords), wrap("Mức hữu ích tối thiểu", level),
        h("label", { class: "digest-check" }, exclude, "Bỏ tin bị cờ quảng cáo trá hình hoặc kiêng cữ dân gian"),
        h("label", { class: "digest-check" }, watchOnly, "Chỉ gửi thay đổi của mục Theo dõi (không kèm tin báo cáo)")),
      h("label", { class: "digest-check" }, empty, "Gửi email cả khi không có tin mới"),
      h("div", { class: "head-tools" }, save, button("Huỷ", () => go("subscriptions")),
        item ? button("Gửi thư cho tôi", sendTest) : null,
        item ? button("Lịch sử", () => go("subscriptions", { id: item.id, view: "runs" })) : null),
      formError, status);
    week.addEventListener("change", refresh);
    refresh();
    return [head, bento(span(7, sheet(h("h2", { text: item ? "Sửa lịch" : "Tạo lịch" }),
      params.action === "disable" && item?.active ? button("Xác nhận tắt lịch này", () => disable(item)) : null, form)),
      span(5, sheet(h("div", { class: "section-head" }, h("h2", { text: "Xem trước" }), week), results))), listing];
  }

  /* ================= Sources ================= */
  async function sources(params) {
    const d = await api("/api/sources");
    const count = (keys) => d.routes.filter((r) => keys.includes(r.state)).length;
    const fold = [
      { name: "Hoạt động tốt", keys: ["healthy"] }, { name: "Ít tin", keys: ["quiet"] }, { name: "Lâu không có tin", keys: ["dormant"] },
      { name: "Đang lỗi", keys: ["failing", "erroring"] }, { name: "Tắt hoặc chưa chạy", keys: ["disabled", "never_run"] },
    ].map((x) => ({ name: x.name, value: count(x.keys), keys: x.keys }));
    const stateChip = (s) => {
      const label = { healthy: "Hoạt động tốt", quiet: "Ít tin", dormant: "Lâu không có tin", failing: "Lỗi lặp lại", erroring: "Đang lỗi", never_run: "Chưa chạy", disabled: "Đang tắt" }[s] || s;
      const cls = s === "healthy" ? "good" : s === "failing" || s === "erroring" ? "bad" : s === "quiet" || s === "dormant" ? "warn" : "";
      return h("span", { class: `chip ${cls}` }, h("span", { class: "dot" }), label);
    };
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("sources"),
      h("p", { class: "lede" }, `${num(d.routes.length)} tuyến thu thập trong sources.json · sức khỏe tính lúc ${vnTime(d.generated_at)}`))),
      h("div", { class: "kpis", style: { marginTop: "20px" } }, [
        ["Tuyến thu thập", d.routes.length], ["Đang hoạt động", count(["healthy", "quiet"])],
        ["Đang lỗi", count(["failing", "erroring"])], ["Đang tắt", count(["disabled"])],
      ].map(([l, v]) => h("div", { class: "kpi" }, h("div", { class: "kpi-label", text: l }), h("div", { class: "kpi-value tabular", text: num(v) })))));
    const states = chartCard("Trạng thái tuyến", "Bấm để lọc bảng bên dưới.", (box) => Charts.donut(box, {
      items: fold, centerLabel: "tuyến", source: "Nguồn: data/route_health.json", summary: "Số tuyến theo trạng thái",
      onPick: (x) => go("sources", Object.assign({}, params, { state: x.keys.join(",") })),
    }));
    const byGroup = chartCard("Bài liên quan theo nhóm nguồn", "Tổng số bài được đánh giá liên quan (relevant_items) từ trước đến nay.", (box) =>
      Charts.bars(box, { items: d.by_group.map((g) => ({ name: g.name, value: g.relevant })), source: "Nguồn: data/route_health.json", summary: "Bài liên quan theo nhóm", colorIndex: 1, unit: "bài" }));
    const daily = chartCard("Bài tìm thấy mỗi ngày (14 ngày)", "Theo nhóm nguồn, giờ Việt Nam. Ngày có lượt chạy đầy đủ cao vọt là bình thường.", (box) =>
      Charts.line(box, { labels: d.daily.days, tickLabels: d.daily.days.map(shortWeek), series: d.daily.series, source: "Nguồn: data/collection.sqlite3 → runs.found", summary: "Bài tìm thấy mỗi ngày theo nhóm" }));
    const status = chartCard("Kết quả lượt chạy tuyến mỗi ngày", "Thành công, lỗi và bỏ qua (tuyến cần đăng nhập hoặc chờ cấp quyền).", (box) =>
      Charts.columns(box, { labels: d.run_status.days.map(shortWeek), series: d.run_status.series, stacked: true, source: "Nguồn: data/collection.sqlite3 → runs.status", summary: "Kết quả lượt chạy mỗi ngày" }));

    const q = (params.q || "").toLowerCase();
    const stateFilter = params.state ? params.state.split(",") : null;
    const list = d.routes.filter((r) => (!params.group || r.group === params.group) && (!stateFilter || stateFilter.includes(r.state)) &&
      (!params.billing || r.billing === params.billing) &&
      (!q || `${r.id} ${r.publisher || ""} ${r.query || ""} ${r.url || ""} ${r.mode}`.toLowerCase().includes(q)));
    list.sort(params.billing === "paid" ? (a, b) => (b.d30_usd || 0) - (a.d30_usd || 0) || (b.relevant || 0) - (a.relevant || 0) : (a, b) => (b.relevant || 0) - (a.relevant || 0));
    const page = Math.max(1, Number(params.page) || 1), per = 40, pages = Math.max(1, Math.ceil(list.length / per));
    const setParams = (p) => go("sources", Object.assign({}, params, p));
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Danh sách tuyến" }), h("p", { text: "Sắp theo số bài liên quan" })),
      h("div", { class: "filters" },
        h("form", { class: "search", onsubmit: (e) => { e.preventDefault(); setParams({ q: e.target.q.value || null, page: null }); } }, icon("search"),
          h("input", { name: "q", type: "search", value: params.q || "", placeholder: "Mã tuyến, nhà xuất bản, truy vấn…", "aria-label": "Tìm tuyến" })),
        h("select", { "aria-label": "Nhóm nguồn", onchange: (e) => setParams({ group: e.target.value || null, page: null }) }, h("option", { value: "" }, "Nhóm nguồn"),
          d.by_group.map((g) => h("option", { value: g.name, selected: params.group === g.name }, g.name))),
        h("select", { "aria-label": "Trạng thái", onchange: (e) => setParams({ state: e.target.value || null, page: null }) }, h("option", { value: "" }, "Trạng thái"),
          fold.map((f) => h("option", { value: f.keys.join(","), selected: params.state === f.keys.join(",") }, f.name)))),
      h("div", { class: "result-line" }, h("span", { text: `${num(list.length)} / ${num(d.routes.length)} tuyến` })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Tuyến", "Nhóm", "Thị trường · ngôn ngữ", "Trạng thái", "Bài", "Liên quan", "Chi phí", "Lần chạy tốt cuối"].map((t, i) => h("th", { class: i >= 4 && i <= 5 ? "num" : null, text: t })))),
        h("tbody", null, list.slice((page - 1) * per, page * per).map((r) => h("tr", null,
          h("td", null, h("div", { class: "cell-title", text: r.id }), h("div", { class: "cell-sub" }, r.publisher || r.query || r.mode, r.url ? [" · ", h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, host(r.url))] : null)),
          h("td", { text: r.group }), h("td", { text: [r.market, r.language].filter(Boolean).join(" · ") || "—" }), h("td", null, stateChip(r.state)),
          h("td", { class: "num", text: num(r.items) }), h("td", { class: "num", text: `${num(r.relevant)}${r.relevance_rate != null ? ` · ${Math.round(r.relevance_rate * 100)}%` : ""}` }),
          h("td", null, costCell(r)),
          h("td", { text: r.last_ok_at ? vnTime(r.last_ok_at) : "—" })))))),
      pages > 1 ? h("div", { class: "pager" }, h("button", { class: "button", type: "button", disabled: page <= 1, onclick: () => setParams({ page: page - 1 }) }, "Trước"),
        h("span", { text: `Trang ${page}/${pages}` }), h("button", { class: "button", type: "button", disabled: page >= pages, onclick: () => setParams({ page: page + 1 }) }, "Sau")) : null);
    const billingSeg = h("div", { class: "segmented", role: "group", "aria-label": "Loại nguồn" },
      [["", `Tất cả (${num(d.routes.length)})`], ["paid", `Mất phí (${num(d.paid_routes)})`], ["free", `Miễn phí (${num(d.free_routes)})`]].map(([k, l]) =>
        h("button", { type: "button", "aria-pressed": String((params.billing || "") === k), onclick: () => setParams({ billing: k || null, page: null }) }, l)));
    table.querySelector(".filters").prepend(billingSeg);
    const paidView = params.billing === "paid" ? costPanel(d) : null;
    return [head, paidView, bento(span(8, daily), span(4, states), span(8, status), span(4, byGroup), span(12, evidence(table)))];
  }

  function costCell(r) {
    if (r.billing === "free") return h("span", { class: "muted", text: r.provider ? `Miễn phí · ${r.provider.replace(/ \(hạn mức miễn phí\)/, "")}, có hạn mức` : "Miễn phí" });
    if (r.billing === "inactive") return h("span", { class: "muted", text: `${r.provider} · Đang tắt` });
    if (r.last_usd == null) return h("span", null, h("span", { class: "chip warn" }, "Mất phí"), h("div", { class: "cell-sub", text: r.state === "disabled" ? `${r.provider} · chưa bật, chưa phát sinh chi phí` : `${r.provider} · chi phí không ghi trong hệ thống` }));
    return h("span", { class: "tabular" }, h("b", { text: `${usd.format(r.last_usd)} USD` }), h("span", { class: "muted", text: " / lượt gần nhất" }),
      h("div", { class: "cell-sub", text: `${usd.format(r.d30_usd || 0)} USD trong 30 ngày · ${r.paid_runs || 0} lượt · trần ${r.cap_usd != null ? usd.format(r.cap_usd) : "—"} USD/lượt · ${r.provider}` }));
  }
  function costPanel(d) {
    const total30 = d.paid_by_platform.reduce((a, x) => a + x.value, 0);
    const accounts = h("div", { class: "cost-accounts" }, d.accounts.map((a) => h("div", { class: "cost-account" },
      h("div", { class: "kpi-label", text: a.name }),
      a.error ? h("p", { class: "error", text: a.error }) : [
        h("div", { class: "kpi-value tabular", style: { fontSize: "1.6rem" }, text: `${usd.format(a.used)} USD` }),
        h("div", { class: "meter" }, h("span", null, h("i", { style: { "--w": `${Math.min(100, Math.round((100 * a.used) / a.ceiling))}%` } })), h("b", { text: `${Math.round((100 * a.used) / a.ceiling)}%` })),
        h("p", { class: "hint", text: `Đã dùng trong chu kỳ, trên trần tự đặt ${usd.format(a.ceiling)} USD (gói ${usd.format(a.plan)} USD/tháng). Chu kỳ kết thúc ${vnDate(a.cycle_end)}.` })])));
    return sheet(h("div", { class: "section-head" }, h("h2", { text: "Chi phí nguồn mất phí" }), h("p", { text: "Số tiền thật đọc từ Apify; mỗi lượt Apify được gắn vào tuyến đã gọi nó" })),
      h("div", { class: "grid-2-even" }, accounts,
        h("div", null, h("h3", { text: `30 ngày qua theo nền tảng · ${usd.format(total30)} USD`, style: { marginBottom: "10px" } }), (() => {
          const box = h("div"); requestAnimationFrame(() => Charts.bars(box, { items: d.paid_by_platform, colorIndex: 1, unit: "USD", summary: "Chi phí 30 ngày theo nền tảng", source: "Nguồn: Apify /v2/actor-runs (usageTotalUsd) ghép với data/collection.sqlite3 → runs" })); return box; })())),
      d.others.length ? h("ul", { class: "checks", style: { marginTop: "14px" } }, d.others.map((o) => h("li", null, h("b", { text: `${o.name}: ` }), o.note))) : null,
      h("p", { class: "hint", style: { marginTop: "10px" }, text: "Tổng đã dùng của tài khoản có thể lớn hơn tổng theo tuyến: phần chênh là các lượt chạy thử hoặc thu bổ sung không thuộc lượt chạy tuyến nào." }));
  }

  /* ================= Articles ================= */
  const relName = { high: "Cao", medium: "Trung bình", low: "Thấp" };
  async function articles(params) {
    const query = new URLSearchParams({ paged: "1" });
    for (const key of ["q", "week", "relevance", "group", "language", "country", "in_report", "scope", "page"]) {
      if (params[key]) query.set(key, params[key]);
    }
    const d = await api("/api/articles?" + query);
    const rel = Object.fromEntries(d.relevance.map((x) => [x.name, x.value]));
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("articles"),
      h("p", { class: "lede", text: "Kho tin đã thu thập. Mức liên quan là gợi ý từ khóa lúc thu, chưa phải kết quả sàng lọc. Phạm vi lấy theo báo cáo nếu tin đã vào báo cáo; nếu chưa thì là phạm vi của truy vấn đã tìm ra tin." }))),
      h("div", { class: "kpis", style: { marginTop: "20px" } }, [
        ["Tin trong kho", d.total], ["Mức liên quan cao", rel.high],
        ["Mức trung bình", rel.medium], ["Đã vào một báo cáo", d.in_report],
      ].map(([l, v]) => h("div", { class: "kpi" }, h("div", { class: "kpi-label", text: l }), h("div", { class: "kpi-value tabular", text: num(v) })))));
    const perWeek = chartCard("Tin mới vào kho theo tuần", "Theo ngày hệ thống thấy tin lần đầu. Tuần 16/11 cao vì có đợt thu bổ sung dữ liệu cũ.", (box) =>
      Charts.columns(box, { labels: d.per_week.map((x) => shortWeek(x.monday)), series: [{ name: "Tin mới", values: d.per_week.map((x) => x.value) }], source: "Nguồn: items.jsonl → first_seen_at", summary: "Tin mới theo tuần" }));
    const relChart = chartCard("Mức liên quan", "Bấm để lọc bảng.", (box) => Charts.dotPlot(box, {
      items: d.relevance.map((x) => ({ name: relName[x.name], value: x.value, key: x.name, selected: x.name === params.relevance })), source: "Nguồn: items.jsonl → relevance_hint", summary: "Tin theo mức liên quan",
      onPick: (x) => go("articles", Object.assign({}, params, { relevance: x.key, page: null })),
    }));
    const langs = chartCard("Ngôn ngữ nhiều tin nhất", null, (box) => Charts.bars(box, { items: d.languages, source: "Nguồn: items.jsonl → language", summary: "Tin theo ngôn ngữ", colorIndex: 1, onPick: (x) => go("articles", Object.assign({}, params, { language: x.name, page: null })) }));

    const { rows, page, pages, weeks: weekList, selected_week: selectedWeek, country_counts: countryCount } = d;
    const setParams = (p) => go("articles", Object.assign({}, params, p));
    const countriesAll = Object.keys(countryCount).sort((a, b) => (a === MISSING) - (b === MISSING) || a.localeCompare(b, "vi"));
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Danh sách tin" }), h("p", { text: "Mới thấy gần đây ở trên" })),
      h("div", { class: "filters article-filters" },
        h("form", { class: "search", onsubmit: (e) => { e.preventDefault(); setParams({ q: e.target.q.value || null, page: null }); } }, icon("search"),
          h("input", { name: "q", type: "search", value: params.q || "", placeholder: "Tiêu đề hoặc URL…", "aria-label": "Tìm trong kho tin" })),
        h("select", { class: "article-week-filter", "aria-label": "Tuần đăng tin", title: "Tin thiếu ngày đăng dùng ngày thấy lần đầu.",
          onchange: (e) => setParams({ week: e.target.value || null, page: null }) }, h("option", { value: "" }, "Thời gian"),
          weekList.map((monday) => {
            const sunday = new Date(Date.parse(monday) + 6 * 86400000).toISOString();
            return h("option", { value: monday, selected: selectedWeek === monday }, `${vnDate(monday)} – ${vnDate(sunday)}`);
          })),
        h("select", { "aria-label": "Mức", onchange: (e) => setParams({ relevance: e.target.value || null, page: null }) }, h("option", { value: "" }, "Mức"),
          ["high", "medium", "low"].map((k) => h("option", { value: k, selected: params.relevance === k }, relName[k]))),
        h("select", { "aria-label": "Phạm vi", onchange: (e) => setParams({ scope: e.target.value || null, page: null }) }, h("option", { value: "" }, "Phạm vi"),
          ["Ở cữ", "Chăm sóc sau sinh", "Cả hai"].map((k) => h("option", { value: k, selected: params.scope === k }, k))),
        h("select", { "aria-label": "Nhóm nguồn", onchange: (e) => setParams({ group: e.target.value || null, page: null }) }, h("option", { value: "" }, "Nhóm nguồn"),
          d.groups.map((g) => h("option", { value: g, selected: params.group === g }, g))),
        h("select", { "aria-label": "Quốc gia", onchange: (e) => setParams({ country: e.target.value || null, page: null }) }, h("option", { value: "" }, "Quốc gia"),
          countriesAll.map((c) => h("option", { value: c, selected: params.country === c }, `${countryLabel(c)} (${nf.format(countryCount[c])})`))),
        h("label", { class: "chip" }, h("input", { type: "checkbox", checked: !!params.in_report, onchange: (e) => setParams({ in_report: e.target.checked ? "1" : null, page: null }) }), "Chỉ tin đã vào báo cáo"),
        params.language ? h("span", { class: "chip accent active-filter" }, `Ngôn ngữ: ${params.language}`, h("button", { type: "button", class: "linkish", onclick: () => setParams({ language: null }) }, "bỏ")) : null),
      h("div", { class: "result-line" }, h("span", { text: `${num(d.matched)} / ${num(d.total)} tin` })),
      rows.length ? h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Tin", "Quốc gia", "Ngôn ngữ", "Mức", "Ngày đăng", "Thấy lần đầu", "Báo cáo"].map((t) => h("th", { text: t })))),
        h("tbody", null, rows.map((r) => h("tr", { class: "rowlink", tabindex: "0", onclick: (e) => { if (!e.target.closest("a")) articleDrawer(r); }, onkeydown: (e) => { if (e.key === "Enter") articleDrawer(r); } },
          h("td", null, h("div", { class: "cell-title", text: r.title }), h("div", { class: "cell-sub", text: `${host(r.url)} · ${r.groups.join(", ")}${r.scopes.length ? " · " + r.scopes.join(", ") : ""}` })),
          h("td", { text: countryLabel(r.country) }), h("td", { text: r.language || "—" }), h("td", null, h("span", { class: `chip ${r.relevance === "high" ? "good" : r.relevance === "medium" ? "warn" : ""}` }, relName[r.relevance] || r.relevance)),
          h("td", { text: vnDate(r.published) }), h("td", { text: vnDate(r.seen) }),
          h("td", null, r.report ? link("report", { period: `week:${r.report.week}` }, `Tuần ${shortWeek(r.report.week)} · #${r.report.rank}`) : h("span", { class: "muted", text: "—" }))))))) :
        h("div", { class: "empty" }, h("b", { text: "Không có tin khớp" }), "Thử từ khóa khác hoặc bỏ bộ lọc."),
      pages > 1 ? h("div", { class: "pager" }, h("button", { class: "button", type: "button", disabled: page <= 1, onclick: () => setParams({ page: page - 1 }) }, "Trước"),
        h("span", { text: `Trang ${page}/${pages}` }), h("button", { class: "button", type: "button", disabled: page >= pages, onclick: () => setParams({ page: page + 1 }) }, "Sau")) : null);
    return [head, h("div", { class: "grid-3" }, perWeek, relChart, langs), evidence(table)];
  }
  function articleDrawer(r) {
    openDrawer(r.title,
      h("div", { class: "lede" }, h("span", { class: "chip" }, countryLabel(r.country)), h("span", { class: "chip" }, r.language || "?"), h("span", { class: "chip" }, `Mức: ${relName[r.relevance] || r.relevance || "—"}`)),
      r.excerpt ? h("section", null, h("h3", { text: "Trích đoạn lúc thu thập" }), h("p", { class: "quote", text: r.excerpt })) : null,
      h("section", null, h("h3", { text: "Nguồn" }), h("ul", { class: "links" }, h("li", null, h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, icon("link"), r.url))),
        h("dl", { class: "kv", style: { marginTop: "10px" } }, h("dt", { text: "Tuyến thu thập" }), h("dd", { text: r.sources.join(", ") || "—" }),
          h("dt", { text: "Nhóm nguồn" }), h("dd", { text: r.groups.join(", ") || "—" }),
          h("dt", { text: "Phạm vi" }), h("dd", { text: (r.scopes.join(", ") || "Chưa rõ") + (r.scope_basis === "report" ? " (theo báo cáo)" : " (theo truy vấn tìm ra tin)") }),
          h("dt", { text: "Ngày đăng" }), h("dd", { text: vnDate(r.published) }),
          h("dt", { text: "Thấy lần đầu" }), h("dd", { text: vnDate(r.seen) }))),
      h("section", null, h("h3", { text: "Trong báo cáo" }), r.report ? h("p", null, "Có, ", link("report", { period: `week:${r.report.week}` }, `tuần ${vnDate(r.report.week)}, hạng ${r.report.rank}`), ".")
        : h("p", { class: "muted", text: "Chưa vào báo cáo nào (bị loại ở khâu sàng lọc, ngoài cửa sổ tuần, hoặc tuần đó chưa dựng)." })),
      h("p", { class: "hint source", text: "Nguồn: data/items.jsonl" }));
  }

  /* ================= Accounts ================= */
  let importNotice = ""; // result of the last Excel import, shown once after the list reloads
  async function accounts() {
    const d = await api("/api/recipients");
    const err = h("p", { class: "error", role: "alert" });
    const refresh = () => render();
    const change = async (payload) => { err.textContent = ""; try { await post("/api/recipients", payload); refresh(); } catch (e) { err.textContent = e.message; } };
    const enabled = d.recipients.filter((r) => r.enabled).length;
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("accounts"),
      h("p", { class: "lede" }, `Người nhận email báo cáo tuần. ${enabled}/${d.recipients.length} đang bật.`,
        d.sender ? h("span", { class: "chip good" }, h("span", { class: "dot" }), `Gửi từ ${d.sender}`) : h("span", { class: "chip bad" }, "Chưa cấu hình tài khoản gửi")))));
    const form = h("form", { class: "inline-form", onsubmit: (e) => { e.preventDefault(); const v = e.target.email.value.trim(); if (v) change({ email: v, add: true }); } },
      h("input", { type: "email", name: "email", placeholder: "ten@gmail.com", required: true, "aria-label": "Địa chỉ Gmail mới", style: { minWidth: "260px" } }),
      h("button", { class: "button primary", type: "submit" }, "Thêm người nhận"));
    const notice = h("p", { class: "hint import-notice", role: "status", text: importNotice });
    importNotice = "";
    const importExcel = async (file) => {
      err.textContent = notice.textContent = "";
      if (!/\.xlsx$/i.test(file.name) || file.size > 5 * 1024 * 1024) { err.textContent = "Hãy chọn một tệp Excel .xlsx, dung lượng tối đa 5 MB."; return; }
      if (!await confirmBox("Nhập Gmail từ Excel?", [h("p", null, "Tệp: ", h("b", { text: file.name })),
        h("p", { text: "Địa chỉ mới được bật ngay: nhận email báo cáo tuần và đăng nhập được dashboard với quyền nhân viên. Địa chỉ đã có giữ nguyên trạng thái bật hoặc tắt." })], "Nhập danh sách")) return;
      upload.disabled = true;
      notice.textContent = "Đang nhập…";
      try {
        const r = await api("/api/recipients/import", { method: "POST", headers: {
          "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }, body: file });
        importNotice = [`Đã thêm ${num(r.added)} địa chỉ.`,
          r.duplicates ? `${num(r.duplicates)} địa chỉ đã có hoặc lặp trong tệp.` : "",
          r.invalid ? `Bỏ qua ${num(r.invalid)} ô không phải Gmail hợp lệ: ${r.invalid_samples.join(", ")}${r.invalid > r.invalid_samples.length ? "…" : ""}` : ""].filter(Boolean).join(" ");
        refresh();
      } catch (e) { notice.textContent = ""; err.textContent = e.message; upload.disabled = false; }
    };
    const picker = h("input", { type: "file", accept: ".xlsx", hidden: true,
      onchange: (e) => { const file = e.target.files[0]; e.target.value = ""; if (file) importExcel(file); } });
    const upload = h("button", { type: "button", class: "button", onclick: () => picker.click() }, "Tải file Excel lên");
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Người nhận" }), h("p", { text: "Chỉ nhận địa chỉ @gmail.com. Mỗi địa chỉ nhận một lần cho mỗi tuần." })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, h("th", { text: "Địa chỉ" }), h("th", { text: "Nhận báo cáo" }), h("th", { text: "Lần gửi gần đây" }), h("th", null, h("span", { class: "sr", text: "Thao tác" })))),
        h("tbody", null, d.recipients.map((r) => h("tr", null,
          h("th", { text: r.email }),
          h("td", null, h("button", { type: "button", class: "toggle", role: "switch", "aria-checked": String(r.enabled), "aria-label": `Nhận báo cáo: ${r.email}`, onclick: () => change({ email: r.email, enabled: !r.enabled }) })),
          h("td", null, r.attempts.length ? r.attempts.slice(0, 3).map((a) => h("span", { class: `chip ${a.state === "sent" ? "good" : a.state === "failed" ? "bad" : ""}`, style: { marginRight: "6px" } }, `${a.run}: ${a.state}`)) : h("span", { class: "muted", text: "Chưa gửi lần nào" })),
          h("td", { class: "num" }, h("button", { type: "button", class: "button danger", onclick: async () => { if (await confirmBox("Xoá người nhận?", [h("p", null, "Bạn có chắc chắn muốn xoá ", h("b", { text: r.email }), " khỏi danh sách nhận báo cáo?"), h("p", { text: "Có thể thêm lại sau." })], "Xoá")) change({ email: r.email, remove: true }); } }, "Xóa"))))))),
      h("div", { class: "recipient-add" }, form, upload, picker),
      notice, err,
      h("p", { class: "hint source", style: { marginTop: "12px" }, text: "Nguồn: data/delivery.sqlite3 (recipients, send_attempts)" }));
    return [head, evidence(table)];
  }

  /* ================= Theo dõi (04/12/2026) ================= */
  // Đối thủ và đơn vị cần theo dõi. Lịch theo dõi đọc website và mạng xã hội của từng đối tượng, ghi lại thay đổi
  // có bằng chứng (giá, ưu đãi, nội dung, bài đăng). Chỉ dữ kiện, không nhận định (BRD 3.6).
  const WATCH_LEVEL = { full: "good", partial: "warn", blocked: "bad" };
  const WATCH_EVENT = { price_changed: "warn", price_added: "good", price_removed: "bad", link_error: "bad" };
  let watchNotice = "";
  let watchMeta = null; // phạm vi của lần tải trang Theo dõi gần nhất, cho form Sửa mở từ ngăn chi tiết
  const watchLevelChip = (l) => h("span", { class: `chip ${WATCH_LEVEL[l.level] || ""}`, title: l.reason || l.level_label },
    h("span", { class: "dot" }), l.label);
  const watchEventChip = (e) => h("span", { class: `chip ${WATCH_EVENT[e.kind] || "accent"}` }, e.label);
  function watchEventTime(e) {
    if (e.published_at) return `Đăng ${vnTime(e.published_at)}`;
    if (e.kind === "post_new" || e.kind === "content_new" || (e.kind === "offer_new" && !e.after)) {
      return "Chưa rõ ngày đăng";
    }
    return `Phát hiện ${vnTime(e.detected_at)}`;
  }
  const watchEventItem = (e, withName) => h("li", null,
    h("div", { class: "drawer-item-head" }, watchEventChip(e), " ", withName ? h("b", { text: e.target_name + " · " }) : null, e.title),
    e.before || e.after ? h("p", { class: "watch-diff" }, e.before ? h("span", { class: "watch-before", text: e.before }) : null,
      e.before && e.after ? " → " : null, e.after ? h("span", { text: e.after }) : null) : null,
    e.summary ? h("p", { text: e.summary }) : null,
    h("div", { class: "cell-sub" }, watchEventTime(e), e.url ? [" · ", h("a", { href: e.url, target: "_blank", rel: "noopener noreferrer" }, host(e.url))] : null));

  async function watchPage(params) {
    const d = await api("/api/watch");
    watchMeta = { scopes: d.scopes };
    const admin = me?.role === "admin";
    const notice = h("p", { class: "hint import-notice", role: "status", text: watchNotice });
    watchNotice = "";
    const err = h("p", { class: "error", role: "alert" });
    const run = d.last_run;
    const runText = !run ? "Lịch theo dõi chưa chạy lượt nào." : run.status === "running" ? `Lịch theo dõi đang chạy từ ${vnTime(run.started_at)}.`
      : `Lượt Lịch theo dõi gần nhất ${vnTime(run.finished_at || run.started_at)}${run.status === "ok" ? "" : `, ${num(run.summary.errors)} link lỗi`}.`;
    const picker = h("input", { type: "file", accept: ".xlsx", hidden: true, onchange: (e) => {
      const file = e.target.files[0]; e.target.value = ""; if (file) importWatch(file, notice, err);
    } });
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("watch"),
      h("p", { class: "lede", text: `Đối thủ và đơn vị cần theo dõi giá, dịch vụ, ưu đãi. ${runText}` })),
      h("div", { class: "head-tools" },
        admin ? h("button", { type: "button", class: "button primary", onclick: () => watchForm(null, d) }, "Thêm mới") : null,
        admin ? h("button", { type: "button", class: "button", onclick: () => picker.click() }, "Nhập Excel") : null,
        h("a", { class: "button", href: "/api/watch/template", download: "" }, "Tải file mẫu"), picker)),
      h("div", { class: "kpis", style: { marginTop: "20px" } }, [
        ["Đối tượng đang theo dõi", d.counts.active], ["Link", d.counts.links],
        ["Link lấy được dữ liệu", d.counts.working], ["Thay đổi 14 ngày", d.counts.events_14d],
      ].map(([l, v]) => h("div", { class: "kpi" }, h("div", { class: "kpi-label", text: l }), h("div", { class: "kpi-value tabular", text: num(v) })))),
      notice, err);

    const q = (params.q || "").toLowerCase();
    const list = d.targets.filter((t) => !q || `${t.name} ${t.aliases.join(" ")} ${t.country} ${t.links.map((l) => l.url).join(" ")}`.toLowerCase().includes(q));
    const setParams = (p) => go("watch", Object.assign({}, params, p));
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Danh sách theo dõi" }),
      h("p", { text: "Màu của link: xanh lấy được đầy đủ, vàng một phần, đỏ bị chặn hoặc lỗi, xám chưa kiểm hoặc chưa hỗ trợ." })),
      d.targets.length ? [
        h("div", { class: "filters" }, h("form", { class: "search", onsubmit: (e) => { e.preventDefault(); setParams({ q: e.target.q.value || null }); } }, icon("search"),
          h("input", { name: "q", type: "search", value: params.q || "", placeholder: "Tên, tên gọi khác, link…", "aria-label": "Tìm trong Theo dõi" }))),
        h("div", { class: "result-line" }, h("span", { text: `${num(list.length)} / ${num(d.targets.length)} đối tượng` })),
        h("div", { class: "table-scroll" }, h("table", { class: "data watch-table" },
          h("thead", null, h("tr", null, ["Đối tượng", "Link", "Thay đổi 14 ngày", "Thay đổi gần nhất", "Theo dõi"].map((t, i) => h("th", { class: i === 2 ? "num" : null, text: t })))),
          h("tbody", null, list.map((t) => h("tr", { class: t.active ? null : "muted" },
            h("td", null, h("button", { type: "button", class: "linkish cell-title", onclick: () => watchDrawer(t.id) }, t.name),
              h("div", { class: "cell-sub", text: [t.country, t.aliases.join(", ")].filter(Boolean).join(" · ") || "—" })),
            h("td", null, h("div", { class: "watch-links" }, t.links.length ? t.links.map(watchLevelChip) : h("span", { class: "muted", text: "Chưa có link" }))),
            h("td", { class: "num", text: num(t.events_14d) }),
            h("td", null, t.latest_event ? [h("div", { class: "watch-latest" }, watchEventChip(t.latest_event), " ", t.latest_event.title),
              h("div", { class: "cell-sub", text: watchEventTime(t.latest_event) })] : h("span", { class: "muted", text: "Chưa có" })),
            h("td", null, admin ? h("button", { type: "button", class: "toggle", role: "switch", "aria-checked": String(t.active), "aria-label": `Theo dõi ${t.name}`,
              onclick: async () => { err.textContent = ""; try { await post("/api/watch", { action: "toggle", id: t.id, active: !t.active }); render(); } catch (e) { err.textContent = e.message; } } })
              : h("span", { class: `chip ${t.active ? "good" : ""}` }, t.active ? "Đang theo dõi" : "Tạm dừng")))))))]
        : h("div", { class: "empty" }, h("b", { text: "Chưa có đối tượng nào" }),
          admin ? "Bấm Thêm mới, hoặc tải file mẫu, điền tên và link rồi Nhập Excel." : "Quản trị viên chưa thêm đối tượng nào."),
      h("p", { class: "hint source", style: { marginTop: "12px" }, text: "Nguồn: data/watch.sqlite3 (watch_targets, watch_links)" }));

    const recentEvents = d.events.slice(0, 5);
    const remainingEvents = d.events.slice(5);
    const feed = sheet(h("div", { class: "section-head" }, h("h2", { text: "Thay đổi gần đây" }),
      remainingEvents.length ? h("button", { type: "button", class: "linkish nowrap", "aria-haspopup": "dialog",
        onclick: () => openDrawer("Các thay đổi còn lại",
          h("ul", { class: "drawer-list" }, remainingEvents.map((e) => watchEventItem(e, true)))) }, "Xem thêm") : null),
      recentEvents.length ? h("ul", { class: "drawer-list" }, recentEvents.map((e) => watchEventItem(e, true)))
        : h("div", { class: "empty", text: "Chưa ghi nhận thay đổi nào." }),
      h("p", { class: "hint source", text: "Nguồn: data/watch.sqlite3 (watch_events)" }));
    return [head, bento(span(8, evidence(table)), span(4, feed))];
  }

  async function importWatch(file, notice, err) {
    err.textContent = notice.textContent = "";
    if (!/\.xlsx$/i.test(file.name) || file.size > 5 * 1024 * 1024) { err.textContent = "Hãy chọn một tệp Excel .xlsx, dung lượng tối đa 5 MB."; return; }
    if (!await confirmBox("Nhập danh sách theo dõi từ Excel?", [h("p", null, "Tệp: ", h("b", { text: file.name })),
      h("p", { text: "Các dòng cùng Tên gộp thành một đối tượng. Đối tượng đã có chỉ được thêm link mới, link cũ giữ nguyên." })], "Nhập danh sách")) return;
    notice.textContent = "Đang nhập…";
    try {
      const r = await api("/api/watch/import", { method: "POST", headers: {
        "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }, body: file });
      watchNotice = [`Thêm ${num(r.created)} đối tượng mới, bổ sung ${num(r.updated)} đối tượng đã có, ${num(r.links)} link mới.`,
        r.problems.length ? `Bỏ qua: ${r.problems.join(" ")}` : ""].filter(Boolean).join(" ");
      render();
    } catch (e) { notice.textContent = ""; err.textContent = e.message; }
  }

  async function watchDrawer(id) {
    openDrawer("Theo dõi", h("div", { class: "skeleton", style: { minHeight: "240px" } }));
    try { fillWatchDrawer(await api(`/api/watch/target?id=${encodeURIComponent(id)}`)); }
    catch (e) { drawerBody.replaceChildren(h("p", { class: "error", text: e.message })); }
  }

  function fillWatchDrawer(t) {
    const admin = me?.role === "admin";
    const err = h("p", { class: "error", role: "alert" });
    const refresh = async () => { render(); fillWatchDrawer(await api(`/api/watch/target?id=${encodeURIComponent(t.id)}`)); };
    const checkButton = (l) => h("button", { type: "button", class: "button", onclick: async (e) => {
      const b = e.currentTarget; b.disabled = true; b.textContent = "Đang kiểm…"; err.textContent = "";
      try { await post("/api/watch", { action: "check", link: l.id }); await refresh(); }
      catch (x) { err.textContent = x.message; b.disabled = false; b.textContent = "Kiểm tra lại"; }
    } }, "Kiểm tra lại");
    const snap = (s) => s ? [`Lần đọc ${vnTime(s.fetched_at)}`, s.prices ? `${num(s.prices)} mục giá` : "", s.offers ? `${num(s.offers)} dòng ưu đãi` : "",
      s.posts ? `${num(s.posts)} bài đăng` : ""].filter(Boolean).join(" · ") : "Chưa đọc lần nào";
    document.getElementById("drawer-title").textContent = t.name;
    drawerBody.replaceChildren(...[
      h("div", { class: "lede" }, t.country ? h("span", { class: "chip" }, t.country) : null, t.scope_labels.map((s) => h("span", { class: "chip" }, s)),
        h("span", { class: `chip ${t.active ? "good" : ""}` }, t.active ? "Đang theo dõi" : "Tạm dừng")),
      t.aliases.length ? h("p", { class: "hint", text: "Tên gọi khác: " + t.aliases.join(", ") }) : null,
      t.note ? h("p", { text: t.note }) : null,
      h("section", null, h("h3", { text: `Link (${t.links.length})` }), h("ul", { class: "drawer-list" }, t.links.map((l) => h("li", null,
        h("div", { class: "drawer-item-head" }, watchLevelChip(l), " ", h("span", { class: "chip" }, l.level_label)),
        h("a", { href: l.url, target: "_blank", rel: "noopener noreferrer", class: "watch-url" }, l.url),
        l.reason && l.reason !== l.level_label ? h("p", { class: "hint", text: l.reason }) : null,
        h("div", { class: "cell-sub", text: snap(l.snapshot) }),
        admin && l.kind === "website" ? h("div", null, checkButton(l)) : null))), err),
      h("section", null, h("h3", { text: `Thay đổi (${t.events.length})` }), t.events.length
        ? h("ul", { class: "drawer-list" }, t.events.map((e) => watchEventItem(e, false)))
        : h("p", { class: "muted", text: "Chưa có. Lần đọc đầu chỉ làm mốc; từ lượt sau mới so sánh." })),
      t.prices.length ? h("section", null, h("h3", { text: `Giá đang niêm yết trên website (${t.prices.length})` }),
        h("div", { class: "table-scroll watch-prices" }, h("table", { class: "data" },
          h("thead", null, h("tr", null, h("th", { text: "Mục" }), h("th", { class: "num", text: "Giá" }))),
          h("tbody", null, t.prices.map((p) => h("tr", null, h("td", { text: p.key }), h("td", { class: "num nowrap", text: p.value }))))))) : null,
      t.posts.length ? h("section", null, h("h3", { text: "Bài đăng liên quan gần đây" }), h("ul", { class: "drawer-list" }, t.posts.map((p) => h("li", null,
        h("div", { class: "cell-sub" }, `${p.platform === "tiktok" ? "TikTok" : "Facebook"} · ${vnTime(p.time)}`),
        h("p", { text: p.text }), p.url ? h("a", { href: p.url, target: "_blank", rel: "noopener noreferrer" }, "Mở bài") : null)))) : null,
      h("section", null, h("h3", { text: "Tin trong kho nhắc tới" }), t.mentions.length
        ? h("ul", { class: "drawer-list" }, t.mentions.map((m) => h("li", null, h("button", { type: "button", class: "linkish", onclick: () => openStory(m.week, m.id) }, m.title),
          h("div", { class: "cell-sub", text: `Tuần ${vnDate(m.week)}${m.country ? " · " + countryLabel(m.country) : ""}` }))))
        : h("p", { class: "muted", text: "Chưa có tin nào nhắc tên hoặc tên miền website." })),
      admin ? h("div", { class: "drawer-actions" },
        h("button", { type: "button", class: "button primary", onclick: () => watchForm(t) }, "Sửa"),
        h("button", { type: "button", class: "button", onclick: async () => {
          try { await post("/api/watch", { action: "toggle", id: t.id, active: !t.active }); await refresh(); } catch (e) { err.textContent = e.message; }
        } }, t.active ? "Tạm dừng theo dõi" : "Theo dõi lại"),
        h("button", { type: "button", class: "button danger", onclick: async () => {
          if (!await confirmBox("Xoá đối tượng?", [h("p", null, "Xoá ", h("b", { text: t.name }), " cùng mọi link, bản chụp và lịch sử thay đổi."),
            h("p", { text: "Không khôi phục được." })], "Xoá")) return;
          try { await post("/api/watch", { action: "delete", id: t.id }); closeDrawer(); render(); } catch (e) { err.textContent = e.message; }
        } }, "Xoá")) : null,
      h("p", { class: "hint source", text: "Nguồn: data/watch.sqlite3" }),
    ].filter(Boolean));
    drawerBody.scrollTop = 0;
  }

  function watchForm(t, d = watchMeta) {
    const scopes = d?.scopes || Object.fromEntries((t?.scopes || []).map((c, i) => [c, t.scope_labels[i]]));
    const err = h("p", { class: "error", role: "alert" });
    const name = h("input", { type: "text", maxlength: 120, required: true, value: t?.name || "" });
    const aliases = h("input", { type: "text", maxlength: 400, value: (t?.aliases || []).join(", "), placeholder: "Tên viết tắt, tên tiếng Anh…" });
    const country = h("input", { type: "text", maxlength: 60, value: t?.country || "Việt Nam" });
    const note = h("textarea", { rows: 2, maxlength: 500 }, t?.note || "");
    const scopeBox = h("div", { class: "weekday-pick", role: "group", "aria-label": "Phạm vi" }, Object.entries(scopes).map(([code, name]) =>
      h("label", null, h("input", { type: "checkbox", value: code, checked: !t || t.scopes.includes(code) }), h("span", { text: name }))));
    const rows = h("div", { class: "watch-link-rows" });
    const addRow = (l = {}) => {
      const row = h("div", { class: "watch-link-row" },
        h("input", { type: "url", value: l.url || "", placeholder: "https://… (website, Facebook, TikTok…)", "aria-label": "Link", maxlength: 2048 }),
        h("button", { type: "button", class: "ghost icon-only", "aria-label": "Bỏ link này", onclick: () => row.remove() }, "×"));
      rows.append(row);
    };
    (t?.links?.length ? t.links : [{}]).forEach(addRow);
    const save = h("button", { type: "submit", class: "button primary" }, t ? "Lưu thay đổi" : "Thêm vào danh sách theo dõi");
    const form = h("form", { class: "watch-form", onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      const links = [...rows.children].map((r) => ({ url: r.querySelector("input").value.trim() })).filter((l) => l.url);
      save.disabled = true;
      try {
        const saved = await post("/api/watch", { action: "save", target: { id: t?.id, name: name.value, aliases: aliases.value, country: country.value,
          note: note.value, scopes: [...scopeBox.querySelectorAll("input:checked")].map((i) => i.value), links } });
        watchNotice = t ? `Đã lưu ${saved.name}.` : `Đã thêm ${saved.name}. Link website được kiểm ở lượt Lịch theo dõi kế tiếp, hoặc bấm Kiểm tra lại ngay.`;
        render();
        fillWatchDrawer(saved);
      } catch (x) { err.textContent = x.message; save.disabled = false; }
    } },
      h("label", { class: "field" }, "Tên", name),
      h("label", { class: "field" }, "Tên gọi khác (cách nhau bằng dấu phẩy)", aliases),
      h("label", { class: "field" }, "Quốc gia", country),
      h("div", { class: "field" }, h("span", { text: "Phạm vi" }), scopeBox),
      h("div", { class: "field" }, h("span", { text: "Link (website chính thức, trang Facebook, TikTok…; hệ thống tự nhận loại)" }), rows,
        h("button", { type: "button", class: "button", onclick: () => addRow() }, "+ Thêm link")),
      h("label", { class: "field" }, "Ghi chú", note),
      err, h("div", { class: "drawer-actions" }, save));
    openDrawer(t ? `Sửa: ${t.name}` : "Thêm vào danh sách theo dõi", form);
    name.focus();
  }

  /* ================= Block ================= */
  async function block() {
    const { entries } = await api("/api/blocklist");
    const status = h("p", { class: "hint", role: "status" });
    const error = h("p", { class: "error", role: "alert" });
    const list = h("div", { class: "block-list table-scroll" });
    const count = h("p");
    let busy = false;

    async function change(button, request, message, form) {
      if (busy) return;
      busy = button.disabled = true;
      status.textContent = "Đang lưu…";
      error.textContent = "";
      try {
        const result = await request();
        if (result.added || result.removed) showEntries(result.entries);
        if (form) form.reset();
        status.textContent = message(result);
      } catch (err) {
        status.textContent = "";
        error.textContent = err.message;
      } finally {
        busy = button.disabled = false;
      }
    }

    function showEntries(items) {
      count.textContent = `${num(items.length)} mục`;
      if (!items.length) {
        list.replaceChildren(h("div", { class: "empty", text: "Chưa có đường dẫn nào bị chặn." }));
        return;
      }
      list.replaceChildren(h("table", { class: "data" },
        h("thead", null, h("tr", null, h("th", { scope: "col", text: "Tên miền hoặc URL" }),
          h("th", { scope: "col" }, h("span", { class: "sr", text: "Thao tác" })))),
        h("tbody", null, items.map((url) => {
          const remove = h("button", { class: "button danger", type: "button", "aria-label": `Bỏ chặn ${url}` }, "Bỏ chặn");
          remove.addEventListener("click", () => change(remove, () => post("/api/blocklist", { action: "remove", url }),
            () => "Đã bỏ chặn đường dẫn."));
          return h("tr", null, h("th", { scope: "row", text: url }), h("td", { class: "num" }, remove));
        }))));
    }
    showEntries(entries);

    const add = h("button", { class: "button primary", type: "submit" }, "Thêm vào danh sách chặn");
    const manual = h("form", { class: "inline-form", onsubmit: (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      change(add, () => post("/api/blocklist", { action: "add", url: form.elements.url.value.trim() }),
        (result) => result.added ? "Đã thêm đường dẫn." : "Đường dẫn này đã có trong danh sách.", form);
    } }, h("input", { class: "block-input", type: "text", name: "url", placeholder: "example.com hoặc example.com/kenh",
      required: true, maxlength: 2048, "aria-label": "Tên miền hoặc URL cần chặn", "aria-describedby": "block-url-hint" }), add);

    const upload = h("button", { class: "button", type: "submit" }, "Nhập Excel");
    const excel = h("form", { class: "inline-form", onsubmit: (event) => {
      event.preventDefault();
      if (busy) return;
      const form = event.currentTarget;
      const file = form.elements.excel.files[0];
      if (!file || !/\.xlsx$/i.test(file.name) || file.size > 5 * 1024 * 1024) {
        status.textContent = "";
        error.textContent = "Hãy chọn một tệp Excel .xlsx, dung lượng tối đa 5 MB.";
        return;
      }
      change(upload, () => api("/api/blocklist/import", { method: "POST", headers: {
        "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      }, body: file }), (result) => `Đã thêm ${num(result.added)} mục. Trùng ${num(result.duplicates)}. Không hợp lệ ${num(result.invalid)}.`, form);
    } }, h("input", { class: "block-input", type: "file", name: "excel", accept: ".xlsx", required: true,
      "aria-label": "Tệp Excel chứa đường dẫn" }), upload);

    return [
      sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("block"),
        h("p", { class: "lede", text: "Chặn nguồn tin theo tên miền hoặc đường dẫn." })))),
      sheet(h("div", { class: "block-forms" },
        h("div", null, h("h2", { text: "Thêm từng đường dẫn" }),
          h("p", { class: "hint", id: "block-url-hint", text: "Tên miền chặn cả tên miền phụ. URL chặn trang và các đường dẫn bên dưới." }), manual),
        h("div", null, h("h2", { text: "Nhập từ Excel" }), excel)), status, error),
      sheet(h("div", { class: "section-head" }, h("h2", { text: "Danh sách chặn" }), count), list)
    ];
  }

  /* ================= Schedules ================= */
  const DEFAULT_TASKS = [["BC53 weekly cut-off", "Thu thập và chốt tuần"], ["BC53 weekly report", "Dựng và gửi báo cáo"]];
  async function schedules() {
    const d = await api("/api/schedules");
    const linux = d.scheduler === "systemd";
    const zone = linux ? { timeZone: "Asia/Ho_Chi_Minh" } : {};
    const scheduleTime = (stamp) => linux && stamp ? new Date(stamp).toLocaleString("vi-VN", {
      ...zone, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit"
    }) : vnTime(stamp);
    const defaults = DEFAULT_TASKS.flatMap(([name, label]) => {
      const task = d.tasks.find((t) => t.name === name && t.schedule);
      return task ? [{ ...task, label }] : [];
    });
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("schedules"),
      h("p", { class: "lede", text: `Lịch tự động thu thập và gửi hàng tuần, đọc lúc ${vnTime(d.read_at)}.` })),
      h("div", { class: "head-tools" }, me && me.can_edit_schedules && d.scheduler !== "systemd" ? h("button", { type: "button", class: "button primary",
        disabled: !defaults.length, onclick: () => scheduleForm(defaults) }, "Đổi lịch") : null,
        blocked("runs") ? null : link("runs", {}, h("span", { class: "button" }, "Chạy thủ công →")))));
    if (d.error) return [head, sheet(h("p", { class: "error", text: d.error }))];
    if (d.notice) return [head, sheet(h("p", { class: "hint", text: d.notice }))];
    const events = [];
    const horizon = Date.now() + 15 * 86400000;
    for (const t of d.tasks) {
      if (!t.next) continue;
      if (t.slots?.length) {
        const local = new Date(Date.now() + 7 * 3600000);
        local.setUTCHours(0, 0, 0, 0);
        for (let offset = 0; offset <= 15; offset++) {
          const day = WEEKDAYS[(local.getUTCDay() + 6) % 7][0];
          for (const slot of t.slots) {
            if (!slot.days.includes(day)) continue;
            const [hour, minute] = slot.time.split(":").map(Number);
            const at = new Date(local.getTime() + ((hour - 7) * 60 + minute) * 60000);
            if (at >= new Date(t.next) && at.getTime() <= horizon) events.push({ at, t });
          }
          local.setUTCDate(local.getUTCDate() + 1);
        }
        continue;
      }
      let at = new Date(t.next);
      const days = t.schedule?.days || [];
      while (at.getTime() <= horizon) {
        if (!days.length || days.includes(WEEKDAYS[(at.getDay() + 6) % 7][0])) events.push({ at: new Date(at), t });
        if (t.kind !== "weekly") break;
        at.setDate(at.getDate() + (days.length ? 1 : 7));
      }
    }
    events.sort((a, b) => a.at - b.at);
    const scheduleNote = (task) => {
      if (task.slots?.length) {
        const slots = task.slots.map((slot) =>
          WEEKDAYS.filter(([day]) => slot.days.includes(day)).map(([, label]) => label).join(", ") + " · " + slot.time);
        return [slots.join(" / "), task.note].filter(Boolean).join(" · ");
      }
      const note = (task.note || "").replace(/\s*\([^()]*\.ps1\)/gi, "").trim();
      return [note, task.week ? "Tuần " + vnDate(task.week) : ""].filter(Boolean).join(" · ");
    };
    const timeline = sheet(h("div", { class: "section-head" }, h("h2", { text: "15 ngày tới" }), h("p", { text: "Tính từ lần chạy kế tiếp và chu kỳ hằng tuần" })),
      events.length ? h("ol", { class: "timeline" }, events.map((e) => h("li", null,
        h("time", { datetime: e.at.toISOString(), text: e.at.toLocaleString("vi-VN", { ...zone, weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) }),
        h("span", { class: `node ${e.t.kind === "once" ? "once" : ""}` }),
        h("div", null, h("b", { text: e.t.label || e.t.name }), h("div", { class: "hint", text: `${[scheduleNote(e.t), relTime(e.at.toISOString())].filter(Boolean).join(" · ")}` }))))) :
        h("div", { class: "empty" }, h("b", { text: "Không có lần chạy nào trong 15 ngày" }),
          d.scheduler === "systemd" ? "Kiểm tra trạng thái lịch trên Lightsail." : "Kiểm tra tác vụ trong Task Scheduler."));
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Lịch đã đăng ký" })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Lịch", "Lần kế tiếp", "Lần trước"].map((text) => h("th", { scope: "col", text })))),
        h("tbody", null, d.tasks.map((t) => {
          const label = (t.label || t.name).replace(/^MediReport (.)/, (_, first) => first.toLocaleUpperCase("vi-VN"));
          const note = [!linux && (t.kind === "weekly" ? "Hằng tuần" : t.kind === "once" ? "Một lần" : ""), scheduleNote(t)].filter(Boolean).join(" · ");
          const result = t.result_vi === "Chưa ghi nhận lượt chạy" ? "Chưa chạy" : t.result_vi;
          return h("tr", null,
            h("td", null, h("div", { class: "cell-title", text: label }), note ? h("div", { class: "cell-sub", text: note }) : null),
            h("td", null, t.next ? scheduleTime(t.next)
              : /^disabled$/i.test(t.state || "") ? h("span", { class: "chip" }, "Đang tắt") : "—"),
            h("td", null, h("span", { class: `chip ${t.result === 0 ? "good" : t.result === 267011 || t.result === 267009 ? "" : "bad"}` }, result),
              t.last ? h("div", { class: "cell-sub", text: scheduleTime(t.last) }) : null));
        })))));
    table.style.alignSelf = "start";
    return [head, h("div", { class: "grid-2" }, evidence(timeline), table)];
  }

  const WEEKDAYS = [["Monday", "T2"], ["Tuesday", "T3"], ["Wednesday", "T4"], ["Thursday", "T5"], ["Friday", "T6"], ["Saturday", "T7"], ["Sunday", "CN"]];
  async function scheduleForm(tasks) {
    let [task] = tasks;
    const pad = (n) => String(n).padStart(2, "0");
    const ymd = (x) => `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;
    const today = ymd(new Date());
    let kind;
    const time = h("input", { type: "time", required: true });
    const day = h("input", { type: "date", min: today });
    const days = h("div", { class: "weekday-pick", role: "group", "aria-label": "Ngày trong tuần" }, WEEKDAYS.map(([v, l]) =>
      h("label", null, h("input", { type: "checkbox", value: v }), h("span", { text: l }))));
    const weeklyRow = h("div", { class: "field" }, h("span", { text: "Ngày chạy mỗi tuần" }), days);
    const onceRow = h("label", { class: "field" }, "Ngày chạy", day);
    const kindSeg = h("div", { class: "segmented seg-sm", role: "group", "aria-label": "Loại lịch" }, [["weekly", "Hằng tuần"], ["once", "Một lần"]].map(([v, l]) =>
      h("button", { type: "button", "data-kind": v, onclick: () => setKind(v) }, l)));
    function setKind(value) {
      kind = value;
      weeklyRow.hidden = kind !== "weekly";
      onceRow.hidden = kind !== "once";
      for (const button of kindSeg.children) button.setAttribute("aria-pressed", String(button.dataset.kind === kind));
    }
    const err = h("p", { class: "error", role: "alert" });
    const next = h("p", { class: "hint" });
    function loadTask(selected) {
      task = selected;
      const current = task.schedule;
      setKind(task.kind);
      time.value = current.time;
      day.value = task.kind === "once" && current.date >= today ? current.date : ymd(new Date(Date.now() + 86400000));
      for (const input of days.querySelectorAll("input")) input.checked = current.days.includes(input.value);
      next.textContent = task.next ? `Lần kế tiếp: ${vnTime(task.next)}` : "";
      err.textContent = "";
    }
    loadTask(task);
    const picker = tasks.length > 1 ? h("label", { class: "field" }, "Lịch mặc định", h("select", {
      onchange: (e) => loadTask(tasks[e.target.selectedIndex]),
    }, tasks.map((t) => h("option", { value: t.name, text: t.label })))) : h("p", { text: task.label || task.name });
    const body = [
      picker, next,
      h("div", { class: "field" }, h("span", { text: "Loại lịch" }), kindSeg), weeklyRow, onceRow,
      h("label", { class: "field" }, "Giờ chạy", time), err];
    for (;;) {
      const ok = await confirmBox("Đổi lịch chạy", body, "Lưu lịch");
      if (!ok) return;
      const payload = { action: "edit", name: task.name, kind, time: time.value };
      if (kind === "weekly") payload.days = [...days.querySelectorAll("input:checked")].map((x) => x.value); else payload.date = day.value;
      try { await post("/api/schedules/change", payload); render(); return; } catch (e) { err.textContent = e.message; }
    }
  }

  /* ================= Manual runs ================= */
  async function runs(params, token) {
    const [info, jobs] = await Promise.all([periods(), api("/api/jobs")]);
    const official = info.weeks.filter((w) => w.kind === "official").map((w) => w.monday);
    const pad = (n) => String(n).padStart(2, "0");
    const ymd = (x) => `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;
    const today = new Date();
    const lm = ymd(new Date(today.getFullYear(), today.getMonth(), today.getDate() - ((today.getDay() + 6) % 7) - 7));
    const buildWeeks = [...new Set([lm, ...official])].sort().reverse();
    const custom = jobs.custom || [];
    const err = h("p", { class: "error", role: "alert" });
    const kinds = [
      ["build", "Dựng báo cáo", "Sàng lọc, xếp hạng và viết Excel/email từ dữ liệu đã có trong kho. Theo tuần: dùng dữ liệu đã chốt của tuần. Theo khoảng ngày: cắt kho theo đúng các ngày đã chọn."],
      ["collect", "Thu thập rồi dựng báo cáo", "Thu thập mọi tuyến trước, rồi dựng báo cáo. Khoảng 30–60 phút, tốn khoảng 1,2 USD Apify. Nguồn chủ yếu trả bài mới, nên khoảng ngày cũ dựa vào dữ liệu đã có."],
      ["send", "Gửi email báo cáo", "Gửi báo cáo đã dựng cho người nhận đang bật. Người đã nhận kỳ này được bỏ qua, trừ khi chọn gửi lại."],
    ];
    let scope = "week";
    const weekSel = h("select", { name: "week", "aria-label": "Tuần" });
    const fromIn = h("input", { type: "date", "aria-label": "Từ ngày", max: ymd(today), value: ymd(new Date(today.getTime() - 7 * 86400000)) });
    const toIn = h("input", { type: "date", "aria-label": "Đến ngày", max: ymd(today), value: ymd(today) });
    const customSel = h("select", { "aria-label": "Báo cáo theo kỳ đã dựng" });
    const resend = h("input", { type: "checkbox" });
    const kindNow = () => new FormData(form).get("kind");
    const weekRow = h("label", { class: "field" }, "Tuần (thứ Hai đến Chủ nhật)", weekSel);
    const rangeRow = h("div", { class: "field range-pick" }, h("span", { text: `Khoảng ngày (tối đa 31 ngày)` }),
      h("div", { class: "range-inputs" }, h("label", null, "Từ", fromIn), h("label", null, "đến", toIn)));
    const customRow = h("label", { class: "field" }, "Báo cáo theo kỳ đã dựng", customSel);
    const resendRow = h("label", { class: "check-row" }, resend, h("span", null, h("b", { text: "Gửi lại" }), " cho cả người đã nhận kỳ này (họ sẽ có thêm một email)"));
    const scopeSeg = h("div", { class: "segmented seg-sm", role: "group", "aria-label": "Khoảng thời gian" }, [["week", "Theo tuần"], ["range", "Theo khoảng ngày"]].map(([v, l]) =>
      h("button", { type: "button", "aria-pressed": String(scope === v), onclick: (e) => {
        scope = v; [...e.currentTarget.parentNode.children].forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget))); sync();
      } }, l)));
    function sync() {
      const kind = kindNow();
      weekSel.replaceChildren(...(kind === "send" ? official : buildWeeks).map((w) => h("option", { value: w }, `${vnDate(w)} – ${vnDate(ymd(new Date(new Date(w).getTime() + 6 * 86400000)))}`)));
      customSel.replaceChildren(...(custom.length ? custom.map((c) => h("option", { value: `${c.start}_${c.end}` }, `${vnDate(c.start)} – ${vnDate(c.end)} · ${num(c.in_file)} tin`))
        : [h("option", { value: "" }, "Chưa có báo cáo theo kỳ nào")]));
      weekRow.hidden = scope !== "week";
      rangeRow.hidden = scope !== "range" || kind === "send";
      customRow.hidden = scope !== "range" || kind !== "send";
      resendRow.hidden = kind !== "send";
    }
    const running = jobs.running;
    const form = h("form", { class: "run-form", onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = "";
      const kind = kindNow();
      const payload = { kind };
      if (scope === "week") payload.week = weekSel.value;
      else if (kind === "send") {
        if (!customSel.value) { err.textContent = "Chưa có báo cáo theo kỳ. Chạy \"Dựng báo cáo\" theo khoảng ngày trước."; return; }
        [payload.from, payload.through] = customSel.value.split("_");
      } else {
        if (!fromIn.value || !toIn.value) { err.textContent = "Chọn đủ ngày bắt đầu và ngày kết thúc."; return; }
        Object.assign(payload, { from: fromIn.value, through: toIn.value });
      }
      if (kind === "send") {
        const q = payload.week ? `week=${payload.week}` : `from=${payload.from}&through=${payload.through}`;
        let pv;
        try { pv = await api(`/api/send-preview?${q}`); } catch (x) { err.textContent = x.message; return; }
        const enabled = pv.recipients.map((r) => r.email);
        if (!enabled.length) { err.textContent = "Chưa bật người nhận nào. Bật trong mục Kho tài khoản trước."; return; }
        const again = resend.checked;
        const fresh = pv.recipients.filter((r) => again || !r.already);
        const skipped = pv.recipients.filter((r) => !again && r.already);
        if (!fresh.length) { err.textContent = `Cả ${enabled.length} địa chỉ đã nhận báo cáo kỳ này. Muốn gửi thêm một lần, đánh dấu "Gửi lại".`; return; }
        const label = `${vnDate(pv.start)} – ${vnDate(pv.end)}`;
        const ok = await confirmBox(again ? `Gửi lại báo cáo ${label}?` : `Gửi báo cáo ${label}?`, [
          h("p", null, `Email kèm Excel ${num(pv.in_file)} tin sẽ gửi tới ${fresh.length} địa chỉ:`),
          h("ul", null, fresh.map((r) => h("li", null, r.email, r.already ? h("span", { class: "chip warn", style: { marginLeft: "6px" } }, "đã nhận, gửi lại") : null))),
          skipped.length ? h("p", { class: "hint" }, `Bỏ qua ${skipped.length} địa chỉ đã nhận kỳ này: ${skipped.map((r) => r.email).join(", ")}.`) : null,
          h("p", { class: "hint", text: again ? "Bạn có chắc chắn muốn gửi lại? Người đã nhận sẽ có thêm một email; không thể thu hồi sau khi gửi." : "Không thể thu hồi email sau khi gửi." })].filter(Boolean),
          again ? `Gửi lại cho ${fresh.length} người` : `Gửi cho ${fresh.length} người`);
        if (!ok) return;
        Object.assign(payload, { confirm: true, recipients: enabled, resend: again });
      }
      try { await post("/api/jobs", payload); render(); } catch (x) { err.textContent = x.message; }
    } },
    h("fieldset", { class: "choice-list", style: { border: 0, padding: 0, margin: 0 } }, h("legend", { class: "sr", text: "Tác vụ" }),
      kinds.map(([k, l, note], i) => h("label", { class: "choice" }, h("input", { type: "radio", name: "kind", value: k, checked: i === 0, onchange: sync }), h("div", null, h("b", { text: l }), h("span", { text: note }))))),
    h("div", { class: "field" }, h("span", { text: "Khoảng thời gian" }), scopeSeg), weekRow, rangeRow, customRow, resendRow,
    h("div", null, h("button", { class: "button primary", type: "submit", disabled: !!running }, icon("runs"), running ? "Đang có tác vụ chạy" : "Chạy"), err));
    sync();
    /* A send job prints its result as one JSON line with every address (UX review 08/12/2026): show counts instead. */
    const readableLog = (tail) => (tail || "").split("\n").map((line) => {
      if (!line.trim().startsWith("{")) return line;
      try {
        const r = JSON.parse(line);
        if (!r || !("sent" in r || "sent_now" in r || "skipped" in r)) return line;
        const failed = Object.values(r.sent || {}).filter((v) => v !== "sent").length;
        return `Kết quả gửi: ${(r.sent_now || []).length} thư mới · ${(r.skipped || []).length} bỏ qua` + (failed ? ` · ${failed} lỗi` : "");
      } catch { return line; }
    }).join("\n");
    const periodText = (j) => (j.scope === "range" ? `${vnDate(j.start)} – ${vnDate(j.end)}` : `Tuần ${vnDate(j.week)}`);
    const current = jobs.running || jobs.jobs[0];
    const statusChip = (j) => j.finished == null ? h("span", { class: "chip accent" }, h("span", { class: "dot" }), "Đang chạy") : j.exit === 0 ? h("span", { class: "chip good" }, "Xong") : h("span", { class: "chip bad" }, `Lỗi (mã ${j.exit})`);
    const live = current ? sheet(h("div", { class: "section-head" }, h("h2", { text: current.finished == null ? "Đang chạy" : "Tác vụ gần nhất" })),
      h("div", { class: "status-line" }, statusChip(current), h("b", { text: current.label }), h("span", { class: "muted", text: `${periodText(current)} · bắt đầu ${vnTime(current.started)}${current.finished ? " · xong " + vnTime(current.finished) : ""}` })),
      h("pre", { class: "logbox", id: "logbox", text: readableLog(jobs.tail) || "(chưa có dòng log nào)" })) : null;
    if (running) {
      pollTimer = setInterval(async () => {
        if (token !== renderToken) return clearInterval(pollTimer);
        try {
          const j = await api("/api/jobs");
          const box = document.getElementById("logbox");
          if (box) { box.textContent = readableLog(j.tail); box.scrollTop = box.scrollHeight; }
          if (!j.running) { clearInterval(pollTimer); periodsCache = null; cache.clear(); render(); }
        } catch { /* keep polling */ }
      }, 3000);
    }
    const done = sheet(h("div", { class: "section-head" }, h("h2", { text: "Đã chạy thủ công" })),
      jobs.jobs.length ? h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Tác vụ", "Kỳ", "Bắt đầu", "Kết quả"].map((t) => h("th", { text: t })))),
        h("tbody", null, jobs.jobs.map((j) => h("tr", null, h("td", null, j.label, j.recipients ? h("div", { class: "cell-sub", text: `${j.recipients.length} người nhận đang bật` }) : null),
          h("td", { class: "nowrap", text: periodText(j) }), h("td", { text: vnTime(j.started) }), h("td", null, statusChip(j))))))) :
        h("div", { class: "empty" }, h("b", { text: "Chưa chạy thủ công lần nào" }), "Xem các lượt chạy theo lịch trong mục Lịch sử chạy."));
    return [sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("runs"), h("p", { class: "lede", text: "Chạy một bước của quy trình ngay, ngoài lịch. Mỗi lúc chỉ chạy một tác vụ." })))),
      h("div", { class: "grid-2" }, sheet(form), live || sheet(h("div", { class: "empty" }, h("b", { text: "Chưa có tác vụ nào" }), "Chọn tác vụ bên trái rồi bấm Chạy."))), done];
  }


  function confirmBox(title, body, okLabel) {
    const dlg = document.getElementById("confirm");
    document.getElementById("confirm-title").textContent = title;
    document.getElementById("confirm-body").replaceChildren(...body);
    const ok = document.getElementById("confirm-ok");
    ok.textContent = okLabel || "Đồng ý";
    // Deletes get the red button, and focus starts on "Hủy" so Enter never deletes by accident.
    const destructive = /^Xo[áa]/.test(okLabel || "");
    ok.classList.toggle("destructive", destructive);
    dlg.returnValue = "";
    dlg.showModal();
    if (destructive) dlg.querySelector('button[value="cancel"]').focus();
    return new Promise((resolve) => dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true }));
  }

  /* ================= Pipeline ================= */
  const ALT_STATUS = { current: ["good", "Đang dùng"], shadow: ["accent", "Chạy song song"], tested: ["", "Đã thử"], dropped: ["bad", "Đã bỏ"], optional: ["", "Tùy chọn"] };
  async function pipelinePage(params) {
    const query = params.week ? "?week=" + encodeURIComponent(params.week) : "";
    const d = await api("/api/pipeline" + query);
    if (!d.week) return [sheet(pageHeading("pipeline"), h("p", { class: "lede", text: "Chưa có kỳ báo cáo." }))];
    const sm = d.summary;
    const jump = (key) => (e) => { e.preventDefault(); document.getElementById(`stage-${key}`).scrollIntoView({ behavior: "smooth", block: "start" }); };
    const flow = h("ol", { class: "flow" }, d.stages.map((s, i) => {
      const cost = sm.cost.stages?.[s.key];
      return h("li", null, h("a", { href: `#stage-${s.key}`, class: "flow-step", onclick: jump(s.key) },
        h("span", { class: "flow-no", text: String(i + 1) }),
        h("span", null, h("span", { class: "flow-name", text: s.name }),
          h("span", { class: "flow-time tabular", text: d.timing?.stages[s.key] || "Chưa có số đo riêng" }),
          cost ? h("span", { class: "flow-time tabular", text: `${cost.label} · ${cost.value}` }) : null)));
    }));
    const weekPicker = h("select", { "aria-label": "Chọn tuần báo cáo", onchange: (e) => go("pipeline", { week: e.target.value === d.weeks[0] ? null : e.target.value }) },
      d.weeks.map((week) => h("option", { value: week, selected: week === d.week }, "Tuần " + vnDate(week))));
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("pipeline"),
      h("p", { class: "lede" }, `Tám khâu từ thu thập đến gửi email. Kỳ báo cáo từ ${vnDate(d.week)}.`,
        d.analysis ? analysisChip(true) : null)), h("div", { class: "head-tools" }, weekPicker)), flow,
      d.analysis ? h("p", { class: "hint flow-note", text: "Số liệu xử lý dùng bản phân tích. Lượt thu và lịch sử gửi lấy từ bản đã phát hành." })
        : d.timing ? h("p", { class: "hint flow-note", text: "Thời lượng từng khâu lấy từ bản báo cáo và nhật ký của kỳ đang xem." }) : null);
    const stages = d.stages.map((s, i) => {
      const card = s.card;
      const cost = s.key === "collect" ? null : sm.cost.stages?.[s.key];
      const results = h("dl", { class: "stage-results" }, card.results.map(([label, value]) =>
        h("div", null, h("dt", { text: label }), h("dd", { class: "tabular", text: value }))),
        cost ? h("div", null, h("dt", { text: cost.label }), h("dd", { class: "tabular", text: cost.value }),
          h("small", { class: "hint", text: cost.source })) : null);
      const compare = h("div", { class: "table-scroll" }, h("table", { class: "data", "aria-label": `So sánh cách làm ở khâu ${s.name}` },
        h("thead", null, h("tr", null, ["Cách", "Trạng thái", "Kết quả đo", "Chi phí"].map((title) => h("th", { scope: "col", text: title })))),
        h("tbody", null, card.comparison.map(([name, status, metric, cost]) => h("tr", { class: status === "current" ? "is-current" : null },
          h("th", { scope: "row", text: name }),
          h("td", null, h("span", { class: `chip ${ALT_STATUS[status][0]}` }, ALT_STATUS[status][1])),
          h("td", { text: metric }),
          h("td", { class: "cell-sub", text: cost ?? "Chưa đo riêng" }))))));
      return sheet(h("div", { class: "stage", id: `stage-${s.key}` },
        h("div", { class: "section-head" },
          h("h2", null, h("span", { class: "stage-no", text: String(i + 1) }), s.name)),
        h("div", { class: "stage-grid" },
          h("div", null, h("h3", { text: "Đang dùng" }), h("p", { class: "stage-method", text: card.method }),
            h("h3", { text: "Input", style: { marginTop: "14px" } }), h("p", { class: "stage-method", text: card.input }),
            h("h3", { text: "Output", style: { marginTop: "14px" } }), h("p", { class: "stage-method", text: card.output })),
          h("div", null, h("h3", { text: "Kết quả" }), results,
            h("p", { class: "hint source" }, "Nguồn kết quả ", evidenceButton(s.name, s.result_source)))),
        h("h3", { text: "So sánh các cách", style: { marginTop: "16px" } }),
        card.scope ? h("p", { class: "hint", text: card.scope }) : null, compare));
    });
    const kv = (rows) => h("dl", { class: "sum-rows" }, rows.map(([k, v, src]) => h("div", null, h("dt", { text: k }), h("dd", { class: "tabular", text: v }), h("small", { text: `Nguồn: ${src}` }))));
    const funnelBox = h("div");
    requestAnimationFrame(() => Charts.bars(funnelBox, { items: sm.effect.funnel, colorIndex: 0, unit: "bài", summary: "Phễu từ bản chốt đến tin trong Excel", source: "Nguồn: bản chốt và manifest.json" }));
    const summary = sheet(h("div", { class: "section-head" }, h("h2", { text: "Tổng kết toàn pipeline" }), h("p", { text: `Tuần ${vnDate(sm.week)}` })),
      h("div", { class: "grid-3" },
        h("div", null, h("h3", { text: "Chi phí" }), kv(sm.cost.rows), h("p", { class: "hint", text: sm.cost.note })),
        h("div", null, h("h3", { text: "Tốc độ" }), kv(sm.speed.rows), h("p", { class: "hint", text: sm.speed.note })),
        h("div", null, h("h3", { text: "Hiệu quả" }), funnelBox, kv(sm.effect.rows), h("p", { class: "hint", text: sm.effect.note }))));
    return [head, summary, ...stages];
  }

  /* ================= Run history ================= */
  async function history(params) {
    const query = new URLSearchParams();
    for (const key of ["week", "scope", "started"]) {
      if (params[key]) query.set(key, params[key]);
    }
    const all = await api(query.size ? `/api/runs?${query}` : "/api/runs");
    const { week: sel, weeks: weekList, costs: costWeeks } = all;
    const d = sel ? { runs: all.runs.filter((r) => r.report_week === sel), profile: all.profile } : all;
    const weekly = d.runs.filter((r) => !r.targeted && (r.kind === "weekly" || r.kind === "collection") && r.minutes != null);
    const collectionRuns = d.runs.filter((r) => r.finished && r.steps.collect != null);
    const full = collectionRuns.filter((r) => !r.targeted);
    const latestCost = sel ? costWeeks.find((c) => c.monday === sel) : costWeeks.at(-1);
    const total = costWeeks.reduce((a, c) => a + c.jev + c.luna, 0);
    const counted = d.runs.filter((r) => r.added != null);
    const added = counted.reduce((a, r) => a + r.added, 0);
    const lastCollect = all.runs.find((r) => r.added != null);
    const picker = h("div", { class: "head-tools" },
      h("div", { class: "segmented", role: "group", "aria-label": "Phạm vi thời gian" },
        h("button", { type: "button", "aria-pressed": String(!sel), onclick: () => go("history", { scope: "all" }) }, "Tất cả"),
        h("button", { type: "button", "aria-pressed": String(!!sel), disabled: !weekList.length, onclick: () => go("history") }, "Theo kỳ")),
      sel ? h("select", { "aria-label": "Chọn kỳ báo cáo", onchange: (e) => go("history", { week: e.target.value }) },
        weekList.map((w) => h("option", { value: w, selected: w === sel }, `Kỳ từ ${vnDate(w)} (${num(all.runs.filter((r) => r.report_week === w).length)} lượt)`))) : null);
    const head = sheet(h("div", { class: "page-head" }, h("div", null, pageHeading("history"),
      h("p", { class: "lede", text: sel ? `Kỳ báo cáo từ ${vnDate(sel)} · ${num(d.runs.length)} lượt chạy.`
        : "Lượt chạy theo lịch và chạy tay, cùng chi phí mô hình theo kỳ báo cáo." })), picker),
      h("div", { class: "kpis", style: { marginTop: "20px" } }, [
        [sel ? "Lượt thu thập đầy đủ của kỳ" : "Lượt thu thập đầy đủ gần nhất", full[0] ? `${num(full[0].collection_minutes)} phút` : "—"],
        sel ? ["Tin thêm vào kho trong các lượt của kỳ", counted.length ? num(added) : "—"]
          : ["Tin thu được lượt gần nhất", lastCollect ? num(lastCollect.added) : "—"],
        [sel ? "Chi phí mô hình của bản hiện tại" : "Chi phí mô hình của kỳ mới nhất", latestCost ? `${usd.format(latestCost.jev + latestCost.luna)} USD` : "—"],
        [sel ? "Tổng lượt chạy của kỳ" : "Tổng chi phí các bản hiện tại", sel ? num(d.runs.length) : `${usd.format(total)} USD`],
      ].map(([l, v]) => h("div", { class: "kpi" }, h("div", { class: "kpi-label", text: l }), h("div", { class: "kpi-value tabular", text: v })))));
    const dur = chartCard("Thời gian mỗi lượt chạy tuần", "", (box) => {
      const rows = weekly.slice(0, 16).reverse();
      Charts.columns(box, { labels: rows.map((r) => `${shortWeek(r.started.slice(0, 10))} ${r.started.slice(11, 16)}`), series: [{ name: "Phút", values: rows.map((r) => r.minutes) }],
        source: "Nguồn: nhật ký chạy tuần và thu thập", summary: "Số phút mỗi lượt chạy", format: (v) => nf.format(Math.round(v)) });
    });
    // The cost chart keeps every week for context and shades the chosen one; a click picks that week.
    const cost = chartCard("Chi phí mô hình theo kỳ (USD)", "Chi phí Jev và Luna của bản báo cáo hiện tại mỗi kỳ.", (box) =>
      Charts.line(box, { labels: costWeeks.map((c) => c.monday), tickLabels: costWeeks.map((c) => shortWeek(c.monday)),
        series: [{ name: "Jev", values: costWeeks.map((c) => c.jev) }, { name: "Luna", values: costWeeks.map((c) => c.luna) }],
        highlight: sel ? [costWeeks.findIndex((c) => c.monday === sel)].filter((i) => i >= 0) : [],
        onPick: (i) => go("history", { week: costWeeks[i].monday }),
        breaks: trendBreaks(costWeeks.map((c) => c.monday)), source: "Nguồn: manifest.json → cost_usd", summary: "Chi phí mô hình theo kỳ báo cáo", format: (v) => usd.format(v) }));
    const stepChip = (k, v) => h("span", { class: `chip ${v === 0 ? "good" : k === "collect" ? "warn" : "bad"}`, style: { marginRight: "4px" }, title: k === "collect" && v ? "Có tuyến lỗi; phần sau vẫn chạy" : null }, `${k} ${v}`);
    const table = sheet(h("div", { class: "section-head" }, h("h2", { text: "Các lượt chạy" }), h("p", { text: "exit 0 là thành công; collect 1 nghĩa là có tuyến lỗi nhưng lượt vẫn chạy tiếp" })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Bắt đầu", "Cửa sổ dữ liệu", "Thời gian", "Tin thu được", "Các bước", "Log"].map((t, i) => h("th", { class: i === 2 || i === 3 ? "num" : null, text: t })))),
        h("tbody", null, (d.runs.length ? d.runs.slice(0, sel ? 200 : 40) : []).map((r) => h("tr", null, h("td", { text: vnTime(r.started) }), h("td", { text: r.window || "—" }),
          h("td", { class: "num", text: r.minutes != null ? `${num(r.minutes)} phút` : "chưa xong" }),
          h("td", { class: "num" }, r.added != null ? [h("b", { text: num(r.added) }), h("div", { class: "cell-sub", text: `tìm thấy ${num(r.found)} · ${num(r.routes)} tuyến` })] : "—"),
          h("td", null, Object.entries(r.steps).map(([k, v]) => stepChip(k, v))), h("td", { text: r.log })))))));
    const prof = d.profile;
    const platforms = prof ? evidence(sheet(h("div", { class: "section-head" }, h("h2", { text: "Thời gian thu thập theo nền tảng" }),
      h("p", { text: `${prof.run.targeted ? "Lượt chạy lại" : "Lượt thu đầy đủ"} · ${vnTime(prof.run.started)} · ${num(prof.run.collection_minutes)} phút, ${num(prof.route_minutes)} phút-tuyến` })),
      h("div", { class: "table-scroll" }, h("table", { class: "data" },
        h("thead", null, h("tr", null, ["Nền tảng", "Phút-tuyến", "Tỷ trọng", "Tuyến", "Bài", "Tuyến lỗi", "Lý do lỗi"].map((t, i) => h("th", { class: i >= 1 && i <= 5 ? "num" : null, text: t })))),
        h("tbody", null, prof.platforms.slice(0, 15).map((p) => h("tr", null, h("th", { text: p.name }),
          h("td", { class: "num", text: nf.format(p.minutes) }), h("td", { class: "num", text: `${p.share}%` }), h("td", { class: "num", text: num(p.routes) }),
          h("td", { class: "num", text: num(p.found) }), h("td", { class: "num" }, p.errors ? h("span", { class: "chip bad" }, num(p.errors)) : "0"),
          h("td", { text: Object.entries(p.kinds).map(([k, v]) => `${k} (${v})`).join(", ") || "—" })))))),
      h("p", { class: "hint source", style: { marginTop: "10px" }, text: "Nguồn: data/collection.sqlite3 → runs (duration_ms, status, detail) trong khoảng START–DONE của lượt" }))) : null;
    const routeRows = prof?.platforms.filter((p) => p.segments?.length) || [];
    const elapsed = (seconds) => {
      const whole = Math.round(seconds);
      return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
    };
    const timelineRow = (p) => h("details", { class: "run-timeline-row" },
      h("summary", { class: "run-timeline-line" },
        h("span", { class: "run-timeline-label" }, h("strong", { text: p.name }),
          h("small", { text: ` · ${num(Object.values(p.groups).reduce((a, b) => a + b, 0))} tuyến` })),
        h("span", { class: "run-timeline-track", "aria-hidden": "true" },
          p.segments.map(([start, end]) => h("span", { class: "run-timeline-bar",
            title: `${p.name} · ${elapsed(start)}–${elapsed(end)}`,
            style: { left: `${100 * start / prof.timeline_seconds}%`, width: `${100 * (end - start) / prof.timeline_seconds}%` } })))),
      h("div", { class: "run-timeline-detail" },
        h("p", { text: `Nhóm chạy lần lượt · ${Object.entries(p.groups).map(([g, n]) => `${g} (${num(n)} tuyến)`).join(", ")}` }),
        h("p", { class: "tabular", text: `Khoảng ghi nhận · ${p.segments.map(([a, b]) => `${elapsed(a)}–${elapsed(b)}`).join(", ")}` })));
    const runPicker = collectionRuns.length > 1 ? h("select", { "aria-label": "Chọn lượt thu thập", onchange: (e) =>
      go("history", { ...(sel ? { week: sel } : { scope: "all" }), started: e.target.value }) },
    collectionRuns.map((r) => h("option", { value: r.started, selected: r.started === prof?.run.started },
      `${vnTime(r.started)} · ${r.targeted ? "Chạy lại các tuyến" : "Thu thập đầy đủ"}`))) : null;
    const timeline = !prof && !collectionRuns.length ? null : sheet(
      h("div", { class: "section-head" }, h("h2", { text: "Diễn biến lượt thu thập" }),
        runPicker || h("p", { text: vnTime(prof?.run.started) })),
      !routeRows.length ? h("p", { class: "hint", text: "Chưa có thời gian theo tuyến cho lượt này." }) : [
      h("p", { class: "hint", text: "Đoạn chồng nhau cho thấy các nền tảng được ghi nhận cùng lúc. Bấm vào hàng để xem nhóm tuyến chạy lần lượt." }),
      h("div", { class: "run-timeline-line run-timeline-scale" },
        h("span", { text: "Nền tảng" }),
        h("div", { class: "run-timeline-ticks tabular", "aria-label": "Phút và giây từ đầu lượt" },
          [0, .25, .5, .75, 1].map((fraction) => h("span", { text: elapsed(prof.timeline_seconds * fraction) })))),
      routeRows.slice(0, 6).map(timelineRow),
      routeRows.length > 6 ? h("details", { class: "run-timeline-more", ontoggle: (event) => {
        const details = event.currentTarget;
        details.firstElementChild.textContent = details.open ? "Thu gọn" : `Xem thêm ${num(routeRows.length - 6)} nền tảng`;
      } },
        h("summary", { text: `Xem thêm ${num(routeRows.length - 6)} nền tảng` }),
        routeRows.slice(6).map(timelineRow),
        h("button", { type: "button", class: "ghost run-timeline-collapse", text: "Thu gọn", onclick: (event) => {
          const details = event.currentTarget.parentElement;
          details.open = false;
          details.firstElementChild.focus();
        } })) : null,
      h("p", { class: "hint source", text: "Trục phút:giây từ đầu lượt đến tuyến cuối ghi kết quả. Nhật ký tuyến có thể gồm thời gian chờ ghi kho." })]);
    const empty = sel && !d.runs.length ? sheet(h("div", { class: "empty" }, h("b", { text: "Chưa có nhật ký lượt chạy cho kỳ này" }), "Chọn kỳ khác hoặc xem Tất cả.")) : null;
    return [head, timeline, platforms ? bento(span(8, platforms), stack(4, dur, cost)) : bento(span(6, dur), span(6, cost)), empty || table];
  }

  const VIEWS = { overview, report, review: reviewPage, kite: kitePage, subscriptions: subscriptionsPage, trends: trendsPage, countries: countriesPage, profiles: profilesPage, sources, articles, watch: watchPage, accounts, block, schedules, runs, history, pipeline: pipelinePage };

  /* ---------- chrome: theme, nav, search ---------- */
  const shell = document.getElementById("shell");
  function storage(fn) { try { return fn(); } catch { return null; } }
  const themeBtn = document.getElementById("theme");
  const tabIcon = document.querySelector('link[rel="icon"]');
  const systemTheme = matchMedia("(prefers-color-scheme: dark)");
  function applyTheme(t) {
    if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
    const dark = t ? t === "dark" : systemTheme.matches;
    tabIcon.href = dark ? "/logo-dark.webp" : "/logo-light.webp";
    themeBtn.replaceChildren(h("img", { src: dark ? "/toggle-dark.webp" : "/toggle-light.webp", alt: "", width: "68", height: "28" }));
    themeBtn.setAttribute("aria-pressed", String(dark));
    themeBtn.setAttribute("aria-label", dark ? "Chuyển sang giao diện sáng" : "Chuyển sang giao diện tối");
  }
  applyTheme(storage(() => localStorage.getItem("bc53-theme")));
  systemTheme.addEventListener("change", () => {
    if (!document.documentElement.dataset.theme) applyTheme();
  });
  themeBtn.addEventListener("click", () => {
    const dark = themeBtn.getAttribute("aria-pressed") === "true";
    const next = dark ? "light" : "dark";
    storage(() => localStorage.setItem("bc53-theme", next));
    applyTheme(next);
    render();
  });
  const collapse = document.getElementById("collapse");
  const sidebar = document.getElementById("sidebar");
  const desktopSidebar = matchMedia("(width > 980px)");
  const labelTip = h("div", { class: "sidebar-tip", hidden: true, "aria-hidden": "true" });
  document.body.append(labelTip);
  function showLabelTip(control, text, preferredLeft) {
    const row = control.getBoundingClientRect();
    const gap = 8;
    const left = preferredLeft ?? row.right + gap;
    labelTip.textContent = text;
    labelTip.hidden = false;
    const rightmost = innerWidth - labelTip.offsetWidth - gap;
    const halfHeight = labelTip.offsetHeight / 2;
    const center = left <= rightmost ? row.top + row.height / 2 : row.bottom + gap + halfHeight;
    labelTip.style.left = `${Math.max(gap, Math.min(left, rightmost))}px`;
    labelTip.style.top = `${Math.max(gap + halfHeight, Math.min(center, innerHeight - gap - halfHeight))}px`;
  }
  function showSidebarTip(control) {
    if (!desktopSidebar.matches || !shell.classList.contains("collapsed")) return;
    showLabelTip(control, control.querySelector(".nav-label").textContent.trim(), sidebar.getBoundingClientRect().right + 8);
  }
  function hideLabelTip() { labelTip.hidden = true; }
  for (const control of sidebar.querySelectorAll("#nav a, #collapse")) {
    control.addEventListener("pointerenter", () => showSidebarTip(control));
    control.addEventListener("pointerleave", hideLabelTip);
    control.addEventListener("focus", () => { if (control.matches(":focus-visible")) showSidebarTip(control); });
    control.addEventListener("blur", hideLabelTip);
  }
  sidebar.addEventListener("scroll", hideLabelTip);
  window.addEventListener("scroll", hideLabelTip, { passive: true });
  window.addEventListener("resize", hideLabelTip);
  window.addEventListener("hashchange", hideLabelTip);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideLabelTip(); });
  function setCollapsed(v) {
    shell.classList.toggle("collapsed", v);
    collapse.setAttribute("aria-pressed", String(v));
    collapse.querySelector(".nav-label").textContent = v ? "Mở rộng" : "Thu gọn";
    hideLabelTip();
  }
  setCollapsed(storage(() => localStorage.getItem("bc53-collapsed")) === "1");
  collapse.addEventListener("click", () => { const v = !shell.classList.contains("collapsed"); setCollapsed(v); storage(() => localStorage.setItem("bc53-collapsed", v ? "1" : "0")); });
  const menu = document.getElementById("menu");
  function closeNav() { shell.classList.remove("nav-open"); menu.setAttribute("aria-expanded", "false"); if (drawer.hidden) scrim.hidden = true; }
  menu.addEventListener("click", () => { const open = !shell.classList.contains("nav-open"); shell.classList.toggle("nav-open", open); menu.setAttribute("aria-expanded", String(open)); scrim.hidden = !open; });
  document.getElementById("search").addEventListener("submit", (e) => { e.preventDefault(); const q = document.getElementById("search-input").value.trim(); go("articles", { q }); });

  /* ---------- sign-in, roles, account menu (26/11/2026) ---------- */
  let me = null;
  const shellEl = document.getElementById("shell");
  const loginScreen = document.getElementById("login-screen");
  const LOGIN_ERRORS = {
    notallowed: "Tài khoản Google này chưa được bật trong mục Kho tài khoản. Nhờ quản trị viên bật địa chỉ này.",
    expired: "Phiên đăng nhập Google đã hết hạn. Bấm đăng nhập lại.", cancelled: "Bạn đã huỷ đăng nhập Google.",
    failed: "Đăng nhập Google không thành công. Thử lại.", config: "Dashboard chưa cấu hình đăng nhập Google.",
  };
  function blocked(page) { return !!me && (me.blocked_pages || []).includes(page); }
  function forbidden(name) {
    return sheet(h("h1", { text: name }), h("div", { class: "empty", style: { marginTop: "14px" } },
      h("b", { text: "Bạn không có quyền xem trang này" }), "Trang này chỉ dành cho admin."));
  }
  function showLogin() {
    me = null;
    ++renderToken;
    clearInterval(pollTimer);
    cache.clear(); periodsCache = null;
    closeDrawer(); closePop();
    main.replaceChildren(); lastPage = null;
    resetKiteChat();
    shellEl.hidden = true; loginScreen.hidden = false;
    closeAccount();
    const m = location.hash.match(/^#\/login\?e=(\w+)/);
    document.getElementById("login-error").textContent = m ? LOGIN_ERRORS[m[1]] || "" : "";
    loginScreen.querySelector("input[name=username]").focus();
  }
  function initials(user) {
    const base = (user.name || user.email || "?").trim();
    return base.split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  }
  function paintAvatar(el, user) {
    el.replaceChildren(user.picture ? h("img", { src: user.picture, alt: "", referrerpolicy: "no-referrer" }) : document.createTextNode(initials(user)));
    el.classList.toggle("admin", user.role === "admin");
  }
  function signedIn(user) {
    me = user;
    loginScreen.hidden = true; shellEl.hidden = false;
    paintAvatar(document.getElementById("avatar"), user);
    paintAvatar(document.getElementById("avatar-lg"), user);
    document.getElementById("account-name").textContent = user.name || user.email;
    document.getElementById("account-mail").textContent = user.email || "Tài khoản quản trị";
    const role = document.getElementById("account-role");
    role.textContent = user.role === "admin" ? "Quản trị viên" : "Nhân viên";
    role.className = `chip ${user.role === "admin" ? "accent" : ""}`;
    document.getElementById("avatar-btn").setAttribute("aria-label", `Tài khoản: ${user.name || user.email}`);
    document.querySelectorAll("#nav a").forEach((a) => { a.parentElement.hidden = blocked(a.dataset.page); });
    if (/^#\/login/.test(location.hash)) window.history.replaceState(null, "", "#/overview");
  }
  const accountMenu = document.getElementById("account-menu");
  const avatarBtn = document.getElementById("avatar-btn");
  function closeAccount() { accountMenu.hidden = true; avatarBtn.setAttribute("aria-expanded", "false"); }
  avatarBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = accountMenu.hidden;
    closeAccount(); closeNotify();
    if (open) { accountMenu.hidden = false; avatarBtn.setAttribute("aria-expanded", "true"); document.getElementById("sign-out").focus(); }
  });
  document.addEventListener("click", (e) => { if (!e.target.closest(".account")) closeAccount(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeAccount(); });
  document.getElementById("sign-out").addEventListener("click", async () => {
    try { await post("/api/logout", {}); } catch { /* the cookie is cleared either way */ }
    window.history.replaceState(null, "", "#/overview");
    showLogin();
  });
  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.currentTarget, errBox = document.getElementById("login-error"), btn = f.querySelector("button");
    errBox.textContent = ""; btn.disabled = true;
    try {
      const r = await post("/api/login", { username: f.username.value.trim(), password: f.password.value });
      f.reset(); signedIn(r.user); cache.clear(); await render();
    } catch (err) { errBox.textContent = err.message; f.password.select(); } finally { btn.disabled = false; }
  });

  window.addEventListener("hashchange", () => { if (/^#\/login/.test(location.hash)) { if (!me) showLogin(); return; } render(); });
  // Keep direct links to a story actionable, but a browser reload starts Kite without a selected story.
  if (performance.getEntriesByType("navigation")[0]?.type === "reload") {
    const { page, params } = parseHash();
    if (page === "kite" && params.item) window.history.replaceState(window.history.state, "", "#/kite");
  }
  fetch("/api/me").then((r) => r.json().then((b) => (r.ok ? b.user : null))).catch(() => null).then((user) => {
    if (!user) { showLogin(); return; }
    signedIn(user);
    render();
  });
})();
