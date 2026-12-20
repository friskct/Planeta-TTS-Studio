import { el, state } from "./dom.js";
import { renderCurrent } from "./record.js";

let switchTabRef = () => {};
let onRestartEngineRef = () => {};

export function setTrainCallbacks({ switchTab, restartEngine }) {
  switchTabRef = switchTab;
  onRestartEngineRef = restartEngine;
}

export function startTrainPolling() {
  stopTrainPolling();
  state.trainTimer = setInterval(() => {
    if (state.activeTab === "train") pollTrain();
  }, 1000);
}

export function stopTrainPolling() {
  if (state.trainTimer) {
    clearInterval(state.trainTimer);
    state.trainTimer = null;
  }
}

function renderVoices(voices, activeVoice) {
  const activeId = activeVoice ? activeVoice.id : null;
  el.useBaseVoiceBtn.disabled = !activeId;
  el.voiceEmpty.hidden = voices.length > 0;
  const sig = JSON.stringify({
    activeId,
    edit: state.editingVoiceId,
    del: state.confirmDeleteVoiceId,
    ids: voices.map((v) => [v.id, v.name, v.created]),
  });
  if (sig === state.lastVoicesSig) return;
  state.lastVoicesSig = sig;
  el.voiceList.innerHTML = "";
  for (const v of voices) {
    const li = document.createElement("li");
    li.className = "voice-item";
    const info = document.createElement("div");
    info.className = "voice-info";

    if (state.editingVoiceId === v.id) {
      const input = document.createElement("input");
      input.type = "text";
      input.className = "input voice-rename-input";
      input.maxLength = 30;
      input.value = v.name || v.id;
      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "btn btn-primary btn-sm";
      saveBtn.textContent = "저장";
      saveBtn.addEventListener("click", () => submitRename(v.id, input.value));
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-secondary btn-sm";
      cancelBtn.textContent = "취소";
      cancelBtn.addEventListener("click", () => {
        state.editingVoiceId = null;
        state.lastVoicesSig = "";
        pollTrain();
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") submitRename(v.id, input.value);
        else if (e.key === "Escape") {
          state.editingVoiceId = null;
          state.lastVoicesSig = "";
          pollTrain();
        }
      });
      info.appendChild(input);
      info.appendChild(saveBtn);
      info.appendChild(cancelBtn);
    } else {
      const name = document.createElement("span");
      name.className = "voice-name";
      name.textContent = v.name || v.id;
      info.appendChild(name);
      if (v.created) {
        const dt = document.createElement("span");
        dt.className = "voice-date mono";
        dt.textContent = String(v.created).replace("T", " ");
        info.appendChild(dt);
      }
      if (v.id === activeId) {
        const badge = document.createElement("span");
        badge.className = "badge badge-ok";
        badge.textContent = "✓ 사용 중";
        info.appendChild(badge);
      }
    }

    const actions = document.createElement("div");
    actions.className = "voice-actions";
    const prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.className = "btn btn-secondary btn-sm";
    prevBtn.textContent = "미리듣기";
    prevBtn.addEventListener("click", () => previewVoice(v.id, el.voiceListMsg, prevBtn));

    const applyBtn = document.createElement("button");
    applyBtn.type = "button";
    applyBtn.className = "btn btn-secondary btn-sm";
    applyBtn.textContent = v.id === activeId ? "적용됨" : "송출 적용";
    applyBtn.disabled = v.id === activeId;
    applyBtn.addEventListener("click", () => activateVoice(v.id, el.voiceListMsg, false));

    const renameBtn = document.createElement("button");
    renameBtn.type = "button";
    renameBtn.className = "btn btn-secondary btn-sm";
    renameBtn.textContent = "이름 변경";
    renameBtn.addEventListener("click", () => {
      state.confirmDeleteVoiceId = null;
      state.editingVoiceId = v.id;
      state.lastVoicesSig = "";
      pollTrain();
    });

    actions.appendChild(prevBtn);
    actions.appendChild(applyBtn);
    actions.appendChild(renameBtn);

    if (state.confirmDeleteVoiceId === v.id) {
      const confirmBtn = document.createElement("button");
      confirmBtn.type = "button";
      confirmBtn.className = "btn btn-danger btn-sm";
      confirmBtn.textContent = "삭제 확인";
      confirmBtn.addEventListener("click", () => deleteVoice(v.id));
      const cancelDel = document.createElement("button");
      cancelDel.type = "button";
      cancelDel.className = "btn btn-secondary btn-sm";
      cancelDel.textContent = "취소";
      cancelDel.addEventListener("click", () => {
        state.confirmDeleteVoiceId = null;
        state.lastVoicesSig = "";
        pollTrain();
      });
      actions.appendChild(confirmBtn);
      actions.appendChild(cancelDel);
    } else {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-secondary btn-sm btn-danger-ghost";
      delBtn.textContent = "삭제";
      delBtn.addEventListener("click", () => {
        state.editingVoiceId = null;
        state.confirmDeleteVoiceId = v.id;
        state.lastVoicesSig = "";
        pollTrain();
      });
      actions.appendChild(delBtn);
    }

    li.appendChild(info);
    li.appendChild(actions);
    el.voiceList.appendChild(li);
  }
}

