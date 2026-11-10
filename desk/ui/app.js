"use strict";

const $ = (id) => document.getElementById(id);
const DAY_NAMES = ["V", "H", "K", "Sze", "Cs", "P", "Szo"];
const NUDGE_EVERY_MS = 200; // must stay well below HOLD_GRACE_S in controller.py
const SPEED_CHIPS = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0];

let api = null;
let state = null; // { desk, pad, stats }
let tab = localStorage.getItem("tab") || "desk";
let forceSetup = { desk: false, pad: false };
let metric = localStorage.getItem("metric") || "steps";
let holdDir = null;
let holdTimer = null;

window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  bindUi();
  $("autostart").checked = await api.get_autostart();
  render(await api.get_state());
});

// Pushed from Python on every state change.
window.deskUpdate = (s) => render(s);

function bindUi() {
  $("btnMin").onclick = () => api.minimize();
  $("btnHide").onclick = () => api.hide();

  for (const t of document.querySelectorAll(".tab")) {
    t.onclick = () => {
      endHold();
      tab = t.dataset.tab;
      localStorage.setItem("tab", tab);
      render(state);
    };
  }

  // desk
  for (const btn of document.querySelectorAll(".hold-btn")) {
    btn.addEventListener("pointerdown", (e) => {
      btn.setPointerCapture(e.pointerId);
      startHold(btn.dataset.dir);
    });
    for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) btn.addEventListener(ev, endHold);
  }
  $("btnStop").onclick = () => api.stop();
  // A mouse click must not leave the focus on a preset button: a later Enter would press it again.
  for (const btn of document.querySelectorAll(".preset-go, .preset-save")) btn.addEventListener("mousedown", (e) => e.preventDefault());
  for (const btn of document.querySelectorAll(".preset-go")) btn.onclick = () => api.go_preset(btn.dataset.preset);
  for (const btn of document.querySelectorAll(".preset-save")) {
    btn.onclick = () => {
      api.save_preset(btn.dataset.preset);
      btn.classList.add("saved");
      setTimeout(() => btn.classList.remove("saved"), 1200);
    };
  }
  $("autostart").onchange = async (e) => {
    e.target.checked = await api.set_autostart(e.target.checked);
  };
  $("btnDevice").onclick = () => { forceSetup.desk = true; render(state); };
  $("btnBack").onclick = () => { forceSetup.desk = false; render(state); };
  $("btnScan").onclick = () => api.scan();

  // walking pad
  $("padMinus").onclick = () => api.pad_change_speed(-0.1);
  $("padPlus").onclick = () => api.pad_change_speed(0.1);
  $("padChips").innerHTML = SPEED_CHIPS.map((v) => `<button class="chip" data-speed="${v}">${v.toFixed(1)}</button>`).join("");
  for (const chip of document.querySelectorAll(".chip")) chip.onclick = () => api.pad_set_target(Number(chip.dataset.speed));
  $("padAction").onclick = () => padAction();
  $("btnPadDevice").onclick = () => { forceSetup.pad = true; render(state); };
  $("btnPadBack").onclick = () => { forceSetup.pad = false; render(state); };
  $("btnPadScan").onclick = () => api.pad_scan();
  for (const b of document.querySelectorAll("#metricSwitch button")) {
    b.onclick = () => {
      metric = b.dataset.metric;
      localStorage.setItem("metric", metric);
      render(state);
    };
  }
  $("btnWidget").onclick = () => api.widget_toggle();
  const goalInput = $("goalInput");
  $("btnGoal").onclick = () => {
    goalInput.value = state ? state.pad.stepGoal : 5000;
    goalInput.hidden = false;
    $("btnGoal").hidden = true;
    goalInput.focus();
    goalInput.select();
  };
  const closeGoal = (save) => {
    if (goalInput.hidden) return;
    if (save && goalInput.value !== "") api.pad_set_goal(Number(goalInput.value));
    goalInput.hidden = true;
    $("btnGoal").hidden = false;
  };
  goalInput.addEventListener("keydown", (e) => {
    e.stopPropagation(); // typing digits must not reach the pad shortcuts
    if (e.key === "Enter") closeGoal(true);
    if (e.key === "Escape") closeGoal(false);
  });
  goalInput.addEventListener("blur", () => closeGoal(true));

  window.addEventListener("keydown", (e) => (tab === "pad" ? padKey(e) : deskKey(e)));
  window.addEventListener("keyup", (e) => {
    if (tab === "desk" && (e.key === "ArrowUp" || e.key === "ArrowDown")) endHold();
  });
  window.addEventListener("blur", endHold);
}

