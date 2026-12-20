import { el, state } from "./dom.js";

export function showFeedback(kind, text) {
  if (!text) {
    el.recordFeedback.hidden = true;
    el.recordFeedback.textContent = "";
    return;
  }
  const icon = kind === "error" ? "⚠ " : kind === "warn" ? "▲ " : "✓ ";
  el.recordFeedback.className = `feedback feedback-${kind}`;
  el.recordFeedback.textContent = icon + text;
  el.recordFeedback.hidden = false;
}

function formatElapsed(sec) {
  const s = Math.max(0, Number(sec) || 0);
  return s.toFixed(1) + "초";
}

export function updateRecordButton(elapsed = 0) {
  el.recordBtn.classList.toggle("recording", state.recording);
  el.recordBtn.setAttribute("aria-pressed", String(state.recording));
  el.recordBtnLabel.textContent = state.recording ? `녹음 정지 (${formatElapsed(elapsed)})` : "녹음 시작";
  el.prevBtn.disabled = state.recording || state.currentIndex <= 0;
  el.nextBtn.disabled = state.recording || state.currentIndex >= state.sentences.length - 1;
  el.sentenceJumpSelect.disabled = state.recording;
  el.jumpUndoneBtn.disabled = state.recording;
  const item = state.sentences[state.currentIndex];
  const isDone = item ? state.done.has(item.id) : false;
  el.deleteRecBtn.disabled = state.recording || !isDone;
}

function renderJumpSelect() {
  if (!state.sentences.length) return;
  const sig = `${Array.from(state.done).sort().join(",")}:${state.sentences.length}`;
  if (sig !== state.lastJumpSig) {
    state.lastJumpSig = sig;
    el.sentenceJumpSelect.innerHTML = "";
    state.sentences.forEach((s, idx) => {
      const opt = document.createElement("option");
      opt.value = String(idx);
      const mark = state.done.has(s.id) ? "✓" : "○";
      const snippet = s.text.length > 26 ? s.text.slice(0, 26) + "…" : s.text;
      opt.textContent = `${mark} ${idx + 1}. [${s.category}] ${snippet}`;
      el.sentenceJumpSelect.appendChild(opt);
    });
  }
  el.sentenceJumpSelect.value = String(state.currentIndex);
}

export function renderProgress() {
  const total = state.sentences.length || 200;
  const count = state.done.size;
  const pct = total ? Math.round((count / total) * 100) : 0;
  el.progressLabel.textContent = `완료 ${count} / ${total}`;
  el.progressPct.textContent = `${pct}%`;
  el.progressFill.style.width = `${pct}%`;
  el.trainDoneCount.textContent = `${count} / ${total}`;
  renderJumpSelect();
}

export function renderCurrent() {
  if (!state.sentences.length) return;
  const item = state.sentences[state.currentIndex];
  const isDone = state.done.has(item.id);
  el.categoryBadge.textContent = item.category;
  if (item.emotion) {
    el.emotionBadge.textContent = item.emotion;
    el.emotionBadge.hidden = false;
  } else {
    el.emotionBadge.hidden = true;
  }
  el.doneBadge.hidden = !isDone;
  el.indexLabel.textContent = `${state.currentIndex + 1} / ${state.sentences.length}`;
  el.guideText.textContent = item.guide;
  el.scriptText.textContent = `“${item.text}”`;
  el.playBtn.disabled = !isDone || state.recording;
  stopPlayback();
  updateRecordButton();
  renderProgress();
}

export function stopPlayback() {
  if (!el.playbackAudio.paused) {
    el.playbackAudio.pause();
    el.playbackAudio.currentTime = 0;
  }
  state.playing = false;
  el.playBtnLabel.textContent = "다시 듣기";
}

async function saveCurrentIndex() {
  try {
    await fetch("/api/progress", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_index: state.currentIndex }),
    });
  } catch {
    // Non-fatal: UI still moves locally.
  }
}

export async function move(delta) {
  if (state.recording || !state.sentences.length) return;
  const next = Math.min(Math.max(state.currentIndex + delta, 0), state.sentences.length - 1);
  if (next === state.currentIndex) return;
  state.currentIndex = next;
  showFeedback(null, "");
  renderCurrent();
  await saveCurrentIndex();
}

async function jumpToNextUndone() {
  if (state.recording || !state.sentences.length) return false;
  const n = state.sentences.length;
  for (let step = 1; step <= n; step++) {
    const idx = (state.currentIndex + step) % n;
    if (!state.done.has(state.sentences[idx].id)) {
      state.currentIndex = idx;
      showFeedback(null, "");
      renderCurrent();
      await saveCurrentIndex();
      return true;
    }
  }
  showFeedback("ok", "모든 문장을 녹음 완료했어요!");
  return false;
}

