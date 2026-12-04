/* Shared UI helpers for the Xindus demo pages. */
(function () {
  const P = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const ICONS = {
    good: P('<circle cx="12" cy="12" r="10"/><path d="m8 12.5 2.8 2.8L16.5 9.5"/>'),
    warning: P('<circle cx="12" cy="12" r="10"/><path d="M12 7v5l3 2"/>'),
    serious: P('<path d="M10.3 3.9 1.8 18.4A2 2 0 0 0 3.5 21h17a2 2 0 0 0 1.7-2.6L13.7 3.9a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/>'),
    critical: P('<path d="M7.9 2h8.2L22 7.9v8.2L16.1 22H7.9L2 16.1V7.9Z"/><path d="M12 8v4M12 16h.01"/>'),
    check: P('<path d="M20 6 9 17l-5-5"/>'),
    checks: '<svg viewBox="0 0 16 11" fill="currentColor" aria-hidden="true"><path d="M11.07.65 10.1 0 4.6 7.07 1.9 4.7l-.8.86 3.6 3.17zM15.1.65 14.12 0 8.62 7.07l-.6-.53-.8.86 1.5 1.3z"/></svg>',
    arrow: P('<path d="M5 12h14M13 6l6 6-6 6"/>'),
    back: P('<path d="M19 12H5M11 18l-6-6 6-6"/>'),
    send: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M3.4 20.4 21 12 3.4 3.6 3.4 10l12.6 2-12.6 2z"/></svg>',
    verified: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 1.5 14.6 4l3.5-.4.9 3.4 3.1 1.7-1.3 3.3 1.3 3.3-3.1 1.7-.9 3.4-3.5-.4L12 22.5 9.4 20l-3.5.4-.9-3.4-3.1-1.7L3.2 12 1.9 8.7 5 7l.9-3.4 3.5.4z"/><path d="m8 12.3 2.6 2.6L16 9.5" stroke="#fff" stroke-width="2" fill="none"/></svg>',
    shield: P('<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>'),
    box: P('<path d="M21 8 12 3 3 8v8l9 5 9-5Z"/><path d="m3 8 9 5 9-5M12 13v8"/>'),
    stamp: P('<path d="M5 22h14M5 18h14v-3a2 2 0 0 0-2-2h-3V9.5a3.5 3.5 0 1 0-4 0V13H7a2 2 0 0 0-2 2Z"/>'),
    plane: P('<path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2Z"/>'),
    landmark: P('<path d="M3 22h18M6 18v-7M10 18v-7M14 18v-7M18 18v-7M12 2l9 5H3Z"/>'),
    truck: P('<path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2M15 18H9M19 18h2a1 1 0 0 0 1-1v-3.6a1 1 0 0 0-.2-.6l-3.5-4.4A1 1 0 0 0 17.5 8H14"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/>'),
    home: P('<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1Z"/>'),
    receipt: P('<path d="M4 2v20l3-2 3 2 2-2 2 2 3-2 3 2V2l-3 2-3-2-2 2-2-2-3 2Z"/><path d="M8 8h8M8 12h8M8 16h5"/>'),
    store: P('<path d="M3 9 4.5 4h15L21 9M3 9v11h18V9M3 9h18M9 20v-6h6v6"/>'),
    radar: P('<path d="M19.07 4.93A10 10 0 1 0 22 12"/><path d="M16.24 7.76A6 6 0 1 0 18 12"/><circle cx="12" cy="12" r="2"/><path d="m13.4 10.6 6-6"/>'),
    chat: P('<path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.1A8.4 8.4 0 0 1 4 11.5 8.5 8.5 0 0 1 12.5 3h.5a8.5 8.5 0 0 1 8 8Z"/>'),
    user: P('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
    search: P('<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>'),
    copy: P('<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'),
    x: P('<path d="M18 6 6 18M6 6l12 12"/>'),
    flag: P('<path d="M4 22V4a1 1 0 0 1 1-1h12l-2 4 2 4H5"/>'),
    list: P('<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>'),
    layers: P('<path d="m12 2 10 5-10 5L2 7Z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>'),
    file: P('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>'),
    mail: P('<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-10 6L2 7"/>'),
    info: P('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>'),
    sparkle: P('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>'),
    alert: P('<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>'),
    signal: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="2" y="15" width="3" height="5" rx="1"/><rect x="7" y="11" width="3" height="9" rx="1"/><rect x="12" y="7" width="3" height="13" rx="1"/><rect x="17" y="3" width="3" height="17" rx="1"/></svg>',
    battery: '<svg viewBox="0 0 28 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><rect x="2" y="6" width="21" height="12" rx="3"/><rect x="4" y="8" width="15" height="8" rx="1.5" fill="currentColor"/><path d="M25 10v4"/></svg>',
    refresh: P('<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>'),
    clock: P('<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>'),
  };
  const STEP_ICON = { booked: "receipt", pickup: "box", export: "stamp", flight: "plane", import: "landmark", carrier: "truck", delivered: "home" };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  async function api(path, body) {
    const opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
    const r = await fetch(path, opts);
    if (!r.ok) {
      const error = await r.json().catch(() => ({}));
      throw new Error(typeof error.detail === "string" ? error.detail : `${r.status} ${r.statusText}`);
    }
    return r.json();
  }

  const status = (tone, label, size = "") => `<span class="status ${tone} ${size}">${ICONS[tone] || ""}${esc(label)}</span>`;

  function journey(steps) {
    return `<div class="journey">${steps.map((s) => `
      <div class="step ${s.state} ${s.tone || ""}">
        <div class="node">${s.state === "done" ? ICONS.check : ICONS[STEP_ICON[s.key]]}</div>
        <div class="lbl">${esc(s.label)}</div>
        <div class="sub">${esc(s.state === "done" ? (s.date || "") : s.state === "current" ? (s.note || "In progress") : "")}</div>
      </div>`).join("")}</div>`;
  }

  function vjourney(steps) {
    return `<ul class="vjourney">${steps.map((s) => `
      <li class="${s.state} ${s.tone || ""}">
        <div class="node">${s.state === "done" ? ICONS.check : ICONS[STEP_ICON[s.key]]}</div>
        <div class="t">${esc(s.label)}</div>
        <div class="d">${esc(s.state === "done" ? (s.date || "") : s.state === "current" ? (s.note || "In progress") : "")}</div>
      </li>`).join("")}</ul>`;
  }

  const miniJourney = (steps) => `<div class="mini-journey" aria-hidden="true">${steps.map((s) => `<i class="${s.state} ${s.tone || ""}"></i>`).join("")}</div>`;

  function toast(text) {
    let t = $(".toast");
    if (!t) { t = document.createElement("div"); t.className = "toast"; document.body.appendChild(t); }
    t.textContent = text; t.classList.add("show");
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 1800);
  }

  const clock = () => new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

  // The steps the server actually goes through, shown while a reply is being prepared (ms after sending).
  const THINKING = [
    [0, "Finding your order…"],
    [900, "Checking the latest partner updates…"],
    [2200, "Writing a reply…"],
    [7000, "Double-checking every date…"],
    [13000, "Almost there…"],
  ];

  /* WhatsApp-style chat. opts: { root, onSend(text) -> Promise<{reply, verified}>, quick: [] } */
  function Chat(opts) {
    const body = $(".wa-body", opts.root), input = $(".wa-input input", opts.root), btn = $(".wa-input button", opts.root);
    const quick = $(".wa-quick", opts.root);
    let busy = false;
    function add(who, text, extra = "") {
      const row = document.createElement("div");
      row.className = "msg " + who;
      row.innerHTML = `<div class="bubble">${esc(text)}<div class="meta">${extra}${clock()}${who === "me" ? ICONS.checks : ""}</div></div>`;
      body.appendChild(row); body.scrollTop = body.scrollHeight;
      return row;
    }
    function system(text) {
      const d = document.createElement("div"); d.className = "wa-sys"; d.innerHTML = `<span>${esc(text)}</span>`;
      body.appendChild(d);
    }
    // "typing…" under the bot's name in the header, like WhatsApp
    const grow = $(".wa-head .grow", opts.root);
    let headStatus = grow && $(".st", grow);
    if (grow && !headStatus) { headStatus = document.createElement("div"); headStatus.className = "st"; grow.appendChild(headStatus); }
    const setHead = (t) => { if (headStatus) { headStatus.textContent = t; headStatus.classList.toggle("typing-now", !!t); } };

    async function send(text) {
      text = (text || "").trim(); if (!text || busy) return;
      busy = true; btn.disabled = true; input.value = "";
      add("me", text);
      // A thinking bubble that walks through the real steps of the pipeline while the reply is being prepared.
      const typing = document.createElement("div");
      typing.className = "msg bot";
      typing.innerHTML = `<div class="bubble thinking"><span class="dots"><i></i><i></i><i></i></span><span class="tlabel">${esc(THINKING[0][1])}</span></div>`;
      body.appendChild(typing); body.scrollTop = body.scrollHeight;
      setHead("typing…");
      const label = $(".tlabel", typing);
      const timers = THINKING.slice(1).map(([ms, t]) => setTimeout(() => {
        label.classList.add("swap");
        setTimeout(() => { label.textContent = t; label.classList.remove("swap"); }, 180);
      }, ms));
      const started = Date.now();
      let r = null, failed = false;
      try { r = await opts.onSend(text); } catch (e) { failed = true; }
      await new Promise((ok) => setTimeout(ok, Math.max(0, 700 - (Date.now() - started))));  // no flicker on instant replies
      timers.forEach(clearTimeout); typing.remove(); setHead("");
      if (failed) add("bot", "Sorry, I couldn't reach the tracking service. Please try again.");
      else add("bot", r.reply, r.verified ? `<span class="verified" title="Checked against tracking data before sending">${ICONS.shield}checked</span>` : "");
      busy = false; btn.disabled = false; input.focus();
    }
    $(".wa-input", opts.root).addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });
    if (quick) quick.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) send(b.dataset.q || b.textContent); });
    return {
      add, system, send,
      setQuick(list) { if (quick) quick.innerHTML = list.map((q) => `<button type="button" data-q="${esc(q)}">${esc(q)}</button>`).join(""); },
      clear(day) { body.innerHTML = day ? `<div class="wa-day"><span>${esc(day)}</span></div>` : ""; },
    };
  }

  const sessionId = () => (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2));

  window.UI = { ICONS, esc, $, $$, api, status, journey, vjourney, miniJourney, toast, Chat, sessionId };
})();