async function submitRename(voiceId, newName) {
  try {
    const res = await fetch(`/api/voices/${encodeURIComponent(voiceId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newName }),
    });
    const data = await res.json();
    if (!res.ok) {
      el.voiceListMsg.className = "feedback feedback-error";
      el.voiceListMsg.textContent = "⚠ " + (data.detail || "이름을 변경하지 못했어요.");
      el.voiceListMsg.hidden = false;
      return;
    }
    state.editingVoiceId = null;
    state.lastVoicesSig = "";
    el.voiceListMsg.className = "feedback feedback-ok";
    el.voiceListMsg.textContent = "✓ 목소리 이름을 변경했어요.";
    el.voiceListMsg.hidden = false;
    await pollTrain();
  } catch {
    el.voiceListMsg.className = "feedback feedback-error";
    el.voiceListMsg.textContent = "⚠ 서버와 연결할 수 없어요.";
    el.voiceListMsg.hidden = false;
  }
}

async function deleteVoice(voiceId) {
  try {
    const res = await fetch(`/api/voices/${encodeURIComponent(voiceId)}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) {
      el.voiceListMsg.className = "feedback feedback-error";
      el.voiceListMsg.textContent = "⚠ " + (data.detail || "목소리 모델을 삭제하지 못했어요.");
      el.voiceListMsg.hidden = false;
      return;
    }
    state.confirmDeleteVoiceId = null;
    state.lastVoicesSig = "";
    el.voiceListMsg.className = "feedback feedback-ok";
    el.voiceListMsg.textContent = "✓ 목소리 모델을 삭제했어요.";
    el.voiceListMsg.hidden = false;
    await pollTrain();
  } catch {
    el.voiceListMsg.className = "feedback feedback-error";
    el.voiceListMsg.textContent = "⚠ 서버와 연결할 수 없어요.";
    el.voiceListMsg.hidden = false;
  }
}