export async function toggleRecord() {
  if (state.busy || !state.sentences.length) return;
  state.busy = true;
  stopPlayback();
  try {
    if (!state.recording) {
      const item = state.sentences[state.currentIndex];
      const res = await fetch("/api/record/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sentence_id: item.id }),
      });
      const data = await res.json();
      if (!res.ok) {
        showFeedback("error", data.detail || "녹음을 시작하지 못했어요.");
        return;
      }
      state.recording = true;
      state.recStartedAt = Date.now();
      state.wsSawRecording = false;
      showFeedback(null, "");
      updateRecordButton(0);
      el.playBtn.disabled = true;
      el.deleteRecBtn.disabled = true;
    } else {
      const res = await fetch("/api/record/stop", { method: "POST" });
      const data = await res.json();
      state.recording = false;
      if (!res.ok) {
        showFeedback("error", data.detail || "녹음을 저장하지 못했어요.");
        renderCurrent();
        return;
      }
      if (!data.ok) {
        showFeedback("warn", data.message || "너무 짧아요. 다시 녹음해 주세요.");
        renderCurrent();
        return;
      }
      state.done = new Set(data.done || []);
      renderCurrent();
      const metrics = `(${data.duration}초 · 최고 ${data.peak_db} dB · 평균 ${data.rms_db ?? "--"} dB)`;
      if (data.warning) {
        showFeedback("warn", `${data.warning} ${metrics}`);
      } else {
        showFeedback("ok", `저장 완료 ${metrics}`);
        if (el.autoAdvanceToggle.checked && state.currentIndex < state.sentences.length - 1) {
          state.currentIndex += 1;
          renderCurrent();
          await saveCurrentIndex();
          showFeedback("ok", `이전 문장 저장 완료 ${metrics} — 다음 문장으로 이동했어요.`);
        }
      }
    }
  } catch {
    state.recording = false;
    showFeedback("error", "서버와 연결할 수 없어요.");
    renderCurrent();
  } finally {
    state.busy = false;
  }
}

