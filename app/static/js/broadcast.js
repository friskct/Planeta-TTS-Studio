import { el, state } from "./dom.js";

function buildOverlayUrl(style) {
  const s = style || state.overlayStyle;
  const base = `${location.origin}/overlay`;
  const params = new URLSearchParams();
  if (s.pos && s.pos !== "bottom") params.set("pos", s.pos);
  if (s.size && s.size !== "md") params.set("size", s.size);
  if (s.bg !== undefined && Math.abs(Number(s.bg) - 0.78) > 0.001) {
    params.set("bg", Number(s.bg).toFixed(2));
  }
  if (s.show_caption === false) params.set("caption", "0");
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

export function connectBroadcastSocket() {
  if (state.bcWsTimer) {
    clearTimeout(state.bcWsTimer);
    state.bcWsTimer = null;
  }
  if (state.bcWs && state.bcWs.readyState <= WebSocket.OPEN) return;
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/broadcast`);
  state.bcWs = ws;
  ws.onopen = () => {
    stopBroadcastFallbackPoll();
  };
  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "state" && msg.data) {
        renderBroadcast(msg.data);
      }
    } catch {
      // ignore malformed message
    }
  };
  ws.onclose = () => {
    state.bcWs = null;
    if (state.activeTab === "broadcast") {
      startBroadcastFallbackPoll();
      state.bcWsTimer = setTimeout(connectBroadcastSocket, 2000);
    }
  };
  ws.onerror = () => {
    ws.close();
  };
}

export function disconnectBroadcastSocket() {
  stopBroadcastFallbackPoll();
  if (state.bcWsTimer) {
    clearTimeout(state.bcWsTimer);
    state.bcWsTimer = null;
  }
  if (state.bcWs) {
    const old = state.bcWs;
    state.bcWs = null;
    old.onclose = null;
    old.close();
  }
}

function startBroadcastFallbackPoll() {
  if (state.bcPollTimer) return;
  state.bcPollTimer = setInterval(() => {
    if (state.activeTab === "broadcast") pollBroadcast();
  }, 5000);
}

function stopBroadcastFallbackPoll() {
  if (state.bcPollTimer) {
    clearInterval(state.bcPollTimer);
    state.bcPollTimer = null;
  }
}

async function copyOverlayUrl() {
  const url = el.overlayUrlInput.value;
  let copied = false;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(url);
      copied = true;
    } catch {
      copied = false;
    }
  }
  if (!copied) {
    el.overlayUrlInput.focus();
    el.overlayUrlInput.select();
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
  }
  el.copyOverlayBtn.textContent = copied ? "✓ 복사됨" : "복사 실패";
  setTimeout(() => {
    el.copyOverlayBtn.textContent = "주소 복사";
  }, 1500);
}

export async function loadOutputDevices(refresh = false) {
  try {
    let selectedName = null;
    if (refresh) {
      const res = await fetch("/api/devices/refresh", { method: "POST" });
      const data = await res.json();
      state.outputDevices = data.output_devices || [];
      selectedName = data.selected_output_name;
    } else {
      const res = await fetch("/api/devices/output");
      const data = await res.json();
      state.outputDevices = data.devices || [];
      selectedName = data.selected_name;
    }
    el.outputSelect.innerHTML = "";
    const noneOpt = document.createElement("option");
    noneOpt.value = "";
    noneOpt.textContent = "사용 안 함";
    el.outputSelect.appendChild(noneOpt);
    for (const d of state.outputDevices) {
      const opt = document.createElement("option");
      opt.value = String(d.id);
      let label = d.name;
      if (d.virtual) label += " (가상 케이블)";
      else if (d.default) label += " (기본)";
      opt.textContent = label;
      if (selectedName && d.name === selectedName) opt.selected = true;
      el.outputSelect.appendChild(opt);
    }
  } catch {
    // ignore transient error
  }
}

function renderEmotions(emotions, activeKey) {
  if (el.emotionGroup.children.length !== emotions.length) {
    el.emotionGroup.innerHTML = "";
    for (const em of emotions) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "emo-btn";
      btn.dataset.key = String(em.key);
      const title = document.createElement("span");
      title.className = "emo-name";
      title.textContent = `${em.key}. ${em.name}`;
      const meta = document.createElement("span");
      meta.className = "emo-meta";
      btn.appendChild(title);
      btn.appendChild(meta);
      btn.addEventListener("click", () => updateBroadcastSettings({ emotion: em.key }));
      el.emotionGroup.appendChild(btn);
    }
  }
  for (let i = 0; i < emotions.length; i++) {
    const em = emotions[i];
    const btn = el.emotionGroup.children[i];
    btn.setAttribute("aria-pressed", String(em.key === activeKey));
    const meta = btn.querySelector(".emo-meta");
    const label = !em.recorded ? "– 미녹음" : em.valid === false ? "⚠ 3~10초 필요" : "✓ 녹음됨";
    if (meta && meta.textContent !== label) meta.textContent = label;
  }
}

function renderQuickPhrases(phrases) {
  state.quickPhrases = phrases;
  const sig = JSON.stringify(phrases);
  if (sig === state.lastQuickSig) return;
  state.lastQuickSig = sig;
  el.quickPhraseList.innerHTML = "";
  phrases.forEach((text, idx) => {
    const chip = document.createElement("div");
    chip.className = "quick-chip";
    const sendBtn = document.createElement("button");
    sendBtn.type = "button";
    sendBtn.className = "quick-send";
    sendBtn.textContent = text;
    sendBtn.addEventListener("click", () => sendSpeak(text));
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "quick-del";
    delBtn.setAttribute("aria-label", `${text} 삭제`);
    delBtn.textContent = "×";
    delBtn.addEventListener("click", () => {
      const next = state.quickPhrases.filter((_, i) => i !== idx);
      updateBroadcastSettings({ quick_phrases: next }, el.quickError);
    });
    chip.appendChild(sendBtn);
    chip.appendChild(delBtn);
    el.quickPhraseList.appendChild(chip);
  });
}

function renderBroadcast(data) {
  state.lastBroadcast = data;
  const s = data.settings || {};
  const count = Number(data.overlay_clients) || 0;
  const connText = count > 0 ? `● OBS 연결됨 (${count})` : "○ OBS 미연결";
  el.obsStatusBadge.textContent = connText;
  el.obsStatusBadge.className = count > 0 ? "badge badge-ok" : "badge badge-neutral";
  el.overlayConnText.textContent = connText;
  el.overlayConnText.className = `status-label ${count > 0 ? "status-ok" : "status-muted"}`;

  if (count > 0 && !state.obsAutoCollapsed) {
    el.obsSetupDetails.open = false;
    state.obsAutoCollapsed = true;
  }

  el.overlayAudioToggle.checked = Boolean(s.overlay_audio);
  el.monitorToggle.checked = Boolean(s.monitor_enabled);
  const volPct = Math.round((Number(s.monitor_volume) || 0) * 100);
  if (document.activeElement !== el.monitorVolume) {
    el.monitorVolume.value = String(volPct);
    el.monitorVolumeVal.textContent = `${volPct}%`;
  }
  if (document.activeElement !== el.speedRange) {
    const sp = Number(s.speed) || 1.0;
    el.speedRange.value = sp.toFixed(2);
    el.speedVal.textContent = `${sp.toFixed(2)}x`;
  }
  el.alwaysOnTopToggle.checked = Boolean(s.always_on_top);

  const style = s.overlay_style || state.overlayStyle;
  state.overlayStyle = style;
  el.overlayPosSelect.value = style.pos || "bottom";
  el.overlaySizeSelect.value = style.size || "md";
  const bgPct = Math.round((style.bg ?? 0.78) * 100);
  if (document.activeElement !== el.overlayBgRange) {
    el.overlayBgRange.value = String(bgPct);
    el.overlayBgVal.textContent = `${bgPct}%`;
  }
  el.overlayCaptionToggle.checked = style.show_caption !== false;
  el.overlayUrlInput.value = buildOverlayUrl(style);

  if (document.activeElement !== el.outputSelect) {
    const existingMissing = el.outputSelect.querySelector('option[value="__missing__"]');
    const savedName = s.output_device_name;
    const match = savedName ? state.outputDevices.find((d) => d.name === savedName) : null;
    if (savedName && !match) {
      if (!existingMissing) {
        const opt = document.createElement("option");
        opt.value = "__missing__";
        opt.textContent = `${savedName} (연결 끊김)`;
        el.outputSelect.appendChild(opt);
      } else {
        existingMissing.textContent = `${savedName} (연결 끊김)`;
      }
      el.outputSelect.value = "__missing__";
    } else {
      if (existingMissing) existingMissing.remove();
      el.outputSelect.value = match ? String(match.id) : "";
    }
  }

  const desktopOk = Boolean(data.desktop);
  el.alwaysOnTopToggle.disabled = !desktopOk;
  el.desktopHint.hidden = desktopOk;

  renderEmotions(data.emotions || [], Number(s.emotion) || 1);
  renderQuickPhrases(Array.isArray(s.quick_phrases) ? s.quick_phrases : []);

  const hotkeys = data.hotkeys || [];
  if (desktopOk && hotkeys.length) {
    el.hotkeyWrap.hidden = false;
    const hkSig = JSON.stringify(hotkeys);
    if (hkSig !== state.lastHotkeysSig) {
      state.lastHotkeysSig = hkSig;
      el.hotkeyList.innerHTML = "";
      const prevTarget = el.hotkeyTargetSelect.value;
      el.hotkeyTargetSelect.innerHTML = "";
      for (const hk of hotkeys) {
        const li = document.createElement("li");
        li.className = hk.ok ? "hotkey-chip mono" : "hotkey-chip failed mono";
        li.textContent = hk.ok ? `${hk.combo} · ${hk.action}` : `⚠ ${hk.combo} · 등록 실패`;
        el.hotkeyList.appendChild(li);

        if (hk.key) {
          const opt = document.createElement("option");
          opt.value = hk.key;
          opt.textContent = `${hk.action} (${hk.combo})`;
          el.hotkeyTargetSelect.appendChild(opt);
        }
      }
      if (prevTarget) el.hotkeyTargetSelect.value = prevTarget;
    }
  } else {
    el.hotkeyWrap.hidden = true;
  }

  const hasOutput = (count > 0 && s.overlay_audio) || Boolean(s.output_device_name) || Boolean(s.monitor_enabled);
  el.noOutputWarn.hidden = hasOutput;

  const eng = data.engine || {};
  const engLabel = eng.name || "윈도우 테스트 음성";
  el.engineInfoText.textContent = eng.fallback_reason
    ? `현재 엔진: ${engLabel} · ${eng.fallback_reason}`
    : `현재 엔진: ${engLabel}`;
  el.bcEngineRestartBtn.hidden = eng.server_state !== "error";
  if (data.active_voice && data.active_voice.name) {
    el.activeVoiceText.textContent = `사용 중인 목소리: ${data.active_voice.name}`;
    el.activeVoiceText.hidden = false;
  } else {
    el.activeVoiceText.hidden = true;
  }

  const errs = [];
  if (data.engine && data.engine.error) errs.push(data.engine.error);
  if (data.output_error) errs.push(data.output_error);
  if (errs.length) {
    el.broadcastAlert.textContent = "⚠ " + errs.join(" · ");
    el.broadcastAlert.hidden = false;
  } else {
    el.broadcastAlert.hidden = true;
  }

  el.currentSpeaking.textContent = data.current ? `▶ ${data.current.text}` : "대기 중";

  const q = data.queue || [];
  if (q.length) {
    el.queueWrap.hidden = false;
    const qSig = JSON.stringify(q);
    if (qSig !== state.lastQueueSig) {
      state.lastQueueSig = qSig;
      el.queueList.innerHTML = "";
      for (const item of q) {
        const li = document.createElement("li");
        li.textContent = `• ${item.text}`;
        el.queueList.appendChild(li);
      }
    }
  } else {
    el.queueWrap.hidden = true;
    state.lastQueueSig = "";
  }

  const hist = data.history || [];
  el.historyEmpty.hidden = hist.length > 0;
  const hSig = JSON.stringify(hist);
  if (hSig !== state.lastHistorySig) {
    state.lastHistorySig = hSig;
    el.historyList.innerHTML = "";
    for (const h of hist) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-btn";
      btn.textContent = h.text;
      btn.addEventListener("click", () => sendSpeak(h.text));
      li.appendChild(btn);
      el.historyList.appendChild(li);
    }
  }
}

export async function pollBroadcast() {
  try {
    const res = await fetch("/api/broadcast/state");
    if (!res.ok) return;
    renderBroadcast(await res.json());
  } catch {
    // ignore transient poll error
  }
}

export async function updateBroadcastSettings(partial, errTarget = null) {
  if (errTarget) errTarget.hidden = true;
  try {
    const res = await fetch("/api/broadcast/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(partial),
    });
    if (!res.ok) {
      const err = await res.json();
      const msg = err.detail || "설정을 저장하지 못했어요.";
      if (errTarget) {
        errTarget.textContent = "⚠ " + msg;
        errTarget.hidden = false;
      } else {
        showSpeakError(msg);
      }
      return false;
    }
    if (!state.bcWs || state.bcWs.readyState !== WebSocket.OPEN) {
      await pollBroadcast();
    }
    return true;
  } catch {
    if (errTarget) {
      errTarget.textContent = "⚠ 서버와 연결할 수 없어요.";
      errTarget.hidden = false;
    } else {
      showSpeakError("서버와 연결할 수 없어요.");
    }
    return false;
  }
}

export function showSpeakError(msg) {
  if (!msg) {
    el.speakError.hidden = true;
    el.speakError.textContent = "";
    return;
  }
  el.speakError.textContent = "⚠ " + msg;
  el.speakError.hidden = false;
}

export async function sendSpeak(text) {
  showSpeakError("");
  try {
    const res = await fetch("/api/broadcast/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const data = await res.json();
    if (!res.ok) {
      showSpeakError(data.detail || "송출하지 못했어요.");
      return false;
    }
    if (!state.bcWs || state.bcWs.readyState !== WebSocket.OPEN) {
      await pollBroadcast();
    }
    return true;
  } catch {
    showSpeakError("서버와 연결할 수 없어요.");
    return false;
  }
}

async function speakFromInput() {
  const text = el.speakInput.value.trim();
  if (!text) return;
  const ok = await sendSpeak(text);
  if (ok) {
    el.speakInput.value = "";
    el.dictPreview.hidden = true;
  }
}

export async function stopSpeaking() {
  try {
    await fetch("/api/broadcast/stop", { method: "POST" });
  } catch {
    // ignore
  }
  if (state.activeTab === "broadcast" && (!state.bcWs || state.bcWs.readyState !== WebSocket.OPEN)) {
    await pollBroadcast();
  }
}

function schedulePreview() {
  if (state.previewTimer) clearTimeout(state.previewTimer);
  const text = el.speakInput.value;
  if (!text.trim()) {
    el.dictPreview.hidden = true;
    return;
  }
  state.previewTimer = setTimeout(async () => {
    try {
      const res = await fetch("/api/dict/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      const data = await res.json();
      if (data.converted && data.converted !== text) {
        el.dictPreview.textContent = `읽을 문장: ${data.converted}`;
        el.dictPreview.hidden = false;
      } else {
        el.dictPreview.hidden = true;
      }
    } catch {
      el.dictPreview.hidden = true;
    }
  }, 150);
}

function showDictError(msg) {
  if (!msg) {
    el.dictError.hidden = true;
    el.dictError.textContent = "";
    return;
  }
  el.dictError.textContent = "⚠ " + msg;
  el.dictError.hidden = false;
}

function renderDictionary() {
  el.dictList.innerHTML = "";
  state.dictEntries.forEach((entry, idx) => {
    const li = document.createElement("li");
    li.className = "dict-item";
    const span = document.createElement("span");
    span.textContent = `${entry.src} → ${entry.dst}`;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "dict-del";
    del.textContent = "삭제";
    del.addEventListener("click", () => {
      const next = state.dictEntries.filter((_, i) => i !== idx);
      saveDictionary(next);
    });
    li.appendChild(span);
    li.appendChild(del);
    el.dictList.appendChild(li);
  });
}

export async function loadDictionary() {
  try {
    const res = await fetch("/api/dict");
    const data = await res.json();
    state.dictEntries = data.entries || [];
    renderDictionary();
  } catch {
    showDictError("사전을 불러오지 못했어요.");
  }
}

async function saveDictionary(entries) {
  showDictError("");
  try {
    const res = await fetch("/api/dict", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ entries }),
    });
    const data = await res.json();
    if (!res.ok) {
      showDictError(data.detail || "사전을 저장하지 못했어요.");
      return false;
    }
    state.dictEntries = data.entries || [];
    renderDictionary();
    schedulePreview();
    return true;
  } catch {
    showDictError("사전을 저장하지 못했어요.");
    return false;
  }
}

export function bindBroadcastEvents(onRestartEngine) {
  el.outputRefreshBtn.addEventListener("click", () => loadOutputDevices(true));
  el.bcEngineRestartBtn.addEventListener("click", () => onRestartEngine());

  el.speakInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      speakFromInput();
    }
  });

  el.speakInput.addEventListener("input", schedulePreview);
  el.speakBtn.addEventListener("click", speakFromInput);
  el.stopBtn.addEventListener("click", stopSpeaking);

  el.quickAddForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = el.quickPhraseInput.value.trim();
    if (!text) return;
    const next = [...state.quickPhrases, text];
    const ok = await updateBroadcastSettings({ quick_phrases: next }, el.quickError);
    if (ok) el.quickPhraseInput.value = "";
  });

  el.copyOverlayBtn.addEventListener("click", copyOverlayUrl);
  el.overlayPosSelect.addEventListener("change", () => {
    updateBroadcastSettings({ overlay_style: { pos: el.overlayPosSelect.value } });
  });
  el.overlaySizeSelect.addEventListener("change", () => {
    updateBroadcastSettings({ overlay_style: { size: el.overlaySizeSelect.value } });
  });
  el.overlayBgRange.addEventListener("input", () => {
    el.overlayBgVal.textContent = `${el.overlayBgRange.value}%`;
  });
  el.overlayBgRange.addEventListener("change", () => {
    updateBroadcastSettings({ overlay_style: { bg: Number(el.overlayBgRange.value) / 100 } });
  });
  el.overlayCaptionToggle.addEventListener("change", () => {
    updateBroadcastSettings({ overlay_style: { show_caption: el.overlayCaptionToggle.checked } });
  });
  el.overlayAudioToggle.addEventListener("change", () => {
    updateBroadcastSettings({ overlay_audio: el.overlayAudioToggle.checked });
  });
  el.monitorToggle.addEventListener("change", () => {
    updateBroadcastSettings({ monitor_enabled: el.monitorToggle.checked });
  });
  el.monitorVolume.addEventListener("input", () => {
    el.monitorVolumeVal.textContent = `${el.monitorVolume.value}%`;
  });
  el.monitorVolume.addEventListener("change", () => {
    updateBroadcastSettings({ monitor_volume: Number(el.monitorVolume.value) / 100 });
  });
  el.outputSelect.addEventListener("change", () => {
    const val = el.outputSelect.value;
    if (val === "__missing__") return;
    updateBroadcastSettings({ output_device_id: val === "" ? null : Number(val) });
  });
  el.speedRange.addEventListener("input", () => {
    el.speedVal.textContent = `${Number(el.speedRange.value).toFixed(2)}x`;
  });
  el.speedRange.addEventListener("change", () => {
    updateBroadcastSettings({ speed: Number(el.speedRange.value) });
  });
  el.alwaysOnTopToggle.addEventListener("change", () => {
    updateBroadcastSettings({ always_on_top: el.alwaysOnTopToggle.checked });
  });

  el.hotkeyEditForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = el.hotkeyTargetSelect.value;
    const combo = el.hotkeyComboInput.value.trim();
    if (!key) return;
    const ok = await updateBroadcastSettings({ hotkeys: { [key]: combo } }, el.hotkeyError);
    if (ok) el.hotkeyComboInput.value = "";
  });

  el.dictAddForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const src = el.dictSrcInput.value.trim();
    const dst = el.dictDstInput.value;
    if (!src) {
      showDictError("원본 단어를 입력해 주세요.");
      return;
    }
    const next = [...state.dictEntries, { src, dst }];
    const ok = await saveDictionary(next);
    if (ok) {
      el.dictSrcInput.value = "";
      el.dictDstInput.value = "";
    }
  });

  document.addEventListener("keydown", (e) => {
    if (state.activeTab !== "broadcast") return;
    const tag = e.target?.tagName?.toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (e.key >= "1" && e.key <= "5" && !e.ctrlKey && !e.altKey && !e.metaKey) {
      updateBroadcastSettings({ emotion: Number(e.key) });
    }
  });
}