function deskKey(e) {
  if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    e.preventDefault();
    startHold(e.key === "ArrowUp" ? "up" : "down");
  } else if (e.key === " ") {
    e.preventDefault();
    api.stop();
  } else if (e.key === "1" && !e.repeat) {
    api.go_preset("sit");
  } else if (e.key === "2" && !e.repeat) {
    api.go_preset("stand");
  }
}

function padKey(e) {
  if (e.key === " " || e.key === "Escape") {
    e.preventDefault();
    api.pad_stop(); // stop must always work, whatever the UI thinks the belt is doing
  } else if (e.key === "Enter" && !e.repeat) {
    e.preventDefault();
    if (state && state.pad.belt === "stopped") api.pad_start();
  } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    e.preventDefault();
    api.pad_change_speed(e.key === "ArrowUp" ? 0.1 : -0.1);
  }
}

function padAction() {
  if (!state) return;
  if (state.pad.belt === "stopped") api.pad_start();
  else api.pad_stop();
}

function startHold(dir) {
  if (!state || state.desk.status !== "connected" || holdDir === dir) return;
  endHold(false);
  holdDir = dir;
  api.nudge(dir);
  holdTimer = setInterval(() => api.nudge(dir), NUDGE_EVERY_MS);
  $(dir === "up" ? "btnUp" : "btnDown").classList.add("active");
}

function endHold(sendStop = true) {
  if (!holdDir) return;
  clearInterval(holdTimer);
  holdDir = null;
  $("btnUp").classList.remove("active");
  $("btnDown").classList.remove("active");
  if (sendStop) api.stop();
}

// ---- rendering ---------------------------------------------------------------

function render(s) {
  if (!s) return;
  state = s;
  const { desk, pad } = s;

  for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t.dataset.tab === tab);
  $("padLive").classList.toggle("on", pad.belt !== "stopped");
  $("btnWidget").classList.toggle("active", s.widget.open);

  const active = tab === "pad" ? pad : desk;
  const st = active.status;
  $("statusDot").className = "dot " + (st === "connected" ? "connected" : st === "connecting" || st === "searching" ? "connecting" : st === "error" ? "error" : "");
  $("deviceName").textContent = active.device.name || "";

  const deskSetup = forceSetup.desk || desk.status === "no_device";
  const padSetup = forceSetup.pad || pad.status === "no_device";
  $("viewControl").hidden = tab !== "desk" || deskSetup;
  $("viewSetup").hidden = tab !== "desk" || !deskSetup;
  $("viewPad").hidden = tab !== "pad" || padSetup;
  $("viewPadSetup").hidden = tab !== "pad" || !padSetup;

  if (tab === "desk") {
    if (deskSetup) renderSetup(desk, { list: "scanList", scan: "btnScan", back: "btnBack", label: "Asztal keresése", flag: "isDesk", badge: "asztal", select: (r) => { forceSetup.desk = false; api.select_device(r.address, r.name); } });
    else renderControl(desk, s.stats);
  } else {
    if (padSetup) renderSetup(pad, { list: "padScanList", scan: "btnPadScan", back: "btnPadBack", label: "Sétapad keresése", flag: "isPad", badge: "sétapad", select: (r) => { forceSetup.pad = false; api.pad_select_device(r.address, r.name); } });
    else renderPad(pad, s.stats, s.runs || []);
  }
}