async function deleteCurrent() {
  if (state.recording || !state.sentences.length) return;
  const item = state.sentences[state.currentIndex];
  if (!state.done.has(item.id)) return;
  stopPlayback();
  try {
    const res = await fetch(`/api/record/audio/${encodeURIComponent(item.id)}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) {
      showFeedback("error", data.detail || "녹음 파일을 삭제하지 못했어요.");
      return;
    }
    state.done = new Set(data.done || []);
    renderCurrent();
    showFeedback("ok", "녹음 파일을 삭제했어요.");
  } catch {
    showFeedback("error", "서버와 연결할 수 없어요.");
  }
}

function playCurrent() {
  if (state.recording || !state.sentences.length) return;
  if (state.playing) {
    stopPlayback();
    return;
  }
  const item = state.sentences[state.currentIndex];
  if (!state.done.has(item.id)) return;
  el.playbackAudio.src = `/api/record/audio/${encodeURIComponent(item.id)}?t=${Date.now()}`;
  el.playbackAudio.play().then(() => {
    state.playing = true;
    el.playBtnLabel.textContent = "재생 중지";
  }).catch(() => {
    showFeedback("error", "녹음 파일을 재생하지 못했어요.");
  });
}

function updateMeter(payload) {
  const db = Number(payload.db);
  const clamped = Math.min(0, Math.max(-60, Number.isFinite(db) ? db : -60));
  const pct = ((clamped + 60) / 60) * 100;
  el.meterFill.style.width = `${pct.toFixed(1)}%`;
  el.micMeter.setAttribute("aria-valuenow", String(Math.round(clamped)));
  el.micDb.textContent = clamped <= -59.5 ? "-- dB" : `${clamped.toFixed(1)} dB`;

  let cls = "status-muted";
  let label = "대기 중";
  let barColor = "var(--accent)";
  if (clamped >= -50) {
    if (clamped > -3) {
      cls = "status-danger";
      label = "⚠ 찢어짐 주의";
      barColor = "var(--danger)";
    } else if (clamped >= -12) {
      cls = "status-ok";
      label = "✓ 적정";
      barColor = "var(--ok)";
    } else {
      cls = "status-warn";
      label = "▼ 작음";
      barColor = "var(--warn)";
    }
  }
  el.micStatus.className = `status-label ${cls}`;
  el.micStatus.textContent = label;
  el.meterFill.style.backgroundColor = barColor;

  if (payload.recording) {
    if (state.recording) {
      state.wsSawRecording = true;
      updateRecordButton(payload.elapsed);
    }
  } else if (state.recording && (state.wsSawRecording || Date.now() - state.recStartedAt > 800)) {
    state.recording = false;
    renderCurrent();
  }
}

export function connectLevelSocket() {
  if (state.wsTimer) {
    clearTimeout(state.wsTimer);
    state.wsTimer = null;
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/level`);
  state.ws = ws;
  ws.onmessage = (event) => {
    try {
      updateMeter(JSON.parse(event.data));
    } catch {
      // Ignore malformed frame.
    }
  };
  ws.onclose = () => {
    state.ws = null;
    state.wsTimer = setTimeout(connectLevelSocket, 2000);
  };
  ws.onerror = () => {
    ws.close();
  };
}

export async function loadDevices(refresh = false) {
  try {
    let devices = [];
    let selectedId = null;
    let errMsg = null;
    if (refresh) {
      const res = await fetch("/api/devices/refresh", { method: "POST" });
      const data = await res.json();
      devices = data.input_devices || [];
      selectedId = data.selected_input_id;
      errMsg = data.input_error;
    } else {
      const res = await fetch("/api/devices/input");
      const data = await res.json();
      devices = data.devices || [];
      selectedId = data.selected_id;
      errMsg = data.error;
    }
    el.micSelect.innerHTML = "";
    if (!devices.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "연결된 마이크 없음";
      el.micSelect.appendChild(opt);
      el.micSelect.disabled = true;
    } else {
      el.micSelect.disabled = false;
      for (const d of devices) {
        const opt = document.createElement("option");
        opt.value = String(d.id);
        opt.textContent = d.default ? `${d.name} (기본)` : d.name;
        if (d.id === selectedId) opt.selected = true;
        el.micSelect.appendChild(opt);
      }
    }
    if (errMsg) {
      el.micError.textContent = "⚠ " + errMsg;
      el.micError.hidden = false;
    } else {
      el.micError.hidden = true;
    }
  } catch {
    el.micError.textContent = "⚠ 마이크 목록을 불러오지 못했어요.";
    el.micError.hidden = false;
  }
}

export function bindRecordEvents() {
  el.micSelect.addEventListener("change", async () => {
    const id = Number(el.micSelect.value);
    if (!Number.isFinite(id)) return;
    if (state.recording) {
      state.recording = false;
      showFeedback("warn", "마이크가 변경되어 진행 중이던 녹음을 취소했어요.");
    }
    try {
      const res = await fetch("/api/devices/input", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const data = await res.json();
      if (!res.ok) {
        el.micError.textContent = "⚠ " + (data.detail || "마이크를 열지 못했어요.");
        el.micError.hidden = false;
      } else {
        el.micError.hidden = true;
      }
    } catch {
      el.micError.textContent = "⚠ 마이크 변경 요청에 실패했어요.";
      el.micError.hidden = false;
    }
    renderCurrent();
  });

  el.micRefreshBtn.addEventListener("click", () => loadDevices(true));
  el.sentenceJumpSelect.addEventListener("change", async () => {
    if (state.recording) return;
    const idx = Number(el.sentenceJumpSelect.value);
    if (!Number.isFinite(idx) || idx === state.currentIndex) return;
    state.currentIndex = Math.min(Math.max(idx, 0), Math.max(state.sentences.length - 1, 0));
    showFeedback(null, "");
    renderCurrent();
    await saveCurrentIndex();
  });
  el.jumpUndoneBtn.addEventListener("click", jumpToNextUndone);
  el.prevBtn.addEventListener("click", () => move(-1));
  el.nextBtn.addEventListener("click", () => move(1));
  el.recordBtn.addEventListener("click", toggleRecord);
  el.playBtn.addEventListener("click", playCurrent);
  el.deleteRecBtn.addEventListener("click", deleteCurrent);
  el.playbackAudio.addEventListener("ended", stopPlayback);

  document.addEventListener("keydown", (e) => {
    if (state.activeTab !== "record") return;
    const tag = e.target?.tagName?.toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (e.code === "Space") {
      e.preventDefault();
      if (!e.repeat) toggleRecord();
    } else if (e.key === "ArrowLeft" && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      move(-1);
    } else if (e.key === "ArrowRight" && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      move(1);
    }
  });

  document.addEventListener("keyup", (e) => {
    if (e.code !== "Space" || state.activeTab !== "record") return;
    const tag = e.target?.tagName?.toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    e.preventDefault();
  });
}
