"use strict";

const $ = (id) => document.getElementById(id);
const DAY_NAMES = ["V", "H", "K", "Sze", "Cs", "P", "Szo"];
const NUDGE_EVERY_MS = 200; // must stay well below HOLD_GRACE_S in controller.py

let api = null;
let state = null;
let forceSetup = false;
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

  for (const btn of document.querySelectorAll(".hold-btn")) {
    btn.addEventListener("pointerdown", (e) => {
      btn.setPointerCapture(e.pointerId);
      startHold(btn.dataset.dir);
    });
    for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) btn.addEventListener(ev, endHold);
  }
  $("btnStop").onclick = () => api.stop();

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
  $("btnDevice").onclick = () => { forceSetup = true; render(state); };
  $("btnBack").onclick = () => { forceSetup = false; render(state); };
  $("btnScan").onclick = () => api.scan();

  window.addEventListener("keydown", (e) => {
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
  });
  window.addEventListener("keyup", (e) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown") endHold();
  });
  window.addEventListener("blur", endHold);
}

function startHold(dir) {
  if (!state || state.status !== "connected" || holdDir === dir) return;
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

function render(s) {
  if (!s) return;
  state = s;
  const connected = s.status === "connected";

  $("statusDot").className = "dot " + (connected ? "connected" : s.status === "connecting" ? "connecting" : s.status === "error" ? "error" : "");
  $("deviceName").textContent = s.device.name || "";

  const setup = forceSetup || s.status === "no_device";
  $("viewSetup").hidden = !setup;
  $("viewControl").hidden = setup;
  if (setup) renderSetup(s);
  else renderControl(s, connected);
}

function renderControl(s, connected) {
  const h = s.height;
  $("heightValue").textContent = h == null ? "––.–" : h.toFixed(1);
  document.querySelector(".height").classList.toggle("dim", h == null);

  const posture = $("posture");
  posture.className = "posture " + (s.posture || "");
  posture.textContent = s.posture === "stand" ? "Álló" : s.posture === "sit" ? "Ülő" : "Nincs kapcsolat";

  const line = $("statusLine");
  line.classList.toggle("error", s.status === "error");
  line.textContent =
    connected ? (s.moving ? "Mozog…" : " ")
    : s.status === "connecting" ? "Kapcsolódás…"
    : s.status === "error" ? s.message
    : (s.message || "Újracsatlakozás…");

  for (const b of document.querySelectorAll(".hold-btn, .preset-go, .preset-save")) b.disabled = !connected;
  $("btnStop").hidden = !(connected && s.moving && !holdDir);

  const { sit, stand } = s.presets;
  $("presetSit").innerHTML = `${sit.toFixed(1)}<small>cm</small>`;
  $("presetStand").innerHTML = `${stand.toFixed(1)}<small>cm</small>`;
  for (const card of document.querySelectorAll(".preset")) {
    const target = s.presets[card.dataset.preset];
    card.classList.toggle("current", h != null && Math.abs(h - target) < 0.6);
  }

  renderTrack(h, sit, stand);
  renderStats(s.stats);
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

function renderStats(days) {
  const today = days[days.length - 1];
  const total = today.sit + today.stand;
  $("todayTotal").textContent = fmt(total);
  $("todaySit").textContent = fmt(today.sit);
  $("todayStand").textContent = fmt(today.stand);
  $("todayPct").textContent = total > 0 ? `${Math.round((today.stand / total) * 100)}%` : "";
  $("splitSit").style.width = total ? `${(today.sit / total) * 100}%` : "0";
  $("splitStand").style.width = total ? `${(today.stand / total) * 100}%` : "0";

  const max = Math.max(3600, ...days.map((d) => d.sit + d.stand));
  $("week").innerHTML = days
    .map((d, i) => {
      const name = DAY_NAMES[new Date(d.date + "T12:00:00").getDay()];
      const tip = `${d.date}: ülés ${fmt(d.sit)}, állás ${fmt(d.stand)}`;
      return `<div class="day${i === days.length - 1 ? " today" : ""}" title="${tip}">
        <div class="day-bar"><div class="s" style="height:${(d.sit / max) * 100}%"></div><div class="t" style="height:${(d.stand / max) * 100}%"></div></div>
        <span class="day-label">${name}</span></div>`;
    })
    .join("");
}

function renderSetup(s) {
  $("btnBack").hidden = !s.device.address;
  const scanBtn = $("btnScan");
  scanBtn.disabled = s.scanning;
  scanBtn.textContent = s.scanning ? "Keresés…" : s.scanResults ? "Újrakeresés" : "Asztal keresése";

  const list = $("scanList");
  if (!s.scanResults) {
    list.innerHTML = s.message && s.status === "error" ? `<div class="scan-empty">${escapeHtml(s.message)}</div>` : "";
    return;
  }
  if (s.scanResults.length === 0) {
    list.innerHTML = `<div class="scan-empty">Nem találtam Bluetooth eszközt. Ébreszd fel az asztalt, és próbáld újra.</div>`;
    return;
  }
  list.innerHTML = "";
  for (const r of s.scanResults) {
    const row = document.createElement("button");
    row.className = "scan-row";
    row.innerHTML = `<span><div class="name">${escapeHtml(r.name)}</div><div class="meta">${escapeHtml(r.address)} · ${r.rssi} dBm</div></span>${r.isDesk ? '<span class="badge">asztal</span>' : ""}`;
    row.onclick = () => {
      forceSetup = false;
      api.select_device(r.address, r.name);
    };
    list.appendChild(row);
  }
}

function escapeHtml(t) {
  return String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
