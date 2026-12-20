from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Any, Callable

WINDOW_TITLE = "Planeta TTS Studio"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
SW_SHOW = 5
SW_RESTORE = 9

HOTKEY_META: list[tuple[int, str, str, str]] = [
    (1, "stop", "말 끊기", "Ctrl+Alt+S"),
    (2, "emo_1", "감정 1 (차분)", "Ctrl+Alt+1"),
    (3, "emo_2", "감정 2 (하이텐션)", "Ctrl+Alt+2"),
    (4, "emo_3", "감정 3 (당황)", "Ctrl+Alt+3"),
    (5, "emo_4", "감정 4 (장난)", "Ctrl+Alt+4"),
    (6, "emo_5", "감정 5 (속삭임)", "Ctrl+Alt+5"),
    (7, "focus", "입력창 포커스", "Ctrl+Alt+T"),
]
DEFAULT_HOTKEYS: dict[str, str] = {key: combo for _hid, key, _action, combo in HOTKEY_META}

window: Any | None = None
_hotkey_thread: threading.Thread | None = None
_hotkey_tid: int = 0
_hotkey_handlers: dict[str, Callable[[], None]] = {}
_hotkey_results: list[dict[str, Any]] = []
_hotkey_ready = threading.Event()
_lock = threading.Lock()


def available() -> bool:
    return window is not None


def set_on_top(flag: bool) -> bool:
    if window is None:
        return False
    window.on_top = bool(flag)
    return True


def parse_hotkey(combo: str) -> tuple[int, int] | None:
    parts = [p.strip() for p in str(combo or "").split("+") if p.strip()]
    if len(parts) < 2:
        return None
    mods = 0
    key_tok = parts[-1].upper()
    for token in parts[:-1]:
        t = token.upper()
        if t in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif t == "ALT":
            mods |= MOD_ALT
        elif t == "SHIFT":
            mods |= MOD_SHIFT
        else:
            return None
    if mods == 0:
        return None
    if len(key_tok) == 1 and ("A" <= key_tok <= "Z" or "0" <= key_tok <= "9"):
        vk = ord(key_tok)
    elif key_tok.startswith("F") and key_tok[1:].isdigit():
        num = int(key_tok[1:])
        if not (1 <= num <= 12):
            return None
        vk = 0x70 + (num - 1)
    else:
        return None
    return mods | MOD_NOREPEAT, vk


def normalize_hotkeys(custom_combos: dict[str, str] | None = None) -> dict[str, str]:
    merged = dict(DEFAULT_HOTKEYS)
    if isinstance(custom_combos, dict):
        for key in DEFAULT_HOTKEYS:
            val = custom_combos.get(key)
            if isinstance(val, str) and val.strip():
                merged[key] = val.strip()
    return merged


def bring_window_to_front(title: str = WINDOW_TITLE) -> bool:
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
            user32.ShowWindow(hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            return True
        finally:
            if attached:
                try:
                    user32.AttachThreadInput(fg_tid, cur_tid, False)
                except Exception:
                    pass
    except Exception:
        return False


def focus_input() -> None:
    if not bring_window_to_front(WINDOW_TITLE):
        print("[안내] 창을 앞으로 가져오지 못했어요.")
    if window is not None:
        try:
            window.evaluate_js("window.focusSpeakInput && window.focusSpeakInput()")
        except Exception as exc:
            print(f"[안내] 입력창 포커스 실패: {exc}")


def hotkey_status() -> list[dict[str, Any]]:
    with _lock:
        if _hotkey_results:
            return [dict(item) for item in _hotkey_results]
    return [
        {"key": key, "combo": combo, "action": action, "ok": False}
        for _hid, key, action, combo in HOTKEY_META
    ]


def stop_hotkeys() -> None:
    global _hotkey_thread, _hotkey_tid
    with _lock:
        thread = _hotkey_thread
        tid = _hotkey_tid
        _hotkey_thread = None
        _hotkey_tid = 0
    if tid:
        try:
            ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        except Exception:
            pass
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=2.0)


def start_hotkeys(
    handlers: dict[str, Callable[[], None]],
    custom_combos: dict[str, str] | None = None,
) -> None:
    global _hotkey_thread, _hotkey_handlers
    stop_hotkeys()
    with _lock:
        _hotkey_handlers = dict(handlers)
    combos = normalize_hotkeys(custom_combos)
    _hotkey_ready.clear()

    def _run() -> None:
        global _hotkey_tid
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        with _lock:
            _hotkey_tid = int(kernel32.GetCurrentThreadId())

        dispatch: dict[int, Callable[[], None]] = {}
        results: list[dict[str, Any]] = []

        for hid, key, action, default_combo in HOTKEY_META:
            combo = combos.get(key, default_combo)
            parsed = parse_hotkey(combo)
            ok = False
            if parsed is not None:
                mods, vk = parsed
                ok = bool(user32.RegisterHotKey(None, hid, mods, vk))
                if ok:
                    fn = _hotkey_handlers.get(key) or _hotkey_handlers.get(default_combo)
                    if fn is not None:
                        dispatch[hid] = fn
            results.append({"key": key, "combo": combo, "action": action, "ok": ok})

        with _lock:
            _hotkey_results.clear()
            _hotkey_results.extend(results)
        _hotkey_ready.set()

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    fn = dispatch.get(int(msg.wParam))
                    if fn is not None:
                        try:
                            fn()
                        except Exception as exc:
                            print(f"[안내] 단축키 처리 중 오류: {exc}")
        finally:
            for hid in dispatch:
                try:
                    user32.UnregisterHotKey(None, hid)
                except Exception:
                    pass

    thread = threading.Thread(target=_run, daemon=True, name="global-hotkeys")
    with _lock:
        _hotkey_thread = thread
    thread.start()
    _hotkey_ready.wait(timeout=2.0)


def reload_hotkeys(custom_combos: dict[str, str] | None = None) -> None:
    with _lock:
        handlers = dict(_hotkey_handlers)
        active = _hotkey_thread is not None
    if active and handlers:
        start_hotkeys(handlers, custom_combos)
