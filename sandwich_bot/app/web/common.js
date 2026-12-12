/* Shared by the main window and the in-game overlay: the bridge to the app,
   formatting, icons and the machine model. */
(function () {
  "use strict";
  window.addEventListener("error", (e) => {
    try { window.webkit.messageHandlers.sw.postMessage(JSON.stringify({ type: "jsError", msg: String(e.message), src: String(e.filename || "").split("/").pop(), line: e.lineno, col: e.colno })); } catch (_) { /* plain browser */ }
  });

  const SW = (window.SW = {
    state: {
      settings: null, perms: {}, roblox: {}, bot: { phase: "idle" }, status: {}, state: {},
      logs: [], timeline: [], hotkeys: {}, foods: {}, screen: {}, hover: false,
    },
    handlers: {},
    // Python -> page
    recv(msg) {
      const { kind, data } = msg;
      const st = SW.state;
      switch (kind) {
        case "init": Object.assign(st, data); break;
        case "bot": st.bot = data; break;
        case "status": st.status = data || {}; break;
        case "state": st.state = data || {}; break;
        case "perms": st.perms = data; break;
        case "roblox": st.roblox = data; break;
        case "settings": st.settings = data.settings; st.hotkeys = data.hotkeys; break;
        case "logs": st.logs.push(...data); if (st.logs.length > 3000) st.logs.splice(0, st.logs.length - 3000); break;
        case "timeline": st.timeline.push(data); if (st.timeline.length > 300) st.timeline.shift(); break;
        case "hover": st.hover = data.on; break;
        case "tap": st.tapOk = data.ok; break;
        case "health": st.health = data; break;
      }
      const h = SW.handlers[kind];
      if (h) h(data);
      if (SW.handlers.any) SW.handlers.any(kind, data);
    },
    // page -> Python
    post(type, extra) {
      const m = Object.assign({ type }, extra || {});
      try { window.webkit.messageHandlers.sw.postMessage(JSON.stringify(m)); }
      catch (e) { console.log("post", m); }
    },
    on(kind, fn) { SW.handlers[kind] = fn; },
  });

  // ------------------------------------------------------------ time
  // the bot, the app and this page share the Mac's clock: no correction. One taken
  // from a message delivered late (a hidden window runs scripts late) put every
  // countdown behind the game's timers
  SW.now = () => Date.now() / 1000;
  SW.pad = (n) => String(n).padStart(2, "0");
  SW.hms = (s) => {
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return h ? `${h}:${SW.pad(m)}:${SW.pad(x)}` : `${m}:${SW.pad(x)}`;
  };
  SW.short = (s) => {          // 42m, 1h 05m, 45s
    s = Math.max(0, Math.round(s));
    if (s < 60) return `${s}s`;
    const m = Math.round(s / 60);
    if (m < 60) return `${m}m`;
    return `${Math.floor(m / 60)}h ${SW.pad(m % 60)}m`;
  };
  SW.tiny = (s) => {           // for 30px tiles: 42m, 1h5, 9s
    s = Math.max(0, Math.round(s));
    if (s < 60) return `${s}s`;
    const m = Math.ceil(s / 60);
    if (m < 60) return `${m}m`;
    return m % 60 ? `${Math.floor(m / 60)}h${SW.pad(m % 60)}` : `${m / 60}h`;
  };
  SW.clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  SW.ago = (t) => {
    const s = SW.now() - t;
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return new Date(t * 1000).toLocaleDateString();
  };
  SW.money = (v) => {
    if (v == null || !isFinite(v)) return "—";
    const units = [["Qi", 1e18], ["Qa", 1e15], ["T", 1e12], ["B", 1e9], ["M", 1e6], ["K", 1e3]];
    for (const [u, n] of units) if (v >= n) return `$${(v / n).toFixed(v / n >= 100 ? 0 : v / n >= 10 ? 1 : 2)}${u}`;
    return `$${Math.round(v)}`;
  };
  SW.esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ---------------------------------------------------------- machines
  SW.MACHINES = [
    { key: "toaster", name: "Toasters", one: "Toaster", food: "strudel" },
    { key: "pan", name: "Pans", one: "Pan", food: "raspberry" },
    { key: "board", name: "Cutting boards", one: "Cutting board", food: "kiwi" },
  ];
  SW.FOOD_NAME = { strudel: "Toaster Strudel", raspberry: "Raspberry", kiwi: "Kiwi" };
  SW.COOK = { toaster: 90 * 60, pan: 120 * 60, board: 105 * 60 };

  SW.live = () => ["starting", "running", "paused", "stopping"].includes(SW.state.bot.phase) && SW.state.status && SW.state.status.slots;

  /* Every machine's state: unknown | open | cooking | loaded, with time left. Toasters
     and pans are numbered along their row, boards from the left as seen where the
     floor button lands (older bots did not tell boards apart: sorted then). */
  SW.machines = () => {
    const st = SW.state, live = SW.live();
    const src = live ? st.status : st.state;
    const slots = (src && src.slots) || {};
    const pending = (live && st.status.pending) || {};
    const routes = (src && src.routes) || {};
    const margin = (live && st.status.margin) || 3;
    const tgt = live && st.status.target;
    const now = SW.now();
    const out = {};
    for (const m of SW.MACHINES) {
      const raw = slots[m.key] || [null, null, null, null, null];
      let list = raw.map((r, k) => {
        const o = { k, machine: m.key, ready_at: r, route: (routes[m.key] || []).includes(k), target: false };
        if ((pending[m.key] || []).includes(k)) o.state = "loaded";
        else if (r == null) o.state = "unknown";
        else if (r + margin <= now) o.state = "open";
        else {
          o.state = "cooking";
          o.left = r - now;
          o.progress = Math.min(1, Math.max(0, 1 - o.left / SW.COOK[m.key]));
        }
        if (tgt && tgt.machine === m.key && tgt.k === k && (m.key !== "board" || src.boards_positional)) o.target = true;
        return o;
      });
      if (m.key === "board" && !src.boards_positional) {
        const rank = { open: 0, loaded: 1, cooking: 2, unknown: 3 };
        list = list.slice().sort((a, b) => rank[a.state] - rank[b.state] || (a.left || 0) - (b.left || 0))
          .map((o, i) => Object.assign(o, { k: i }));
      }
      out[m.key] = list;
    }
    return out;
  };
  SW.counts = (list) => list.reduce((c, o) => (c[o.state] = (c[o.state] || 0) + 1, c), {});
  SW.nextFree = (ms) => {
    let best = null;
    for (const m of SW.MACHINES) for (const o of ms[m.key]) {
      if (o.state === "cooking" && (!best || o.left < best.left)) best = Object.assign({ one: m.one, mk: m.key }, o);
    }
    return best;
  };
  SW.tileText = (o) => ({ open: "OPEN", loaded: "START", unknown: "?" }[o.state] || SW.tiny(o.left));
  SW.session = () => {
    const s = SW.state.bot.session;
    if (!s) return null;
    const run = s.run_s + (s.seg ? SW.now() - s.seg : 0);
    const stats = (SW.state.status && SW.state.status.stats) || {};
    const total = Object.values(stats.delivered || {}).reduce((a, b) => a + b, 0);
    return {
      run, started: s.started,
      delivered: s.delivered0 == null ? 0 : Math.max(0, total - s.delivered0),
      pulls: s.pulls0 == null ? 0 : Math.max(0, (stats.pulls || 0) - s.pulls0),
    };
  };

  // ------------------------------------------------------------- icons
  const P = (d, extra) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" ${extra || ""}>${d}</svg>`;
  const F = (d) => `<svg viewBox="0 0 24 24" fill="currentColor">${d}</svg>`;
  SW.ICON = {
    play: F('<path d="M8 5.6v12.8a1.1 1.1 0 0 0 1.7.94l10-6.4a1.1 1.1 0 0 0 0-1.88l-10-6.4A1.1 1.1 0 0 0 8 5.6z"/>'),
    pause: F('<rect x="6" y="5" width="4.2" height="14" rx="1.3"/><rect x="13.8" y="5" width="4.2" height="14" rx="1.3"/>'),
    stop: F('<rect x="6" y="6" width="12" height="12" rx="2.6"/>'),
    dashboard: P('<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>'),
    machines: P('<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.6 2.4M9.5 2.8h5"/>'),
    activity: P('<path d="M3 12h3.8l2.6-6.5 5 13 2.6-6.5H21"/>'),
    settings: P('<path d="M4 7h9.5M18.5 7H20M4 17h3.5M12.5 17H20"/><circle cx="16" cy="7" r="2.3"/><circle cx="10" cy="17" r="2.3"/>'),
    book: P('<path d="M12 6.6C10.4 5.1 7.9 4.6 4 4.6v13.8c3.9 0 6.4.5 8 2 1.6-1.5 4.1-2 8-2V4.6c-3.9 0-6.4.5-8 2z"/><path d="M12 6.6v13.8"/>'),
    check: P('<path d="M5 12.6l4.4 4.4L19 7.4"/>'),
    x: P('<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>'),
    alert: P('<path d="M10.3 4.3 2.9 17.4A2 2 0 0 0 4.6 20.4h14.8a2 2 0 0 0 1.7-3L13.7 4.3a2 2 0 0 0-3.4 0z"/><path d="M12 9.5v4.2"/><path d="M12 17h.01"/>'),
    info: P('<circle cx="12" cy="12" r="9"/><path d="M12 11v5.4M12 7.9h.01"/>'),
    chevron: P('<path d="M9 5.5l6.5 6.5L9 18.5"/>'),
    down: P('<path d="M6 9.5l6 6 6-6"/>'),
    keyboard: P('<rect x="2.5" y="6" width="19" height="12" rx="2.6"/><path d="M6.5 10h.01M10 10h.01M14 10h.01M17.5 10h.01M7.5 14.2h9"/>'),
    eye: P('<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>'),
    link: P('<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'),
    refresh: P('<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4.5V11h-6.5"/>'),
    folder: P('<path d="M3 7.2a2.2 2.2 0 0 1 2.2-2.2h3.9l2.2 2.6h7.5A2.2 2.2 0 0 1 21 9.8v7a2.2 2.2 0 0 1-2.2 2.2H5.2A2.2 2.2 0 0 1 3 16.8z"/>'),
    trash: P('<path d="M4 7h16M9.5 7V4.6h5V7M6.5 7l1 12.6a1.5 1.5 0 0 0 1.5 1.4h6a1.5 1.5 0 0 0 1.5-1.4l1-12.6"/>'),
    clock: P('<circle cx="12" cy="12" r="9"/><path d="M12 7.2V12l3.3 2"/>'),
    coins: P('<ellipse cx="12" cy="6.5" rx="7" ry="3"/><path d="M5 6.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/><path d="M5 11.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/>'),
    shield: P('<path d="M12 3 4.6 6v6c0 4.4 3.1 7.7 7.4 9 4.3-1.3 7.4-4.6 7.4-9V6z"/><path d="M9 12.2l2.1 2.1 4-4.1"/>'),
    lock: P('<rect x="5" y="10.5" width="14" height="10" rx="2.6"/><path d="M8.2 10.5V7.6a3.8 3.8 0 0 1 7.6 0v2.9"/>'),
    monitor: P('<rect x="2.5" y="4" width="19" height="13" rx="2.6"/><path d="M8.5 21h7M12 17v4"/>'),
    cursor: P('<path d="M5.5 3.5l12.6 6.2-5.3 1.7-2.1 5.7z"/><path d="M13 12.4l5 5"/>'),
    hand: P('<path d="M8 12.5V5.6a1.5 1.5 0 0 1 3 0V11M11 10.6V4.6a1.5 1.5 0 0 1 3 0v6.2M14 10.8V6.6a1.5 1.5 0 0 1 3 0v6.8a7 7 0 0 1-7 7h-.4a6 6 0 0 1-5.1-2.8l-2-3.2a1.5 1.5 0 0 1 2.4-1.8L8 15.4"/>'),
    sparkle: P('<path d="M12 3.5l1.7 5L18.8 10l-5.1 1.5L12 16.5l-1.7-5L5.2 10l5.1-1.5z"/><path d="M18.5 16.5l.6 1.8 1.9.7-1.9.6-.6 1.9-.6-1.9-1.9-.6 1.9-.7z"/>'),
    copy: P('<rect x="8.5" y="8.5" width="12" height="12" rx="2.6"/><path d="M15.5 8.5V6a2.5 2.5 0 0 0-2.5-2.5H6A2.5 2.5 0 0 0 3.5 6v7A2.5 2.5 0 0 0 6 15.5h2.5"/>'),
    external: P('<path d="M14 4h6v6M20 4l-8.6 8.6"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>'),
    search: P('<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>'),
    minus: P('<path d="M6.5 12h11"/>'),
    plus: P('<path d="M12 6.5v11M6.5 12h11"/>'),
    gamepad: P('<path d="M7.2 8h9.6a4.5 4.5 0 0 1 4.4 5.4l-.8 3.9a2.6 2.6 0 0 1-4.6 1.1L14.4 16H9.6l-1.4 2.4a2.6 2.6 0 0 1-4.6-1.1l-.8-3.9A4.5 4.5 0 0 1 7.2 8z"/><path d="M8.2 10.8v3.2M6.6 12.4h3.2M15.8 11.4h.01M17.6 13.4h.01"/>'),
    bolt: P('<path d="M13 2.8 4.8 13.4H11l-1 7.8 8.2-10.6H12z"/>'),
    flask: P('<path d="M9 3.5h6M10 3.5v6.2L5 18.1a1.6 1.6 0 0 0 1.4 2.4h11.2a1.6 1.6 0 0 0 1.4-2.4L14 9.7V3.5"/><path d="M7.6 14.6h8.8"/>'),
    lever: P('<path d="M5 20.5h14"/><path d="M9.5 20.5 15.8 7.2"/><circle cx="16.6" cy="5.4" r="2.1"/>'),
    bell: P('<path d="M6 9.6a6 6 0 0 1 12 0c0 6.4 2.5 7.9 2.5 7.9h-17S6 16 6 9.6z"/><path d="M10 20.4a2.2 2.2 0 0 0 4 0"/>'),
    volume: P('<path d="M4 9.5h3.4L12 5.6v12.8l-4.6-3.9H4z"/><path d="M15.6 9a4 4 0 0 1 0 6M18.2 6.4a7.6 7.6 0 0 1 0 11.2"/>'),
    robot: P('<rect x="4" y="8" width="16" height="11.5" rx="3.2"/><path d="M12 8V4.8"/><circle cx="12" cy="3.9" r="1"/><path d="M9 13.2h.01M15 13.2h.01M9.5 16.6h5"/>'),
    list: P('<path d="M9 6.5h11M9 12h11M9 17.5h11M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01"/>'),
    grip: F('<circle cx="9" cy="6" r="1.4"/><circle cx="15" cy="6" r="1.4"/><circle cx="9" cy="12" r="1.4"/><circle cx="15" cy="12" r="1.4"/><circle cx="9" cy="18" r="1.4"/><circle cx="15" cy="18" r="1.4"/>'),
    wave: P('<path d="M3 15c2.5 0 2.5-3 5-3s2.5 3 5 3 2.5-3 5-3 2.5 3 3 3"/><path d="M3 9c2.5 0 2.5-3 5-3s2.5 3 5 3 2.5-3 5-3 2.5 3 3 3"/>'),
    trophy: P('<path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4M12 13v4M8.5 20.5h7M9.5 17h5v3.5h-5z"/>'),
    route: P('<circle cx="6" cy="18" r="2.4"/><circle cx="18" cy="6" r="2.4"/><path d="M8.4 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.6"/>'),
    door: P('<path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h7"/><path d="M10 12h10.5M17 8.5l3.5 3.5-3.5 3.5"/>'),
  };

  // machine and food art (filled, coloured)
  SW.MACHINE_ART = {
    toaster: `<svg viewBox="0 0 32 32"><rect x="9" y="5.5" width="5" height="7" rx="1.6" fill="#f3c27a"/><rect x="17.5" y="5.5" width="5" height="7" rx="1.6" fill="#f3c27a"/><rect x="3.5" y="10" width="24" height="17" rx="5.5" fill="currentColor"/><rect x="26" y="14" width="3.6" height="7" rx="1.6" fill="currentColor" opacity=".7"/><rect x="7" y="20" width="9" height="2.6" rx="1.3" fill="#000" opacity=".22"/></svg>`,
    pan: `<svg viewBox="0 0 32 32"><circle cx="13" cy="16.5" r="10.5" fill="currentColor"/><circle cx="13" cy="16.5" r="7" fill="#000" opacity=".2"/><rect x="21.5" y="14.6" width="9.5" height="3.8" rx="1.9" fill="currentColor" opacity=".8"/><circle cx="10.5" cy="14" r="2" fill="#fff" opacity=".16"/></svg>`,
    board: `<svg viewBox="0 0 32 32"><rect x="2.5" y="9" width="23" height="16.5" rx="4.5" fill="currentColor"/><rect x="24" y="14.2" width="6" height="6" rx="2" fill="currentColor" opacity=".75"/><circle cx="27" cy="17.2" r="1.1" fill="#000" opacity=".35"/><path d="M6.5 13.5h13" stroke="#000" stroke-opacity=".16" stroke-width="1.6" stroke-linecap="round"/><path d="M6.5 18.5h10" stroke="#000" stroke-opacity=".16" stroke-width="1.6" stroke-linecap="round"/></svg>`,
  };
  SW.FOOD_ART = {
    strudel: `<svg viewBox="0 0 32 32"><rect x="4" y="9" width="24" height="15" rx="4.5" fill="#e8ae63" stroke="#c98a3f" stroke-width="1.2"/><path d="M8 14.5l2.7 2.7 2.7-2.7 2.7 2.7 2.7-2.7 2.7 2.7 2.7-2.7" stroke="#fff8ec" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    raspberry: `<svg viewBox="0 0 32 32"><path d="M16 6.5c-1.5-2.5-5-2.5-6-1 2 .3 4 1.4 5 2.8M16 6.5c1.5-2.5 5-2.5 6-1-2 .3-4 1.4-5 2.8" fill="#5bbf4a"/><g fill="#ff4f7b"><circle cx="12.5" cy="12" r="3.2"/><circle cx="19.5" cy="12" r="3.2"/><circle cx="16" cy="11" r="3.2"/><circle cx="10.6" cy="17" r="3.2"/><circle cx="16" cy="16.5" r="3.4"/><circle cx="21.4" cy="17" r="3.2"/><circle cx="13" cy="21.8" r="3.2"/><circle cx="19" cy="21.8" r="3.2"/><circle cx="16" cy="25.4" r="2.8"/></g><g fill="#fff" opacity=".35"><circle cx="11.6" cy="11" r=".9"/><circle cx="15" cy="15.4" r=".9"/><circle cx="20.4" cy="16" r=".9"/></g></svg>`,
    kiwi: `<svg viewBox="0 0 32 32"><circle cx="16" cy="16" r="12.5" fill="#8a6235"/><circle cx="16" cy="16" r="10.6" fill="#8bd75a"/><circle cx="16" cy="16" r="7" fill="#b7ec84"/><circle cx="16" cy="16" r="3.2" fill="#f4fbe6"/><g fill="#2b2a1c"><circle cx="16" cy="9.6" r=".8"/><circle cx="21.5" cy="12.6" r=".8"/><circle cx="21.5" cy="19.4" r=".8"/><circle cx="16" cy="22.4" r=".8"/><circle cx="10.5" cy="19.4" r=".8"/><circle cx="10.5" cy="12.6" r=".8"/></g></svg>`,
  };
  SW.LOGO = `<svg viewBox="0 0 64 64" class="logo-svg"><defs>
      <linearGradient id="lg-bun" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffd27a"/><stop offset="1" stop-color="#f29a33"/></linearGradient>
      <linearGradient id="lg-bun2" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f6b157"/><stop offset="1" stop-color="#d9771f"/></linearGradient></defs>
    <path d="M9 29.5C9 18.5 19.3 11 32 11s23 7.5 23 18.5c0 2-1.4 3.2-3.4 3.2H12.4C10.4 32.7 9 31.5 9 29.5z" fill="url(#lg-bun)"/>
    <g fill="#fff4dc"><ellipse cx="22" cy="20.5" rx="1.9" ry="1.1" transform="rotate(-25 22 20.5)"/><ellipse cx="31" cy="17" rx="1.9" ry="1.1"/><ellipse cx="40.5" cy="20" rx="1.9" ry="1.1" transform="rotate(25 40.5 20)"/><ellipse cx="27" cy="25.5" rx="1.7" ry="1" transform="rotate(-10 27 25.5)"/><ellipse cx="36" cy="25" rx="1.7" ry="1" transform="rotate(12 36 25)"/></g>
    <path d="M8.5 35.5c2.6 0 2.6 2.6 5.2 2.6s2.6-2.6 5.2-2.6 2.6 2.6 5.2 2.6 2.6-2.6 5.2-2.6 2.6 2.6 5.2 2.6 2.6-2.6 5.2-2.6 2.6 2.6 5.2 2.6 2.6-2.6 5.2-2.6" stroke="#7fd957" stroke-width="4.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
    <rect x="10.5" y="39.4" width="43" height="5" rx="2.5" fill="#ff5d73"/>
    <path d="M10 44.2h44l-5.2 5.6-4.6-3.6-5.6 4.8-4.8-4.6-5.4 4.6-4.8-4.6-4.6 3.6z" fill="#ffd84d"/>
    <rect x="9.5" y="46.5" width="45" height="8.4" rx="4.2" fill="url(#lg-bun2)"/></svg>`;
})();
