export const state = {
  activeTab: "record",
  sentences: [],
  currentIndex: 0,
  done: new Set(),
  recording: false,
  recStartedAt: 0,
  wsSawRecording: false,
  busy: false,
  ws: null,
  wsTimer: null,
  playing: false,
  bcWs: null,
  bcWsTimer: null,
  bcPollTimer: null,
  dictEntries: [],
  outputDevices: [],
  quickPhrases: [],
  overlayStyle: { pos: "bottom", size: "md", bg: 0.78, show_caption: true, hide_ms: 1500 },
  obsAutoCollapsed: false,
  previewTimer: null,
  lastBroadcast: null,
  trainTimer: null,
  trainDefaultsLoaded: false,
  trainResultVoiceId: null,
  previewBlobUrl: null,
  previewBusy: false,
  editingVoiceId: null,
  confirmDeleteVoiceId: null,
  lastHotkeysSig: "",
  lastQueueSig: "",
  lastHistorySig: "",
  lastQuickSig: "",
  lastVoicesSig: "",
  lastJumpSig: "",
};

export const $ = (id) => document.getElementById(id);

export const tabs = Array.from(document.querySelectorAll(".seg-btn"));
export const panels = {
  record: $("panel-record"),
  train: $("panel-train"),
  broadcast: $("panel-broadcast"),
};