function renderControl(desk, stats) {
  const connected = desk.status === "connected";
  const h = desk.height;
  $("heightValue").textContent = h == null ? "––.–" : h.toFixed(1);
  document.querySelector("#viewControl .height").classList.toggle("dim", h == null);

  const posture = $("posture");
  posture.className = "posture " + (desk.posture || "");
  posture.textContent = desk.posture === "stand" ? "Álló" : desk.posture === "sit" ? "Ülő" : "Nincs kapcsolat";

  const line = $("statusLine");
  line.classList.toggle("error", desk.status === "error");
  line.textContent =
    connected ? (desk.moving ? "Mozog…" : " ")
    : desk.status === "connecting" ? "Kapcsolódás…"
    : desk.status === "error" ? desk.message
    : (desk.message || "Újracsatlakozás…");

  for (const b of document.querySelectorAll(".hold-btn, .preset-go, .preset-save")) b.disabled = !connected;
  $("btnStop").hidden = !(connected && desk.moving && !holdDir);

  const { sit, stand } = desk.presets;
  $("presetSit").innerHTML = `${sit.toFixed(1)}<small>cm</small>`;
  $("presetStand").innerHTML = `${stand.toFixed(1)}<small>cm</small>`;
  for (const card of document.querySelectorAll(".preset")) {
    const target = desk.presets[card.dataset.preset];
    card.classList.toggle("current", h != null && Math.abs(h - target) < 0.6);
  }

  renderTrack(h, sit, stand);
  renderStats(stats);
}

function renderTrack(h, sit, stand) {
  const lo = Math.min(60, sit - 5, h ?? 60);
  const hi = Math.max(130, stand + 5, h ?? 130);
  const pct = (v) => `${((v - lo) / (hi - lo)) * 100}%`;
  $("track").classList.toggle("off", h == null);
  $("tickSit").style.left = pct(sit);
  $("tickStand").style.left = pct(stand);
  if (h != null) {
    $("trackKnob").style.left = pct(h);
    $("trackFill").style.width = pct(h);
  } else {
    $("trackFill").style.width = "0";
  }
}

function fmt(seconds) {
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m} p`;
  return `${Math.floor(m / 60)} ó ${m % 60} p`;
}

function fmtClock(seconds) {
  const s = Math.floor(seconds);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? h + ":" : ""}${mm}:${String(sec).padStart(2, "0")}`;
}

function fmtKm(meters) {
  return `${(meters / 1000).toFixed(2).replace(".", ",")} km`;
}

function renderStats(days) {
  const today = days[days.length - 1];
  const total = today.sit + today.stand + today.walk;
  $("todayTotal").textContent = fmt(total);
  $("todaySit").textContent = fmt(today.sit);
  $("todayStand").textContent = fmt(today.stand);
  $("todayWalk").textContent = fmt(today.walk);
  for (const [id, v] of [["splitSit", today.sit], ["splitStand", today.stand], ["splitWalk", today.walk]]) {
    $(id).style.width = total ? `${(v / total) * 100}%` : "0";
  }

  const max = Math.max(3600, ...days.map((d) => d.sit + d.stand + d.walk));
  $("week").innerHTML = days
    .map((d, i) => {
      const name = DAY_NAMES[new Date(d.date + "T12:00:00").getDay()];
      const tip = `${d.date}: ülés ${fmt(d.sit)}, állás ${fmt(d.stand)}, séta ${fmt(d.walk)} (${fmtKm(d.walk_m)})`;
      return `<div class="day${i === days.length - 1 ? " today" : ""}" title="${tip}">
        <div class="day-bar"><div class="s" style="height:${(d.sit / max) * 100}%"></div><div class="t" style="height:${(d.stand / max) * 100}%"></div><div class="w" style="height:${(d.walk / max) * 100}%"></div></div>
        <span class="day-label">${name}</span></div>`;
    })
    .join("");
}

