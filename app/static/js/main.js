import { el, panels, renderDiagnostics, state, tabs } from "./dom.js";
import { bindRecordEvents, connectLevelSocket, loadDevices, renderCurrent } from "./record.js";
import { bindTrainEvents, pollTrain, setTrainCallbacks, startTrainPolling, stopTrainPolling } from "./train.js";
import {
  bindBroadcastEvents,
  connectBroadcastSocket,
  disconnectBroadcastSocket,
  loadDictionary,
  loadOutputDevices,
  pollBroadcast,
  showSpeakError,
  stopSpeaking,
} from "./broadcast.js";

function switchTab(name, focusTab = false) {
  state.activeTab = name;
  for (const btn of tabs) {
    const selected = btn.dataset.tab === name;
    btn.setAttribute("aria-selected", String(selected));
    btn.tabIndex = selected ? 0 : -1;
    if (selected && focusTab) btn.focus();
  }
  for (const [key, panel] of Object.entries(panels)) {
    panel.hidden = key !== name;
  }
  if (name === "broadcast") {
    stopTrainPolling();
    loadOutputDevices();
    loadDictionary();
    pollBroadcast();
    connectBroadcastSocket();
  } else if (name === "train") {
    disconnectBroadcastSocket();
    pollTrain();
    startTrainPolling();
  } else {
    disconnectBroadcastSocket();
    stopTrainPolling();
    loadDevices();
  }
}

async function restartEngine() {
  el.engineRestartBtn.disabled = true;
  el.bcEngineRestartBtn.disabled = true;
  try {
    const res = await fetch("/api/engine/restart", { method: "POST" });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      const msg = "⚠ " + (err.detail || "엔진을 재시작하지 못했어요.");
      if (state.activeTab === "train") {
        el.trainError.textContent = msg;
        el.trainError.hidden = false;
      } else {
        showSpeakError(err.detail || "엔진을 재시작하지 못했어요.");
      }
    }
  } catch {
    if (state.activeTab === "broadcast") showSpeakError("서버와 연결할 수 없어요.");
  } finally {
    el.engineRestartBtn.disabled = false;
    el.bcEngineRestartBtn.disabled = false;
    if (state.activeTab === "train") await pollTrain();
    if (state.activeTab === "broadcast") await pollBroadcast();
  }
}

function setupTabs() {
  for (const btn of tabs) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    btn.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault();
      const idx = tabs.indexOf(btn);
      const nextIdx = (idx + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
      switchTab(tabs[nextIdx].dataset.tab, true);
    });
  }
}

window.focusSpeakInput = () => {
  switchTab("broadcast");
  el.speakInput.focus();
};

async function init() {
  el.overlayUrlInput.value = `${location.origin}/overlay`;
  setupTabs();
  setTrainCallbacks({ switchTab, restartEngine });
  bindRecordEvents();
  bindTrainEvents();
  bindBroadcastEvents(restartEngine);

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.editingVoiceId === null) {
      stopSpeaking();
    }
  });

  try {
    const [scriptRes, progRes] = await Promise.all([
      fetch("/api/script"),
      fetch("/api/progress"),
    ]);
    if (!scriptRes.ok || !progRes.ok) {
      throw new Error("초기 데이터를 불러오지 못했어요.");
    }
    const scriptData = await scriptRes.json();
    const progData = await progRes.json();

    state.sentences = scriptData.sentences || [];
    state.done = new Set(progData.done || []);
    const maxIdx = Math.max(state.sentences.length - 1, 0);
    state.currentIndex = Math.min(Math.max(Number(progData.current_index) || 0, 0), maxIdx);
    renderCurrent();
  } catch (err) {
    el.diagBanner.innerHTML = "";
    const div = document.createElement("div");
    div.className = "callout callout-error";
    div.textContent = "⚠ 오류 · " + (err?.message || "서버와 연결할 수 없어요.");
    el.diagBanner.appendChild(div);
    el.diagBanner.hidden = false;
  }

  loadDevices();
  connectLevelSocket();

  fetch("/api/diagnostics")
    .then((r) => r.json())
    .then(renderDiagnostics)
    .catch(() => {});
}

init();