export const el = {
  diagBanner: $("diagBanner"),
  trainDiagList: $("trainDiagList"),
  trainDoneCount: $("trainDoneCount"),
  micSelect: $("micSelect"),
  micRefreshBtn: $("micRefreshBtn"),
  sentenceJumpSelect: $("sentenceJumpSelect"),
  jumpUndoneBtn: $("jumpUndoneBtn"),
  autoAdvanceToggle: $("autoAdvanceToggle"),
  micStatus: $("micStatus"),
  micDb: $("micDb"),
  micMeter: $("micMeter"),
  meterFill: $("meterFill"),
  micError: $("micError"),
  categoryBadge: $("categoryBadge"),
  emotionBadge: $("emotionBadge"),
  doneBadge: $("doneBadge"),
  indexLabel: $("indexLabel"),
  guideText: $("guideText"),
  scriptText: $("scriptText"),
  recordFeedback: $("recordFeedback"),
  prevBtn: $("prevBtn"),
  recordBtn: $("recordBtn"),
  recordBtnLabel: $("recordBtnLabel"),
  playBtn: $("playBtn"),
  playBtnLabel: $("playBtnLabel"),
  deleteRecBtn: $("deleteRecBtn"),
  nextBtn: $("nextBtn"),
  playbackAudio: $("playbackAudio"),
  progressLabel: $("progressLabel"),
  progressPct: $("progressPct"),
  progressFill: $("progressFill"),
  obsStatusBadge: $("obsStatusBadge"),
  obsSetupDetails: $("obsSetupDetails"),
  overlayConnText: $("overlayConnText"),
  overlayUrlInput: $("overlayUrlInput"),
  copyOverlayBtn: $("copyOverlayBtn"),
  overlayPosSelect: $("overlayPosSelect"),
  overlaySizeSelect: $("overlaySizeSelect"),
  overlayBgRange: $("overlayBgRange"),
  overlayBgVal: $("overlayBgVal"),
  overlayCaptionToggle: $("overlayCaptionToggle"),
  overlayAudioToggle: $("overlayAudioToggle"),
  outputSelect: $("outputSelect"),
  outputRefreshBtn: $("outputRefreshBtn"),
  monitorToggle: $("monitorToggle"),
  monitorVolume: $("monitorVolume"),
  monitorVolumeVal: $("monitorVolumeVal"),
  alwaysOnTopToggle: $("alwaysOnTopToggle"),
  desktopHint: $("desktopHint"),
  emotionGroup: $("emotionGroup"),
  speedRange: $("speedRange"),
  speedVal: $("speedVal"),
  hotkeyWrap: $("hotkeyWrap"),
  hotkeyList: $("hotkeyList"),
  hotkeyEditForm: $("hotkeyEditForm"),
  hotkeyTargetSelect: $("hotkeyTargetSelect"),
  hotkeyComboInput: $("hotkeyComboInput"),
  hotkeyError: $("hotkeyError"),
  noOutputWarn: $("noOutputWarn"),
  broadcastAlert: $("broadcastAlert"),
  speakInput: $("speakInput"),
  dictPreview: $("dictPreview"),
  speakBtn: $("speakBtn"),
  stopBtn: $("stopBtn"),
  speakError: $("speakError"),
  currentSpeaking: $("currentSpeaking"),
  queueWrap: $("queueWrap"),
  queueList: $("queueList"),
  quickPhraseList: $("quickPhraseList"),
  quickAddForm: $("quickAddForm"),
  quickPhraseInput: $("quickPhraseInput"),
  quickError: $("quickError"),
  historyEmpty: $("historyEmpty"),
  historyList: $("historyList"),
  dictAddForm: $("dictAddForm"),
  dictSrcInput: $("dictSrcInput"),
  dictDstInput: $("dictDstInput"),
  dictError: $("dictError"),
  dictList: $("dictList"),
  engineInfoText: $("engineInfoText"),
  bcEngineRestartBtn: $("bcEngineRestartBtn"),
  activeVoiceText: $("activeVoiceText"),
  trainEngineBadge: $("trainEngineBadge"),
  engineRestartBtn: $("engineRestartBtn"),
  trainUsableCount: $("trainUsableCount"),
  trainDuration: $("trainDuration"),
  trainEstimate: $("trainEstimate"),
  trainPrereqWarn: $("trainPrereqWarn"),
  trainElapsed: $("trainElapsed"),
  voiceNameInput: $("voiceNameInput"),
  sovitsEpochsInput: $("sovitsEpochsInput"),
  gptEpochsInput: $("gptEpochsInput"),
  batchSizeInput: $("batchSizeInput"),
  trainStartBtn: $("trainStartBtn"),
  trainStopBtn: $("trainStopBtn"),
  trainError: $("trainError"),
  trainSteps: $("trainSteps"),
  trainProgressWrap: $("trainProgressWrap"),
  trainProgressLabel: $("trainProgressLabel"),
  trainProgressPct: $("trainProgressPct"),
  trainProgressFill: $("trainProgressFill"),
  trainDetail: $("trainDetail"),
  trainLogTail: $("trainLogTail"),
  trainResultCard: $("trainResultCard"),
  trainResultName: $("trainResultName"),
  trainPreviewBtn: $("trainPreviewBtn"),
  trainApplyBtn: $("trainApplyBtn"),
  trainPreviewAudio: $("trainPreviewAudio"),
  trainResultMsg: $("trainResultMsg"),
  useBaseVoiceBtn: $("useBaseVoiceBtn"),
  voiceEmpty: $("voiceEmpty"),
  voiceList: $("voiceList"),
  voiceListMsg: $("voiceListMsg"),
  purgeWavsBtn: $("purgeWavsBtn"),
  purgeConfirmWrap: $("purgeConfirmWrap"),
  purgeConfirmBtn: $("purgeConfirmBtn"),
  purgeCancelBtn: $("purgeCancelBtn"),
  purgeWavsMsg: $("purgeWavsMsg"),
};

export function diagPrefix(level) {
  if (level === "error") return "⚠ 오류 · ";
  if (level === "warn") return "▲ 주의 · ";
  return "✓ 정상 · ";
}

export function diagClass(level) {
  if (level === "error") return "callout callout-error";
  if (level === "warn") return "callout callout-warn";
  return "callout callout-ok";
}

export function renderDiagnostics(data) {
  const checks = data.checks || [];
  el.diagBanner.innerHTML = "";
  const problems = checks.filter((c) => c.level === "error" || c.level === "warn");
  if (problems.length) {
    el.diagBanner.hidden = false;
    for (const c of problems) {
      const div = document.createElement("div");
      div.className = diagClass(c.level);
      div.textContent = diagPrefix(c.level) + c.message;
      el.diagBanner.appendChild(div);
    }
  } else {
    el.diagBanner.hidden = true;
  }

  el.trainDiagList.innerHTML = "";
  for (const c of checks) {
    const li = document.createElement("li");
    li.className = diagClass(c.level);
    li.textContent = diagPrefix(c.level) + c.message;
    el.trainDiagList.appendChild(li);
  }
}