function renderPad(pad, stats, runs) {
  const connected = pad.status === "connected";
  const belt = pad.belt;

  const pill = $("padBelt");
  pill.className = "posture " + (belt === "running" ? "walk" : belt === "countdown" ? "countdown" : "");
  pill.textContent =
    belt === "running" ? "Megy"
    : belt === "countdown" ? `Indul… ${pad.countdown}`
    : belt === "starting" ? "Indul…"
    : belt === "stopping" ? "Lassít…"
    : connected ? "Áll" : "Nincs kapcsolat";

  const moving = belt === "running" || belt === "stopping";
  const shown = moving ? pad.speed : pad.target;
  $("padSpeed").textContent = connected || belt !== "stopped" ? shown.toFixed(1) : "–.–";
  document.querySelector("#viewPad .height").classList.toggle("dim", !moving);

  const line = $("padStatusLine");
  line.classList.toggle("error", pad.status === "error");
  line.textContent =
    pad.status === "searching" ? "Keresem… kapcsold ki-be a sétapadot, a telefon Bluetooth-ja legyen kikapcsolva."
    : pad.status === "connecting" ? "Kapcsolódás…"
    : pad.status === "error" || pad.status === "idle" ? (pad.message || "Újracsatlakozás…")
    : belt === "running" && Math.abs(pad.speed - pad.target) > 0.05 ? `Gyorsít ${pad.target.toFixed(1)} km/h-ra…`
    : (pad.message || " ");

  $("padTarget").textContent = `${pad.target.toFixed(1)} km/h`;
  $("padMinus").disabled = pad.target <= pad.range.min + 1e-6;
  $("padPlus").disabled = pad.target >= pad.range.max - 1e-6;
  for (const chip of document.querySelectorAll(".chip")) {
    const v = Number(chip.dataset.speed);
    chip.classList.toggle("active", Math.abs(v - pad.target) < 0.05);
    chip.disabled = v < pad.range.min - 1e-6 || v > pad.range.max + 1e-6;
  }

  const action = $("padAction");
  if (belt === "stopped") {
    action.className = "pad-action start";
    $("padActionLabel").textContent = "Indítás";
    $("padActionKey").textContent = "Enter";
    action.disabled = !connected;
  } else {
    const early = belt === "starting" || belt === "countdown";
    action.className = "pad-action " + (early ? "cancel" : "stop");
    $("padActionLabel").textContent = early ? "Mégse" : "STOP";
    $("padActionKey").textContent = "Space";
    action.disabled = false; // stop is never disabled
  }

  const ses = pad.session;
  $("padTime").textContent = fmtClock(ses.elapsed_s);
  $("padDist").textContent = fmtKm(ses.distance_m);
  $("padSteps").textContent = ses.steps == null ? "–" : ses.steps.toLocaleString("hu-HU");
  $("padNote").textContent = ses.kcal == null ? "" : `${ses.kcal.toFixed(1).replace(".", ",")} kcal ebben a menetben`;

  renderWalkStats(pad, stats, runs);
}

const METRICS = {
  steps: { label: (v) => num(v), total: (v) => `${num(v)} lépés` },
  walk: { label: (v) => (v >= 3600 ? `${(v / 3600).toFixed(1).replace(".", ",")} ó` : `${Math.round(v / 60)} p`), total: (v) => fmt(v) },
  walk_m: { label: (v) => (v / 1000).toFixed(1).replace(".", ","), total: (v) => fmtKm(v) },
  kcal: { label: (v) => num(v), total: (v) => `${num(v)} kcal` },
};

function num(v) {
  return Math.round(v).toLocaleString("hu-HU");
}

