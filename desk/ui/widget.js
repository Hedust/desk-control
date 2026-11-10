"use strict";

const $ = (id) => document.getElementById(id);
const num = (v) => Math.round(v).toLocaleString("hu-HU");

window.addEventListener("pywebviewready", async () => {
  const api = window.pywebview.api;
  $("btnPin").onclick = () => api.widget_set_pinned($("btnPin").getAttribute("aria-pressed") !== "true");
  $("btnClose").onclick = () => api.widget_toggle();
  render(await api.get_state());
});

// Pushed from Python on every state change while the widget is open.
window.widgetUpdate = (s) => render(s);

function render(s) {
  const today = s.stats[s.stats.length - 1];
  const goal = s.pad.stepGoal || 0;
  const left = Math.max(0, goal - today.steps);
  const done = goal > 0 && left === 0;
  const running = s.pad.belt === "running";

  $("btnPin").setAttribute("aria-pressed", String(s.widget.pinned));

  const liquid = $("liquid");
  liquid.style.width = goal ? `${Math.min(100, (today.steps / goal) * 100)}%` : "0";
  liquid.className = "liquid" + (done ? " done" : running ? " live" : "") + (today.steps ? "" : " empty");

  if (!goal) {
    $("big").textContent = num(today.steps);
    $("bigLabel").textContent = "lépés ma";
    $("progress").textContent = "Nincs beállítva napi cél";
    $("eta").textContent = "";
  } else if (done) {
    $("big").textContent = num(today.steps);
    $("bigLabel").textContent = "lépés, megvan a mai cél";
    $("progress").textContent = `Cél: ${num(goal)}`;
    $("eta").textContent = "";
  } else {
    $("big").textContent = num(left);
    $("bigLabel").textContent = "lépés a célig";
    $("progress").textContent = `${num(today.steps)} / ${num(goal)}`;
    $("eta").textContent = eta(left, s.pad.session, today, running);
  }
}

// Time left at the pace of this walk (once it has a minute of data), otherwise at today's average pace.
function eta(left, ses, today, running) {
  const pace = running && ses.steps && ses.elapsed_s >= 60 ? ses.steps / ses.elapsed_s
    : today.walk > 0 ? today.steps / today.walk : 0;
  if (!pace) return "";
  const min = Math.max(1, Math.round(left / pace / 60));
  return min < 60 ? `kb. ${min} perc séta` : `kb. ${Math.floor(min / 60)} ó ${min % 60} p séta`;
}