function renderTrain(data) {
  const d = data.data || {};
  const total = state.sentences.length || 200;
  el.trainDoneCount.textContent = `${d.done_count || 0} / ${total}`;
  el.trainUsableCount.textContent = `${d.trainable_count || 0}문장`;
  el.trainDuration.textContent = `${d.total_minutes ?? 0}분`;
  el.trainEstimate.textContent = `약 ${d.estimate_min ?? 5}분`;

  if (!state.trainDefaultsLoaded && d.defaults) {
    el.sovitsEpochsInput.value = String(d.defaults.sovits_epochs);
    el.gptEpochsInput.value = String(d.defaults.gpt_epochs);
    el.batchSizeInput.value = String(d.defaults.batch_size);
    state.trainDefaultsLoaded = true;
  }

  const eng = data.engine || {};
  if (!eng.installed) {
    el.trainEngineBadge.className = "badge badge-warn";
    el.trainEngineBadge.textContent = "▲ 엔진 미설치";
  } else if (eng.state === "ready") {
    el.trainEngineBadge.className = "badge badge-ok";
    el.trainEngineBadge.textContent = "● 엔진 준비 완료";
  } else if (eng.state === "starting") {
    el.trainEngineBadge.className = "badge badge-accent";
    el.trainEngineBadge.textContent = "▶ 엔진 시작 중";
  } else if (eng.state === "error") {
    el.trainEngineBadge.className = "badge badge-warn";
    el.trainEngineBadge.textContent = "⚠ 엔진 오류";
  } else {
    el.trainEngineBadge.className = "badge badge-neutral";
    el.trainEngineBadge.textContent = "○ 엔진 대기 중";
  }

  const warns = [];
  if (data.gpu_error) warns.push(data.gpu_error);
  if (eng.state === "error") warns.push(eng.error || "음성 엔진 오류가 발생했어요.");
  if (!eng.installed) warns.push("음성 엔진이 설치되지 않았어요. 시작하기.bat을 다시 실행해 주세요.");
  if ((d.trainable_count || 0) < (d.min_required || 30)) {
    warns.push(`최소 ${d.min_required || 30}문장 이상 녹음해야 학습할 수 있어요(현재 ${d.trainable_count || 0}문장).`);
  }
  if (!d.emo_calm_recorded) {
    warns.push("'차분' 감정 대표 클립(3~10초)을 녹음하면 미리듣기와 실시간 송출에 바로 사용할 수 있어요.");
  }
  if (warns.length) {
    el.trainPrereqWarn.textContent = "▲ " + warns.join(" · ");
    el.trainPrereqWarn.hidden = false;
  } else {
    el.trainPrereqWarn.hidden = true;
  }

  el.engineRestartBtn.hidden = eng.state !== "error";

  const running = Boolean(data.running);
  el.trainStartBtn.disabled = running || Boolean(data.gpu_error) || !eng.installed || (d.trainable_count || 0) < (d.min_required || 30);
  el.trainStopBtn.hidden = !running;
  if (running || (data.elapsed || 0) > 0) {
    const sec = Math.floor(data.elapsed || 0);
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    el.trainElapsed.textContent = m > 0 ? `${m}분 ${s}초` : `${s}초`;
    el.trainElapsed.hidden = false;
  } else {
    el.trainElapsed.hidden = true;
  }

  const icons = { pending: "○", running: "▶", done: "✓", failed: "⚠" };
  const stepItems = el.trainSteps.querySelectorAll(".step-item");
  for (const st of data.steps || []) {
    const node = Array.from(stepItems).find((n) => n.dataset.step === st.key);
    if (!node) continue;
    node.className = `step-item ${st.state}`;
    node.textContent = `${icons[st.state] || "○"} ${st.label}`;
  }

  if (running && data.progress && data.progress.total_epochs > 0) {
    const pr = data.progress;
    el.trainProgressWrap.hidden = false;
    el.trainProgressLabel.textContent = `${pr.label} (${pr.epoch} / ${pr.total_epochs} epoch)`;
    el.trainProgressPct.textContent = `${pr.pct}%`;
    el.trainProgressFill.style.width = `${Math.min(100, Math.max(0, pr.pct))}%`;
  } else {
    el.trainProgressWrap.hidden = true;
  }

  if (data.detail) {
    el.trainDetail.textContent = data.detail;
    el.trainDetail.hidden = false;
  } else {
    el.trainDetail.hidden = true;
  }
  if (data.log_tail) {
    el.trainLogTail.textContent = data.log_tail;
    el.trainLogTail.hidden = false;
  } else {
    el.trainLogTail.hidden = true;
  }
  if (data.error) {
    el.trainError.textContent = "⚠ " + data.error;
    el.trainError.hidden = false;
  } else {
    el.trainError.hidden = true;
  }

  if (data.result) {
    state.trainResultVoiceId = data.result.id;
    el.trainResultName.textContent = `✓ ${data.result.name}`;
    el.trainResultCard.hidden = false;
  } else {
    el.trainResultCard.hidden = true;
  }

  renderVoices(data.voices || [], data.active_voice || null);
}

export async function pollTrain() {
  try {
    const res = await fetch("/api/train/status");
    if (!res.ok) return;
    renderTrain(await res.json());
  } catch {
    // ignore transient error
  }
}

async function startTraining() {
  el.trainError.hidden = true;
  el.trainResultMsg.hidden = true;
  const name = el.voiceNameInput.value.trim();
  if (!name) {
    el.trainError.textContent = "⚠ 목소리 이름을 입력해 주세요.";
    el.trainError.hidden = false;
    return;
  }
  const payload = {
    name,
    sovits_epochs: Number(el.sovitsEpochsInput.value),
    gpt_epochs: Number(el.gptEpochsInput.value),
    batch_size: Number(el.batchSizeInput.value),
  };
  try {
    const res = await fetch("/api/train/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      el.trainError.textContent = "⚠ " + (data.detail || "학습을 시작하지 못했어요.");
      el.trainError.hidden = false;
      return;
    }
    await pollTrain();
  } catch {
    el.trainError.textContent = "⚠ 서버와 연결할 수 없어요.";
    el.trainError.hidden = false;
  }
}

async function stopTraining() {
  try {
    await fetch("/api/train/stop", { method: "POST" });
    await pollTrain();
  } catch {
    // ignore
  }
}