function renderWalkStats(pad, days, runs) {
  const today = days[days.length - 1];
  const goal = pad.stepGoal || 0;

  $("walkToday").textContent = `${fmt(today.walk)} séta`;
  $("goalSteps").textContent = num(today.steps);
  $("goalOf").textContent = goal ? `/ ${num(goal)} lépés` : "lépés";
  const pct = goal ? Math.min(100, (today.steps / goal) * 100) : 0;
  $("goalFill").style.width = `${pct}%`;
  $("goalFill").classList.toggle("done", goal > 0 && today.steps >= goal);
  const avg = today.walk > 0 ? (today.walk_m / today.walk) * 3.6 : null;
  $("walkFacts").textContent = `${fmtKm(today.walk_m)} · ${num(today.kcal)} kcal · átlag ${avg == null ? "–" : avg.toFixed(1).replace(".", ",")} km/h`;

  for (const b of document.querySelectorAll("#metricSwitch button")) b.classList.toggle("active", b.dataset.metric === metric);
  const m = METRICS[metric];
  const goalRef = metric === "steps" && goal ? goal : 0;
  const max = Math.max(1, goalRef * 1.1, ...days.map((d) => d[metric]));
  $("walkWeek").innerHTML = days
    .map((d, i) => {
      const name = DAY_NAMES[new Date(d.date + "T12:00:00").getDay()];
      const v = d[metric];
      const tip = `${d.date}: ${num(d.steps)} lépés, ${fmt(d.walk)}, ${fmtKm(d.walk_m)}, ${num(d.kcal)} kcal`;
      const line = goalRef ? `<div class="goal-line" style="bottom:${(goalRef / max) * 100}%"></div>` : "";
      return `<div class="day${i === days.length - 1 ? " today" : ""}" title="${tip}">
        <span class="day-value">${v ? m.label(v) : ""}</span>
        <div class="day-bar">${line}<div class="w" style="height:${(v / max) * 100}%"></div></div>
        <span class="day-label">${name}</span></div>`;
    })
    .join("");
  const sum = (k) => days.reduce((a, d) => a + d[k], 0);
  $("weekTotal").textContent = `7 nap: ${num(sum("steps"))} lépés · ${fmtKm(sum("walk_m"))} · ${num(sum("kcal"))} kcal · ${fmt(sum("walk"))}`;

  const list = [...runs].sort((a, b) => b.start.localeCompare(a.start));
  const live = pad.belt === "running" || pad.belt === "stopping";
  $("runCount").textContent = list.length ? `${list.length} db` : "";
  $("runList").innerHTML = list.length
    ? list
        .map((r, i) => {
          const kcal = r.kcal == null ? "" : ` · ${num(r.kcal)} kcal`;
          return `<div class="run-row${live && i === 0 ? " live" : ""}">
            <span class="run-time">${r.start.slice(11, 16)}</span>
            <span class="run-main">${fmtClock(r.elapsed_s)} · ${fmtKm(r.distance_m)} · ${num(r.steps)} lépés</span>
            <span class="run-side">${r.avg_kmh ? r.avg_kmh.toFixed(1).replace(".", ",") + " km/h" : ""}${kcal}</span>
          </div>`;
        })
        .join("")
    : `<div class="runs-empty">Ma még nem sétáltál.</div>`;
}

function renderSetup(dev, o) {
  $(o.back).hidden = !dev.device.address;
  const scanBtn = $(o.scan);
  scanBtn.disabled = dev.scanning;
  scanBtn.textContent = dev.scanning ? "Keresés…" : dev.scanResults ? "Újrakeresés" : o.label;

  const list = $(o.list);
  if (!dev.scanResults) {
    list.innerHTML = dev.message && dev.status === "error" ? `<div class="scan-empty">${escapeHtml(dev.message)}</div>` : "";
    return;
  }
  if (dev.scanResults.length === 0) {
    list.innerHTML = `<div class="scan-empty">Nem találtam Bluetooth eszközt. Próbáld újra.</div>`;
    return;
  }
  list.innerHTML = "";
  for (const r of dev.scanResults) {
    const row = document.createElement("button");
    row.className = "scan-row";
    row.innerHTML = `<span><div class="name">${escapeHtml(r.name)}</div><div class="meta">${escapeHtml(r.address)} · ${r.rssi} dBm</div></span>${r[o.flag] ? `<span class="badge">${o.badge}</span>` : ""}`;
    row.onclick = () => o.select(r);
    list.appendChild(row);
  }
}

function escapeHtml(t) {
  return String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
