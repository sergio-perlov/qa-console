/* Small SVG/HTML chart kit. Colors come only from CSS tokens. */
(function () {
  const tipEl = () => document.getElementById("tip");
  const Tip = {
    show(html, e) {
      const t = tipEl();
      t.innerHTML = html;
      t.classList.add("show");
      Tip.move(e);
    },
    move(e) {
      const t = tipEl();
      const pad = 14, w = t.offsetWidth, h = t.offsetHeight;
      let x = e.clientX + pad, y = e.clientY - h - pad;
      if (x + w > innerWidth - 8) x = e.clientX - w - pad;
      if (y < 8) y = e.clientY + pad;
      t.style.left = x + "px";
      t.style.top = y + "px";
    },
    hide() { tipEl().classList.remove("show"); },
    /** Attach a hover tooltip to every element matching `sel` inside root; html(el) builds the content. */
    bind(root, sel, html) {
      root.querySelectorAll(sel).forEach(el => {
        el.addEventListener("mouseenter", e => Tip.show(html(el), e));
        el.addEventListener("mousemove", Tip.move);
        el.addEventListener("mouseleave", Tip.hide);
      });
    },
  };

  /**
   * Single-series line with area, optional goal line, crosshair + tooltip.
   * points: [{label, value, tip}]  (value may be null = gap)
   */
  function line(el, points, opt = {}) {
    const W = 640, H = opt.height || 220, m = { t: 16, r: 16, b: 28, l: 40 };
    const vals = points.map(p => p.value).filter(v => v != null);
    if (!vals.length) { el.innerHTML = `<div class="empty small">${I18N.t("common.nodata_period")}</div>`; return; }
    const yMin = opt.yMin ?? Math.max(0, Math.floor((Math.min(...vals, opt.goal ?? 100) - 5) / 10) * 10);
    const yMax = opt.yMax ?? 100;
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const x = i => m.l + (points.length === 1 ? iw / 2 : (i * iw) / (points.length - 1));
    const y = v => m.t + ih - ((v - yMin) / (yMax - yMin || 1)) * ih;
    const ticks = 4, fmt = opt.fmt || (v => Math.round(v) + "%");
    let grid = "";
    for (let i = 0; i <= ticks; i++) {
      const v = yMin + ((yMax - yMin) * i) / ticks;
      grid += `<line class="grid-line" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`
        + `<text class="axis-text" x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">${fmt(v)}</text>`;
    }
    const every = Math.ceil(points.length / 7);
    const xl = points.map((p, i) => (i % every === 0 || i === points.length - 1)
      ? `<text class="axis-text" x="${x(i)}" y="${H - 6}" text-anchor="middle">${p.label}</text>` : "").join("");
    const pts = points.map((p, i) => p.value == null ? null : [x(i), y(p.value)]).filter(Boolean);
    const d = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + "," + p[1].toFixed(1)).join("");
    const area = pts.length > 1 ? `${d}L${pts.at(-1)[0]},${m.t + ih}L${pts[0][0]},${m.t + ih}Z` : "";
    let goal = "";
    if (opt.goal != null && opt.goal >= yMin) {
      // Put the label where the series is farthest from it: right or left end, above or below the line.
      const text = `${opt.goalLabel || I18N.t("common.goal")} ${fmt(opt.goal)}`;
      const gy = y(opt.goal), bw = text.length * 6.6 + 8, bh = 12, pad = 6;
      const lineAt = px => {           // series y at screen x (linear between points)
        if (!pts.length) return null;
        if (px <= pts[0][0]) return pts[0][1];
        for (let i = 1; i < pts.length; i++) if (px <= pts[i][0]) {
          const [x0, y0] = pts[i - 1], [x1, y1] = pts[i];
          return y0 + (y1 - y0) * ((px - x0) / (x1 - x0 || 1));
        }
        return pts.at(-1)[1];
      };
      const spots = [[W - m.r, "end", -1], [W - m.r, "end", 1], [m.l + 4, "start", -1], [m.l + 4, "start", 1]]
        .map(([ax, anchor, side]) => {
          const x0 = anchor === "end" ? ax - bw : ax, top = side < 0 ? gy - pad - bh : gy + pad;
          let clear = Infinity;
          for (let px = x0 - 6; px <= x0 + bw + 6; px += 3) {   // 6px margin for the end-point dot
            const ly = lineAt(px);
            if (ly != null) clear = Math.min(clear, ly < top ? top - ly : ly > top + bh ? ly - top - bh : -1);
          }
          return { ax, anchor, ty: side < 0 ? gy - pad - 2 : gy + pad + bh - 2, clear };
        });
      const best = spots.reduce((a, b) => (b.clear > a.clear + 4 ? b : a));
      goal = `<line class="goal" x1="${m.l}" x2="${W - m.r}" y1="${gy}" y2="${gy}"/>`
        + `<text class="goal-text" x="${best.ax}" y="${best.ty}" text-anchor="${best.anchor}">${text}</text>`;
    }
    const last = pts.at(-1);
    const uid = "g" + Math.random().toString(36).slice(2, 7);
    el.innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${opt.label || "trend"}">
      <defs><linearGradient id="${uid}" x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stop-color="var(--c-accent)" stop-opacity=".55"/><stop offset="1" stop-color="var(--c-accent)" stop-opacity="0"/></linearGradient></defs>
      ${grid}${xl}
      <path d="${area}" fill="url(#${uid})" style="animation: fade calc(.9s * var(--motion)) both"/>
      ${goal}
      <path class="line draw" d="${d}" pathLength="1" style="--len:1"/>
      ${last ? `<circle class="marker" cx="${last[0]}" cy="${last[1]}" r="5"/>` : ""}
      <line class="cross" y1="${m.t}" y2="${m.t + ih}" x1="-10" x2="-10" visibility="hidden"/>
      <circle class="marker hover-dot" r="5" cx="-10" cy="-10" visibility="hidden"/>
      <rect x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" fill="transparent" class="hit" style="cursor:${opt.onClick ? "pointer" : "crosshair"}"/>
    </svg></div>`;
    const svg = el.querySelector("svg"), cross = svg.querySelector(".cross"), dot = svg.querySelector(".hover-dot");
    const hit = svg.querySelector(".hit");
    const indexAt = e => {
      const r = svg.getBoundingClientRect();
      const sx = ((e.clientX - r.left) / r.width) * W;
      const i = Math.round(((sx - m.l) / iw) * (points.length - 1));
      return Math.max(0, Math.min(points.length - 1, i));
    };
    if (opt.onClick) hit.addEventListener("click", e => opt.onClick(indexAt(e), points[indexAt(e)]));
    hit.addEventListener("mousemove", e => {
      const i = indexAt(e);
      const p = points[i];
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      if (p.value != null) { dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(p.value)); dot.setAttribute("visibility", "visible"); }
      else dot.setAttribute("visibility", "hidden");
      Tip.show(p.tip || `<b>${p.label}</b><br>${p.value == null ? I18N.t("common.none") : fmt(p.value)}`, e);
    });
    hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); Tip.hide(); });
  }

  /**
   * Horizontal stacked bars. rows: [{name, parts:[{v, cls, label}], value, tip}], scale = max total.
   */
  function hbars(el, rows, opt = {}) {
    if (!rows.length) { el.innerHTML = `<div class="empty small">${I18N.t("common.none")}</div>`; return; }
    const max = opt.max ?? Math.max(...rows.map(r => r.parts.reduce((s, p) => s + p.v, 0)), 1);
    el.innerHTML = `<div class="hbars">${rows.map((r, i) => `
      <${r.href ? `a href="${r.href}"` : "div"} class="hbar${r.href ? " link" : ""}" data-i="${i}">
        <span class="name" title="${r.name}">${r.name}</span>
        <span class="track">${r.parts.filter(p => p.v > 0).map(p =>
          `<span style="width:${(p.v / max) * 100}%;background:${p.color};animation-delay:${i * 40}ms"></span>`).join("")}
          ${opt.goal != null ? `<i class="goalmark" style="inset-inline-start:${opt.goal}%"></i>` : ""}</span>
        <span class="v">${r.value}</span>
      </${r.href ? "a" : "div"}>`).join("")}</div>`;
    Tip.bind(el, ".hbar", n => rows[+n.dataset.i].tip);
  }

  window.Charts = { line, hbars, Tip };
})();
