from __future__ import annotations

import socket
import sys
import threading
import time
import webbrowser
from typing import Callable

import uvicorn

from app import desktop, gpu
from app.broadcast import broadcaster, load_settings
from app.server import app
from app.trainer import trainer

HOST = "127.0.0.1"
PORT = 8780
URL = f"http://{HOST}:{PORT}/"


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _ask_yes_no(message: str, title: str = "Planeta TTS Studio") -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        MB_YESNO = 0x00000004
        MB_ICONWARNING = 0x00000030
        IDYES = 6
        return int(ctypes.windll.user32.MessageBoxW(None, message, title, MB_YESNO | MB_ICONWARNING)) == IDYES
    except Exception:
        return True


def _confirm_close(
    trainer_running: bool,
    obs_connected: bool,
    playing: bool,
    ask_fn: Callable[[str, str], bool] | None = None,
) -> bool:
    if trainer_running:
        msg = "지금 목소리 모델 학습이 진행 중이에요.\n창을 닫으면 학습이 중지됩니다. 정말 종료할까요?"
    elif playing:
        msg = "지금 방송으로 음성을 송출 중이에요.\n정말 종료할까요?"
    elif obs_connected:
        msg = "OBS 오버레이가 연결되어 있어요.\n창을 닫으면 방송 자막과 음성이 끊깁니다. 정말 종료할까요?"
    else:
        return True
    fn = ask_fn or _ask_yes_no
    return bool(fn(msg, "종료 확인"))


def _print_diagnostics() -> None:
    diag = gpu.diagnose()
    print("[진단] 시스템 점검 결과:")
    for item in diag.get("checks", []):
        prefix = {"ok": "정상", "warn": "주의", "error": "오류"}.get(item["level"], "안내")
        print(f"  [{prefix}] {item['message']}")


def main() -> int:
    if _port_in_use(HOST, PORT):
        print("Planeta TTS Studio가 이미 실행 중이에요.")
        if not desktop.bring_window_to_front():
            webbrowser.open(URL)
        return 0

    _print_diagnostics()

    config = uvicorn.Config(app, host=HOST, port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 15.0
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)

    if not server.started:
        print("[오류] 내부 서버를 시작하지 못했어요.")
        return 1

    try:
        import webview

        settings = load_settings()
        window = webview.create_window(
            "Planeta TTS Studio",
            URL,
            width=1120,
            height=860,
            min_size=(860, 640),
            on_top=bool(settings.get("always_on_top", False)),
        )

        def _on_closing() -> bool:
            st = broadcaster.state()
            return _confirm_close(
                trainer_running=bool(trainer.status().get("running")),
                obs_connected=(int(st.get("overlay_clients", 0)) > 0),
                playing=broadcaster.is_playing(),
            )

        window.events.closing += _on_closing
        desktop.window = window
        desktop.start_hotkeys(
            {
                "stop": broadcaster.stop,
                "emo_1": lambda: broadcaster.set_emotion(1),
                "emo_2": lambda: broadcaster.set_emotion(2),
                "emo_3": lambda: broadcaster.set_emotion(3),
                "emo_4": lambda: broadcaster.set_emotion(4),
                "emo_5": lambda: broadcaster.set_emotion(5),
                "focus": desktop.focus_input,
            },
            custom_combos=settings.get("hotkeys"),
        )
        webview.start()
        desktop.stop_hotkeys()
        desktop.window = None
        server.should_exit = True
        thread.join(timeout=5.0)
        return 0
    except Exception as exc:
        print(f"[안내] 데스크톱 창을 열지 못해 기본 브라우저로 열게요. ({exc})")
        webbrowser.open(URL)
        try:
            while thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            server.should_exit = True
            thread.join(timeout=5.0)
        return 0


if __name__ == "__main__":
    sys.exit(main())
