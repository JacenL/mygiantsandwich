/* Sandwicher main window */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const S = SW.state;
  const ICON = SW.ICON;
  const PERM = {
    screen: { name: "Screen Recording", why: "To see the game. Screenshots stay in memory.", ic: "monitor" },
    accessibility: { name: "Accessibility", why: "To press keys and click inside Roblox.", ic: "cursor" },
    input: { name: "Input Monitoring", why: "To pause when you touch the mouse or keyboard, and for hotkeys.", ic: "hand" },
  };
  let page = "dashboard";
  let askedPerm = false;
  let seenErrors = 0;
  const waitSeen = {};

  // ================================================================ helpers
  function icons(root) {
    $$("[data-ic]", root).forEach((el) => {
      if (el.tagName === "I" || el.tagName === "SPAN") el.outerHTML = ICON[el.dataset.ic] || "";
    });
    $$("[data-logo]", root).forEach((el) => { el.innerHTML = SW.LOGO; });
  }
  function swap(el, html) {               // fade between two texts
    if (!el || el.innerHTML === html) return;
    el.classList.add("out");
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.innerHTML = html; el.classList.remove("out"); }, 170);
  }
  function set(el, text) { if (el && el.textContent !== text) el.textContent = text; }
  function hk(slot) { return (S.hotkeys && S.hotkeys[slot]) || (slot === "toggle" ? "⌃⌥P" : "⌃⌥Q"); }
  function machineName(m, k) {
    const one = { toaster: "Toaster", pan: "Pan", board: "Cutting board" }[m] || m;
    return k == null || m === "board" ? `a ${one.toLowerCase()}` : `${one} ${k + 1}`;
  }
  function totalDelivered(stats) { return Object.values((stats && stats.delivered) || {}).reduce((a, b) => a + b, 0); }
  function allStats() { return (SW.live() ? S.status.stats : S.state.stats) || {}; }
  function missingPerms() { return Object.keys(PERM).filter((k) => !S.perms[k]); }

  // ================================================================= toasts
  function toast(text, kind) {
    kind = kind || "info";
    const ic = { ok: "check", info: "info", warn: "alert", error: "alert" }[kind] || "info";
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.innerHTML = `<span class="ti">${ICON[ic]}</span><div class="tx">${SW.esc(text)}</div>`;
    $("#toasts").appendChild(el);
    const kill = () => { el.classList.add("out"); setTimeout(() => el.remove(), 380); };
    el.addEventListener("click", kill);
    setTimeout(kill, kind === "error" ? 9000 : 5500);
    while ($("#toasts").children.length > 4) $("#toasts").firstChild.remove();
  }

  // ================================================================ confirm
  let cfYes = null;
  function confirmBox(title, text, yes, fn) {
    set($("#cf-title"), title); set($("#cf-text"), text); set($("#cf-yes"), yes || "OK");
    cfYes = fn; $("#confirm").classList.add("open");
  }

  // ============================================================ navigation
  const TITLES = { dashboard: "Dashboard", machines: "Machines", activity: "Activity", settings: "Settings" };
  function go(p) {
    if (!TITLES[p]) return;
    page = p;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === p));
    $$(".page").forEach((s) => s.classList.toggle("active", s.id === `page-${p}`));
    set($("#page-title"), TITLES[p]);
    if (p === "activity") { seenErrors = 0; $("#act-badge").classList.remove("on"); scrollLogEnd(true); }
  }

  // ================================================================== hero
  let lastPhase = null, cdShown = null;
  function renderHero() {
    const b = S.bot, ph = b.phase, hero = $("#hero");
    const status = S.status || {};
    hero.dataset.phase = ph;
    const playing = ph === "running" || ph === "starting";
    $("#ic-play").classList.toggle("off", playing || ph === "stopping");
    $("#ic-pause").classList.toggle("off", !playing);
    const chip = $("#hero-chip");
    chip.className = `chip ${(ph === "starting" || ph === "running") && status.blocked ? "paused" : ph}`;
    chip.querySelector(".dot").classList.toggle("pulse", ph === "running");
    let chipT, title, sub, acts = [];
    const missing = missingPerms();
    if (ph === "idle") {
      const err = b.exit && (b.exit.error || (b.exit.code && b.exit.code !== 0 && !b.stop_reason));
      chipT = missing.length ? "Setup needed" : "Ready";
      title = missing.length ? "Finish setting up" : (err ? "The bot stopped" : "Ready to start");
      if (missing.length) sub = `Sandwicher still needs ${missing.map((k) => PERM[k].name).join(" and ")}.`;
      else if (b.exit && b.exit.text) sub = SW.esc(b.exit.text);
      else if (b.stop_reason) sub = `Stopped: ${SW.esc(b.stop_reason)}`;
      else if (!S.roblox.running) sub = "Open Roblox and join <i>My Giant Sandwich</i>, then press Start.";
      else sub = `Roblox is open. Press Start or <kbd>${hk("toggle")}</kbd>; the bot takes over after a short countdown.`;
      if (missing.length) acts.push(`<button class="btn primary" data-action="setup"><i>${ICON.sparkle}</i>Continue setup</button>`);
      else {
        if (!S.roblox.running) acts.push(`<button class="btn" data-action="${S.settings && S.settings.server_link ? "join" : "open-roblox"}">${ICON.gamepad}${S.robloxInstalled === false ? "Get Roblox" : (S.settings && S.settings.server_link ? "Join my server" : "Open Roblox")}</button>`);
        acts.push(`<button class="btn" data-action="test-once">${ICON.flask}Test run</button>`);
      }
    } else if (ph === "countdown") {
      const what = (b.countdown && b.countdown.action) || "start";
      chipT = { start: "Starting", resume: "Resuming", restart: "Restarting" }[what];
      title = `${chipT} in <span class="num" id="hero-cd">${Math.max(0, Math.ceil(b.countdown.end - SW.now()))}</span>…`;
      sub = what === "restart" ? "The bot quit unexpectedly; it starts again in a moment." : "Let go of the mouse and keyboard. Roblox comes to the front.";
      acts.push(`<button class="btn" data-action="cancel">${ICON.x}Cancel</button>`);
    } else if ((ph === "starting" || ph === "running") && status.blocked) {
      chipT = "Waiting";
      title = "A macOS dialog is in the way";
      sub = "A system dialog is covering Roblox. Answer it yourself (Sandwicher never does). Clicking it does not pause the bot: it carries on by itself.";
      acts.push(`<button class="btn danger" data-action="stop">${ICON.stop}Stop</button>`);
    } else if (ph === "starting" || ph === "running") {
      chipT = ph === "starting" ? "Starting" : "Running";
      title = ph === "starting" ? "Getting ready" : "Keeping your machines cooking";
      sub = SW.esc(status.activity || "Switching to Roblox");
      acts.push(`<button class="btn" data-action="pause">${ICON.pause}Pause</button>`, `<button class="btn danger" data-action="stop">${ICON.stop}Stop</button>`);
    } else if (ph === "paused") {
      chipT = "Paused"; title = "Paused";
      const r = b.pause_reason || "";
      sub = (/mouse|keyboard|touch/i.test(r) ? "You used the mouse or keyboard. " : /from Sandwicher|hotkey/i.test(r) ? "You paused it. " :
        r ? `${SW.esc(r)}. ` : "") + `Resume with <kbd>${hk("toggle")}</kbd> or the button.`;
      acts.push(`<button class="btn primary" data-action="resume">${ICON.play}Resume</button>`, `<button class="btn danger" data-action="stop">${ICON.stop}Stop</button>`);
    } else if (ph === "stopping") {
      chipT = "Stopping"; title = "Stopping…"; sub = "Letting go of every key and saving progress.";
    }
    set($("#hero-chip-t"), chipT);
    if (ph !== lastPhase) { swap($("#hero-title"), title); lastPhase = ph; }
    else if (ph !== "countdown") { if ($("#hero-title").innerHTML !== title) $("#hero-title").innerHTML = title; }
    if ($("#hero-sub").innerHTML !== sub) swap($("#hero-sub"), sub);
    const ah = acts.join("");
    if ($("#hero-actions").innerHTML !== ah) $("#hero-actions").innerHTML = ah;
    $("#big-btn").title = { idle: "Start", countdown: "Cancel", starting: "Pause", running: "Pause", paused: "Resume", stopping: "" }[ph];
    // countdown ring
    const bar = $("#cd-bar");
    if (ph === "countdown" && b.countdown) {
      const key = b.countdown.end;
      if (cdShown !== key) {
        cdShown = key;
        const left = Math.max(0.05, b.countdown.end - SW.now()), total = b.countdown.total || left;
        bar.style.transition = "none";
        bar.style.strokeDashoffset = String(439.8 * (1 - left / total));
        requestAnimationFrame(() => requestAnimationFrame(() => {
          bar.style.transition = `stroke-dashoffset ${left}s linear`;
          bar.style.strokeDashoffset = "439.8";
        }));
      }
    } else cdShown = null;
    // sidebar status
    const col = { running: "var(--good)", starting: "var(--accent)", countdown: "var(--accent)", paused: "var(--warn)", stopping: "var(--bad)" }[ph] || "var(--faint)";
    $("#side-dot").style.color = col;
    $("#side-dot").classList.toggle("pulse", ph === "running");
    set($("#side-status"), chipT);
  }
  let lastCd = null;
  function tickCountdown() {
    const b = S.bot;
    if (b.phase !== "countdown" || !b.countdown) { lastCd = null; return; }
    const n = Math.max(0, Math.ceil(b.countdown.end - SW.now()));
    const el = $("#cd-num");
    if (n !== lastCd) {
      lastCd = n;
      el.textContent = String(n || "");
      el.classList.remove("pop"); void el.offsetWidth; el.classList.add("pop");
      const h = $("#hero-cd"); if (h) h.textContent = String(n);
    }
  }

  // ================================================================ status
  function activityIcon(a) {
    a = (a || "").toLowerCase();
    if (/lever/.test(a)) return "lever";
    if (/buying|collect/.test(a)) return "coins";
    if (/taking|learning/.test(a)) return "route";
    if (/starting the|starting (toaster|pan|a )/.test(a)) return "play";
    if (/checking|camera/.test(a)) return "eye";
    if (/holding|waiting|every machine|cooking/.test(a)) return "clock";
    if (/back|rejoin|recover|joining|opening|switching/.test(a)) return "refresh";
    if (/throw/.test(a)) return "trash";
    if (/purchase/.test(a)) return "shield";
    return "robot";
  }
  function renderNow() {
    const ph = S.bot.phase, st = S.status || {};
    const live = ["starting", "running", "paused", "stopping"].includes(ph);
    let a, d, ic = "robot", busy = false;
    if (live) {
      a = ph === "paused" ? "Paused" : (st.activity || "Starting up");
      d = ph === "paused" ? (S.bot.pause_reason || "") : (st.detail || "");
      ic = ph === "paused" ? "pause" : activityIcon(st.activity);
      busy = ph !== "paused";
      if (!d && st.wait_until) d = `Next look ${SW.clock(st.wait_until)}`;
    } else if (ph === "countdown") {
      a = "Counting down"; d = "Hands off the mouse and keyboard."; ic = "clock"; busy = true;
    } else {
      a = "Waiting for you to press Start";
      d = "Sandwicher keeps all 15 machines cooking: 5 toasters, 5 pans and 5 cutting boards.";
    }
    const icEl = $("#now-icon");
    if (icEl.dataset.ic !== ic) { icEl.dataset.ic = ic; icEl.innerHTML = ICON[ic]; }
    icEl.classList.toggle("busy", busy);
    if ($("#now-a").textContent !== a) { swap($("#now-a"), SW.esc(a)); }
    set($("#now-d"), d);
    const wb = $("#now-wait");
    const wu = live && ph !== "paused" ? st.wait_until : null;
    if (wu && wu > SW.now()) {
      if (!waitSeen[wu]) waitSeen[wu] = SW.now();
      const span = Math.max(1, wu - waitSeen[wu]);
      wb.classList.add("on");
      wb.firstElementChild.style.width = `${Math.min(100, 100 * (SW.now() - waitSeen[wu]) / span)}%`;
      set($("#now-d"), `${d && !/^Next look/.test(d) ? d + " · " : ""}next step in ${SW.hms(wu - SW.now())}`);
    } else wb.classList.remove("on");
    const held = live ? st.holding : (S.state && S.state.holding);
    const hEl = $("#holding");
    if (held && SW.FOOD_NAME[held]) {
      hEl.style.display = "";
      const html = `<span class="art">${SW.FOOD_ART[held]}</span>Holding <b>${SW.FOOD_NAME[held]}</b>`;
      if (hEl.innerHTML !== html) hEl.innerHTML = html;
    } else hEl.style.display = "none";
  }

  function renderStats() {
    const ses = SW.session(), stats = allStats();
    const ph = S.bot.phase;
    set($("#st-run"), ses ? SW.hms(ses.run) : "0:00");
    set($("#st-run-s"), !ses ? "Not started yet" : ph === "paused" ? "Paused" : ph === "idle" ? "Last session" : `Since ${SW.clock(ses.started)}`);
    set($("#st-del"), String(ses ? ses.delivered : 0));
    set($("#st-del-s"), `All time: ${totalDelivered(stats).toLocaleString()}`);
    set($("#st-pulls"), String(ses ? ses.pulls : 0));
    set($("#st-pulls-s"), `All time: ${(stats.pulls || 0).toLocaleString()}`);
    const bal = S.status && S.status.balance;
    set($("#st-bal"), SW.money(bal));
    set($("#sess-since"), ses && ph !== "idle" ? `started ${SW.clock(ses.started)}` : "");
    // next machine to free up
    const ms = SW.machines();
    let open = 0;
    for (const m of SW.MACHINES) open += ms[m.key].filter((o) => o.state === "open").length;
    const nf = SW.nextFree(ms);
    let html;
    const onIt = ph === "running" || ph === "starting" ? ": the bot is filling them." : ph === "paused" ? ": waiting while paused." :
      ph === "idle" ? ": press Start to fill them." : ".";
    if (open) html = `${ICON.sparkle}<span><b>${open} machine${open > 1 ? "s" : ""} open</b>${onIt}</span>`;
    else if (nf) html = `<span class="art">${SW.MACHINE_ART[nf.mk]}</span><span>Next free: <b>${nf.mk === "board" ? "a cutting board" : `${nf.one} ${nf.k + 1}`}</b> in <b class="num">${SW.hms(nf.left)}</b> (${SW.clock(nf.ready_at)})</span>`;
    else html = `${ICON.clock}<span>No timers read yet. The bot reads every machine when it starts.</span>`;
    const nl = $("#next-line");
    if (nl.innerHTML !== html) nl.innerHTML = html;
    $$(".art", nl).forEach((a) => { a.style.color = `var(--${nf ? nf.mk : "toaster"})`; });
  }

  // =============================================================== machines
  const COLORS = { toaster: "var(--toaster)", pan: "var(--pan)", board: "var(--board)" };
  function buildMachines() {
    const g = $("#mgroups");
    g.innerHTML = SW.MACHINES.map((m) => `
      <div class="mgroup" data-m="${m.key}" style="--mc:${COLORS[m.key]}">
        <div class="mgroup-head"><span class="art" style="color:${COLORS[m.key]}">${SW.MACHINE_ART[m.key]}</span>
          <div><div class="n">${m.name}</div><div class="c" data-count></div></div></div>
        <div class="tiles">${[0, 1, 2, 3, 4].map((k) => `<div class="tile" data-k="${k}"><span class="fill"></span><span class="k">${m.key === "board" ? "" : k + 1}</span><span class="tv"></span><span class="tl"></span></div>`).join("")}</div>
      </div>`).join("");
    const sec = $("#m-sections");
    sec.innerHTML = SW.MACHINES.map((m) => `
      <div class="section" data-m="${m.key}" style="--mc:${COLORS[m.key]}">
        <div class="section-head"><span class="art" style="color:${COLORS[m.key]}">${SW.MACHINE_ART[m.key]}</span>
          <h3>${m.name}</h3><span class="meta">take ${SW.FOOD_NAME[m.food]} · ${SW.COOK[m.key] / 60} min</span>
          <span class="right" data-count></span></div>
        <div class="mcards">${[0, 1, 2, 3, 4].map((k) => `
          <div class="mcard" data-k="${k}"><span class="k">${m.key === "board" ? "" : "#" + (k + 1)}</span>
            ${m.key === "board" ? "" : `<span class="rt" title="Route learned">${ICON.route}</span>`}
            <div class="ringbox"><svg viewBox="0 0 84 84"><circle class="track" cx="42" cy="42" r="36"/><circle class="bar" cx="42" cy="42" r="36" stroke-dasharray="226.2" stroke-dashoffset="226.2"/></svg><div class="mid"></div></div>
            <div class="st"></div><div class="when"></div></div>`).join("")}</div>
      </div>`).join("");
  }
  function countText(list) {
    const c = SW.counts(list), parts = [];
    if (c.open) parts.push(`${c.open} open`);
    if (c.cooking) parts.push(`${c.cooking} cooking`);
    if (c.loaded) parts.push(`${c.loaded} to start`);
    if (c.unknown) parts.push(`${c.unknown} not read`);
    return parts.join(" · ");
  }
  function renderMachines() {
    const ms = SW.machines();
    for (const m of SW.MACHINES) {
      const list = ms[m.key];
      const grp = $(`.mgroup[data-m="${m.key}"]`);
      set($("[data-count]", grp), countText(list));
      list.forEach((o, i) => {
        const t = grp.querySelector(`.tile[data-k="${i}"]`);
        const cls = `tile ${o.state}${o.target ? " target" : ""}`;
        if (t.className !== cls) t.className = cls;
        set(t.querySelector(".tv"), SW.tileText(o));
        set(t.querySelector(".tl"), { open: "empty", loaded: "loaded", unknown: "not read", cooking: "left" }[o.state]);
        t.querySelector(".fill").style.height = o.state === "cooking" ? `${Math.round(o.progress * 100)}%` : o.state === "open" ? "100%" : "0%";
        t.title = tileTitle(m, o);
      });
      const sec = $(`.section[data-m="${m.key}"]`);
      set($("[data-count]", sec), countText(list));
      list.forEach((o, i) => {
        const c = sec.querySelector(`.mcard[data-k="${i}"]`);
        const cls = `mcard ${o.state}${o.target ? " target" : ""}`;
        if (c.className !== cls) c.className = cls;
        const bar = c.querySelector(".bar");
        const frac = o.state === "cooking" ? o.progress : o.state === "open" ? 1 : 0;
        bar.style.strokeDashoffset = String(226.2 * (1 - frac));
        bar.style.stroke = o.state === "open" ? "var(--good)" : o.state === "loaded" ? "var(--warn)" : "var(--mc)";
        const mid = c.querySelector(".mid");
        const midHtml = o.state === "cooking" ? `<span class="num">${SW.tiny(o.left)}</span>` :
          o.state === "open" ? `<span style="color:var(--good)">OPEN</span>` : o.state === "loaded" ? `<span style="color:var(--warn)">START</span>` :
          `<span style="color:var(--faint)">?</span>`;
        if (mid.innerHTML !== midHtml) mid.innerHTML = midHtml;
        set(c.querySelector(".st"), { open: "Open", cooking: "Cooking", loaded: "Loaded", unknown: "Not read yet" }[o.state]);
        set(c.querySelector(".when"), o.state === "cooking" ? `ready ${SW.clock(o.ready_at)}` : o.state === "open" ? "ready for food" :
          o.state === "loaded" ? "starts next" : "read when needed");
        const rt = c.querySelector(".rt");
        if (rt) { rt.classList.toggle("on", o.route); rt.title = o.route ? "Route learned" : "Route not learned yet"; }
      });
    }
    const live = SW.live();
    const chip = $("#m-chip");
    chip.className = `chip ${live ? "running" : ""}`;
    chip.querySelector(".dot").classList.toggle("pulse", !!live);
    const saved = S.state && S.state.saved_at;
    set(chip.lastElementChild, live ? "Live" : saved ? `Last known · ${SW.clock(saved)}` : "Nothing read yet");
  }
  function tileTitle(m, o) {
    const n = m.key === "board" ? "Cutting board" : `${m.one} ${o.k + 1}`;
    return { open: `${n}: open`, loaded: `${n}: loaded, needs starting`, unknown: `${n}: not read yet`,
      cooking: `${n}: ${SW.hms(o.left || 0)} left (ready ${o.ready_at ? SW.clock(o.ready_at) : ""})` }[o.state];
  }

  // =============================================================== timeline
  function tlInfo(e) {
    const art = (f) => `<span class="art">${SW.FOOD_ART[f] || ""}</span>`;
    switch (e.kind) {
      case "delivered": return { ic: art(e.food), cls: "good", text: `${SW.FOOD_NAME[e.food] || "Food"} into ${machineName(e.machine, e.k)}`, sub: e.ready_at ? `ready at ${SW.clock(e.ready_at)}` : "" };
      case "rolled": return { ic: ICON.lever, cls: "info", text: `Rolled ${SW.FOOD_NAME[e.food] || e.food}`, sub: `${e.pulls} lever pull${e.pulls === 1 ? "" : "s"}` };
      case "started": return { ic: ICON.play, cls: "good", text: `Started ${machineName(e.machine, e.k)}`, sub: "it was loaded" };
      case "collected": return { ic: ICON.coins, cls: "good", text: "Collected money", sub: `${SW.money(e.before)} → ${SW.money(e.after)}` };
      case "trashed": return { ic: ICON.trash, cls: "warn", text: "Threw away the food in hand", sub: e.text || "" };
      case "recover": return { ic: ICON.refresh, cls: "warn", text: "Getting back on track", sub: e.text || "" };
      case "rejoin": return { ic: ICON.door, cls: "warn", text: `Rejoining ${e.public ? "a public server" : "your private server"}`, sub: "" };
      case "notify": return { ic: ICON.bell, cls: "warn", text: e.text || "", sub: "" };
      case "error": return { ic: ICON.alert, cls: "bad", text: e.text || "Error", sub: "" };
      case "crash": return { ic: ICON.alert, cls: "bad", text: "The bot quit unexpectedly", sub: e.text || "" };
      case "paused": return { ic: ICON.pause, cls: "warn", text: "Paused", sub: /mouse|keyboard/i.test(e.text || "") ? "you used the mouse or keyboard" : /from Sandwicher|hotkey/i.test(e.text || "") ? "by you" : (e.text || "") };
      case "resumed": return { ic: ICON.play, cls: "good", text: "Resumed", sub: "" };
      case "session": return { ic: /stop|finish/i.test(e.text) ? ICON.stop : ICON.play, cls: "info", text: e.text, sub: "" };
      default: return { ic: ICON.info, cls: "", text: e.text || e.kind, sub: "" };
    }
  }
  function tlRow(e) {
    const i = tlInfo(e);
    return `<div class="tl-item"><span class="tl-ic ${i.cls}">${i.ic}</span><div class="tl-body"><div class="tl-text">${SW.esc(i.text)}</div>${i.sub ? `<div class="tl-sub">${SW.esc(i.sub)}</div>` : ""}</div><span class="tl-time" data-t="${e.t}">${SW.ago(e.t)}</span></div>`;
  }
  const EMPTY_TL = `<div class="empty">${ICON.activity}<div>Nothing yet. Deliveries, rolls and pauses show up here.</div></div>`;
  function renderTimeline() {
    const items = S.timeline.slice().reverse();
    $("#dash-tl").innerHTML = items.length ? items.slice(0, 6).map(tlRow).join("") : EMPTY_TL;
    $("#full-tl").innerHTML = items.length ? items.slice(0, 300).map(tlRow).join("") : EMPTY_TL;
  }
  function addTimeline(e) {
    for (const id of ["#dash-tl", "#full-tl"]) {
      const box = $(id);
      if (box.querySelector(".empty")) box.innerHTML = "";
      box.insertAdjacentHTML("afterbegin", tlRow(e));
      const max = id === "#dash-tl" ? 6 : 300;
      while (box.children.length > max) box.lastElementChild.remove();
    }
    if ((e.kind === "error" || e.kind === "crash") && page !== "activity") {
      seenErrors += 1;
      const b = $("#act-badge"); b.textContent = String(seenErrors); b.classList.add("on");
    }
  }
  function refreshAgo() { $$(".tl-time[data-t]").forEach((el) => set(el, SW.ago(Number(el.dataset.t)))); }

  // =================================================================== logs
  let logLvl = "all", logQ = "";
  function logMatch(e) {
    if (logLvl === "problems" && !["warning", "error"].includes(e.lvl)) return false;
    if (logLvl === "important" && (e.lvl === "debug" || e.lvl === "plain")) return false;
    if (logQ && !(`${e.msg} ${e.src}`.toLowerCase().includes(logQ))) return false;
    return true;
  }
  function logRow(e) {
    return `<div class="logline ${e.lvl}"><span class="lt">${SW.esc(e.t || "")}</span><span class="ls">${SW.esc(e.src || "")}</span><span class="lm">${SW.esc(e.msg)}</span></div>`;
  }
  function nearBottom(el) { return el.scrollHeight - el.scrollTop - el.clientHeight < 60; }
  function scrollLogEnd(force) { const el = $("#logbox"); if (force || nearBottom(el)) el.scrollTop = el.scrollHeight; }
  function renderLogs() {
    const box = $("#logbox");
    const rows = S.logs.filter(logMatch).slice(-1500);
    box.innerHTML = rows.length ? rows.map(logRow).join("") : `<div class="empty">${ICON.list}<div>The bot's log appears here while it runs.</div></div>`;
    scrollLogEnd(true);
  }
  function addLogs(list) {
    const box = $("#logbox");
    const stick = nearBottom(box);
    if (box.querySelector(".empty")) box.innerHTML = "";
    box.insertAdjacentHTML("beforeend", list.filter(logMatch).map(logRow).join(""));
    while (box.children.length > 1500) box.firstElementChild.remove();
    if (stick) box.scrollTop = box.scrollHeight;
  }

  // ================================================================= checks
  function checkRow(ok, title, sub, action) {
    const cls = ok === true ? "ok" : ok === "bad" ? "bad" : "no";
    const ic = ok === true ? ICON.check : ok === "bad" ? ICON.x : ICON.alert;
    return `<div class="check ${cls}"><span class="ci">${ic}</span><div class="cb"><div class="ct">${title}</div>${sub ? `<div class="cs">${sub}</div>` : ""}</div>${action || ""}</div>`;
  }
  function renderChecks() {
    const miss = missingPerms(), rows = [];
    rows.push(miss.length ? checkRow(false, `${3 - miss.length} of 3 permissions allowed`, `Missing: ${miss.map((k) => PERM[k].name).join(", ")}`,
      `<button class="btn sm" data-action="setup">Fix</button>`) : checkRow(true, "Permissions allowed", "Screen Recording, Accessibility, Input Monitoring"));
    if (S.robloxInstalled === false) rows.push(checkRow("bad", "Roblox is not installed", "", `<button class="btn sm" data-action="open-roblox">Get Roblox</button>`));
    else if (!S.roblox.running) rows.push(checkRow(false, "Roblox is not open", S.settings && S.settings.server_link ? "Start opens your private server if needed." : "Open it and join your plot.",
      `<button class="btn sm" data-action="${S.settings && S.settings.server_link ? "join" : "open-roblox"}">Open</button>`));
    else rows.push(checkRow(true, "Roblox is open", S.roblox.fullscreen === false ? "In a window: it is switched to full screen when the bot starts." : S.roblox.fullscreen ? "In full screen." : ""));
    rows.push(S.settings && S.settings.server_link ? checkRow(true, "Private server link saved", "Used to rejoin after a disconnect.")
      : checkRow(false, "No private server link", "After a disconnect it would join a public server.", `<button class="btn sm" data-goto="settings">Add</button>`));
    rows.push(S.tapOk ? checkRow(true, "Hotkeys ready", `<kbd>${hk("toggle")}</kbd> start / pause · <kbd>${hk("stop")}</kbd> stop`)
      : checkRow(false, "Hotkeys need Input Monitoring", "Allow it in the setup window."));
    if (S.screen && S.screen.ok === false) rows.push(checkRow(false, "Different screen shape", "Sandwicher was tuned on a 14-inch MacBook Pro screen; it may miss things on this one."));
    const html = rows.join("");
    if ($("#checks").innerHTML !== html) $("#checks").innerHTML = html;
    // permissions card in settings + setup step
    const prow = (k, withBtn) => {
      const ok = S.perms[k];
      const btn = ok ? `<span class="chip running" style="height:26px"><span class="dot"></span>Allowed</span>`
        : `<button class="btn sm primary" data-perm="${k}">Allow</button>`;
      return `<div class="check ${ok ? "ok" : "no"} perm-row"><span class="ci">${ICON[PERM[k].ic]}</span><div class="cb"><div class="ct">${PERM[k].name}</div><div class="cs">${PERM[k].why}</div></div>${withBtn ? btn : (ok ? "" : `<button class="btn sm" data-perm-open="${k}">Open settings</button>`)}</div>`;
    };
    const ph = Object.keys(PERM).map((k) => prow(k, false)).join("");
    if ($("#perm-checks").innerHTML !== ph) $("#perm-checks").innerHTML = ph;
    const sp = Object.keys(PERM).map((k) => prow(k, true)).join("");
    if ($("#setup-perms").innerHTML !== sp) $("#setup-perms").innerHTML = sp;
    $("#relaunch-note").style.display = askedPerm && miss.length ? "" : "none";
    const sb = $("#set-badge");
    sb.textContent = String(miss.length); sb.classList.toggle("on", miss.length > 0);
    // setup: roblox step
    const rr = [];
    rr.push(S.robloxInstalled === false ? checkRow("bad", "Roblox is not installed", "Install it from roblox.com first.", `<button class="btn sm" data-action="open-roblox">Get Roblox</button>`)
      : checkRow(true, "Roblox is installed", ""));
    rr.push(S.roblox.running ? checkRow(true, "Roblox is open", "Join My Giant Sandwich and stand on your own plot.")
      : checkRow(false, "Roblox is not open", "Open it and join My Giant Sandwich.", `<button class="btn sm" data-action="${S.settings && S.settings.server_link ? "join" : "open-roblox"}">Open Roblox</button>`));
    rr.push(checkRow(true, "Full screen: automatic", "If Roblox is in a window, the bot switches it to full screen."));
    rr.push(checkRow(true, "Camera: Classic", "Roblox Settings → Camera Mode → Classic. The bot sets the zoom and angle itself."));
    const rh = rr.join("");
    if ($("#setup-roblox").innerHTML !== rh) $("#setup-roblox").innerHTML = rh;
  }

  function renderBanner() {
    const slot = $("#banner-slot");
    const miss = missingPerms();
    const b = S.bot;
    let html = "";
    if (b.exit && b.exit.error && b.phase === "idle") {
      const e = b.exit.error;
      const setupErr = e === "input_monitoring" || e === "screen_recording";
      const title = setupErr ? "The bot could not start" : e === "stuck" ? "Stopped to be safe" :
        e === "memory" ? "Stopped: memory" : "The bot stopped";
      const btn = setupErr ? `<button class="btn sm" data-action="setup">Open setup</button>`
        : `<button class="btn sm" data-goto="activity">See what happened</button>`;
      html = `<div class="banner err"><span class="bi">${ICON.alert}</span><div><div class="bt">${title}</div><div class="bs">${SW.esc(b.exit.text || "")}</div></div>${btn}</div>`;
    } else if (miss.length) {
      html = `<div class="banner"><span class="bi">${ICON.lock}</span><div><div class="bt">Finish setting up Sandwicher</div><div class="bs">${3 - miss.length} of 3 permissions allowed. Each one takes a few seconds.</div></div><button class="btn sm primary" data-action="setup">Continue setup</button></div>`;
    }
    if (slot.innerHTML !== html) slot.innerHTML = html;
  }

  function renderHealth() {
    const h = S.health || {};
    const parts = [];
    if (h.bot_mb != null) parts.push(`bot ${h.bot_mb} MB`);
    if (h.free_pct != null) parts.push(`Mac ${h.free_pct}% free`);
    if (h.swap_mb) parts.push(`swap ${(h.swap_mb / 1024).toFixed(1)} GB`);
    set($("#mem-line"), parts.length ? parts.join(" · ") : "—");
  }

  // ================================================================ settings
  function getSetting(path) { return path.split(".").reduce((o, k) => (o ? o[k] : undefined), S.settings); }
  function patchFor(path, v) {
    const parts = path.split(".");
    return parts.length === 1 ? { [parts[0]]: v } : { [parts[0]]: { [parts[1]]: v } };
  }
  function renderSettings() {
    if (!S.settings) return;
    $$("[data-set]").forEach((b) => b.classList.toggle("on", !!getSetting(b.dataset.set)));
    $("#cd-range").value = S.settings.countdown_s;
    set($("#cd-val"), `${S.settings.countdown_s} s`);
    if (document.activeElement !== $("#server-link")) $("#server-link").value = S.settings.server_link || "";
    if (document.activeElement !== $("#setup-link")) $("#setup-link").value = S.settings.server_link || "";
    const cb = S.settings.collect_below;
    $$("#collect-seg button").forEach((b) => b.classList.toggle("active", Number(b.dataset.v) === cb));
    set($("#key-state"), S.settings.rescue.has_key ? "A key is saved (hidden)." : "No key saved: Claude help stays off.");
    $$("[data-hk-rec]").forEach((b) => { if (!b.classList.contains("rec")) set(b, hk(b.dataset.hkRec)); });
    $$("[data-hk]").forEach((k) => set(k, hk(k.dataset.hk)));
    set($("#data-dir"), S.dataDir ? `Timers, settings, logs and debug images: ${S.dataDir}` : "");
    set($("#g-data-dir"), S.dataDir || "");
    set($("#about-line"), `Sandwicher ${S.version || ""}${S.dev ? " (developer mode)" : ""}`);
    set($("#side-version"), `v${S.version || "1.0"}`);
    set($("#g-version"), S.version ? `${S.version}` : "");
  }
  function saveSetting(path, v) { SW.post("settings", { patch: patchFor(path, v) }); }

  // hotkey recording
  let rec = null;
  function startRec(btn) {
    stopRec();
    rec = btn.dataset.hkRec;
    btn.classList.add("rec");
    btn.textContent = "Press keys…";
    set($(`#hk-err-${rec}`), "");
    SW.post("recording", { on: true });
  }
  function stopRec() {
    if (!rec) return;
    const b = $(`[data-hk-rec="${rec}"]`);
    b.classList.remove("rec");
    b.textContent = hk(rec);
    rec = null;
    SW.post("recording", { on: false });
  }
  window.addEventListener("keydown", (e) => {
    if (rec) {
      e.preventDefault(); e.stopPropagation();
      if (["Shift", "Control", "Alt", "Meta", "CapsLock", "Fn"].includes(e.key)) return;
      if (e.code === "Escape") { stopRec(); return; }
      const mods = [];
      if (e.ctrlKey) mods.push("ctrl"); if (e.altKey) mods.push("alt"); if (e.shiftKey) mods.push("shift"); if (e.metaKey) mods.push("cmd");
      SW.post("hotkey", { slot: rec, code: e.code, mods });
      return;
    }
    if (e.key === "Escape") {
      if ($("#confirm").classList.contains("open")) $("#confirm").classList.remove("open");
      else if ($("#guide").classList.contains("open")) closeGuide();
    }
  }, true);

  // ================================================================== guide
  function buildGuide() {
    const toc = $("#g-toc");
    $$(".g-sec").forEach((s) => {
      const a = document.createElement("a");
      a.href = `#${s.id}`; a.dataset.target = s.id;
      a.innerHTML = `${ICON[s.dataset.ic] || ""}<span>${s.dataset.title}</span>`;
      toc.appendChild(a);
    });
    const main = $("#g-main");
    const io = new IntersectionObserver((ents) => {
      ents.forEach((en) => {
        if (en.isIntersecting) $$("#g-toc a").forEach((a) => a.classList.toggle("active", a.dataset.target === en.target.id));
      });
    }, { root: main, rootMargin: "-10% 0px -75% 0px" });
    $$(".g-sec").forEach((s) => io.observe(s));
    // figures: a mini overlay and the tile legend
    $("#g-tiles-fig").innerHTML = `<div class="tiles" style="max-width:420px;margin:0 auto;--mc:var(--toaster)">
      <div class="tile open"><span class="fill" style="height:100%"></span><span class="k">1</span><span class="tv">OPEN</span><span class="tl">ready</span></div>
      <div class="tile cooking"><span class="fill" style="height:30%"></span><span class="k">2</span><span class="tv">1h03</span><span class="tl">left</span></div>
      <div class="tile cooking target"><span class="fill" style="height:80%"></span><span class="k">3</span><span class="tv">18m</span><span class="tl">left</span></div>
      <div class="tile loaded"><span class="fill"></span><span class="k">4</span><span class="tv">START</span><span class="tl">loaded</span></div>
      <div class="tile unknown"><span class="fill"></span><span class="k">5</span><span class="tv">?</span><span class="tl">not read</span></div></div>
      <div class="cap">Open · cooking · the machine it is heading to · loaded · not read yet</div>`;
    $("#g-overlay-fig").innerHTML = `<div style="display:flex;gap:18px;align-items:center;justify-content:center">
      <div style="width:250px;height:150px;border-radius:12px;background:linear-gradient(160deg,#4b3426,#2a1d16);position:relative;overflow:hidden;border:1px solid var(--line)">
        <div style="position:absolute;inset:auto 0 0 0;height:46%;background:linear-gradient(180deg,#a2653a,#7c4a28)"></div>
        <div style="position:absolute;top:10px;left:50%;transform:translateX(-50%);width:58px;height:12px;border-radius:4px;background:#ff8f3a"></div>
        <div style="position:absolute;right:8px;top:34px;width:58px;height:96px;border-radius:9px;background:rgba(22,19,28,.88);border:1px solid rgba(255,255,255,.15);box-shadow:0 6px 18px rgba(0,0,0,.5)">
          <div style="display:flex;gap:4px;align-items:center;padding:6px 6px 4px"><span class="dot pulse" style="color:var(--good);width:5px;height:5px"></span><span style="height:4px;width:24px;border-radius:3px;background:rgba(255,255,255,.4)"></span></div>
          ${[0, 1, 2].map((r) => `<div style="display:flex;gap:2px;padding:3px 6px">${[0, 1, 2, 3, 4].map((i) => `<span style="flex:1;height:9px;border-radius:2px;background:${(r + i) % 3 === 0 ? "var(--good)" : ["var(--toaster)", "var(--pan)", "var(--board)"][r]};opacity:${(r + i) % 3 === 0 ? 0.9 : 0.45}"></span>`).join("")}</div>`).join("")}
          <div style="display:flex;gap:3px;padding:8px 6px 0"><span style="flex:1;height:10px;border-radius:3px;background:rgba(255,255,255,.18)"></span><span style="flex:1;height:10px;border-radius:3px;background:rgba(255,93,115,.45)"></span></div>
        </div>
      </div>
      <div style="font-size:12px;color:var(--muted);max-width:260px">The overlay sits at the right edge of the game, over the paid buttons, out of the way of everything the bot does.</div></div>`;
  }
  function openGuide(id) {
    $("#guide").classList.add("open");
    if (id) setTimeout(() => { const el = document.getElementById(id); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 260);
  }
  function closeGuide() { $("#guide").classList.remove("open"); }

  // ================================================================== setup
  let step = 0;
  const STEPS = 5;
  function openSetup(at) {
    step = at || 0;
    $("#setup").classList.add("open");
    showStep(step, false);
  }
  function closeSetup() { $("#setup").classList.remove("open"); }
  function showStep(n, back) {
    $$(".slide").forEach((s) => {
      const on = Number(s.dataset.step) === n;
      s.classList.toggle("active", on);
      s.classList.toggle("back", on && !!back);
    });
    $$("#stepper i").forEach((d, i) => { d.className = i === n ? "on" : i < n ? "done" : ""; });
    $("#setup-back").style.visibility = n === 0 ? "hidden" : "visible";
    const next = $("#setup-next");
    if (n === 0) next.textContent = "Get started";
    else if (n === 1) next.textContent = missingPerms().length ? "Continue anyway" : "Continue";
    else if (n === STEPS - 1) next.textContent = "Done";
    else next.textContent = "Continue";
  }

  // ================================================================ actions
  function act(a, el) {
    switch (a) {
      case "guide": openGuide(); break;
      case "guide-close": closeGuide(); break;
      case "setup": closeGuide(); openSetup(missingPerms().length ? 1 : 0); break;
      case "start": SW.post("start", { mode: "normal" }); break;
      case "test-once": SW.post("start", { mode: "once" }); go("dashboard"); break;
      case "test-dry": SW.post("start", { mode: "dry" }); go("dashboard"); break;
      case "pause": SW.post("pause"); break;
      case "resume": SW.post("resume"); break;
      case "stop": SW.post("stop"); break;
      case "cancel": SW.post("cancel"); break;
      case "open-roblox": SW.post("roblox", { action: "open" }); break;
      case "join": SW.post("roblox", { action: "join" }); break;
      case "open-data": SW.post("open", { what: "data" }); break;
      case "open-log": SW.post("open", { what: "log" }); break;
      case "copy-log": SW.post("copy", { text: S.logs.filter(logMatch).map((e) => `${e.t} ${e.lvl} ${e.src}: ${e.msg}`).join("\n") }); toast("Log copied.", "ok"); break;
      case "clear-log": S.logs = []; renderLogs(); break;
      case "overlay-reset": SW.post("overlayReset"); toast("The overlay is back in its usual spot.", "ok"); break;
      case "save-link": saveLink($("#server-link").value); break;
      case "setup-save-link": saveLink($("#setup-link").value); break;
      case "save-key": {
        const v = $("#api-key").value.trim();
        if (!v) { toast("Paste your Anthropic API key first.", "warn"); break; }
        SW.post("settings", { patch: { rescue: { api_key: v } } });
        $("#api-key").value = ""; toast("API key saved.", "ok"); break;
      }
      case "clear-key": SW.post("settings", { patch: { rescue: { api_key: "", enabled: false } } }); toast("API key removed.", "ok"); break;
      case "reset-routes": confirmBox("Forget learned routes?", "The bot forgets the walk to each machine and its camera calibration, and learns them again as it plays.", "Forget", () => SW.post("reset", { what: "routes" })); break;
      case "reset-timers": confirmBox("Forget machine timers?", "Every machine shows \"?\" until the bot reads it again at the next start.", "Forget", () => SW.post("reset", { what: "timers" })); break;
      case "relaunch": SW.post("relaunch"); break;
      case "confirm-yes": $("#confirm").classList.remove("open"); if (cfYes) cfYes(); cfYes = null; break;
      case "confirm-no": $("#confirm").classList.remove("open"); cfYes = null; break;
    }
  }
  function saveLink(v) {
    v = (v || "").trim();
    if (v && !/^https:\/\/(www\.)?roblox\.com\/share\?/.test(v)) { toast("That doesn't look like a Roblox share link (https://www.roblox.com/share?code=…).", "warn"); return; }
    SW.post("settings", { patch: { server_link: v } });
    toast(v ? "Private server link saved." : "Private server link removed.", "ok");
  }

  function wire() {
    document.addEventListener("click", (e) => {
      const nav = e.target.closest(".nav-item");
      if (nav) { go(nav.dataset.page); return; }
      const gt = e.target.closest("[data-goto]");
      if (gt) { e.preventDefault(); go(gt.dataset.goto); return; }
      const anchor = e.target.closest("a[href]");
      if (anchor) {
        e.preventDefault();
        const href = anchor.getAttribute("href");
        if (href.startsWith("#")) openGuide(href.slice(1));
        else if (/^https?:/.test(href)) SW.post("open", { what: "url", url: href });
        return;
      }
      const sw = e.target.closest("[data-set]");
      if (sw) {
        const path = sw.dataset.set, v = !getSetting(path);
        sw.classList.toggle("on", v);
        if (path === "rescue.enabled" && v && !S.settings.rescue.has_key) toast("Add your Anthropic API key below for Claude help to work.", "info");
        saveSetting(path, v); return;
      }
      const hb = e.target.closest("[data-hk-rec]");
      if (hb) { if (rec === hb.dataset.hkRec) stopRec(); else startRec(hb); return; }
      const pb = e.target.closest("[data-perm]");
      if (pb) { askedPerm = true; SW.post("perm", { action: "request", which: pb.dataset.perm }); renderChecks(); return; }
      const po = e.target.closest("[data-perm-open]");
      if (po) { SW.post("perm", { action: "open", which: po.dataset.permOpen }); return; }
      const sg = e.target.closest("#collect-seg button");
      if (sg) { saveSetting("collect_below", Number(sg.dataset.v)); $$("#collect-seg button").forEach((b) => b.classList.toggle("active", b === sg)); return; }
      const lv = e.target.closest("#log-lvl button");
      if (lv) { logLvl = lv.dataset.l; $$("#log-lvl button").forEach((b) => b.classList.toggle("active", b === lv)); renderLogs(); return; }
      const tab = e.target.closest(".tab");
      if (tab) {
        $$(".tab").forEach((t) => t.classList.toggle("active", t === tab));
        $("#tab-timeline").style.display = tab.dataset.tab === "timeline" ? "" : "none";
        $("#tab-log").style.display = tab.dataset.tab === "log" ? "" : "none";
        if (tab.dataset.tab === "log") scrollLogEnd(true);
        return;
      }
      const a = e.target.closest("[data-action]");
      if (a) { e.preventDefault(); act(a.dataset.action, a); }
    });
    $("#big-btn").addEventListener("click", () => {
      if (S.bot.phase === "idle" && missingPerms().length) { openSetup(1); return; }
      SW.post("toggle");
    });
    $("#cd-range").addEventListener("input", (e) => set($("#cd-val"), `${e.target.value} s`));
    $("#cd-range").addEventListener("change", (e) => saveSetting("countdown_s", Number(e.target.value)));
    $("#log-q").addEventListener("input", (e) => { logQ = e.target.value.trim().toLowerCase(); renderLogs(); });
    $("#server-link").addEventListener("keydown", (e) => { if (e.key === "Enter") saveLink(e.target.value); });
    $("#setup-next").addEventListener("click", () => {
      if (step === STEPS - 1) { closeSetup(); SW.post("onboarded"); go("dashboard"); return; }
      if (step === 2 && $("#setup-link").value.trim() !== ((S.settings && S.settings.server_link) || "")) saveLink($("#setup-link").value);
      step += 1; showStep(step, false);
    });
    $("#setup-back").addEventListener("click", () => { if (step > 0) { step -= 1; showStep(step, true); } });
  }

  // ============================================================= messages
  function renderAll() {
    renderSettings(); renderHero(); renderNow(); renderStats(); renderMachines(); renderChecks(); renderBanner(); renderHealth();
  }
  SW.on("init", () => {
    renderAll(); renderTimeline(); renderLogs();
    $("#app").classList.add("ready");
    if (S.settings && !S.settings.onboarded) setTimeout(() => openSetup(0), 450);
  });
  SW.on("bot", () => { renderHero(); renderNow(); renderStats(); renderMachines(); renderBanner(); });
  SW.on("status", () => { renderHero(); renderNow(); renderStats(); renderMachines(); });
  SW.on("state", () => { renderStats(); renderMachines(); renderNow(); });
  SW.on("perms", () => { renderChecks(); renderHero(); renderBanner(); if (step === 1) showStep(1); });
  SW.on("roblox", () => { renderChecks(); renderHero(); });
  SW.on("tap", () => renderChecks());
  SW.on("health", () => renderHealth());
  SW.on("settings", () => { renderSettings(); renderChecks(); renderHero(); });
  SW.on("timeline", (e) => addTimeline(e));
  SW.on("logs", (list) => addLogs(list));
  SW.on("toast", (d) => toast(d.text, d.kind));
  SW.on("needSetup", () => openSetup(1));
  SW.on("show", (d) => {
    if (d.page === "guide") openGuide();
    else if (d.page === "about") openGuide("g-about");
    else { closeGuide(); go(d.page); }
  });
  SW.on("hotkeyResult", (d) => {
    const b = $(`[data-hk-rec="${d.slot}"]`);
    if (!b) return;
    if (d.error) {
      set($(`#hk-err-${d.slot}`), d.error);
      b.classList.remove("shake"); void b.offsetWidth; b.classList.add("shake");
      return;                                     // keep recording: try another
    }
    set($(`#hk-err-${d.slot}`), "");
    rec = null;
    b.classList.remove("rec");
    SW.post("recording", { on: false });
    b.textContent = hk(d.slot);
    b.classList.add("ok"); setTimeout(() => b.classList.remove("ok"), 1200);
    toast(`Hotkey set to ${hk(d.slot)}.`, "ok");
  });

  // ================================================================= start
  icons(document);
  buildMachines();
  buildGuide();
  icons($("#g-toc"));
  wire();
  setInterval(() => { renderStats(); renderMachines(); renderNow(); tickCountdown(); }, 1000);
  setInterval(tickCountdown, 200);
  setInterval(refreshAgo, 30000);
  SW.post("ready");
  if (!window.webkit) {                              // opened in a plain browser: demo data
    setTimeout(() => SW.recv({ kind: "init", data: { version: "1.0.0", settings: { onboarded: true, hotkeys: {}, countdown_s: 3, auto_pause: true, overlay: { enabled: true }, notifications: true, sounds: true, server_link: "", collect_below: 1e15, rescue: { enabled: false, has_key: false }, auto_restart: true, verbose: false }, perms: { screen: true, accessibility: true, input: true }, roblox: { running: true, fullscreen: true }, bot: { phase: "idle" }, status: {}, state: {}, logs: [], timeline: [], hotkeys: { toggle: "⌃⌥P", stop: "⌃⌥Q" }, robloxInstalled: true, tapOk: true, screen: { ok: true } } }), 50);
  }
})();
