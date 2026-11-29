/* BC53 charts: small SVG charts drawn at the container's real width (no stretched text).
   Every chart has a legend when it has >= 2 series, a hover tooltip, and a table view for screen readers and
   for anyone who wants the numbers. Colours come from CSS tokens --s1..--s5 (validated set, light and dark). */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  const motionDuration = 420;
  let pageMotion = true;
  const pendingMotion = new WeakMap();
  const activeMotion = new Set();
  const motionObserver = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      motionObserver.unobserve(entry.target);
      const play = pendingMotion.get(entry.target);
      pendingMotion.delete(entry.target);
      if (!reducedMotion.matches && entry.target.isConnected) play?.();
    }
  });

  function playWhenVisible(target, play) {
    if (!target.isConnected || reducedMotion.matches) return;
    pendingMotion.set(target, play);
    motionObserver.observe(target);
  }

  function animate(target, frames, timing) {
    const effect = target.animate(frames, { duration: motionDuration, ...timing });
    activeMotion.add(effect);
    effect.finished.then(() => activeMotion.delete(effect), () => activeMotion.delete(effect));
  }

  function resetMotion(animatePage = pageMotion) {
    pageMotion = animatePage;
    motionObserver.disconnect();
    for (const effect of activeMotion) effect.cancel();
    activeMotion.clear();
  }

  reducedMotion.addEventListener("change", () => {
    if (reducedMotion.matches) resetMotion();
  });

  function revealKpis(view) {
    const stagger = [[0, 7], [48, 5], [87, 4], [119, 3]];
    view.querySelectorAll(".kpis > .kpi").forEach((card, index) => {
      const [delay, distance] = stagger[Math.min(index, stagger.length - 1)];
      playWhenVisible(card, () => animate(card, [
        { opacity: .78, transform: `translateY(${distance}px)` },
        { opacity: 1, transform: "translateY(0)" },
      ], { delay, easing: "cubic-bezier(.23, 1, .32, 1)", fill: "backwards" }));
    });
  }

  function revealChart(host, motion = pageMotion) {
    if (!motion) return;
    playWhenVisible(host, () => {
      for (const mark of host.querySelectorAll(".chart-marks, .hbar-fill, .dot-plot-point, .share-bar")) {
        const box = mark.matches(".chart-marks") ? " view-box" : "";
        animate(mark, [
          { clipPath: `inset(0 100% 0 0)${box}` },
          { clipPath: `inset(0 0 0 0)${box}` },
        ], { easing: "linear" });
      }
    });
  }
  const fmt = new Intl.NumberFormat("vi-VN");
  const valueLabel = (value, format = fmt.format) => value == null ? "—" : format(value);
  const el = (tag, attrs = {}, parent) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  };
  const h = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  // slots 0-4 are the validated hues; a 6th series is neutral grey (never a cycled colour)
  const color = (i) => (i > 4 ? "var(--ink-3)" : `var(--s${i + 1})`);
  const niceMax = (v) => {
    if (v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const n = v / p;
    // Fine steps that still split into 4 round ticks, so the top of the axis sits close to the data.
    return ([1, 1.2, 1.6, 2, 2.4, 3, 4, 5, 6, 8, 10].find((s) => n <= s) || 10) * p;
  };

  let tip;
  function tooltip() {
    if (!tip) { tip = h("div", "chart-tip"); tip.setAttribute("role", "presentation"); document.body.appendChild(tip); }
    return tip;
  }
  function showTip(event, title, rows) {
    const t = tooltip();
    t.replaceChildren(h("b", null, title));
    for (const r of rows) {
      const line = h("div", "tip-row");
      if (r.color) { const sw = h("i", "sw"); sw.style.background = r.color; line.append(sw); }
      line.append(h("span", null, r.name), h("strong", null, r.value));
      t.append(line);
    }
    t.hidden = false;
    const pad = 14, w = t.offsetWidth, hh = t.offsetHeight;
    let x = event.clientX + pad, y = event.clientY + pad;
    if (x + w > innerWidth - 8) x = event.clientX - w - pad;
    if (y + hh > innerHeight - 8) y = event.clientY - hh - pad;
    t.style.transform = `translate(${Math.max(8, x)}px, ${Math.max(8, y)}px)`;
  }
  function hideTip() { if (tip) tip.hidden = true; }

  function legend(names, slots) {
    const box = h("div", "legend");
    names.forEach((n, i) => {
      const item = h("span", "legend-item");
      const sw = h("i", "sw"); sw.style.background = color(slots ? slots[i] : i);
      item.append(sw, document.createTextNode(n));
      box.append(item);
    });
    return box;
  }

  function table(headers, rows) {
    const wrap = h("div", "table-scroll chart-table");
    const t = h("table", "data");
    const tr = h("tr");
    headers.forEach((x) => tr.append(h("th", null, x)));
    const thead = h("thead"); thead.append(tr);
    const tbody = h("tbody");
    rows.forEach((r) => { const row = h("tr"); r.forEach((c, i) => row.append(h(i ? "td" : "th", i ? "num" : null, c))); tbody.append(row); });
    t.append(thead, tbody); wrap.append(t);
    return wrap;
  }

  /* Frame: figure with plot area, legend, table toggle, source line. draw(width) returns an svg. */
  function frame(host, { names, slots, tableHeaders, tableRows, summary, source, height, draw, motion }) {
    host.replaceChildren();
    host.classList.add("chart");
    if (names && names.length > 1) host.append(legend(names, slots));
    const plot = h("div", "plot");
    plot.setAttribute("role", "img");
    plot.setAttribute("aria-label", summary);
    host.append(plot);
    const foot = h("div", "chart-foot");
    if (source) foot.append(h("span", "source", source));
    if (tableRows) {
      const toggle = h("button", "linkish", "Xem bảng số liệu");
      toggle.type = "button";
      toggle.setAttribute("aria-expanded", "false");
      const tbl = table(tableHeaders, tableRows);
      tbl.hidden = true;
      toggle.addEventListener("click", () => {
        tbl.hidden = !tbl.hidden;
        toggle.setAttribute("aria-expanded", String(!tbl.hidden));
        toggle.textContent = tbl.hidden ? "Xem bảng số liệu" : "Ẩn bảng số liệu";
      });
      foot.append(toggle);
      host.append(foot, tbl);
    } else if (source) {
      host.append(foot);
    }
    let last = 0;
    const render = () => {
      const width = Math.round(plot.clientWidth);
      if (!width || width === last) return;
      const firstDraw = last === 0;
      last = width;
      plot.replaceChildren(draw(width, height));
      if (firstDraw) revealChart(plot, motion);
    };
    new ResizeObserver(render).observe(plot);
    requestAnimationFrame(render);
  }

  function axisY(svg, max, left, top, w, ph, ticks = 4, format = (v) => fmt.format(v)) {
    for (let i = 0; i <= ticks; i++) {
      const v = (max / ticks) * i;
      const y = top + ph - (v / max) * ph;
      el("line", { x1: left, x2: left + w, y1: y, y2: y, class: i ? "grid" : "base" }, svg);
      const t = el("text", { x: left - 8, y: y + 4, "text-anchor": "end", class: "tick" }, svg);
      t.textContent = format(v);
    }
  }

  /* Line: labels on x, 1-3 series. opts.breaks = indices after which the line breaks (a gap in time). */
  function line(host, { labels, labelHeader = "Tuần", series, tickLabels, highlight = [], breaks = [], source, summary, format, height = 240, onPick, canPick = () => true, endLabels = false, motion }) {
    const names = series.map((s) => s.name);
    const slot = (si) => (series[si].slot != null ? series[si].slot : si);
    frame(host, {
      names, slots: series.map((_, si) => slot(si)), source, height, summary, motion,
      tableHeaders: [labelHeader, ...names],
      tableRows: labels.map((l, i) => [tickLabels ? tickLabels[i] : l, ...series.map((s) => valueLabel(s.values[i]))]),
      draw(width) {
        const left = 44, right = endLabels ? 58 : 12, top = 12, bottom = 30;
        const svg = el("svg", { width, height, viewBox: `0 0 ${width} ${height}` });
        const w = width - left - right, ph = height - top - bottom;
        const max = niceMax(Math.max(0, ...series.flatMap((s) => s.values)));
        const n = labels.length;
        const x = (i) => left + (n === 1 ? w / 2 : (i / (n - 1)) * w);
        const y = (v) => top + ph - (v / max) * ph;
        highlight.forEach((i) => {
          const half = Math.min(18, Math.max(6, w / Math.max(1, n - 1) / 2));
          const x0 = Math.max(left, x(i) - half), x1 = Math.min(left + w, x(i) + half);
          el("rect", { x: x0, y: top, width: Math.max(8, x1 - x0), height: ph, class: "band", rx: 6 }, svg);
        });
        axisY(svg, max, left, top, w, ph, 4, format);
        const every = Math.ceil(n / Math.max(2, Math.floor(w / 64)));
        labels.forEach((l, i) => {
          if (i % every && i !== n - 1) return;
          const t = el("text", { x: x(i), y: height - 9, "text-anchor": "middle", class: "tick" }, svg);
          t.textContent = tickLabels ? tickLabels[i] : l;
        });
        breaks.forEach((i) => {
          const gx = (x(i) + x(i + 1)) / 2;
          el("line", { x1: gx, x2: gx, y1: top, y2: top + ph, class: "gap" }, svg);
        });
        const marks = el("g", { class: "chart-marks" }, svg);
        series.forEach((s, si) => {
          let d = "";
          s.values.forEach((v, i) => {
            if (v != null) d += `${s.values[i - 1] == null || breaks.includes(i - 1) ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
          });
          el("path", { d, class: "series-line", stroke: color(slot(si)) }, marks);
          s.values.forEach((v, i) => {
            const lonely = (s.values[i - 1] == null || breaks.includes(i - 1)) && (s.values[i + 1] == null || breaks.includes(i));
            if (v != null && (lonely || highlight.includes(i))) el("circle", { cx: x(i), cy: y(v), r: 4, fill: color(slot(si)), class: "dot" }, marks);
          });
        });
        if (endLabels && n) {
          // Direct labels: the last value of each series beside its end point, nudged apart so they never overlap.
          const ends = series.map((s, si) => ({ v: s.values[n - 1], si, y: y(s.values[n - 1] || 0) })).filter((e) => e.v != null).sort((a, b) => a.y - b.y);
          for (let k = 1; k < ends.length; k++) ends[k].y = Math.max(ends[k].y, ends[k - 1].y + 15);
          const over = ends.length ? ends[ends.length - 1].y - (top + ph) : 0;
          if (over > 0) ends.forEach((e) => { e.y -= over; });
          ends.forEach((e) => {
            const t = el("text", { x: x(n - 1) + 9, y: e.y + 4, class: "end-label" }, svg);
            t.textContent = (format || fmt.format)(e.v);
            el("circle", { cx: x(n - 1), cy: y(e.v), r: 4, fill: color(slot(e.si)), class: "dot" }, marks);
          });
        }
        const cross = el("line", { y1: top, y2: top + ph, class: "cross", visibility: "hidden" }, svg);
        const hit = el("rect", { x: left, y: top, width: w, height: ph, fill: "transparent" }, svg);
        hit.addEventListener("pointermove", (e) => {
          const r = svg.getBoundingClientRect();
          const i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - left) / w) * (n - 1))));
          cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
          showTip(e, tickLabels ? tickLabels[i] : labels[i], series.map((s, si) => ({ name: s.name, value: valueLabel(s.values[i], format), color: color(slot(si)) })));
          hit.style.cursor = onPick && canPick(i) ? "pointer" : "";
        });
        if (onPick) hit.addEventListener("click", (e) => {
          const r = svg.getBoundingClientRect();
          const i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - left) / w) * (n - 1))));
          if (canPick(i)) onPick(i);
        });
        hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
        return svg;
      },
    });
  }

  /* Columns: labels on x; series grouped side by side, or stacked when opts.stacked. */
  function columns(host, { labels, labelHeader = "", series, stacked = false, source, summary, height = 240, onPick, canPick = () => true, format, highlight = [], showTable = true, motion }) {
    const names = series.map((s) => s.name);
    const slot = (si) => (series[si].slot != null ? series[si].slot : si);
    frame(host, {
      names, slots: series.map((_, si) => slot(si)), source, height, summary, motion,
      tableHeaders: [labelHeader, ...names],
      tableRows: showTable ? labels.map((l, i) => [l, ...series.map((s) => valueLabel(s.values[i]))]) : null,
      draw(width) {
        const left = 44, right = 8, top = 14, bottom = 34;
        const svg = el("svg", { width, height, viewBox: `0 0 ${width} ${height}` });
        const w = width - left - right, ph = height - top - bottom, n = labels.length;
        const totals = labels.map((_, i) => series.reduce((a, s) => a + (s.values[i] || 0), 0));
        const max = niceMax(Math.max(0, ...(stacked ? totals : series.flatMap((s) => s.values))));
        axisY(svg, max, left, top, w, ph, 4, format);
        const slotW = w / n;
        const groupW = Math.min(slotW * 0.72, stacked ? 44 : 22 * series.length + 2 * (series.length - 1));
        const gap = Math.min(2, groupW / (2 * series.length));
        const barW = stacked ? groupW : (groupW - gap * (series.length - 1)) / series.length;
        const every = Math.ceil(n / Math.max(2, Math.floor(w / 92)));
        const marks = el("g", { class: "chart-marks" }, svg);
        labels.forEach((l, i) => {
          const cx = left + slotW * i + slotW / 2;
          if (highlight.includes(i)) {
            const band = el("rect", { x: left + slotW * i + 2, y: top, width: slotW - 4, height: ph, class: "band", rx: 6 });
            svg.insertBefore(band, marks);
          }
          let base = top + ph;
          series.forEach((s, si) => {
            const v = s.values[i] || 0, bh = (v / max) * ph;
            const bx = stacked ? cx - barW / 2 : cx - groupW / 2 + si * (barW + gap);
            const by = stacked ? base - bh : top + ph - bh;
            if (bh > 0) {
              const r = Math.min(4, barW / 2, bh);
              const top4 = !stacked || si === series.length - 1 || series.slice(si + 1).every((t) => !t.values[i]);
              el("path", { d: roundedTop(bx, by, barW, bh - (stacked && si < series.length - 1 && bh > 2 ? 2 : 0), top4 ? r : 0), fill: color(slot(si)), class: "bar" }, marks);
            }
            if (stacked) base -= bh;
          });
          if (slotW >= 56 || i % every === 0 || i === n - 1) {
            const fit = Math.max(6, Math.floor(slotW / 6.4));
            const lines = tickLines(l, fit);
            lines.forEach((line, li) => {
              const t = el("text", { x: cx, y: height - (lines.length > 1 ? 19 - li * 13 : 12), "text-anchor": "middle", class: "tick" }, svg);
              t.textContent = line;
            });
            if (lines.join(" ") !== l) el("title", {}, svg.lastChild).textContent = l;
          }
          const pickable = onPick && canPick(i);
          const hit = el("rect", { x: left + slotW * i, y: top, width: slotW, height: ph, fill: "transparent", class: pickable ? "pick" : "" }, svg);
          hit.addEventListener("pointermove", (e) => showTip(e, l, series.map((s, si) => ({ name: s.name, value: valueLabel(s.values[i], format), color: color(slot(si)) }))));
          hit.addEventListener("pointerleave", hideTip);
          if (pickable) hit.addEventListener("click", () => onPick(i));
        });
        return svg;
      },
    });
  }

  // Split a tick label into at most two lines of `fit` characters, breaking at spaces; cut the rest with "…".
  function tickLines(l, fit) {
    if (l.length <= fit) return [l];
    const words = l.split(" ");
    let first = "";
    while (words.length && (first ? first + " " + words[0] : words[0]).length <= fit) first = first ? first + " " + words.shift() : words.shift();
    if (!first) return [l.slice(0, fit - 1) + "…"];
    let rest = words.join(" ");
    if (rest.length > fit) rest = rest.slice(0, fit - 1) + "…";
    return rest ? [first, rest] : [first];
  }

  function roundedTop(x, y, w, hgt, r) {
    if (hgt <= 0) return "";
    r = Math.min(r, hgt);
    return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`;
  }

  /* Horizontal bars: one value per named row, sorted by caller. Rows can be clickable. */
  function bars(host, { items, source, summary, onPick, colorIndex = 0, unit = "tin" }) {
    const max = Math.max(1, ...items.map((d) => d.value));
    host.replaceChildren();
    host.classList.add("chart");
    const list = h("ol", "hbars");
    list.setAttribute("aria-label", summary);
    items.forEach((d) => {
      const li = h("li");
      const body = h(onPick ? "button" : "div", "hbar");
      if (onPick) { body.type = "button"; body.addEventListener("click", () => onPick(d)); body.title = `Xem ${d.value} ${unit}: ${d.name}`; }
      const fill = h("span", "hbar-fill");
      fill.style.setProperty("--w", `${(d.value / max) * 100}%`);
      fill.style.background = d.muted ? "var(--ink-4)" : color(colorIndex);
      body.append(h("span", "hbar-name", d.name), h("span", "hbar-track"), h("strong", "hbar-value", fmt.format(d.value)));
      body.children[1].append(fill);
      li.append(body); list.append(li);
    });
    host.append(list);
    revealChart(list);
    const foot = h("div", "chart-foot");
    if (source) foot.append(h("span", "source", source));
    host.append(foot);
  }

  /* Donut: one whole split into <= 5 named parts, each labelled with its share. */
  function donut(host, { items, source, summary, centerLabel = "tin", onPick }) {
    const total = items.reduce((a, d) => a + d.value, 0);
    host.replaceChildren();
    host.classList.add("chart", "donut-chart");
    const size = 168, r = 70, stroke = 24, c = 2 * Math.PI * r;
    const svg = el("svg", { width: size, height: size, viewBox: `0 0 ${size} ${size}`, role: "img", "aria-label": summary });
    el("circle", { cx: size / 2, cy: size / 2, r, class: "donut-track", "stroke-width": stroke, fill: "none" }, svg);
    const marks = el("g", { class: "chart-marks" }, svg);
    let offset = 0;
    items.forEach((d, i) => {
      if (!d.value) return;
      const len = (d.value / total) * c;
      const gap = items.filter((x) => x.value).length > 1 ? 2 : 0;
      const seg = el("circle", {
        cx: size / 2, cy: size / 2, r, fill: "none", stroke: color(i), "stroke-width": stroke,
        "stroke-dasharray": `${Math.max(0, len - gap)} ${c}`, "stroke-dashoffset": -offset,
        transform: `rotate(-90 ${size / 2} ${size / 2})`, class: "donut-seg" + (onPick ? " pick" : ""),
      }, marks);
      seg.addEventListener("pointermove", (e) => showTip(e, d.name, [{ name: "Số tin", value: fmt.format(d.value) }, { name: "Tỷ trọng", value: pct(d.value, total) }]));
      seg.addEventListener("pointerleave", hideTip);
      if (onPick) seg.addEventListener("click", () => onPick(d));
      offset += len;
    });
    const mid = el("text", { x: size / 2, y: size / 2 + 2, "text-anchor": "middle", class: "donut-total" }, svg);
    mid.textContent = fmt.format(total);
    const sub = el("text", { x: size / 2, y: size / 2 + 20, "text-anchor": "middle", class: "donut-sub" }, svg);
    sub.textContent = centerLabel;
    const wrap = h("div", "donut-wrap");
    wrap.append(svg);
    const keys = h("ul", "donut-keys");
    items.forEach((d, i) => {
      const li = h("li");
      const inner = h(onPick ? "button" : "span", "donut-key");
      if (onPick) { inner.type = "button"; inner.addEventListener("click", () => onPick(d)); }
      const sw = h("i", "sw"); sw.style.background = color(i);
      inner.append(sw, h("span", "k-name", d.name), h("strong", null, fmt.format(d.value)), h("span", "k-pct", pct(d.value, total)));
      li.append(inner); keys.append(li);
    });
    wrap.append(keys);
    host.append(wrap);
    revealChart(svg);
    const foot = h("div", "chart-foot");
    if (source) foot.append(h("span", "source", source));
    host.append(foot);
  }

  const pct = (v, t) => (t ? `${Math.round((100 * v) / t)}%` : "0%");

  /* Dot plot: share on a fixed 0–100% scale, with the count alongside each point. */
  function dotPlot(host, { items, source, summary, onPick }) {
    const total = items.reduce((sum, item) => sum + item.value, 0);
    host.replaceChildren();
    host.classList.add("chart");
    const list = h("ul", "hbars");
    list.setAttribute("aria-label", summary);
    items.forEach((item, index) => {
      const row = h("li");
      const body = h(onPick ? "button" : "div", "hbar dot-plot-row");
      if (onPick) {
        body.type = "button";
        body.setAttribute("aria-pressed", String(!!item.selected));
        body.addEventListener("click", () => onPick(item));
      }
      const track = h("span", "dot-plot-track");
      track.setAttribute("aria-hidden", "true");
      const point = h("span", "dot-plot-point");
      point.style.left = total ? `${100 * item.value / total}%` : "0%";
      point.style.background = color(index);
      track.append(point);
      body.append(h("span", "hbar-name", item.name), track, h("strong", "hbar-value", fmt.format(item.value)), h("span", "k-pct", pct(item.value, total)));
      row.append(body);
      list.append(row);
    });
    const axis = h("div", "hbar dot-plot-row dot-plot-axis");
    axis.setAttribute("aria-hidden", "true");
    const ticks = h("span", "dot-plot-ticks");
    ["0%", "50%", "100%"].forEach((value) => ticks.append(h("span", null, value)));
    axis.append(ticks);
    const foot = h("div", "chart-foot dot-plot-foot");
    foot.append(h("span", null, `${fmt.format(total)} tin`));
    if (source) foot.append(h("span", "source", source));
    host.append(list, axis, foot);
    revealChart(list);
  }

  /* Shares: several breakdowns of the same total as 100% bars stacked in one card.
     Each group: { label, note, items:[{name,value}], onPick }. Segments keep a 2px surface gap. */
  function shares(host, { groups, source, summary, unit = "tin" }) {
    host.replaceChildren();
    host.classList.add("chart", "shares-chart");
    const wrap = h("div", "shares");
    wrap.setAttribute("aria-label", summary);
    groups.forEach((g) => {
      const total = g.items.reduce((a, d) => a + d.value, 0);
      const sec = h("section", "share-group");
      const head = h("div", "share-head");
      head.append(h("h3", "share-label", g.label), h("span", "share-total", `${fmt.format(total)} ${unit}`));
      sec.append(head);
      const bar = h("div", "share-bar");
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", `${g.label}: ` + g.items.map((d) => `${d.name} ${pct(d.value, total)}`).join(", "));
      g.items.forEach((d, i) => {
        if (!d.value) return;
        const seg = h("span", "share-seg" + (g.onPick ? " pick" : ""));
        seg.style.flexGrow = String(d.value);
        seg.style.background = color(i);
        seg.addEventListener("pointermove", (e) => showTip(e, d.name, [{ name: "Số tin", value: fmt.format(d.value) }, { name: "Tỷ trọng", value: pct(d.value, total) }]));
        seg.addEventListener("pointerleave", hideTip);
        if (g.onPick) seg.addEventListener("click", () => g.onPick(d));
        bar.append(seg);
      });
      sec.append(bar);
      const keys = h("ul", "donut-keys share-keys");
      g.items.forEach((d, i) => {
        const li = h("li");
        const k = h(g.onPick ? "button" : "div", "donut-key");
        if (g.onPick) { k.type = "button"; k.addEventListener("click", () => g.onPick(d)); }
        const sw = h("span", "sw"); sw.style.background = color(i);
        k.append(sw, h("span", "k-name", d.name), h("strong", null, fmt.format(d.value)), h("span", "k-pct", pct(d.value, total)));
        li.append(k); keys.append(li);
      });
      sec.append(keys);
      if (g.note) sec.append(h("p", "share-note", g.note));
      wrap.append(sec);
    });
    host.append(wrap);
    revealChart(wrap);
    const foot = h("div", "chart-foot");
    if (source) foot.append(h("span", "source", source));
    host.append(foot);
  }

  window.Charts = { line, columns, bars, donut, dotPlot, shares, hideTip, resetMotion, revealKpis };
})();