async function previewVoice(voiceId, msgEl, triggerBtn = null) {
  if (!voiceId || state.previewBusy) return;
  state.previewBusy = true;
  if (triggerBtn) triggerBtn.disabled = true;
  if (el.trainPreviewBtn) el.trainPreviewBtn.disabled = true;
  msgEl.className = "feedback feedback-ok";
  msgEl.textContent = "미리듣기 음성 생성 중...";
  msgEl.hidden = false;
  try {
    const res = await fetch("/api/train/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_id: voiceId }),
    });
    if (!res.ok) {
      const err = await res.json();
      msgEl.className = "feedback feedback-error";
      msgEl.textContent = "⚠ " + (err.detail || "미리듣기를 만들지 못했어요.");
      return;
    }
    const blob = await res.blob();
    if (state.previewBlobUrl) URL.revokeObjectURL(state.previewBlobUrl);
    const url = URL.createObjectURL(blob);
    state.previewBlobUrl = url;
    el.trainPreviewAudio.src = url;
    el.trainPreviewAudio.hidden = false;
    el.trainPreviewAudio.play().catch(() => {});
    msgEl.className = "feedback feedback-ok";
    msgEl.textContent = "✓ 미리듣기 음성이 준비됐어요.";
  } catch {
    msgEl.className = "feedback feedback-error";
    msgEl.textContent = "⚠ 미리듣기 요청에 실패했어요.";
  } finally {
    state.previewBusy = false;
    if (triggerBtn) triggerBtn.disabled = false;
    if (el.trainPreviewBtn) el.trainPreviewBtn.disabled = false;
  }
}

async function activateVoice(voiceId, msgEl, goBroadcast) {
  try {
    const res = await fetch("/api/voices/activate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_id: voiceId }),
    });
    if (!res.ok) {
      const err = await res.json();
      msgEl.className = "feedback feedback-error";
      msgEl.textContent = "⚠ " + (err.detail || "목소리를 적용하지 못했어요.");
      msgEl.hidden = false;
      return;
    }
    if (goBroadcast) {
      switchTabRef("broadcast");
    } else {
      msgEl.className = "feedback feedback-ok";
      msgEl.textContent = voiceId ? "✓ 선택한 목소리를 방송 송출에 적용했어요." : "✓ 기본 모델로 되돌렸어요.";
      msgEl.hidden = false;
      await pollTrain();
    }
  } catch {
    msgEl.className = "feedback feedback-error";
    msgEl.textContent = "⚠ 서버와 연결할 수 없어요.";
    msgEl.hidden = false;
  }
}

async function purgeTrainingWavs() {
  try {
    const res = await fetch("/api/record/purge-training-wavs", { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      el.purgeWavsMsg.className = "feedback feedback-error";
      el.purgeWavsMsg.textContent = "⚠ " + (data.detail || "원본 녹음을 정리하지 못했어요.");
      el.purgeWavsMsg.hidden = false;
      return;
    }
    el.purgeConfirmWrap.hidden = true;
    state.done = new Set(data.done || []);
    renderCurrent();
    el.purgeWavsMsg.className = "feedback feedback-ok";
    el.purgeWavsMsg.textContent = `✓ 학습용 원본 ${data.deleted_count}개 삭제 완료 (감정 클립 ${data.kept_count}개 보존)`;
    el.purgeWavsMsg.hidden = false;
    await pollTrain();
  } catch {
    el.purgeWavsMsg.className = "feedback feedback-error";
    el.purgeWavsMsg.textContent = "⚠ 서버와 연결할 수 없어요.";
    el.purgeWavsMsg.hidden = false;
  }
}

export function bindTrainEvents() {
  el.engineRestartBtn.addEventListener("click", () => onRestartEngineRef());
  el.trainStartBtn.addEventListener("click", startTraining);
  el.trainStopBtn.addEventListener("click", stopTraining);
  el.trainPreviewBtn.addEventListener("click", () => previewVoice(state.trainResultVoiceId, el.trainResultMsg, el.trainPreviewBtn));
  el.trainApplyBtn.addEventListener("click", () => activateVoice(state.trainResultVoiceId, el.trainResultMsg, true));
  el.useBaseVoiceBtn.addEventListener("click", () => activateVoice(null, el.voiceListMsg, false));
  el.purgeWavsBtn.addEventListener("click", () => {
    el.purgeWavsMsg.hidden = true;
    el.purgeConfirmWrap.hidden = false;
  });
  el.purgeCancelBtn.addEventListener("click", () => {
    el.purgeConfirmWrap.hidden = true;
  });
  el.purgeConfirmBtn.addEventListener("click", purgeTrainingWavs);
}
