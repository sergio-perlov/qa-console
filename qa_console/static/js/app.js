/* QA Console front end: hash router, live stream, run consoles, pages, theme studio. No build step. */
(function () {
  "use strict";
  const { Tip } = window.Charts;
  const t = (k, p) => I18N.t(k, p);
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const page = $("#page");

  // ------------------------------------------------------------------ utils
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function api(path, opt = {}) {
    const r = await fetch("/api" + path, {
      method: opt.method || "GET",
      headers: opt.body ? { "Content-Type": "application/json" } : {},
      body: opt.body ? JSON.stringify(opt.body) : undefined,
    });
    const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
    if (!r.ok) throw new Error(data?.error || r.statusText);
    return data;
  }
  const post = (path, body = {}) => api(path, { method: "POST", body });
  const icon = (id, cls = "") => `<svg class="${cls}"><use href="#${id}"/></svg>`;
  const ICON = {
    passed: "i-check", stable: "i-check", approved: "i-check", shipped: "i-check",
    failed: "i-fail", error: "i-fail", broken: "i-fail", blocked: "i-fail",
    flaky: "i-flaky", retried: "i-flaky", known: "i-flaky", running: "i-spin", queued: "i-spin", verifying: "i-spin",
  };
  const label = st => t("st." + st);
  const pill = (st, cls) => st ? `<span class="pill ${esc(cls || st)}">${icon(ICON[cls || st] || "i-skip")}${esc(label(st))}</span>` : "";
  // history: one tick per run, oldest -> newest. P/F/R from the API (R = failed, then passed on retry)
  const HIST = { P: "passed", F: "failed", R: "retried" };
  const hist = arr => {
    const marks = (arr || []).map(s => HIST[s] || s);
    if (!marks.length) return `<span class="hist empty" aria-label="history">—</span>`;
    const bad = marks.filter(m => m === "failed" || m === "error").length;
    return `<span class="hist" role="img" aria-label="${esc(t("res.history"))}: ${marks.length - bad}/${marks.length}">${marks.map(m =>
      `<i class="${esc(m)}" title="${esc(label(m))}"></i>`).join("")}</span>`;
  };
  const why = x => x.flaky_reason ? `<div class="why">${esc(x.flaky_reason.kind === "retry"
    ? t("t.why_retry", { run: x.flaky_reason.run }) : t("t.why_flips", { f: Math.round((x.flip_rate || 0) * 100) }))}</div>` : "";
  const short = id => esc(String(id).split("::").pop());
  const nf = (v, d = 0) => v == null || isNaN(v) ? "—" : Number(v).toLocaleString(I18N.locale, { minimumFractionDigits: 0, maximumFractionDigits: d });
  const pct = (v, d = 0) => v == null ? "—" : nf(v, d) + "%";
  function dur(s) {
    if (s == null) return "—";
    if (s < 1) return `${Math.round(s * 1000)} ${t("u.ms")}`;
    if (s < 60) return `${nf(s, s < 10 ? 1 : 0)} ${t("u.s")}`;
    const m = Math.floor(s / 60), r = Math.round(s % 60);
    return `${m} ${t("u.min")}${r ? ` ${r} ${t("u.s")}` : ""}`;
  }
  function ago(iso) {
    if (!iso) return "—";
    const d = (Date.now() - new Date(iso)) / 1000;
    if (d < 60) return t("t.now");
    if (d < 3600) return t("t.min", { n: Math.floor(d / 60) });
    if (d < 86400) return t("t.hour", { n: Math.floor(d / 3600) });
    return t("t.day", { n: Math.floor(d / 86400) });
  }
  function money(v, cur, signed) {
    if (v == null) return "—";
    const n = Number(v);  // display only: amounts are computed server-side in Decimal
    const s = Math.abs(n).toLocaleString(I18N.locale, { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 });
    const sign = signed ? (n > 0 ? "+" : n < 0 ? "−" : "") : "";
    return `<bdi>${sign}${s}${cur ? " " + esc(cur) : ""}</bdi>`;
  }
  // payroll-testkit context "5 shifts, 40.0167h at 7.25/h" -> "5 shifts · 40 h 1 m · rate 7.25/h"
  function hm(hours) {
    const mins = Math.round(hours * 60), h = Math.floor(mins / 60), m = mins % 60;
    return [h ? `${h} ${t("u.h")}` : "", m ? `${m} ${t("u.m")}` : ""].filter(Boolean).join(" ") || `0 ${t("u.m")}`;
  }
  function humanCtx(ctx) {
    if (!ctx) return "—";
    const m = String(ctx).match(/^(\d+) shifts?, ([\d.]+)h at ([\d.]+)\/h(.*)$/);
    return m ? `${t("shifts", { n: m[1] })} · ${hm(+m[2])} · ${t("rate", { r: m[3] })}${esc(m[4])}` : esc(ctx);
  }
  function toast(html, ms = 4200) {
    const el = document.createElement("div");
    el.className = "toast"; el.innerHTML = html;
    $("#toasts").append(el);
    setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 320); }, ms);
  }
  const fail = e => toast(`${icon("i-fail")}<span>${esc(e.message || e)}</span>`, 6000);
  const motionOn = (el = document.documentElement) => (parseFloat(getComputedStyle(el).getPropertyValue("--motion")) || 0) > 0;
  function countUp(root = page) {
    const motion = parseFloat(getComputedStyle(root).getPropertyValue("--motion")) || 0;
    $$("[data-count]", root).forEach(el => {
      const to = parseFloat(el.dataset.count), dec = +(el.dataset.dec || 0);
      const out = v => v.toLocaleString(I18N.locale, { minimumFractionDigits: dec, maximumFractionDigits: dec });
      if (!motion || isNaN(to)) { el.textContent = isNaN(to) ? "—" : out(to); return; }
      const t0 = performance.now(), D = 900 * motion;
      const step = now => {
        const k = Math.min(1, (now - t0) / D), e = 1 - Math.pow(1 - k, 3);
        el.textContent = out(to * e);
        if (k < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }
  const runBar = r => {
    const total = Math.max(r.expected || 0, r.done || 0, 1);
    return `<div class="bar" role="img" aria-label="${r.passed} passed, ${r.failed} failed">
      <span class="p" style="width:${(r.passed / total) * 100}%"></span><span class="f" style="width:${(r.failed / total) * 100}%"></span><span class="s" style="width:${(r.skipped / total) * 100}%"></span></div>`;
  };
  const eyebrow = () => esc(((S.settings && S.settings.repo_path) || "").split(/[\\/]/).filter(Boolean).pop() || "QA console");
  const hero = (title, sub, actions = "") => `<header class="hero"><div><span class="eyebrow">${eyebrow()}</span><h1>${title}<span class="dot"></span></h1>${sub ? `<p>${sub}</p>` : ""}</div><div class="hero-actions">${actions}</div></header>`;
  const empty = (h, p = "") => `<div class="empty"><h3>${h}</h3><p>${p}</p></div>`;
  const arrow = () => icon("i-arrow", "arr");
  const qs = obj => "?" + new URLSearchParams(obj).toString();

  // ------------------------------------------------------------------ state
  const S = {
    settings: {}, active: new Map(), page: null, refreshTimer: null, roomRun: {},
    tf: { q: "", suite: "", area: "", markers: new Set(), classes: new Set(), statuses: new Set(), sort: "suite", dir: 1, limit: 200 },
    sel: new Set(), tests: [],
  };

  // ------------------------------------------------------------------ run console (progress + live log)
  const Consoles = new Map();  // run id -> {el, pre, loaded, follow, run}
  function consoleEl(runId) {
    runId = +runId;
    let c = Consoles.get(runId);
    if (c) return c.el;
    const el = document.createElement("div");
    el.className = "console"; el.dataset.run = runId;
    el.innerHTML = `
      <div class="con-head"><span class="con-dots"><i></i><i></i><i></i></span><b class="con-title">${esc(t("run.title", { id: runId }))}</b>
        <span class="con-status"></span><span class="spacer"></span>
        <label class="con-follow small"><input type="checkbox" checked> ${t("con.follow")}</label>
        <button class="con-btn" data-con-open title="${esc(t("common.open"))}">${icon("i-arrow")}</button>
        <button class="con-btn stop" data-con-abort title="${esc(t("common.stop"))}">${icon("i-stop")}</button></div>
      <div class="con-progress">
        <div class="con-bar"><span class="p"></span><span class="f"></span><span class="s"></span></div>
        <div class="con-meta"><b class="pct">0%</b><span class="nums"></span><span class="spacer"></span><span class="eta"></span></div></div>
      <pre class="con-log" tabindex="0"><span class="muted">${esc(t("con.waiting"))}</span></pre>`;
    c = { el, pre: el.querySelector("pre"), loaded: false, follow: true, run: null };
    Consoles.set(runId, c);
    el.querySelector(".con-follow input").onchange = e => { c.follow = e.target.checked; if (c.follow) c.pre.scrollTop = c.pre.scrollHeight; };
    el.querySelector("[data-con-open]").onclick = () => openRun(runId);
    el.querySelector("[data-con-abort]").onclick = () => post(`/runs/${runId}/abort`).catch(fail);
    Promise.all([api(`/runs/${runId}`), api(`/runs/${runId}/log`)]).then(([run, log]) => {
      c.pre.innerHTML = "";
      conAppend(runId, log || "", true);
      c.loaded = true;
      if (!log && !["queued", "running"].includes(run.status)) c.pre.innerHTML = `<span class="muted">${esc(t("con.nolog"))}</span>`;
      conUpdate(run);
    }).catch(() => { c.loaded = true; });
    return el;
  }
  function colorLine(line) {
    const e = esc(line);
    if (/^\$ /.test(line)) return `<span class="l-cmd">${e}</span>`;
    if (/={3,}|^collected/.test(line)) return `<span class="l-sum">${e}</span>`;
    if (/\bRERUN\b/.test(line)) return `<span class="l-warn">${e}</span>`;
    if (/\b(FAILED|ERROR)\b|AssertionError|Error:|^E\s/.test(line)) return `<span class="l-bad">${e}</span>`;
    if (/\bPASSED\b/.test(line)) return `<span class="l-ok">${e}</span>`;
    if (/\bSKIPPED\b|\bXFAIL\b|\bxfail\b/.test(line)) return `<span class="l-skip">${e}</span>`;
    return e;
  }
  function conAppend(runId, text, initial) {
    const c = Consoles.get(+runId);
    if (!c || (!c.loaded && !initial) || !text) return;
    c.pre.insertAdjacentHTML("beforeend", text.split(/(?<=\n)/).map(colorLine).join(""));
    if (c.pre.childNodes.length > 1600) {  // keep the DOM light on long runs
      while (c.pre.childNodes.length > 1200) c.pre.removeChild(c.pre.firstChild);
    }
    if (c.follow) c.pre.scrollTop = c.pre.scrollHeight;
  }
  function conUpdate(run) {
    const c = run && Consoles.get(+run.id);
    if (!c) return;
    c.run = run;
    const total = Math.max(run.expected || 0, run.done || 0, 1);
    const live = ["queued", "running"].includes(run.status);
    const q = sel => c.el.querySelector(sel);
    q(".con-bar .p").style.width = (run.passed / total) * 100 + "%";
    q(".con-bar .f").style.width = (run.failed / total) * 100 + "%";
    q(".con-bar .s").style.width = (run.skipped / total) * 100 + "%";
    q(".pct").textContent = run.expected ? Math.round((100 * run.done) / total) + "%" : live ? "…" : "100%";
    q(".nums").innerHTML = `${run.done}/${run.expected || "?"} · <span class="ok">${run.passed} ✓</span>${run.failed ? ` · <span class="bad">${run.failed} ✕</span>` : ""}${run.skipped ? ` · ${run.skipped} –` : ""}`;
    q(".con-status").innerHTML = pill(run.status);
    q("[data-con-abort]").hidden = !live;
    c.el.classList.toggle("live", live);
    const started = new Date(run.started_at).getTime();
    const elapsed = ((run.finished_at ? new Date(run.finished_at).getTime() : Date.now()) - started) / 1000;
    if (!live) q(".eta").textContent = t("con.done", { t: dur(Math.max(elapsed, 0)) });
    else if (run.done && run.expected > run.done) q(".eta").textContent = t("con.eta", { t: dur((elapsed / run.done) * (run.expected - run.done)) });
    else q(".eta").textContent = "";
  }
  function mountConsoles(root = page) {
    $$("[data-console]", root).forEach(ph => { const el = consoleEl(ph.dataset.console); ph.replaceWith(el); conUpdate(S.active.get(+ph.dataset.console) || Consoles.get(+ph.dataset.console)?.run); });
  }

  // ------------------------------------------------------------------ live stream
  function connect() {
    const es = new EventSource("/api/stream");
    const conn = $("#conn");
    es.onopen = () => { conn.classList.add("on"); conn.querySelector("b").textContent = "live"; };
    es.onerror = () => { conn.classList.remove("on"); conn.querySelector("b").textContent = "offline"; };
    es.addEventListener("run", e => onRun(JSON.parse(e.data)));
    es.addEventListener("log", e => { const d = JSON.parse(e.data); conAppend(d.run_id, d.text); });
    es.addEventListener("result", e => {
      const d = JSON.parse(e.data);
      if (d.run) { d.run.current = d.test_id; onRun(d.run, true); }
      const row = page.querySelector(`tr[data-id="${CSS.escape(d.test_id)}"]`);
      if (row) { row.classList.remove("flash"); void row.offsetWidth; row.classList.add("flash"); }
      scheduleRefresh("result");
    });
    ["coverage", "release", "settings"].forEach(k => es.addEventListener(k, () => scheduleRefresh("other")));
  }
  function onRun(run, fromResult) {
    if (!run) return;
    const was = S.active.get(run.id);
    conUpdate(run);
    if (["queued", "running"].includes(run.status)) {
      S.active.set(run.id, { ...was, ...run, current: run.current || was?.current });
    } else {
      if (was) {
        S.active.delete(run.id);
        toast(`${icon(run.failed ? "i-fail" : "i-check")}<span>${t("live.done_toast", { b: esc(run.branch), id: run.id, p: run.passed })}${run.failed ? t("live.failed_part", { f: run.failed }) : ""}</span>`);
      }
      if (!fromResult) scheduleRefresh("run", 300);
    }
    renderLive();
  }
  function renderLive() {
    // keyed update: a row is created once (with its entrance animation), then only its parts change
    const box = $("#live");
    const runs = [...S.active.values()].sort((a, b) => a.id - b.id);
    const ids = new Set(runs.map(r => String(r.id)));
    $$(".live-run", box).forEach(el => { if (!ids.has(el.dataset.run)) el.remove(); });
    for (const r of runs) {
      let el = box.querySelector(`.live-run[data-run="${r.id}"]`);
      if (!el) {
        el = document.createElement("div");
        el.className = "live-run"; el.dataset.run = r.id;
        el.innerHTML = `<span class="badge"><i></i><b class="st"></b></span>
          <span class="who"><b>${esc(r.branch)}</b><div>#${r.id} · ${esc(r.trigger)}${r.author ? " · " + esc(r.author) : ""}${r.suites?.length ? " · " + esc(r.suites.slice(0, 3).join(", ")) + (r.suites.length > 3 ? "…" : "") : ""}</div></span>
          <div class="bar"><span class="p"></span><span class="f"></span><span class="s"></span></div>
          <span class="nums"></span>
          <button class="play stop" data-abort="${r.id}" title="${esc(t("common.stop"))}" aria-label="${esc(t("common.stop"))}">${icon("i-stop")}</button>
          <span class="current"></span>`;
        box.append(el);
      }
      const total = Math.max(r.expected || 0, r.done || 0, 1);
      el.querySelector(".st").textContent = r.status === "queued" ? "QUEUE" : "LIVE";
      el.querySelector(".bar .p").style.width = (r.passed / total) * 100 + "%";
      el.querySelector(".bar .f").style.width = (r.failed / total) * 100 + "%";
      el.querySelector(".bar .s").style.width = (r.skipped / total) * 100 + "%";
      el.querySelector(".nums").textContent = `${r.done}/${r.expected || "?"}${r.failed ? ` · ✕ ${r.failed}` : ""}`;
      el.querySelector(".current").textContent = r.current ? "▸ " + r.current : t("live.collecting");
    }
  }
  $("#live").addEventListener("click", async e => {
    const b = e.target.closest("[data-abort]");
    if (b) { await post(`/runs/${b.dataset.abort}/abort`).catch(fail); return; }
    const r = e.target.closest("[data-run]");
    if (r) openRun(+r.dataset.run);
  });
  // Rooms and releases hold consoles: they re-render only when a run starts or ends, never per result.
  const QUIET_PAGES = new Set(["rooms", "releases", "settings"]);
  function scheduleRefresh(kind, ms = 900) {
    if (kind === "result" && QUIET_PAGES.has(S.page)) return;
    clearTimeout(S.refreshTimer);
    S.refreshTimer = setTimeout(() => {
      const typing = page.contains(document.activeElement) && document.activeElement.matches("input, textarea, select");
      if (S.page === "settings") return;
      if (typing) return scheduleRefresh(kind, 3000);
      route(true);
    }, ms);
  }

  // ------------------------------------------------------------------ drawer
  function openDrawer(html) {
    $("#drawer-body").innerHTML = html;
    $("#drawer").hidden = false;
    mountConsoles($("#drawer-body"));
  }
  $("#drawer").addEventListener("click", e => { if (e.target.closest("[data-close]")) $("#drawer").hidden = true; });
  document.addEventListener("keydown", e => { if (e.key === "Escape") $("#drawer").hidden = true; });
  $("#drawer-body").addEventListener("click", async e => {
    const rb = e.target.closest("[data-result]");
    if (rb) return openResult(+rb.dataset.result);
    const tb = e.target.closest("[data-test]");
    if (tb) return openTest(tb.dataset.test);
    const rr = e.target.closest("[data-rerun]");
    if (rr) { const run = await post("/launch", { test_ids: [rr.dataset.rerun], branch: rr.dataset.branch }).catch(fail); if (run) openRun(run.id); }
  });

  async function openRun(id) {
    const r = await api(`/runs/${id}`).catch(fail);
    if (!r) return;
    const final = new Map();
    r.results.forEach(x => final.set(x.test_id, x));
    const rank = s => ({ failed: 0, error: 0, skipped: 2, passed: 3 }[s] ?? 1);
    const rows = [...final.values()].sort((a, b) => rank(a.status) - rank(b.status));
    const retried = new Set(r.results.filter(x => x.attempt > 1).map(x => x.test_id));
    const explain = (r.explain || []).filter(x => x.suites?.length || x.kind === "ignored" || x.kind === "rule_none");
    openDrawer(`
      <h2 class="sec" style="margin-top:0">${t("run.title", { id: r.id })} ${pill(r.status)}</h2>
      <p class="muted">${esc(r.branch)}${r.commit_sha ? " @ " + esc(r.commit_sha) : ""} · ${esc(r.trigger)} · ${esc(r.selection)} · ${r.author ? esc(r.author) + " · " : ""}${ago(r.started_at)}</p>
      <p class="small">${t("run.counts", { p: r.passed, f: r.failed, s: r.skipped, r: r.retried, d: dur(r.duration) })}</p>
      <div data-console="${r.id}"></div>
      ${explain.length ? `<h3 style="margin-top:26px">${t("run.why")}</h3>${explainList(explain)}` : ""}
      <h3 style="margin-top:26px">${t("run.results")}</h3>
      <div class="table-wrap"><table><thead><tr><th>${t("r.status")}</th><th>${t("t.c.test")}</th><th>${t("run.suite")}</th><th class="num">${t("run.time")}</th><th></th></tr></thead><tbody>
      ${rows.map(x => {
        const st = retried.has(x.test_id) && x.status === "passed" ? "retried" : x.status;
        const bad = x.status === "failed" || x.status === "error";
        return `<tr class="${bad ? "row-bad" : ""}"><td>${pill(st)}</td>
        <td><a class="tname link-plain" href="javascript:void 0" data-test="${esc(x.test_id)}">${short(x.test_id)}</a>${x.message ? `<div class="tid">${esc(x.message.split("\n")[0].slice(0, 140))}</div>` : ""}</td>
        <td>${esc(x.suite || "")}</td><td class="num mono">${dur(x.duration)}</td>
        <td>${bad || x.attachments ? `<button class="btn sm ${x.money ? "" : "ghost"}" data-result="${x.id}">${x.money ? icon("i-coin") : ""}${x.attachments ? icon("i-clip") : ""}${t("run.inspect")}</button>` : ""}</td></tr>`;
      }).join("")}
      </tbody></table></div>
      <div class="row" style="margin-top:22px"><a class="btn ghost sm" href="/api/runs/${r.id}/log" target="_blank">${t("run.rawlog")} ${arrow()}</a></div>`);
  }

  function explainList(items) {
    return `<ul class="list-clean">${items.map(x => {
      const why = x.args && Object.keys(x.args).length || ["fallback", "ignored"].includes(x.kind) ? t("why." + x.kind, x.args || {}) : esc(x.why);
      return `<li><span><span class="mono">${esc(x.file)}</span><br><span class="small muted">${esc(why)}</span></span>
      <span class="tags-end"><span class="tag ${x.kind === "history" ? "on" : ""}">${esc(t("kind." + x.kind))}</span>${(x.suites || []).map(s => `<span class="tag">${esc(s)}</span>`).join("")}</span></li>`;
    }).join("")}</ul>`;
  }

  async function openResult(id) {
    const r = await api(`/results/${id}`).catch(fail);
    if (!r) return;
    const h = await api(`/tests/history?id=${encodeURIComponent(r.test_id)}`).catch(() => []);
    const m = r.money, lines = m ? Object.entries(m.lines) : [];
    openDrawer(`
      <h2 class="sec" style="margin-top:0">${t("res.title")} ${pill(r.status)}</h2>
      <a class="tname link-plain" href="javascript:void 0" data-test="${esc(r.test_id)}">${short(r.test_id)}</a><div class="tid">${esc(r.test_id)}</div>
      <p class="muted small">${t("res.meta", { r: r.run_id, b: esc(r.branch), a: r.attempt })} · ${dur(r.duration)}</p>
      <div class="row"><button class="btn sm" data-rerun="${esc(r.test_id)}" data-branch="${esc(r.branch)}">${icon("i-play")}${t("res.rerun")}</button>
        <span class="small muted">${t("res.history")}</span>${hist(h.slice(0, 16).reverse().map(x => x.status))}</div>
      ${m ? `<h3 style="margin-top:24px">${t("res.money")}</h3>
        <p class="muted">${humanCtx(m.context)}${m.context ? ` · ${t("res.money_ctx")}` : ""}</p>
        <table><thead><tr><th>${t("res.code")}</th><th class="num">${t("res.expected")}</th><th class="num">${t("res.actual")}</th><th class="num">${t("res.diff")}</th></tr></thead><tbody>
        ${lines.map(([code, v]) => `<tr><td><b>${esc(code)}</b></td><td class="num mono">${money(v.expected)}</td><td class="num mono">${money(v.actual)}</td>
          <td class="num mono"><b class="${+v.delta < 0 ? "delta-down" : ""}">${money(v.delta, "", true)}</b></td></tr>`).join("")}
        </tbody></table><p class="small muted">${t("res.neg")}</p>` : ""}
      ${r.repro ? `<h3 style="margin-top:26px">${t("res.repro")}</h3><p class="muted small">${t("res.repro_p")}</p>
        <pre class="log" id="repro-code" dir="ltr">${esc(r.repro.code)}</pre>
        <div class="row"><button class="btn sm" data-copy="repro-code">${icon("i-copy")}${t("res.copy_ex")}</button>
        <code class="mono" id="repro-cmd" dir="ltr">${esc(r.repro.command)}</code><button class="icon-btn" data-copy="repro-cmd" title="${esc(t("res.copy_cmd"))}">${icon("i-copy")}</button></div>` : ""}
      ${evidence(r.attachments || [])}
      <h3 style="margin-top:26px">${t("res.message")}</h3>
      ${r.message ? `<pre class="log" dir="ltr">${esc(r.message)}</pre>` : `<p class="muted">${t("res.no_message")}</p>`}`);
    $$("[data-copy]", $("#drawer-body")).forEach(b => b.addEventListener("click", async () => {
      await navigator.clipboard.writeText($("#" + b.dataset.copy).textContent);
      toast(`${icon("i-check")}<span>${t("common.copied")}</span>`, 1800);
    }));
  }

  // screenshots, videos, Playwright traces and logs the attempt left behind
  function evidence(files) {
    if (!files.length) return "";
    const url = (a, dl) => `/api/attachments/${a.id}${dl ? "?download=1" : ""}`;
    const size = n => n < 1024 ? `${n} B` : n < 1048576 ? `${nf(n / 1024, 0)} KB` : `${nf(n / 1048576, 1)} MB`;
    const by = k => files.filter(a => a.kind === k);
    const other = files.filter(a => !["image", "video"].includes(a.kind));
    return `<h3 style="margin-top:26px">${t("att.title")} <span class="small muted">${files.length}</span></h3>
      ${by("video").map(a => `<video class="att-video" controls preload="metadata" src="${url(a)}"></video>`).join("")}
      ${by("image").length ? `<div class="att-shots">${by("image").map(a => `<a href="${url(a)}" target="_blank" title="${esc(a.name)}">
        <img src="${url(a)}" alt="${esc(a.name)}" loading="lazy"></a>`).join("")}</div>` : ""}
      ${other.length ? `<ul class="list-clean att-files">${other.map(a => `<li><span><b class="mono">${esc(a.name)}</b><br>
        <span class="small muted">${a.kind === "trace" ? t("att.trace", { cmd: `<code class="mono" dir="ltr">npx playwright show-trace ${esc(a.name)}</code>` }) : esc(a.mime)} · ${size(a.size)}</span></span>
        <a class="btn sm ghost" href="${url(a, true)}">${t("att.download")}</a></li>`).join("")}</ul>` : ""}`;
  }

  async function openTest(id) {
    const [h, list] = await Promise.all([api(`/tests/history?id=${encodeURIComponent(id)}`), S.tests.length ? S.tests : api("/tests")]);
    S.tests = list;
    const tt = list.find(x => x.test_id === id) || {};
    openDrawer(`<h2 class="sec" style="margin-top:0">${esc(tt.name || short(id))}</h2><div class="tid">${esc(id)}</div>
      <div class="row" style="margin:16px 0">${pill(tt.class)} ${pill(tt.last_status)} ${(tt.markers || []).map(m => `<span class="tag">${esc(m)}</span>`).join("")}</div>
      <p class="muted">${esc(tt.suite)} · ${esc(tt.area)}${tt.owner ? " · " + t("t.owner", { o: esc(tt.owner) }) : ""} · ${pct(tt.pass_rate)} pass · ${t("t.flip", { f: Math.round((tt.flip_rate || 0) * 100) })}</p>
      <div class="row"><button class="btn" data-rerun="${esc(id)}">${icon("i-play")}${t("common.run")}</button></div>
      <h3 style="margin-top:26px">${t("t.last50")}</h3>
      <table><thead><tr><th>${t("r.status")}</th><th>${t("br.run")}</th><th>${t("common.branch")}</th><th class="num">${t("run.time")}</th><th>${t("r.when")}</th><th></th></tr></thead><tbody>
      ${h.map(r => `<tr><td>${pill(r.status)}${r.attempt > 1 ? ` <span class="tag">${t("t.attempt", { n: r.attempt })}</span>` : ""}</td><td class="mono">#${r.run_id}</td><td>${esc(r.branch)}</td>
        <td class="num mono">${dur(r.duration)}</td><td class="small muted">${ago(r.ts)}</td>
        <td>${["failed", "error"].includes(r.status) || r.attachments ? `<button class="btn sm ghost" data-result="${r.id}">${r.attachments ? icon("i-clip") : ""}${t("run.inspect")}</button>` : ""}</td></tr>`).join("")}</tbody></table>`);
  }

  // global delegated navigation helpers inside pages
  page.addEventListener("click", e => {
    const r = e.target.closest("[data-open-run]");
    if (r) { e.preventDefault(); return openRun(+r.dataset.openRun); }
    const res = e.target.closest("[data-result]");
    if (res) { e.preventDefault(); return openResult(+res.dataset.result); }
    const tst = e.target.closest("[data-test]");
    if (tst && !e.target.closest("button, input, select")) { e.preventDefault(); return openTest(tst.dataset.test); }
  });

  // ------------------------------------------------------------------ pages
  const pages = {};
  const CLS_COLOR = { stable: "var(--c-pass)", flaky: "var(--c-flaky)", broken: "var(--c-fail)", new: "var(--c-skip)" };
  const classLegend = () => `<div class="legend">${Object.entries(CLS_COLOR).map(([c, v]) => `<a href="#/tests${qs({ class: c })}"><i style="background:${v}"></i>${label(c)}</a>`).join("")}</div>`;
  const dayLabel = d => d.slice(5).split("-").reverse().join(".");

  pages.overview = async () => {
    const o = await api("/overview?days=14");
    const k = o.kpi, cur = k.currency;
    const classes = ["stable", "flaky", "broken", "new"].map(c => ({ c, n: o.classes[c] || 0 }));
    const totalC = classes.reduce((s, x) => s + x.n, 0) || 1;
    page.innerHTML = `
      ${hero(t("ov.title"), t("ov.sub", { tests: nf(k.tests), runs: k.runs, days: o.days, branches: k.branches }),
        `<a class="btn ghost" href="#/tests">${t("ov.alltests")} ${arrow()}</a><a class="btn" href="#/runs">${t("common.run")} ${icon("i-play")}</a>`)}
      <section class="kpis">
        <a class="card kpi accent lift" href="#/quality"><div class="label">Pass rate</div><div class="value"><span data-count="${k.pass_rate ?? "x"}" data-dec="1">0</span><small>%</small></div><div class="foot">${t("ov.passrate_foot", { n: nf(k.executed) })}</div>${arrow()}</a>
        <a class="card kpi lift" href="#/money"><div class="label">${icon("i-coin")}${t("ov.money")}</div><div class="value"><span data-count="${k.money_per_example}" data-dec="2">0</span><small>${esc(cur)}</small></div><div class="foot">${t("ov.money_foot", { n: k.money_tests, y: money(k.money_annual, cur) })}</div>${arrow()}</a>
        <a class="card kpi lift" href="#/tests${qs({ class: "flaky" })}"><div class="label">${icon("i-flaky")}${t("ov.flaky")}</div><div class="value" data-count="${k.flaky}">0</div><div class="foot">${t("common.of", { n: nf(k.tests) })}</div>${arrow()}</a>
        <a class="card kpi lift" href="#/tests${qs({ class: "broken" })}"><div class="label">${icon("i-fail")}${t("ov.broken")}</div><div class="value" data-count="${k.broken}">0</div><div class="foot">${t("ov.broken_foot")}</div>${arrow()}</a>
        <a class="card kpi lift" href="#/runs${qs({ focus: "branches" })}"><div class="label">${icon("i-branch")}${t("ov.reg")}</div><div class="value"><span data-count="${k.failing_branches}">0</span><small>/${k.branches}</small></div><div class="foot">${t("ov.reg_foot")}</div>${arrow()}</a>
        <a class="card kpi lift" href="#/coverage"><div class="label">${icon("i-shield")}${t("ov.cov")}</div><div class="value"><span data-count="${k.coverage ?? "x"}" data-dec="1">0</span><small>%</small></div><div class="foot">${k.coverage_delta == null ? "—" : `<span class="${k.coverage_delta >= 0 ? "delta-up" : "delta-down"}">${k.coverage_delta >= 0 ? "▲" : "▼"} ${nf(Math.abs(k.coverage_delta), 1)}</span> ${t("ov.cov_prev")}`}</div>${arrow()}</a>
      </section>

      <section class="grid g-7-5" style="margin-top:22px">
        <div class="card"><div class="card-head"><div><h3><a href="#/quality">${t("ov.trend")}</a></h3><div class="sub">${t("ov.trend_sub")}</div></div></div><div id="trend"></div></div>
        <div class="card"><div class="card-head"><div><h3>${t("ov.classes")}</h3><div class="sub">${t("ov.classes_sub", { b: esc(S.settings.base_branch || "main") })}</div></div></div>
          <div class="stack">${classes.filter(x => x.n).map((x, i) => `<a href="#/tests${qs({ class: x.c })}" data-c="${x.c}" style="width:${(x.n / totalC) * 100}%;background:${CLS_COLOR[x.c]};animation-delay:${i * 80}ms"></a>`).join("")}</div>
          <div class="gauges">${classes.map(x => `<a href="#/tests${qs({ class: x.c })}" style="--c:${CLS_COLOR[x.c]}"><b>${x.n}</b><span>${label(x.c)}</span></a>`).join("")}</div>
          <h3 style="margin-top:26px"><a href="#/runs${qs({ focus: "savings" })}">${t("ov.savings")}</a></h3>
          <p class="muted small" style="margin:0 0 10px">${t("ov.savings_sub")}</p>
          <a class="row stat-row" href="#/runs${qs({ focus: "savings" })}">
            <div><div class="big-num md" data-count="${o.savings.minutes_saved}" data-dec="1">0</div><div class="small muted">${t("ov.min_saved")}</div></div>
            <div><div class="big-num md">${pct(o.savings.avg_share)}</div><div class="small muted">${t("ov.share")}</div></div>
            <div><div class="big-num md ${o.savings.misses.length ? "bad" : ""}">${o.savings.misses.length}</div><div class="small muted">${t("ov.missed")}</div></div></a>
        </div>
      </section>

      <section class="grid g-7-5" style="margin-top:22px">
        <div class="card"><div class="card-head"><div><h3>${t("ov.branches")}</h3><div class="sub">${t("ov.branches_sub")}</div></div><a class="link-all" href="#/runs${qs({ focus: "branches" })}">${t("common.all")} ${arrow()}</a></div>
          ${o.branches.length ? o.branches.map(branchRow).join("") : empty(t("ov.noruns"), t("ov.noruns_p"))}</div>
        <div class="card"><div class="card-head"><div><h3>${t("ov.topflaky")}</h3><div class="sub">${t("ov.topflaky_sub")}</div></div><a class="link-all" href="#/tests${qs({ class: "flaky" })}">${t("common.all")} ${arrow()}</a></div>
          ${o.flaky.length ? `<ul class="list-clean">${o.flaky.map(x => `<li class="clickable" data-test="${esc(x.test_id)}"><span><div class="tname">${short(x.test_id)}</div><div class="small muted">${esc(x.suite)} · ${esc(x.area)}</div></span>
            <span class="end">${hist(x.history)}<div class="small mono">${t("ov.flips", { f: Math.round(x.flip_rate * 100), p: nf(x.pass_rate) })}</div></span></li>`).join("")}</ul>` : empty(t("ov.noflaky"), t("ov.noflaky_p"))}
          ${o.broken.length ? `<h3 style="margin-top:22px">${t("ov.brokenlist")}</h3><ul class="list-clean">${o.broken.map(x => `<li class="clickable" data-test="${esc(x.test_id)}"><span class="tname">${short(x.test_id)}</span>${pill("broken")}</li>`).join("")}</ul>` : ""}
        </div>
      </section>

      <section class="card" style="margin-top:22px"><div class="card-head"><div><h3>${t("ov.heat")}</h3><div class="sub">${t("ov.heat_sub", { n: o.heatmap.runs.length })}</div></div></div>
        <div id="heat"></div>
        <div class="legend"><span><i class="lg passed"></i>${label("passed")}</span><span><i class="lg failed"></i>${label("failed")}</span><span><i class="lg retried"></i>${label("retried")}</span><span><i class="lg skipped"></i>${label("skipped")}</span><span><i class="lg"></i>${t("ov.notrun")}</span></div>
      </section>

      <section class="grid g2" style="margin-top:22px">
        <div class="card"><div class="card-head"><div><h3>${t("ov.bysuite")}</h3><div class="sub">${t("ov.byclass_sub")}</div></div></div><div id="by-suite"></div>${classLegend()}</div>
        <div class="card"><div class="card-head"><div><h3>${t("ov.byarea")}</h3><div class="sub">${t("ov.byclass_sub")}</div></div></div><div id="by-area"></div>${classLegend()}</div>
      </section>

      <section class="grid g2" style="margin-top:22px">
        <div class="card"><div class="card-head"><div><h3>${t("ov.team")}</h3><div class="sub">${t("ov.team_sub", { d: o.days })}</div></div></div>
          <table><thead><tr><th>${t("ov.author")}</th><th class="num">${t("ov.runs")}</th><th class="num">passed</th><th class="num">failed</th></tr></thead><tbody>
          ${o.by_author.map(a => `<tr class="clickable" onclick="location.hash='#/runs${qs({ author: a.author })}'"><td class="tname">${esc(a.author)}</td><td class="num">${a.runs}</td><td class="num">${a.passed}</td><td class="num">${a.failed}</td></tr>`).join("")}</tbody></table></div>
        <div class="card"><div class="card-head"><div><h3>${t("ov.slowest")}</h3><div class="sub">${t("ov.slowest_sub")}</div></div></div>
          <ul class="list-clean">${o.slowest.map(x => `<li class="clickable" data-test="${esc(x.test_id)}"><span><div class="tname">${short(x.test_id)}</div><div class="small muted">${esc(x.suite)}</div></span><span class="mono">${dur(x.avg_duration)}</span></li>`).join("")}</ul></div>
      </section>`;

    Charts.line($("#trend"), o.daily.map(d => ({
      label: dayLabel(d.day), value: d.rate,
      tip: `<b>${d.day}</b><br>pass rate ${pct(d.rate, 1)}<br>${d.p} passed · ${d.f} failed · ${d.s} skipped`,
    })), { goal: 95, label: "pass rate", fmt: v => pct(v), onClick: () => { location.hash = "#/quality"; } });
    const classRows = (rows, key) => rows.slice(0, 11).map(r => ({
      name: r.name, value: r.total, href: `#/tests${qs({ [key]: r.name })}`,
      parts: ["stable", "flaky", "broken", "new"].map(c => ({ v: r[c] || 0, color: CLS_COLOR[c] })),
      tip: `<b>${esc(r.name)}</b><br>${t("ov.cls_tip", { t: r.total, s: r.stable || 0, f: r.flaky || 0, b: r.broken || 0 })}${r.failing ? `<br>${t("ov.failing_now", { n: r.failing })}` : ""}`,
    }));
    Charts.hbars($("#by-suite"), classRows(o.by_suite, "suite"));
    Charts.hbars($("#by-area"), classRows(o.by_area, "area"));
    heatmap($("#heat"), o.heatmap);
    Tip.bind(page, ".stack a", el => `<b>${label(el.dataset.c)}</b><br>${t("common.tests_n", { n: o.classes[el.dataset.c] })}`);
    countUp();
  };

  function branchRow(b) {
    const nfl = b.new_failures || [], kf = b.known_failures || [];
    const st = ["queued", "running"].includes(b.status) ? b.status : nfl.length ? "failed" : kf.length ? "known" : "passed";
    return `<div class="branch"><div><div class="bn">${icon("i-branch")}<a href="#/runs${qs({ branch: b.branch })}">${esc(b.branch)}</a> ${pill(st)}</div>
      <div class="meta">${b.author ? esc(b.author) + " · " : ""}#${b.id} · ${esc(b.selection || b.trigger)} · ${ago(b.started_at)} · ${b.passed}/${b.done} passed</div></div>
      <div class="end">${hist(b.history)}<div style="margin-top:8px"><button class="btn sm ghost" data-open-run="${b.id}">${t("br.run")} ${arrow()}</button></div></div>
      ${nfl.length ? `<div class="fails"><span class="small" style="font-weight:800">${t("br.newfail")}</span>${nfl.slice(0, 5).map(x => `<code class="clickable" data-test="${esc(x)}">${short(x)}</code>`).join("")}${nfl.length > 5 ? `<span class="small muted">+${nfl.length - 5}</span>` : ""}</div>` : ""}
      ${kf.length ? `<div class="fails small muted">${t("br.known", { n: kf.length })}</div>` : ""}</div>`;
  }

  function heatmap(el, h) {
    if (!h.tests.length) { el.innerHTML = empty(t("ov.heat_none"), t("ov.heat_none_p")); return; }
    const cols = h.runs.length;
    el.innerHTML = `<div class="heat" style="grid-template-columns:minmax(160px,260px) repeat(${cols},1fr)">
      <span></span>${h.runs.map(r => `<a class="small muted heat-col" href="javascript:void 0" data-open-run="${r.id}" title="${esc(r.branch)}">#${r.id}</a>`).join("")}
      ${h.tests.map((x, ti) => `<a class="rowname" href="javascript:void 0" data-test="${esc(x)}" title="${esc(x)}">${short(x)}</a>${h.runs.map((r, ri) => {
        const st = h.cells[x]?.[r.id] || "";
        return `<span class="cell ${st}" data-t="${ti}" data-r="${ri}" style="animation-delay:${(ti * cols + ri) * 4}ms"></span>`;
      }).join("")}`).join("")}</div>`;
    Tip.bind(el, ".cell", c => {
      const x = h.tests[+c.dataset.t], r = h.runs[+c.dataset.r], st = h.cells[x]?.[r.id];
      return `<b>${short(x)}</b><br>#${r.id} · ${esc(r.branch)}${r.author ? " · " + esc(r.author) : ""}<br>${st ? label(st) : t("ov.notrun")}`;
    });
    el.addEventListener("click", e => { const c = e.target.closest(".cell"); if (c) openRun(h.runs[+c.dataset.r].id); });
  }

  // ---------------------------------------------------------------- pass rate drill-down
  pages.quality = async () => {
    const q = await api("/quality?days=14");
    const rateRows = (rows, key, href) => rows.filter(r => r.rate != null).map(r => ({
      name: r.name, value: pct(r.rate, 1), href: href ? href(r) : null,
      parts: [{ v: r.rate, color: r.rate >= 95 ? "var(--c-ink)" : "var(--c-accent)" }],
      tip: `<b>${esc(r.name)}</b><br>${pct(r.rate, 1)} · ${r.p} passed · ${r.f} failed`,
    }));
    page.innerHTML = `
      ${hero(t("q.title"), t("q.sub", { d: q.days }))}
      <section class="kpis k4">
        <div class="card kpi"><div class="label">Pass rate</div><div class="value"><span data-count="${q.kpi.pass_rate ?? "x"}" data-dec="1">0</span><small>%</small></div></div>
        <div class="card kpi"><div class="label">${t("q.executed")}</div><div class="value" data-count="${q.kpi.executed}">0</div></div>
        <a class="card kpi lift" href="#/runs"><div class="label">${t("ov.runs")}</div><div class="value" data-count="${q.kpi.runs}">0</div>${arrow()}</a>
        <a class="card kpi lift" href="#/runs"><div class="label">${t("q.runs_failed")}</div><div class="value bad" data-count="${q.kpi.runs_failed}">0</div>${arrow()}</a>
      </section>
      <section class="card" style="margin-top:22px"><div class="card-head"><div><h3>${t("ov.trend")}</h3></div></div><div id="q-trend"></div></section>
      <section class="grid g2" style="margin-top:22px">
        <div class="card"><h3>${t("q.bybranch")}</h3><div id="q-branch" style="margin-top:16px"></div></div>
        <div class="card"><h3>${t("q.bysuite")}</h3><div id="q-suite" style="margin-top:16px"></div></div>
        <div class="card"><h3>${t("q.byarea")}</h3><div id="q-area" style="margin-top:16px"></div></div>
        <div class="card"><h3>${t("q.byauthor")}</h3><div id="q-author" style="margin-top:16px"></div></div>
      </section>
      <section class="grid g2" style="margin-top:22px">
        <div class="card"><div class="card-head"><div><h3>${t("q.worst")}</h3><div class="sub">${t("q.worst_sub")}</div></div></div>
          <ul class="list-clean">${q.worst.map(x => `<li class="clickable" data-test="${esc(x.test_id)}"><span><div class="tname">${short(x.test_id)}</div><div class="small muted">${esc(x.suite)} · ${pill(x.class)}</div></span><span class="end">${hist(x.history)}<div class="mono small">${pct(x.pass_rate)}</div></span></li>`).join("")}</ul></div>
        <div class="card"><div class="card-head"><div><h3>${t("q.topfail")}</h3></div></div>
          <ul class="list-clean">${q.top_failures.map(x => `<li class="clickable" data-test="${esc(x.test_id)}"><span><div class="tname">${short(x.test_id)}</div><div class="small muted">${esc(x.suite)} · ${esc(x.area)}</div></span><b class="mono">${x.n} ${t("q.fails")}</b></li>`).join("")}</ul></div>
      </section>`;
    Charts.line($("#q-trend"), q.daily.map(d => ({ label: dayLabel(d.day), value: d.rate, tip: `<b>${d.day}</b><br>${pct(d.rate, 1)} · ${d.p} passed · ${d.f} failed` })), { goal: 95, height: 240, fmt: v => pct(v) });
    Charts.hbars($("#q-branch"), rateRows(q.by_branch, "branch", r => `#/runs${qs({ branch: r.name })}`), { max: 100, goal: 95 });
    Charts.hbars($("#q-suite"), rateRows(q.by_suite, "suite", r => `#/tests${qs({ suite: r.name })}`), { max: 100, goal: 95 });
    Charts.hbars($("#q-area"), rateRows(q.by_area, "area", r => `#/tests${qs({ area: r.name })}`), { max: 100, goal: 95 });
    Charts.hbars($("#q-author"), rateRows(q.by_author, "author", r => `#/runs${qs({ author: r.name })}`), { max: 100, goal: 95 });
    countUp();
  };

  // ---------------------------------------------------------------- money
  pages.money = async () => {
    const m = await api("/money"), cur = m.currency;
    const maxCode = Math.max(...m.by_code.map(c => Math.abs(+c.under) + +c.over), 0.01);
    page.innerHTML = `
      ${hero(t("m.title"), t("m.sub"))}
      <section class="grid g3">
        <div class="card accent"><div class="label small caps">${t("m.per_example")}</div><div class="big-num" style="margin:14px 0 6px"><span data-count="${m.abs_total}" data-dec="2">0</span> <small>${esc(cur)}</small></div><div>${t("m.per_example_foot", { n: m.tests.length })}</div></div>
        <div class="card ink"><div class="label small caps">${t("m.annual")}</div><div class="big-num fit" style="margin:14px 0 6px">≈ <span data-count="${m.annual}">0</span> <small>${esc(cur)}</small></div>
          <div class="muted">${t("m.annual_foot", { h: nf(m.headcount), p: m.periods })}</div></div>
        <div class="card"><div class="label small caps muted">${t("m.where")}</div>
          <ul class="list-clean" style="margin-top:8px">${m.by_branch.map(b => `<li class="clickable" onclick="location.hash='#/runs${qs({ branch: b.branch })}'"><span class="tname">${icon("i-branch")} ${esc(b.branch)}</span><span class="mono">${money(b.abs, cur)}</span></li>`).join("") || `<li class="muted">${t("m.nowhere")}</li>`}</ul></div>
      </section>
      <section class="grid g-7-5" style="margin-top:22px">
        <div class="card"><div class="card-head"><div><h3>${t("m.failing")}</h3><div class="sub">${t("m.failing_sub")}</div></div></div>
          ${m.tests.length ? `<div class="table-wrap"><table><thead><tr><th>${t("m.test")}</th><th>${t("m.example")}</th><th class="num">GROSS</th><th></th></tr></thead><tbody>
          ${m.tests.map(x => `<tr><td><a class="tname link-plain" href="javascript:void 0" data-test="${esc(x.test_id)}">${short(x.test_id)}</a><div class="small muted">${x.branches.map(esc).join(", ")}</div></td>
            <td class="small">${humanCtx(x.context)}</td><td class="num mono"><b class="${+x.gross < 0 ? "delta-down" : ""}">${money(x.gross, cur, true)}</b></td>
            <td><button class="btn sm" data-result="${x.result_id}">${t("m.example")} ${arrow()}</button></td></tr>`).join("")}</tbody></table></div>`
            : empty(t("m.none"), t("m.none_p"))}</div>
        <div class="card"><div class="card-head"><div><h3>${t("m.bycode")}</h3><div class="sub">${t("m.bycode_sub")}</div></div></div>
          ${m.by_code.length ? `<div class="hbars">${m.by_code.map(c => `<div class="hbar" style="grid-template-columns:70px 1fr auto">
            <span class="name">${esc(c.code)}</span>
            <span class="track"><span style="width:${(Math.abs(+c.under) + +c.over) / maxCode * 100}%;background:var(--c-ink)"></span></span>
            <span class="v">${+c.under ? `<span class="delta-down">${money(c.under, "", true)}</span>` : ""}${+c.under && +c.over ? " / " : ""}${+c.over ? money(c.over, "", true) : ""}</span></div>`).join("")}</div>
            <p class="small muted" style="margin-top:16px">${t("m.legend")}</p>` : empty(t("common.none"))}</div>
      </section>`;
    countUp();
  };

  // ---------------------------------------------------------------- runs & branches
  pages.runs = async (q, soft) => {
    const branchF = q.get("branch"), authorF = q.get("author");
    const [br, runsAll, sav, tests] = await Promise.all([api("/branches"), api("/runs?limit=60" + (branchF ? "&branch=" + encodeURIComponent(branchF) : "")), api("/savings"), api("/tests")]);
    const runs = authorF ? runsAll.filter(r => (r.author || "—") === authorF) : runsAll;
    if (!soft && q.get("run")) setTimeout(() => openRun(+q.get("run")));  // deep link: #/runs?run=42
    const suites = [...new Set(tests.map(x => x.suite))].sort();
    const markers = [...new Set(tests.flatMap(x => x.markers || []))].sort();
    const names = [...new Set([...br.git.map(b => b.branch), ...br.branches.map(b => b.branch)])];
    const repo = !!S.settings.repo_path;
    page.innerHTML = `
      ${hero(t("r.title"), repo ? t("r.repo", { p: esc(S.settings.repo_path), b: esc(br.base) }) : t("r.norepo"),
        repo ? `<button class="btn" id="impact-all">${icon("i-diff")}${t("r.checkall")}</button>` : `<a class="btn ghost" href="#/settings">${t("r.connect")} ${arrow()}</a>`)}
      ${br.error ? `<div class="locked-note">${icon("i-fail")} git: ${esc(br.error)}</div>` : ""}
      <datalist id="branch-list">${names.map(n => `<option value="${esc(n)}">`).join("")}</datalist>
      <section class="grid g2">
        <div class="card"><div class="card-head"><div><h3>${t("r.diff")}</h3><div class="sub">${t("r.diff_sub", { b: esc(br.base) })}</div></div></div>
          <div class="row"><input class="input" id="imp-branch" list="branch-list" placeholder="${esc(t("common.branch"))}" style="flex:1">
            <button class="btn dark" id="imp-go">${icon("i-diff")}${t("r.analyse")}</button></div>
          <details style="margin-top:12px"><summary class="small muted" style="cursor:pointer">${t("r.whatif")}</summary>
            <textarea class="input" id="imp-files" rows="4" dir="ltr" placeholder="src/payroll_testkit/oracle.py" style="margin-top:10px"></textarea>
            <button class="btn sm ghost" id="imp-whatif" style="margin-top:8px">${t("r.calc")}</button></details>
          <div id="imp-out"></div></div>
        <div class="card"><div class="card-head"><div><h3>${t("r.manual")}</h3><div class="sub">${t("r.manual_sub")}</div></div></div>
          <div class="row"><input class="input" id="l-branch" list="branch-list" value="${esc(br.base)}" style="flex:1"><input class="input" id="l-author" placeholder="${esc(t("common.author_opt"))}" style="flex:1"></div>
          <p class="small muted" style="margin:14px 0 6px">${t("r.suites_all")}</p><div class="chips" id="l-suites">${suites.map(s => `<button class="chip" data-v="${esc(s)}">${esc(s)}</button>`).join("")}</div>
          <p class="small muted" style="margin:14px 0 6px">${t("r.markers")}</p><div class="chips" id="l-markers">${markers.map(s => `<button class="chip" data-v="${esc(s)}">${esc(s)}</button>`).join("")}</div>
          <div class="row" style="margin-top:20px"><button class="play lg" id="l-go" aria-label="${esc(t("common.run"))}">${icon("i-play")}</button><span class="muted small">${t("r.live_hint")}</span></div></div>
      </section>

      <section class="grid g-7-5" style="margin-top:22px">
        <div class="card" id="sec-branches"><div class="card-head"><div><h3>${t("ov.branches")}</h3><div class="sub">${t("r.branches_sub")}</div></div></div>
          ${br.branches.map(branchRow).join("") || empty(t("ov.noruns"))}
          ${br.git.filter(g => !br.branches.some(b => b.branch === g.branch)).map(g => `<div class="branch"><div><div class="bn">${icon("i-branch")}${esc(g.branch)} ${pill("never", "new")}</div><div class="meta">${esc(g.author)} · ${esc(g.subject)}</div></div><div><button class="btn sm" data-imp="${esc(g.branch)}">${icon("i-diff")}Diff</button></div></div>`).join("")}</div>
        <div class="card" id="sec-savings"><div class="card-head"><div><h3>${t("r.honesty")}</h3><div class="sub">${t("r.honesty_sub")}</div></div></div>
          <div class="row stat-row"><div><div class="big-num md">${sav.runs}</div><div class="small muted">${t("r.by_diff")}</div></div>
            <div><div class="big-num md">${nf(sav.tests_skipped)}</div><div class="small muted">${t("r.not_run")}</div></div>
            <div><div class="big-num md">${nf(sav.minutes_saved, 1)}</div><div class="small muted">${t("r.ci_min")}</div></div></div>
          <h3 style="margin-top:24px">${t("r.misses")} ${sav.misses.length ? pill("failed") : pill("passed")} <b>${sav.misses.length}</b></h3>
          <p class="small muted">${t("r.misses_p")}</p>
          <ul class="list-clean">${sav.misses.map(x => `<li><span><a class="tname link-plain" href="javascript:void 0" data-test="${esc(x.test_id)}">${short(x.test_id)}</a><div class="small muted">${esc(x.branch)} · ${t("r.suite_n", { s: esc(x.suite) })}</div></div></span>
            <span class="small"><a href="javascript:void 0" data-open-run="${x.impact_run}">#${x.impact_run}</a> → <a href="javascript:void 0" data-open-run="${x.full_run}">#${x.full_run}</a></span></li>`).join("")}</ul></div>
      </section>

      <section class="card" style="margin-top:22px"><div class="card-head"><div><h3>${t("r.recent")}</h3>
        ${branchF || authorF ? `<div class="row" style="margin-top:8px">${branchF ? `<a class="tag on" href="#/runs">${icon("i-branch")} ${esc(branchF)} ✕</a>` : ""}${authorF ? `<a class="tag on" href="#/runs">${t("r.filter_author", { a: esc(authorF) })} ✕</a>` : ""}</div>` : ""}</div></div>
        <div class="table-wrap"><table><thead><tr><th>#</th><th>${t("r.status")}</th><th>${t("common.branch")}</th><th>${t("r.who")}</th><th>${t("r.selection")}</th><th style="width:22%">${t("r.progress")}</th><th class="num">${t("r.tests")}</th><th>${t("r.when")}</th></tr></thead><tbody>
        ${runs.map(r => `<tr data-open-run="${r.id}" class="clickable"><td class="mono">${r.id}</td><td>${pill(r.status)}</td><td class="tname">${esc(r.branch)}</td>
          <td class="small">${esc(r.author || "—")} · ${esc(r.trigger)}</td><td class="small">${esc(r.selection)}${r.suites?.length ? `: ${esc(r.suites.slice(0, 3).join(", "))}${r.suites.length > 3 ? "…" : ""}` : ""}</td>
          <td>${runBar(r)}</td><td class="num mono">${r.passed}/${r.done}</td><td class="small muted">${ago(r.started_at)}</td></tr>`).join("")}</tbody></table></div></section>`;

    if (!soft && q.get("focus")) setTimeout(() => $("#sec-" + q.get("focus"))?.scrollIntoView({ behavior: motionOn() ? "smooth" : "auto", block: "start" }), 120);
    $$(".chips", page).forEach(c => c.addEventListener("click", e => e.target.closest(".chip")?.classList.toggle("on")));
    const chosen = id => $$(`#${id} .chip.on`).map(c => c.dataset.v);
    $("#l-go").onclick = async () => {
      const run = await post("/launch", { branch: $("#l-branch").value, author: $("#l-author").value || null, suites: chosen("l-suites"), markers: chosen("l-markers") }).catch(fail);
      if (run) openRun(run.id);
    };
    const showImpact = (imp, branch) => {
      $("#imp-out").innerHTML = `<div style="margin-top:18px"><div class="row between"><span>${t("r.picked", { n: imp.suites.length, t: imp.total_suites })}${imp.full ? t("r.full") : ""}${imp.changed != null ? t("r.changed", { n: imp.changed }) : ""}</span>
        ${branch && imp.suites.length ? `<button class="btn sm" id="imp-run">${icon("i-play")}${t("r.run_selected")}</button>` : ""}</div>
        <div style="margin:10px 0">${imp.suites.map(s => `<span class="tag on">${esc(s)}</span>`).join("") || `<span class="muted small">${t("r.no_tests_needed")}</span>`}</div>${explainList(imp.files)}</div>`;
      const b = $("#imp-run");
      if (b) b.onclick = async () => {
        const run = await post("/launch", { branch, suites: imp.suites, selection: imp.full ? "full" : "impact", changed_files: imp.changed_files, explain: imp.files, trigger: "push" }).catch(fail);
        if (run) openRun(run.id);
      };
    };
    const analyse = async branch => { $("#imp-branch").value = branch; const imp = await post("/impact", { branch }).catch(fail); if (imp) showImpact(imp, branch); };
    $("#imp-go").onclick = () => analyse($("#imp-branch").value);
    $$("[data-imp]", page).forEach(b => b.onclick = () => analyse(b.dataset.imp));
    $("#imp-whatif").onclick = async () => {
      const imp = await post("/impact", { files: $("#imp-files").value.split(/\s+/).filter(Boolean) }).catch(fail);
      if (imp) showImpact(imp, null);
    };
    const all = $("#impact-all");
    if (all) all.onclick = async () => {
      const res = await post("/impact/all", { launch: true }).catch(fail);
      if (res) toast(`${icon("i-diff")}<span>${t("r.checked", { n: res.length, r: res.filter(x => x.run).length })}</span>`);
    };
  };

  // ---------------------------------------------------------------- tests catalog
  pages.tests = async (q, soft) => {
    const [tests, rooms] = await Promise.all([api("/tests"), api("/rooms")]);
    S.tests = tests;
    const f = S.tf;
    if (!soft && ["suite", "area", "class", "status", "marker", "q"].some(k => q.has(k))) {  // deep link from a metric
      Object.assign(f, { q: q.get("q") || "", suite: q.get("suite") || "", area: q.get("area") || "", limit: 200,
        classes: new Set(q.getAll("class")), statuses: new Set(q.getAll("status")), markers: new Set(q.getAll("marker")) });
    }
    const uniq = k => [...new Set(tests.flatMap(x => [].concat(x[k] || [])))].sort();
    const count = (k, v) => tests.filter(x => [].concat(x[k] || []).includes(v)).length;
    page.innerHTML = `
      ${hero(`${t("t.word")} <em id="t-num">${tests.length}</em><span class="of">/&nbsp;${tests.length}</span>`, t("t.sub", { n: tests.length }))}
      <div class="card">
        <div class="filters">
          <input class="input search" id="f-q" placeholder="${esc(t("t.search"))}" value="${esc(f.q)}">
          <select class="input" id="f-suite"><option value="">${t("t.allsuites")}</option>${uniq("suite").map(s => `<option ${s === f.suite ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
          <select class="input" id="f-area"><option value="">${t("t.allareas")}</option>${uniq("area").map(s => `<option ${s === f.area ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
        </div>
        <div class="filters"><span class="small muted flabel">${t("t.class")}</span><div class="chips" data-set="classes">${["stable", "flaky", "broken", "new"].map(c => `<button class="chip ${f.classes.has(c) ? "on" : ""}" data-v="${c}">${label(c)} <span class="n">${count("class", c)}</span></button>`).join("")}</div></div>
        <div class="filters"><span class="small muted flabel">${t("t.status")}</span><div class="chips" data-set="statuses">${["passed", "failed", "error", "skipped"].map(c => `<button class="chip ${f.statuses.has(c) ? "on" : ""}" data-v="${c}">${label(c)} <span class="n">${count("last_status", c)}</span></button>`).join("")}</div></div>
        <div class="filters"><span class="small muted flabel">${t("t.markers")}</span><div class="chips" data-set="markers">${uniq("markers").map(c => `<button class="chip ${f.markers.has(c) ? "on" : ""}" data-v="${esc(c)}">${esc(c)} <span class="n">${count("markers", c)}</span></button>`).join("")}</div></div>
        <div class="table-wrap"><table><thead><tr>
          <th style="width:34px"><input type="checkbox" id="sel-all" aria-label="select all"></th>
          ${[["last_status", "t.c.status"], ["name", "t.c.test"], ["suite", "t.c.suite"], ["area", "t.c.area"], ["", "t.c.markers"], ["class", "t.c.class"], ["pass_rate", "t.c.pass", 1], ["avg_duration", "t.c.time", 1], ["", "t.c.history"]]
            .map(([k, l, n]) => `<th class="${k ? "sort" : ""} ${n ? "num" : ""} ${f.sort === k ? "sorted" + (f.dir > 0 ? " asc" : "") : ""}" data-sort="${k}">${t(l)}</th>`).join("")}<th></th></tr></thead>
          <tbody id="t-body"></tbody></table></div>
        <div id="t-more"></div>
      </div>
      <div id="bulk"></div>`;
    const draw = () => {
      const qq = f.q.toLowerCase();
      const rows = tests.filter(x => (!qq || x.test_id.toLowerCase().includes(qq)) && (!f.suite || x.suite === f.suite) && (!f.area || x.area === f.area)
        && (!f.classes.size || f.classes.has(x.class)) && (!f.statuses.size || f.statuses.has(x.last_status))
        && (!f.markers.size || (x.markers || []).some(m => f.markers.has(m))));
      if (f.sort) rows.sort((a, b) => { const x = a[f.sort] ?? "", y = b[f.sort] ?? ""; return (x > y ? 1 : x < y ? -1 : 0) * f.dir; });
      const shown = rows.slice(0, f.limit);
      if ($("#t-num")) $("#t-num").textContent = nf(rows.length);
      $("#t-body").innerHTML = shown.map(x => `<tr data-id="${esc(x.test_id)}" class="${S.sel.has(x.test_id) ? "sel" : ""}">
        <td><input type="checkbox" data-sel ${S.sel.has(x.test_id) ? "checked" : ""} aria-label="select"></td>
        <td>${pill(x.last_status)}</td>
        <td class="clickable" data-test="${esc(x.test_id)}"><div class="tname">${esc(x.name)}</div><div class="tid">${esc(x.test_id)}</div></td>
        <td>${esc(x.suite)}</td><td>${esc(x.area)}</td><td>${(x.markers || []).map(m => `<span class="tag">${esc(m)}</span>`).join("")}</td>
        <td>${pill(x.class)}${why(x)}</td><td class="num mono">${pct(x.pass_rate)}</td><td class="num mono">${dur(x.avg_duration)}</td>
        <td>${hist(x.history)}</td>
        <td><button class="play" data-play="${esc(x.test_id)}" title="${esc(t("t.run_one"))}" aria-label="${esc(t("t.run_one"))}">${icon("i-play")}</button></td></tr>`).join("")
        || `<tr><td colspan="11">${empty(t("t.nothing"), t("t.nothing_p"))}</td></tr>`;
      $("#t-more").innerHTML = rows.length > shown.length ? `<div class="row" style="justify-content:center;margin-top:16px"><button class="btn ghost sm" id="more">${t("t.more", { n: rows.length - shown.length })}</button></div>` : `<p class="small muted" style="margin-top:12px">${t("t.count", { n: rows.length, t: tests.length })}</p>`;
      const more = $("#more"); if (more) more.onclick = () => { f.limit += 300; draw(); };
      drawBulk();
    };
    const drawBulk = () => {
      $("#bulk").innerHTML = S.sel.size ? `<div class="bulk"><b>${t("t.selected", { n: S.sel.size })}</b><span class="spacer"></span>
        <input class="input" id="b-branch" value="${esc(S.settings.base_branch || "main")}" style="width:180px;color:var(--c-ink)">
        <button class="btn" id="b-run">${icon("i-play")}${t("common.run")}</button>
        <select class="input" id="b-room" style="color:var(--c-ink)"><option value="">${t("t.toroom")}</option>${rooms.map(r => `<option value="${r.id}">${esc(r.name)}</option>`).join("")}<option value="new">${t("t.newroom")}</option></select>
        <button class="btn ghost sm" id="b-clear">${t("t.reset")}</button></div>` : "";
      if (!S.sel.size) return;
      $("#b-clear").onclick = () => { S.sel.clear(); draw(); };
      $("#b-run").onclick = async () => { const run = await post("/launch", { branch: $("#b-branch").value, test_ids: [...S.sel] }).catch(fail); if (run) openRun(run.id); };
      $("#b-room").onchange = async e => {
        let id = e.target.value;
        if (!id) return;
        if (id === "new") {
          const name = prompt(t("t.roomname"));
          if (!name) return;
          id = (await post("/rooms", { name, test_ids: [...S.sel] })).id;
        } else await post(`/rooms/${id}/tests`, { test_ids: [...S.sel] });
        toast(`${icon("i-room")}<span>${t("t.added", { n: S.sel.size })}</span>`);
        S.sel.clear(); location.hash = "#/rooms";
      };
    };
    draw();
    $("#f-q").oninput = e => { f.q = e.target.value; f.limit = 200; draw(); };
    $("#f-suite").onchange = e => { f.suite = e.target.value; draw(); };
    $("#f-area").onchange = e => { f.area = e.target.value; draw(); };
    $$("[data-set]", page).forEach(c => c.addEventListener("click", e => {
      const ch = e.target.closest(".chip"); if (!ch) return;
      const set = f[c.dataset.set]; set.has(ch.dataset.v) ? set.delete(ch.dataset.v) : set.add(ch.dataset.v);
      ch.classList.toggle("on"); draw();
    }));
    $$("th.sort", page).forEach(th => th.onclick = () => {
      const k = th.dataset.sort; f.dir = f.sort === k ? -f.dir : 1; f.sort = k;
      $$("th", page).forEach(x => x.classList.remove("sorted", "asc")); th.classList.add("sorted"); if (f.dir > 0) th.classList.add("asc");
      draw();
    });
    $("#sel-all").onchange = e => { $$("#t-body tr[data-id]").forEach(tr => e.target.checked ? S.sel.add(tr.dataset.id) : S.sel.delete(tr.dataset.id)); draw(); };
    $("#t-body").addEventListener("change", e => {
      if (!e.target.matches("[data-sel]")) return;
      const id = e.target.closest("tr").dataset.id;
      e.target.checked ? S.sel.add(id) : S.sel.delete(id);
      e.target.closest("tr").classList.toggle("sel", e.target.checked); drawBulk();
    });
    $("#t-body").addEventListener("click", async e => {
      const p = e.target.closest("[data-play]");
      if (p) { e.stopPropagation(); const run = await post("/launch", { test_ids: [p.dataset.play] }).catch(fail); if (run) openRun(run.id); }
    });
  };

  // ---------------------------------------------------------------- testing rooms
  pages.rooms = async () => {
    const [rooms, rels] = await Promise.all([api("/rooms"), api("/releases")]);
    const consoleFor = r => {
      const live = [...S.active.values()].filter(x => x.room_id === r.id).sort((a, b) => b.id - a.id)[0];
      const id = live?.id || S.roomRun[r.id] || r.last_run?.id;
      return id ? `<div data-console="${id}"></div>` : `<div class="console idle"><p class="muted small">${t("rm.console_idle")}</p></div>`;
    };
    const groupTests = tests => {
      const g = new Map();
      tests.forEach(x => { const k = x.ticket || ""; if (!g.has(k)) g.set(k, []); g.get(k).push(x); });
      return [...g.entries()].sort((a, b) => (a[0] === "") - (b[0] === "") || a[0].localeCompare(b[0]));
    };
    page.innerHTML = `
      ${hero(t("rm.title"), t("rm.sub"), `<button class="btn" id="room-new">${icon("i-plus")}${t("rm.new")}</button>`)}
      <section class="rooms">${rooms.map(r => {
        const suites = [...new Set(r.tests.map(x => x.suite).filter(Boolean))].sort();
        return `<div class="card room" data-room="${r.id}">
          <div class="card-head"><div><h3>${esc(r.name)}</h3><div class="sub">${esc(r.description)}</div></div>
            <button class="play lg" data-play-all title="${esc(t("rm.playall"))}" aria-label="${esc(t("rm.playall"))}">${icon("i-play")}</button></div>
          <div class="room-grid">
            <div class="room-left">
              <div class="row small muted">${icon("i-branch")} <input class="input slim" data-room-branch value="${esc(r.branch)}"> · ${t("rm.n", { n: r.tests.length })}</div>
              ${suites.length ? `<p class="small muted" style="margin:14px 0 6px">${t("rm.suites")}</p><div class="chips">${suites.map(s => `<button class="chip play-chip" data-play-suite="${esc(s)}">${icon("i-play")}${esc(s)}</button>`).join("")}</div>` : ""}
              <div class="row" style="margin-top:12px"><select class="input slim" data-release><option value="">${t("rm.release")}</option>${rels.filter(x => x.status !== "shipped").map(x => `<option value="${x.id}">${esc(x.version)} · ${esc(x.branch)}</option>`).join("")}</select></div>
              ${groupTests(r.tests).map(([ticket, list]) => `
                <div class="ticket">
                  <div class="ticket-head">${ticket ? `<span class="ticket-key">${esc(ticket)}</span>` : `<span class="muted small">${t("rm.no_ticket")}</span>`}
                    <span class="spacer"></span><button class="play" data-play-ids="${esc(list.map(x => x.test_id).join("\n"))}" title="${esc(ticket ? t("rm.ticket", { k: ticket }) : t("common.run"))}">${icon("i-play")}</button></div>
                  <ul class="list-clean">${list.map(x => `<li><span style="min-width:0" class="clickable" data-test="${esc(x.test_id)}"><div class="tname">${short(x.test_id)}</div><div class="tid">${esc(x.test_id)}</div></span>
                    <span class="row nowrap">${pill(x.last_status)}<button class="play sm" data-play-ids="${esc(x.test_id)}" aria-label="${esc(t("t.run_one"))}">${icon("i-play")}</button>
                    <button class="icon-btn sm" data-ticket="${esc(x.test_id)}" title="${esc(t("rm.set_ticket"))}">#</button>
                    <button class="icon-btn sm" data-room-rm="${esc(x.test_id)}" title="${esc(t("rm.remove"))}" aria-label="${esc(t("rm.remove"))}">${icon("i-x")}</button></span></li>`).join("")}</ul>
                </div>`).join("")}
              <textarea class="input" data-room-ids rows="2" dir="ltr" placeholder="${esc(t("rm.paste"))}" style="margin-top:14px"></textarea>
              <div class="row" style="margin-top:10px"><input class="input slim" data-room-ticket placeholder="${esc(t("rm.ticket_ph"))}" style="flex:1"><button class="btn sm ghost" data-room-add>${icon("i-plus")}${t("rm.attach")}</button></div>
              <button class="btn sm ghost" data-room-del style="margin-top:14px">${t("rm.delete")}</button>
            </div>
            <div class="room-console" data-console-slot>${consoleFor(r)}</div>
          </div>
        </div>`;
      }).join("") || empty(t("rm.none"), t("rm.none_p"))}</section>`;
    mountConsoles();
    $("#room-new").onclick = async () => {
      const name = prompt(t("t.roomname")); if (!name) return;
      await post("/rooms", { name, branch: S.settings.base_branch }); route(true);
    };
    const showRun = (card, run) => {
      S.roomRun[card.dataset.room] = run.id;
      const slot = card.querySelector("[data-console-slot]");
      slot.innerHTML = `<div data-console="${run.id}"></div>`;
      mountConsoles(slot);
      conUpdate(run);
    };
    $$("[data-release]").forEach(s => s.onchange = async () => {
      if (!s.value) return;
      const card = s.closest("[data-room]");
      const run = await post(`/releases/${s.value}/verify`, { room_id: +card.dataset.room }).catch(fail);
      s.value = "";
      if (run) showRun(card, run);
    });
    page.querySelector(".rooms")?.addEventListener("click", async e => {
      const card = e.target.closest("[data-room]"); if (!card) return;
      const id = card.dataset.room, branch = card.querySelector("[data-room-branch]").value;
      try {
        if (e.target.closest("[data-play-all]")) return showRun(card, await post(`/rooms/${id}/play`, { branch }));
        const ids = e.target.closest("[data-play-ids]");
        if (ids) return showRun(card, await post(`/rooms/${id}/play`, { branch, test_ids: ids.dataset.playIds.split("\n") }));
        const su = e.target.closest("[data-play-suite]");
        if (su) {
          const room = rooms.find(r => r.id === +id);
          return showRun(card, await post(`/rooms/${id}/play`, { branch, test_ids: room.tests.filter(x => x.suite === su.dataset.playSuite).map(x => x.test_id) }));
        }
        const tk = e.target.closest("[data-ticket]");
        if (tk) {
          const v = prompt(t("rm.set_ticket"));
          if (v === null) return;
          await api(`/rooms/${id}/tests`, { method: "PATCH", body: { test_ids: [tk.dataset.ticket], ticket: v } }); return route(true);
        }
        const rm = e.target.closest("[data-room-rm]");
        if (rm) { await api(`/rooms/${id}/tests`, { method: "DELETE", body: { test_ids: [rm.dataset.roomRm] } }); return route(true); }
        if (e.target.closest("[data-room-add]")) {
          const list = card.querySelector("[data-room-ids]").value.split(/\n|,/).map(s => s.trim()).filter(Boolean);
          await post(`/rooms/${id}/tests`, { test_ids: list, ticket: card.querySelector("[data-room-ticket]").value }); return route(true);
        }
        if (e.target.closest("[data-room-del]") && confirm(t("rm.delete_q"))) { await api(`/rooms/${id}`, { method: "DELETE" }); route(true); }
      } catch (err) { fail(err); }
    });
    $$("[data-room-branch]").forEach(i => i.onchange = () => api(`/rooms/${i.closest("[data-room]").dataset.room}`, { method: "PATCH", body: { branch: i.value } }));
  };

  // ---------------------------------------------------------------- releases
  pages.releases = async () => {
    const rels = await api("/releases");
    const order = ["planned", "verifying", "approved", "shipped"];
    page.innerHTML = `
      ${hero(t("rl.title"), t("rl.sub"))}
      <section class="grid g-auto">${rels.map(r => {
        const idx = r.status === "blocked" ? 2 : order.indexOf(r.status);
        const lr = r.last_run, rate = lr && lr.passed + lr.failed ? (100 * lr.passed) / (lr.passed + lr.failed) : null;
        const live = lr && ["queued", "running"].includes(lr.status);
        return `<div class="card lift" data-rel="${r.id}">
          <div class="card-head"><div><h3 style="font-size:30px">${esc(r.version)}</h3><div class="sub">${icon("i-branch")} ${esc(r.branch)}${r.target_date ? " · " + t("rl.until", { d: esc(r.target_date) }) : ""}</div></div>${pill(r.status)}</div>
          <p style="margin:0">${esc(r.notes)}</p>
          <div class="steps">${order.map((s, i) => `<span class="${i < idx ? "done" : i === idx ? (r.status === "blocked" ? "bad" : r.status === "shipped" ? "done" : "cur") : ""}" title="${esc(label(s))}"></span>`).join("")}</div>
          <div class="row between"><div><div class="small muted">${t("rl.gate")}</div><b class="mono">≥ ${nf(r.gate, 1)}%</b></div>
            <div><div class="small muted">${t("rl.last")}</div><b class="mono">${pct(rate, 1)}</b></div>
            <div><div class="small muted">${t("rl.suites")}</div><b>${r.suites?.length ? esc(r.suites.join(", ")) : t("rl.full")}</b></div></div>
          ${lr ? (live ? `<div style="margin-top:14px" data-console="${lr.id}"></div>` : `<div style="margin-top:14px">${runBar(lr)}</div><p class="small muted"><a href="javascript:void 0" data-open-run="${lr.id}">${t("rl.runline", { id: lr.id, p: lr.passed, f: lr.failed, a: ago(lr.started_at) })}</a></p>`) : ""}
          <div class="row" style="margin-top:16px">
            ${r.status !== "shipped" ? `<button class="btn" data-verify>${icon("i-play")}${t("rl.verify")}</button>` : ""}
            ${r.status === "approved" ? `<button class="btn dark" data-ship>${icon("i-rocket")}${t("rl.ship")}</button>` : ""}
            ${r.status === "blocked" ? `<a class="btn ghost sm" href="#/money">${t("rl.why")} ${arrow()}</a>` : ""}</div>
        </div>`;
      }).join("")}
        <form class="card" id="rel-new"><h3>${t("rl.new")}</h3><div class="form-grid" style="margin-top:14px">
          <label class="field">${t("rl.version")}<input class="input" name="version" required placeholder="2.6.0"></label>
          <label class="field">${t("rl.branch")}<input class="input" name="branch" value="${esc(S.settings.base_branch || "main")}"></label>
          <label class="field">${t("rl.date")}<input class="input" type="date" name="target_date"></label>
          <label class="field">${t("rl.gate_pct")}<input class="input" type="number" name="gate" value="95" min="0" max="100" step="0.5"></label></div>
          <label class="field" style="margin-top:14px">${t("rl.suites_in")}<input class="input" name="suites"></label>
          <label class="field" style="margin-top:14px">${t("rl.notes")}<input class="input" name="notes"></label>
          <button class="btn" style="margin-top:18px">${icon("i-plus")}${t("rl.create")}</button></form>
      </section>`;
    mountConsoles();
    page.querySelector(".grid").addEventListener("click", async e => {
      const card = e.target.closest("[data-rel]"); if (!card) return;
      const id = card.dataset.rel;
      if (e.target.closest("[data-verify]")) { const run = await post(`/releases/${id}/verify`).catch(fail); if (run) route(true); }
      if (e.target.closest("[data-ship]")) { await api(`/releases/${id}`, { method: "PATCH", body: { status: "shipped" } }); route(true); }
    });
    $("#rel-new").onsubmit = async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      d.suites = d.suites ? d.suites.split(",").map(s => s.trim()).filter(Boolean) : [];
      await post("/releases", d).catch(fail); route(true);
    };
  };

  // ---------------------------------------------------------------- coverage
  pages.coverage = async () => {
    const [c, f] = await Promise.all([api("/coverage"), api("/features")]);
    const FS = ["passing", "failing", "not_run", "gap"];
    const seg = cnt => FS.filter(k => cnt[k]).map(k => `<i class="fs-${k}" style="flex:${cnt[k]}"></i>`).join("");
    const features = !f.configured ? empty(t("fc.none"), t("fc.none_p", { file: f.file })) : `
      <div class="fc-head">
        <div class="fc-big"><b>${pct(f.total, 1)}</b><span>${t("fc.covered")}</span><small>${t("fc.of", { c: f.counts.passing + f.counts.failing, n: f.scenarios })}</small></div>
        <div class="gauges fc-gauges">${FS.map(k => `<span class="fs-${k}"><b>${f.counts[k]}</b><span>${t("fc." + k)}</span></span>`).join("")}</div>
      </div>
      <div class="fc-grid">${f.features.map(x => {
        const c = x.counts, badge = c.failing ? ["failed", t("fc.n_failing", { n: c.failing })]
          : c.gap ? ["skipped", t("fc.n_gap", { n: c.gap })] : c.not_run ? ["skipped", t("fc.n_not_run", { n: c.not_run })]
          : ["passed", t("fc.all_green")];
        return `
        <details class="card fc-card">
          <summary>
            <div class="fc-top"><h3>${esc(x.name)}</h3><span class="pill ${badge[0]}">${badge[1]}</span></div>
            <div class="fc-num"><b>${Math.round(x.percent ?? 0)}</b><small>%</small><span>${t("fc.scen", { c: c.passing + c.failing, n: x.total })}</span></div>
            <div class="fc-bar">${seg(c)}</div>
            <div class="fc-foot mono">${esc(x.owner || x.id || "")}</div>
          </summary>
          <ul class="fc-scen">${x.scenarios.map(s => `<li><i class="dot fs-${s.state}"></i><span>${esc(s.title)}
            <span class="small muted">${s.tests.length ? s.tests.map(tt => `<a href="javascript:void 0" data-test="${esc(tt.test_id)}" class="mono">${short(tt.test_id)}</a>`).join(" · ") : t("fc.no_tests")}</span></span>
            <span class="small fc-st fs-${s.state}">${t("fc." + s.state)}</span></li>`).join("")}</ul>
        </details>`; }).join("")}</div>`;
    page.innerHTML = `
      ${hero(t("cv.title"), t("cv.sub"))}
      <h2 class="section-title">${t("fc.title")}</h2><p class="small muted" style="margin:-6px 0 18px">${t("fc.sub", { file: f.file })}</p>
      <section style="margin-bottom:40px">${features}</section>
      <h2 class="section-title">${t("fc.code")}</h2><p class="small muted" style="margin:-6px 0 14px">${t("fc.code_sub")}</p>
      <section class="grid g-7-5">
        <div class="card"><div class="card-head"><div><h3>${t("cv.trend")}</h3><div class="sub">${t("cv.trend_sub", { n: c.trend.length })}</div></div></div><div id="cov-trend"></div></div>
        <div class="card"><div class="row" style="gap:28px"><div class="ring" style="--p:${c.total || 0}"><div>${pct(c.total, 1)}</div></div>
          <div><div class="small muted">${t("cv.now")}</div><div class="big-num md">${pct(c.total, 1)}</div>
          <div>${c.delta == null ? "" : `<span class="${c.delta >= 0 ? "delta-up" : "delta-down"}">${c.delta >= 0 ? "▲" : "▼"} ${nf(Math.abs(c.delta), 1)} ${t("cv.pp")}</span> ${t("ov.cov_prev")}`}</div></div></div>
          <label class="field" style="margin-top:24px">${t("cv.goal")}<input class="input" id="cov-goal" type="number" value="${c.goal}" min="0" max="100"></label></div>
      </section>
      <section class="card" style="margin-top:22px"><div class="card-head"><div><h3>${t("cv.areas")}</h3><div class="sub">${t("cv.areas_sub", { g: c.goal })}</div></div></div><div id="cov-areas"></div></section>`;
    Charts.line($("#cov-trend"), c.trend.map(x => ({ label: dayLabel(x.ts.slice(0, 10)), value: x.percent, tip: `<b>${x.ts.slice(0, 10)}</b><br>${pct(x.percent, 1)} · ${esc(x.branch)}` })), { goal: c.goal, fmt: v => pct(v) });
    Charts.hbars($("#cov-areas"), c.areas.map(a => ({
      name: a.area, value: pct(a.percent, 1), href: `#/tests${qs({ area: a.area })}`,
      parts: [{ v: a.percent, color: a.percent >= c.goal ? "var(--c-ink)" : "var(--c-accent)" }],
      tip: `<b>${esc(a.area)}</b><br>${pct(a.percent, 1)} · ${a.percent >= c.goal ? t("cv.reached") : t("cv.left", { n: nf(c.goal - a.percent, 1) })}`,
    })), { max: 100, goal: c.goal });
    $("#cov-goal").onchange = async e => { await api("/settings", { method: "PUT", body: { coverage_goal: +e.target.value } }); route(true); };
  };

  // ---------------------------------------------------------------- settings & theme studio
  const TOKENS = [
    ["--c-bg", "tok.bg"], ["--c-surface", "tok.surface"], ["--c-raised", "tok.raised"], ["--c-ink", "tok.ink"], ["--c-muted", "tok.muted"],
    ["--c-border", "tok.border"], ["--c-hair", "tok.hair"], ["--c-accent", "tok.accent"], ["--c-accent-ink", "tok.accent_ink"],
    ["--c-side", "tok.side"], ["--c-side-ink", "tok.side_ink"],
    ["--c-pass", "tok.pass"], ["--c-fail", "tok.fail"], ["--c-flaky", "tok.flaky"], ["--c-skip", "tok.skip"], ["--c-run", "tok.run"],
  ];
  const PRESETS = {
    editorial: { "--c-bg": "#F4F3F0", "--c-surface": "#FFFFFF", "--c-raised": "#FFFFFF", "--c-ink": "#17171A", "--c-muted": "#8A877F", "--c-border": "#E4E1DA", "--c-hair": "#ECE9E3", "--c-accent": "#5148E6", "--c-accent-ink": "#FFFFFF", "--c-side": "#F4F3F0", "--c-side-ink": "#17171A" },
    mustard: { "--c-bg": "#ECEAE5", "--c-surface": "#F6F5F2", "--c-raised": "#FFFFFF", "--c-ink": "#141414", "--c-muted": "#5F5B54", "--c-border": "#1B1B1B", "--c-hair": "#D6D2CA", "--c-accent": "#E2B547", "--c-accent-ink": "#141414", "--c-side": "#141414", "--c-side-ink": "#F3F1EC" },
    graphite: { "--c-bg": "#121212", "--c-surface": "#1C1C1C", "--c-raised": "#262626", "--c-ink": "#F2F0EB", "--c-muted": "#A39E95", "--c-border": "#3A3A3A", "--c-hair": "#2C2C2C", "--c-accent": "#E2B547", "--c-accent-ink": "#141414", "--c-side": "#0A0A0A", "--c-side-ink": "#F2F0EB" },
    mint: { "--c-bg": "#E6EEEA", "--c-surface": "#F3F7F5", "--c-raised": "#FFFFFF", "--c-ink": "#10201A", "--c-muted": "#4F6159", "--c-border": "#10201A", "--c-hair": "#CBD9D2", "--c-accent": "#3CCB97", "--c-accent-ink": "#08160F", "--c-side": "#10201A", "--c-side-ink": "#EAF4EF" },
    lavender: { "--c-bg": "#ECEAF4", "--c-surface": "#F6F5FB", "--c-raised": "#FFFFFF", "--c-ink": "#17142B", "--c-muted": "#5D5A73", "--c-border": "#17142B", "--c-hair": "#D7D3E8", "--c-accent": "#A58BFF", "--c-accent-ink": "#120E26", "--c-side": "#17142B", "--c-side-ink": "#EEEBFA" },
    coral: { "--c-bg": "#F2ECE8", "--c-surface": "#FAF6F3", "--c-raised": "#FFFFFF", "--c-ink": "#1E1411", "--c-muted": "#6B5A54", "--c-border": "#1E1411", "--c-hair": "#E2D5CE", "--c-accent": "#FF8A65", "--c-accent-ink": "#1E1411", "--c-side": "#1E1411", "--c-side-ink": "#FBEFEA" },
  };
  const FONTS_D = ["Inter", "Montserrat", "Unbounded", "Space Grotesk", "Syne", "Manrope", "Rubik"];
  const FONTS_B = ["Mulish", "Manrope", "Inter", "Nunito Sans", "IBM Plex Sans", "Rubik"];
  const DEFAULT_THEME = { ...PRESETS.editorial, "--c-pass": "#4E9F72", "--c-fail": "#E5484D", "--c-flaky": "#EE8A3C", "--c-skip": "#9C98A6", "--c-run": "#5148E6", display: "Inter", body: "Inter", "--radius": 28, "--border-w": 1, "--motion": 1 };

  function applyTheme(th) {
    const root = document.documentElement.style;
    for (const [k, v] of Object.entries(th)) {
      if (!k.startsWith("--")) continue;
      root.setProperty(k, ["--radius", "--border-w"].includes(k) ? v + "px" : String(v));
    }
    // the OS "reduce motion" setting wins over the theme: no count-ups, no transitions
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) root.setProperty("--motion", "0");
    // Rubik carries the Hebrew (and Cyrillic) glyphs the Latin display fonts lack
    root.setProperty("--font-display", `"${th.display}", "Rubik", "Arial Black", system-ui, sans-serif`);
    root.setProperty("--font-body", `"${th.body}", "Rubik", "Segoe UI", system-ui, sans-serif`);
    const fams = [...new Set([th.display, th.body, "Rubik"])].map(f => `family=${f.replace(/ /g, "+")}:wght@400;500;600;700;800`).join("&");
    $("#font-link").href = `https://fonts.googleapis.com/css2?${fams}&family=JetBrains+Mono:wght@400;600&display=swap`;
  }
  const currentTheme = () => ({ ...DEFAULT_THEME, ...(S.settings.theme || {}), ...(!S.settings.theme_locked ? JSON.parse(localStorage.getItem("qa-theme") || "{}") : {}) });

  pages.settings = async () => {
    S.settings = await api("/settings");
    const th = currentTheme(), locked = !!S.settings.theme_locked, dis = locked ? "disabled" : "";
    page.innerHTML = `
      ${hero(t("s.title"), t("s.sub"))}
      <section class="card">
        <div class="card-head"><div><h3>${t("s.theme")}</h3><div class="sub">${locked ? t("s.locked") : t("s.draft")}</div></div>
          <div class="row">${locked ? `<button class="btn ghost" id="th-unlock">${icon("i-unlock")}${t("s.unlock")}</button>` :
            `<button class="btn ghost" id="th-reset">${t("s.reset")}</button><button class="btn ghost" id="th-save">${t("s.save_team")}</button><button class="btn dark" id="th-lock">${icon("i-lock")}${t("s.lock")}</button>`}</div></div>
        ${locked ? `<div class="locked-note">${icon("i-lock")} ${t("s.locked_note")}</div>` : ""}
        <p class="small muted" style="margin:18px 0 10px">${t("s.presets")}</p>
        <div class="row">${Object.entries(PRESETS).map(([n, p]) => `<button class="preset" data-preset="${n}" ${dis}><span class="sw"><i style="background:${p["--c-bg"]}"></i><i style="background:${p["--c-ink"]}"></i><i style="background:${p["--c-accent"]}"></i></span>${t("preset." + n)}</button>`).join("")}</div>
        <p class="small muted" style="margin:22px 0 10px">${t("s.colors")}</p>
        <div class="swatches">${TOKENS.map(([k, l]) => `<label class="swatch"><input type="color" data-tok="${k}" value="${esc(th[k])}" ${dis}><span><div class="k">${t(l)}</div><div class="h" dir="ltr">${k} · ${esc(th[k])}</div></span></label>`).join("")}</div>
        <div class="form-grid" style="margin-top:22px">
          <label class="field">${t("s.f_display")}<select class="input" data-key="display" ${dis}>${FONTS_D.map(x => `<option ${x === th.display ? "selected" : ""}>${x}</option>`).join("")}</select></label>
          <label class="field">${t("s.f_body")}<select class="input" data-key="body" ${dis}>${FONTS_B.map(x => `<option ${x === th.body ? "selected" : ""}>${x}</option>`).join("")}</select></label>
          <label class="field">${t("s.radius")}: <span id="v-radius">${th["--radius"]}px</span><input type="range" min="0" max="34" data-key="--radius" value="${th["--radius"]}" ${dis}></label>
          <label class="field">${t("s.border")}: <span id="v-border-w">${th["--border-w"]}px</span><input type="range" min="0" max="3" step="0.5" data-key="--border-w" value="${th["--border-w"]}" ${dis}></label>
          <label class="field">${t("s.motion")}: <span id="v-motion">${th["--motion"]}×</span><input type="range" min="0" max="1.5" step="0.25" data-key="--motion" value="${th["--motion"]}" ${dis}></label>
        </div>
      </section>

      <section class="grid g2" style="margin-top:22px">
        <form class="card" id="cfg"><h3>${t("s.runner")}</h3><p class="sub muted small">${t("s.runner_sub")}</p>
          <div class="form-grid" style="margin-top:14px">
            <label class="field" style="grid-column:1/-1">${t("s.repo")}<input class="input" name="repo_path" dir="ltr" value="${esc(S.settings.repo_path)}" placeholder="/home/you/project"></label>
            <label class="field">${t("s.base")}<input class="input" name="base_branch" dir="ltr" value="${esc(S.settings.base_branch)}"></label>
            <label class="field">${t("s.python")}<input class="input" name="python" dir="ltr" value="${esc(S.settings.python)}" placeholder="${esc(t("s.python_ph"))}"></label>
            <label class="field">${t("s.args")}<input class="input" name="extra_args" dir="ltr" value="${esc(S.settings.extra_args)}"></label>
            <label class="field">${t("s.parallel")}<input class="input" type="number" min="1" max="16" name="max_parallel" value="${S.settings.max_parallel}"></label>
            <label class="field" style="grid-column:1/-1">${t("s.url")}<input class="input" name="console_url" dir="ltr" value="${esc(S.settings.console_url)}"></label>
          </div>
          <label class="switch" style="margin-top:16px"><input type="checkbox" name="use_worktrees" ${S.settings.use_worktrees ? "checked" : ""}>${t("s.worktrees")}</label>
          <h3 style="margin-top:26px">${t("s.money")}</h3>
          <div class="form-grid" style="margin-top:12px">
            <label class="field">${t("s.headcount")}<input class="input" type="number" name="headcount" value="${S.settings.headcount}"></label>
            <label class="field">${t("s.periods")}<input class="input" type="number" name="pay_periods" value="${S.settings.pay_periods}"></label>
            <label class="field">${t("s.currency")}<input class="input" name="currency" value="${esc(S.settings.currency)}"></label></div>
          <button class="btn" style="margin-top:20px">${t("common.save")}</button></form>
        <div class="card"><h3>${t("s.rules")}</h3><p class="sub muted small">${t("s.rules_sub")}</p>
          <textarea class="input" id="rules" rows="12" dir="ltr" style="margin-top:12px">${esc(JSON.stringify(S.settings.impact_rules, null, 2))}</textarea>
          <button class="btn" id="rules-save" style="margin-top:12px">${t("s.rules_save")}</button>
          <h3 style="margin-top:26px">${t("s.connect")}</h3>
          <pre class="log" dir="ltr"># qa-console installed in the project's venv
QA_CONSOLE_URL=${esc(location.origin)} pytest

# not installed
PYTHONPATH=/path/to/qa-console QA_CONSOLE_URL=${esc(location.origin)} \\
  pytest -p qa_console.pytest_plugin

# CI, on every push
curl -X POST ${esc(location.origin)}/api/hooks/push \\
  -H 'Content-Type: application/json' \\
  -d '{"branch":"$BRANCH","author":"$AUTHOR"}'</pre></div>
      </section>`;

    const save = d => { localStorage.setItem("qa-theme", JSON.stringify(d)); applyTheme({ ...DEFAULT_THEME, ...d }); };
    let draft = { ...th };
    $$("[data-tok]").forEach(i => i.oninput = () => { draft[i.dataset.tok] = i.value; i.closest(".swatch").querySelector(".h").textContent = `${i.dataset.tok} · ${i.value}`; save(draft); });
    $$("[data-key]").forEach(i => i.oninput = () => {
      draft[i.dataset.key] = i.type === "range" ? +i.value : i.value;
      const lbl = $("#v-" + i.dataset.key.replace(/^--/, "")); if (lbl) lbl.textContent = i.value + (i.dataset.key === "--motion" ? "×" : "px");
      save(draft);
    });
    $$("[data-preset]").forEach(b => b.onclick = () => { draft = { ...draft, ...PRESETS[b.dataset.preset] }; save(draft); route(true); });
    const put = async body => { S.settings = await api("/settings", { method: "PUT", body }); };
    if ($("#th-reset")) $("#th-reset").onclick = () => { localStorage.removeItem("qa-theme"); draft = { ...DEFAULT_THEME, ...(S.settings.theme || {}) }; applyTheme(draft); route(true); };
    if ($("#th-save")) $("#th-save").onclick = async () => { await put({ theme: draft }); localStorage.removeItem("qa-theme"); toast(`${icon("i-check")}<span>${t("s.theme_saved")}</span>`); };
    if ($("#th-lock")) $("#th-lock").onclick = async () => { await put({ theme: draft, theme_locked: true }); localStorage.removeItem("qa-theme"); toast(`${icon("i-lock")}<span>${t("s.theme_locked")}</span>`); route(true); };
    if ($("#th-unlock")) $("#th-unlock").onclick = async () => { await put({ theme_locked: false }); route(true); };
    $("#cfg").onsubmit = async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      d.use_worktrees = e.target.use_worktrees.checked;
      ["max_parallel", "headcount", "pay_periods"].forEach(k => d[k] = +d[k]);
      await put(d).catch(fail); toast(`${icon("i-check")}<span>${t("s.saved")}</span>`);
    };
    $("#rules-save").onclick = async () => {
      try { await put({ impact_rules: JSON.parse($("#rules").value) }); toast(`${icon("i-check")}<span>${t("s.rules_saved")}</span>`); }
      catch (err) { fail(err instanceof SyntaxError ? t("s.notjson", { e: err.message }) : err); }
    };
  };

  // ------------------------------------------------------------------ chrome: nav, language
  const NAV = [["overview", "i-grid"], ["money", "i-coin"], ["quality", "i-pulse"], ["runs", "i-branch"], ["tests", "i-list"], ["rooms", "i-room"], ["releases", "i-rocket"], ["coverage", "i-shield"], ["settings", "i-brush"]];
  function renderChrome() {
    $(".nav").innerHTML = `<span class="nav-ind" aria-hidden="true"></span>` + NAV.map(([p, i]) => `<a href="#/${p}" data-page="${p}">${icon(i)}<span>${t("nav." + p)}</span></a>`).join("");
    $("#langs").innerHTML = I18N.langs.map(l => `<button class="${l === I18N.lang ? "on" : ""}" data-lang="${l}" aria-label="${esc(t("s.lang"))} ${l}">${l.toUpperCase()}</button>`).join("");
    markNav();
  }
  function markNav() {
    const links = $$(".nav a");
    links.forEach(a => a.classList.toggle("on", a.dataset.page === S.page));
    const on = links.find(a => a.dataset.page === S.page), ind = $(".nav-ind");
    if (on && ind) { ind.style.transform = `translateY(${on.offsetTop}px)`; ind.style.height = on.offsetHeight + "px"; ind.style.opacity = 1; }
  }
  $("#langs").addEventListener("click", e => {
    const b = e.target.closest("[data-lang]"); if (!b) return;
    I18N.setLang(b.dataset.lang);
    Consoles.clear();  // their labels are language-bound; they rebuild from the log on next mount
    $("#live").innerHTML = "";
    renderChrome(); renderLive(); route(false);
  });

  // ------------------------------------------------------------------ router (with view transitions)
  async function route(soft) {
    const [path, query] = (location.hash.slice(2) || "overview").split("?");
    const name = pages[path] ? path : "overview";
    const changed = S.page !== name;
    S.page = name;
    if (!soft) Tip.hide();
    markNav();
    const params = new URLSearchParams(query);
    if (soft && !changed) {
      const y = scrollY;
      page.style.setProperty("--motion", "0");  // live refresh: no entrance animations, keep scroll
      try { await pages[name](params, true); } catch (e) { console.error(e); }
      page.style.removeProperty("--motion");
      scrollTo(0, y);
      return;
    }
    if (changed) $("#drawer").hidden = true;
    const first = !S.rendered;
    S.rendered = true;
    let started = null;
    const render = () => started ??= (async () => {  // runs once, whoever calls it first
      if (changed) scrollTo(0, 0);
      try { await pages[name](params, false); }
      catch (e) { page.innerHTML = empty(t("common.loadfail"), esc(e.message)); }
    })();
    // A view transition calls back only when the browser paints a frame. A background tab, a hidden pane or a
    // headless browser may paint none, which used to leave the page blank: the first page renders directly,
    // and a transition that has not started within 300 ms is skipped.
    if (!first && document.startViewTransition && motionOn() && changed && document.visibilityState === "visible") {
      const vt = document.startViewTransition(render);
      vt.ready.catch(() => {});      // a skipped transition is fine: the page still renders
      vt.finished.catch(() => {});
      const late = setTimeout(() => { if (!started) { vt.skipTransition(); render(); } }, 300);
      await vt.updateCallbackDone.catch(() => {});
      clearTimeout(late);
      await render();
    } else await render();
  }
  window.addEventListener("hashchange", () => route(false));
  window.addEventListener("resize", markNav);
  document.fonts?.ready.then(markNav);  // nav item heights change once web fonts arrive

  // ------------------------------------------------------------------ boot
  (async function boot() {
    try { S.settings = await api("/settings"); } catch { S.settings = {}; }
    applyTheme(currentTheme());
    renderChrome();
    (await api("/active").catch(() => [])).forEach(r => S.active.set(r.id, r));
    renderLive();
    connect();
    route(false);
  })();
})();
