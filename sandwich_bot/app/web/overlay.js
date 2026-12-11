/* Sandwicher in-game overlay */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const S = SW.state, ICON = SW.ICON;
  const COLORS = { toaster: "var(--toaster)", pan: "var(--pan)", board: "var(--board)" };
  let collapsed = false, bannerTimer = null;
  const waitSeen = {};

  function set(el, t) { if (el && el.textContent !== t) el.textContent = t; }
  function hk(slot) { return (S.hotkeys && S.hotkeys[slot]) || (slot === "toggle" ? "⌃⌥P" : "⌃⌥Q"); }

  // ------------------------------------------------------------ build
  document.querySelectorAll("[data-ic]").forEach((el) => { el.outerHTML = ICON[el.dataset.ic] || ""; });
  document.querySelectorAll("[data-logo]").forEach((el) => { el.innerHTML = SW.LOGO; });
  $("#rows").innerHTML = SW.MACHINES.map((m) => `
    <div class="mrow" data-m="${m.key}" style="--mc:${COLORS[m.key]}">
      <div class="row-l"><span>${m.name}</span><span class="c"></span></div>
      <div class="tiles">${[0, 1, 2, 3, 4].map((k) => `<div class="t" data-k="${k}"><span class="f"></span><span class="v"></span></div>`).join("")}</div>
    </div>`).join("");
  $("#strip").innerHTML = SW.MACHINES.map((m) => [0, 1, 2, 3, 4].map((k) => `<i data-m="${m.key}" data-k="${k}" style="--mc:${COLORS[m.key]}"></i>`).join("")).join("");

  // ----------------------------------------------------------- render
  function activityIcon(a) {
    a = (a || "").toLowerCase();
    if (/lever/.test(a)) return "lever";
    if (/buying|collect/.test(a)) return "coins";
    if (/taking|learning/.test(a)) return "route";
    if (/starting (the|toaster|pan|a )/.test(a)) return "play";
    if (/checking|camera/.test(a)) return "eye";
    if (/holding|waiting|every machine/.test(a)) return "clock";
    if (/back|rejoin|joining|opening|switching/.test(a)) return "refresh";
    if (/throw/.test(a)) return "trash";
    return "robot";
  }
  function render() {
    const b = S.bot, ph = b.phase, st = S.status || {};
    const ov = $("#ov");
    ov.dataset.phase = ph;
    const blocked = (ph === "running" || ph === "starting") && st.blocked;
    const pillT = blocked ? "Waiting" : { idle: "Stopped", countdown: (b.countdown && b.countdown.action === "resume") ? "Resuming" : "Starting",
      starting: "Starting", running: "Running", paused: "Paused", stopping: "Stopping" }[ph] || "";
    ov.dataset.blocked = blocked ? "1" : "";
    set($("#pill-t"), pillT);
    set($("#slim-t"), pillT);
    $("#pill .dot").classList.toggle("pulse", ph === "running");
    $("#slim-dot").classList.toggle("pulse", ph === "running");
    // activity
    let a, d = "", ic = "robot", busy = false;
    if (ph === "paused") {
      a = "Paused";
      const r = b.pause_reason || "";
      d = /mouse|keyboard|touch/i.test(r) ? "You used the mouse or keyboard." : /from Sandwicher|hotkey/i.test(r) ? "You paused it." : r;
      ic = "pause";
    } else if (ph === "stopping") { a = "Stopping…"; d = "Letting go of every key and saving."; ic = "stop"; }
    else if (ph === "idle") { a = b.stop_reason ? "Stopped by itself" : "Stopped"; d = b.stop_reason || ""; ic = "stop"; }
    else { a = st.activity || "Switching to Roblox"; d = st.detail || ""; ic = activityIcon(a); busy = true; }
    const icEl = $("#act-ic");
    if (icEl.dataset.ic !== ic) { icEl.dataset.ic = ic; icEl.innerHTML = ICON[ic]; }
    icEl.classList.toggle("busy", busy);
    const aEl = $("#act-a");
    if (aEl.textContent !== a) {
      aEl.classList.add("out");
      clearTimeout(aEl._t);
      aEl._t = setTimeout(() => { aEl.textContent = a; aEl.classList.remove("out"); post(); }, 150);
    }
    const wu = (ph === "running" || ph === "starting") ? st.wait_until : null;
    const w = $("#wait");
    if (wu && wu > SW.now()) {
      if (!waitSeen[wu]) waitSeen[wu] = SW.now();
      w.classList.add("on");
      w.firstElementChild.style.width = `${Math.min(100, 100 * (SW.now() - waitSeen[wu]) / Math.max(1, wu - waitSeen[wu]))}%`;
      d = (d ? d + " · " : "") + `next step in ${SW.hms(wu - SW.now())}`;
    } else w.classList.remove("on");
    set($("#act-d"), d);
    const held = SW.live() ? st.holding : null;
    const hEl = $("#held");
    if (held && SW.FOOD_NAME[held]) {
      const html = `<span class="art">${SW.FOOD_ART[held]}</span>Holding <b>${SW.FOOD_NAME[held]}</b>`;
      if (hEl.innerHTML !== html) hEl.innerHTML = html;
      hEl.classList.add("on");
    } else hEl.classList.remove("on");
    // time
    const ses = SW.session();
    set($("#run"), ses ? SW.hms(ses.run) : "0:00");
    set($("#slim-time"), ses ? SW.hms(ses.run) : "0:00");
    set($("#run-l"), ph === "paused" ? "paused" : ph === "idle" ? "this session" : "running");
    // machines
    const ms = SW.machines();
    for (const m of SW.MACHINES) {
      const row = document.querySelector(`.mrow[data-m="${m.key}"]`);
      const list = ms[m.key];
      const c = SW.counts(list);
      set(row.querySelector(".c"), c.open ? `${c.open} open` : c.cooking === 5 ? "all cooking" : "");
      list.forEach((o, i) => {
        const t = row.querySelector(`.t[data-k="${i}"]`);
        const cls = `t ${o.state}${o.target ? " target" : ""}`;
        if (t.className !== cls) t.className = cls;
        set(t.querySelector(".v"), SW.tileText(o));
        t.querySelector(".f").style.width = o.state === "cooking" ? `${Math.round(o.progress * 100)}%` : "0%";
        const s = document.querySelector(`.strip i[data-m="${m.key}"][data-k="${i}"]`);
        if (s && s.className !== o.state) s.className = o.state;
      });
    }
    const nf = SW.nextFree(ms);
    let open = 0;
    for (const m of SW.MACHINES) open += ms[m.key].filter((o) => o.state === "open").length;
    set($("#f-next"), open ? `${open} open now` : nf ? `${nf.mk === "board" ? "Board" : nf.one + " " + (nf.k + 1)} · ${SW.hms(nf.left)}` : "—");
    set($("#f-del"), ses ? `${ses.delivered} this run` : "0");
    // buttons
    const bp = $("#b-pause");
    const paused = ph === "paused", cd = ph === "countdown";
    bp.className = `b${paused ? " primary" : ""}`;
    const label = paused ? "Resume" : cd ? "Cancel" : "Pause";
    const icn = paused ? "play" : cd ? "x" : "pause";
    if (bp.dataset.l !== label) { bp.dataset.l = label; bp.innerHTML = `${ICON[icn]}<span>${label}</span>`; }
    bp.disabled = ph === "stopping" || ph === "idle";
    $("#b-stop").disabled = ph === "stopping" || ph === "idle";
    set($("#k-toggle-l"), paused ? "resume" : "pause");
    document.querySelectorAll("[data-hk]").forEach((k) => set(k, hk(k.dataset.hk)));
    // countdown
    if (cd && b.countdown) {
      const n = Math.max(0, Math.ceil(b.countdown.end - SW.now()));
      const el = $("#cnum");
      if (el.textContent !== String(n)) { el.textContent = String(n); el.classList.remove("pop"); void el.offsetWidth; el.classList.add("pop"); }
      set($("#ctitle"), { start: "Starting", resume: "Resuming", restart: "Restarting" }[b.countdown.action] || "Starting");
      const bar = $("#cbar");
      if (bar.dataset.k !== String(b.countdown.end)) {
        bar.dataset.k = String(b.countdown.end);
        const left = Math.max(0.05, b.countdown.end - SW.now()), total = b.countdown.total || left;
        bar.style.transition = "none";
        bar.style.strokeDashoffset = String(213.6 * (1 - left / total));
        requestAnimationFrame(() => requestAnimationFrame(() => {
          bar.style.transition = `stroke-dashoffset ${left}s linear`;
          bar.style.strokeDashoffset = "213.6";
        }));
      }
    }
  }
  function banner(text, kind) {
    const el = $("#banner");
    el.textContent = text;
    el.className = `banner on ${kind === "error" ? "error" : ""}`;
    clearTimeout(bannerTimer);
    bannerTimer = setTimeout(() => { el.className = "banner"; post(); }, 6000);
    post();
  }

  // ----------------------------------------------------------- size
  let lastH = 0;
  function post() {
    // (no requestAnimationFrame: it never fires while the panel is hidden)
    setTimeout(() => {
      const h = Math.ceil($("#ov").getBoundingClientRect().height);
      if (h && h !== lastH) { lastH = h; SW.post("overlaySize", { h }); }
    }, 0);
  }
  new ResizeObserver(post).observe($("#ov"));

  // ------------------------------------------------------- controls
  $("#b-pause").addEventListener("click", () => {
    const ph = S.bot.phase;
    if (ph === "paused") SW.post("resume");
    else if (ph === "countdown") SW.post("cancel");
    else SW.post("pause");
  });
  $("#b-stop").addEventListener("click", () => SW.post("stop"));
  function setCollapsed(on, save) {
    collapsed = on;
    $("#ov").classList.toggle("collapsed", on);
    if (save) SW.post("settings", { patch: { overlay: { collapsed: on } } });
    post();
  }
  $("#collapse").addEventListener("click", (e) => { e.stopPropagation(); setCollapsed(true, true); });
  $("#expand").addEventListener("click", (e) => { e.stopPropagation(); setCollapsed(false, true); });
  // drag by the title (or the slim bar)
  let drag = null;
  function startDrag(e) {
    if (e.target.closest("button")) return;
    drag = { x: e.screenX, y: e.screenY, moved: false };
    $("#ov").classList.add("dragging");
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function moveDrag(e) {
    if (!drag) return;
    const dx = e.screenX - drag.x, dy = e.screenY - drag.y;
    if (!dx && !dy) return;
    drag.x = e.screenX; drag.y = e.screenY; drag.moved = true;
    SW.post("overlayDrag", { dx, dy });
  }
  function endDrag() {
    if (!drag) return;
    if (drag.moved) SW.post("overlayDragEnd");
    drag = null;
    $("#ov").classList.remove("dragging");
  }
  for (const id of ["#head", "#slim"]) {
    $(id).addEventListener("pointerdown", startDrag);
    $(id).addEventListener("pointermove", moveDrag);
    $(id).addEventListener("pointerup", endDrag);
    $(id).addEventListener("pointercancel", endDrag);
  }
  $("#slim").addEventListener("dblclick", () => setCollapsed(false, true));

  // ------------------------------------------------------- messages
  SW.on("init", () => { setCollapsed(!!(S.settings && S.settings.overlay && S.settings.overlay.collapsed), false); render(); post(); });
  SW.on("any", (kind, data) => {
    if (kind === "toast") { if (data.kind === "warn" || data.kind === "error") banner(data.text, data.kind); return; }
    if (kind === "hover") { $("#ov").classList.toggle("hover", !!data.on); return; }
    if (["bot", "status", "state", "settings"].includes(kind)) render();
    if (kind === "bot") post();
  });
  setInterval(render, 1000);
  setInterval(() => { if (S.bot.phase === "countdown") render(); }, 200);
  SW.post("ready");
})();
