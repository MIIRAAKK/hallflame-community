"""Entry point: Qt overlay on the main thread, Gemini Live + agent on an asyncio thread."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading

from hallflame.config import Settings, in_beta


class SafeFormatter(logging.Formatter):
    def format(self, record):
        import re
        if in_beta() and record.exc_info:
            return f"{self.formatTime(record)} {record.name}: {record.exc_info[0].__name__}"
        line = super().format(record)
        line = re.sub(r"(?i)(bearer\s+|(?:key|token|authorization|secret)[=: ]+)[^\s,]+",
                      r"\1[redacted]", line)
        return re.sub(r"(?:AIza|sk-|eyJ)[A-Za-z0-9._-]{12,}|[a-fA-F0-9]{48,}", "[redacted]", line)


def _setup_logging() -> None:
    from logging.handlers import RotatingFileHandler

    from hallflame.config import app_dir

    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # the windowed .exe has no console
        handlers.append(logging.StreamHandler())
    log_dir = app_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers.append(RotatingFileHandler(log_dir / "hallflame.log", maxBytes=2_000_000, backupCount=3,
                                        encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", handlers=handlers)
    for handler in handlers:
        handler.setFormatter(SafeFormatter("%(asctime)s %(name)s: %(message)s"))
    for noisy in ("httpx", "httpx2", "httpcore2", "openai", "google_genai", "google_genai.models",
                  "google.genai", "comtypes", "websockets"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL if in_beta() else logging.WARNING)
    _capture_crashes(log_dir)


_crash_file = None  # kept open for faulthandler


def _capture_crashes(log_dir) -> None:
    """Make every way hallflame can die leave a trace in the logs folder: native crashes (faulthandler writes
    the Python stack of every thread to crash.log), uncaught exceptions on any thread, and Qt fatal messages."""
    import faulthandler
    import threading

    global _crash_file
    try:
        _crash_file = open(log_dir / "crash.log", "a", encoding="utf-8")  # noqa: SIM115
        faulthandler.enable(file=_crash_file, all_threads=True)
    except OSError:
        pass
    log = logging.getLogger("hallflame.crash")
    sys.excepthook = lambda t, v, tb: log.critical("uncaught exception", exc_info=(t, v, tb))
    threading.excepthook = lambda a: log.critical("uncaught exception in thread %s", a.thread and a.thread.name,
                                                  exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        qt_log = logging.getLogger("hallflame.qt")

        def qt_message(mode, _context, message) -> None:
            if "SetProcessDpiAwarenessContext" in message:
                return  # expected: hallflame sets DPI awareness itself before Qt starts
            if mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                qt_log.critical("%s", message)
            elif mode == QtMsgType.QtWarningMsg:
                qt_log.warning("%s", message)

        qInstallMessageHandler(qt_message)
    except Exception:  # noqa: BLE001 - logging must never stop the app starting
        pass


def main() -> None:
    _setup_logging()
    from PySide6.QtWidgets import QApplication

    from hallflame.config import MissingKey, save_user_setting
    from hallflame.overlay.setup import app_icon, ask_for_keys
    from hallflame.perception.screen import make_dpi_aware

    make_dpi_aware()
    app = QApplication(sys.argv)
    app.setApplicationName("hallflame")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    try:
        settings = Settings.load()
    except MissingKey:
        values = ask_for_keys(first_run=True)  # first run: ask once, remember in %APPDATA%\hallflame\.env
        if not values:
            sys.exit(0)
        for name, value in values.items():
            save_user_setting(name, value)
        logging.info("saved settings: %s", ", ".join(values))
        settings = Settings.load()

    if in_beta():
        # Don't pass the key or the ephemeral loopback secret to applications we launch.
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("HALLFLAME_BRIDGE_SECRET", None)

    from hallflame.agent.assistant import Assistant
    from hallflame.agent.backends import make_backend
    from hallflame.agent.core import Agent
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Recorder, Store
    from hallflame.overlay.drawings import DrawLayer
    from hallflame.overlay.window import Overlay
    from hallflame.overlay.memory import show_memory
    from hallflame.safety.takeover import TakeoverWatcher
    from hallflame.voice.live import LiveVoice

    loop = asyncio.new_event_loop()
    pending: dict[str, asyncio.Future] = {}

    async def ask_approval(reason: str) -> bool:
        fut = loop.create_future()
        pending["approval"] = fut
        overlay.approval_requested.emit(reason)
        drawings.companion_changed.emit("approval", "")  # amber shard, paused at the target
        try:
            while not agent.blocked():
                done, _ = await asyncio.wait({fut}, timeout=0.1)
                if done:
                    return fut.result()
            return False
        finally:
            if pending.get("approval") is fut:
                pending.pop("approval", None)
            if not fut.done():
                fut.cancel()
                overlay.approval_cancelled.emit()

    def decide(ok: bool) -> None:
        def resolve():
            fut = pending.pop("approval", None)
            if fut and not fut.done():
                drawings.companion_changed.emit("working", "")
                fut.set_result(ok)
        if not loop.is_closed():
            loop.call_soon_threadsafe(resolve)

    drawings = DrawLayer()

    def status(text: str) -> None:
        overlay.status_changed.emit(text)
        drawings.status_changed.emit(text)  # errors/stops turn the companion pink

    from hallflame.executor import win32

    win32.on_cursor_move = lambda x, y: drawings.cursor_moved.emit(float(x), float(y))

    def on_agent_state(s: str) -> None:
        overlay.state_changed.emit(s)
        voice.publish_state()
        drawings.glow_changed.emit(s == "working")  # edge glow while hallflame is in control
        # shard companion: Working while driving, Done check when the task lands
        drawings.companion_changed.emit("working" if s == "working" else "idle", "")

    agent = Agent(ask_approval, status, speed=settings.speed, draw=drawings.shapes_changed.emit,
                  on_state=on_agent_state,
                  on_steps=lambda steps: overlay.steps_changed.emit(steps))
    planner = Planner(agent, make_backend(settings))
    planner.recorder = Recorder(agent)
    assistant = Assistant(agent, planner, Store(settings.workflows_dir))
    voice = LiveVoice(
        settings, assistant,
        on_caption=lambda t: overlay.caption_changed.emit(t),
        on_level=lambda lvl: overlay.level_changed.emit(min(1.0, lvl)),
        # the flame shows "working" while a task runs; otherwise listening / speaking
        on_voice_state=lambda s: None if agent.task_running else overlay.state_changed.emit(s),
        on_status=lambda t: overlay.status_changed.emit(t),
        on_bad_key=lambda: overlay.change_key_requested.emit(True),
        on_ack=lambda kind: overlay.ack_changed.emit(kind),            # outline sweep: "got it"
        on_net=lambda state, detail: overlay.net_changed.emit(state, detail))  # network icon

    def takeover(why: str) -> None:
        voice.stop_task()
        if agent.task_running:
            overlay.approval_cancelled.emit()
            status(f"Stopped — {why}. Your turn.")

    def resume() -> None:
        agent.paused.clear()
        status("Listening…")

    def stop() -> None:
        agent.stopped.set()
        voice.stop_task()
        app.quit()

    def set_muted(m: bool) -> None:
        voice.muted = m

    def stop_task() -> None:
        voice.stop_task()
        overlay.approval_cancelled.emit()
        status("Stopped")

    key_dialog_open = False

    def change_key(rejected: bool) -> None:
        nonlocal key_dialog_open
        if key_dialog_open:
            return
        key_dialog_open = True
        was_muted = voice.muted
        values = None
        try:
            # Never keep listening or taking screen frames while credentials are entered.
            stop_task()
            overlay.mic.setChecked(True)
            values = ask_for_keys("That Gemini API key didn't work" if rejected else "", parent=overlay)
            if not values:
                return
            for name, value in values.items():
                save_user_setting(name, value)
            logging.info("saved settings: %s", ", ".join(values))
            restart()
        finally:
            key_dialog_open = False
            if not values:
                overlay.mic.setChecked(was_muted)

    def restart() -> None:
        if in_beta():
            agent.stopped.set()
            voice.stop_task()
            app.exit(75)  # parent restarts us with a live bridge and a fresh settings read
            return
        import subprocess

        args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "hallflame"]
        subprocess.Popen(args, cwd=os.getcwd(), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        stop()

    overlay = Overlay(on_text=voice.send_text, on_stop=stop_task, on_mute=set_muted, on_quit=stop,
                      on_hush=voice.hush, on_change_key=change_key, on_memory=lambda:show_memory(assistant.store))
    overlay.set_decision_handler(decide)
    overlay.orb.playback_level = lambda: voice.player.level  # the "hallflame is speaking" wave
    overlay.net_changed.emit(voice.health.state, voice.health.detail)
    if in_beta():
        from hallflame.voice.island import IslandLink
        from hallflame.executor.catalog import warm
        voice.island = IslandLink(overlay.mic_set_requested.emit, stop_task, overlay.island_connected.emit)
        warm()
    overlay.show()
    if settings.start_muted:
        overlay.mic.setChecked(True)  # emits toggled → voice.muted = True

    def pause() -> None:  # you grabbed the mouse: hold on until you let go
        agent.paused.set()
        drawings.companion_changed.emit("paused", "")  # hides the shard: you have the mouse
        status("Paused — you have the mouse")

    def unpause() -> None:
        agent.paused.clear()
        drawings.companion_changed.emit("working", "")

    def toggle_mic() -> None:  # Ctrl+Alt+Space
        overlay.mic_toggle_requested.emit()

    def guide_input(xy):
        if agent.mode == "guide" and agent.task_running and not loop.is_closed():
            loop.call_soon_threadsafe(agent.guide_input, xy)

    watcher = TakeoverWatcher(on_takeover=takeover, is_task_running=lambda: agent.task_running and agent.mode != "guide",
                              on_guide_input=guide_input,
                              is_agent_busy=agent.agent_busy,
                              on_esc=lambda: voice.player.playing and voice.hush(),
                              on_pause=pause, on_resume=unpause, on_hotkey=toggle_mic)
    watcher.start()

    main_task = loop.create_task(voice.run())

    def run_loop() -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(main_task)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logging.error("Voice session ended (%s)", type(exc).__name__)
            status("Error: voice disconnected. Restart Hallflame.")
        finally:
            if settings.planner_provider == "chatgpt":
                closer = getattr(planner.backend, "close", planner.backend.client.close)
                loop.run_until_complete(closer())
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    worker = threading.Thread(target=run_loop, daemon=True, name="live")
    worker.start()
    if in_beta():
        # The launcher's pipe closes even if its console is closed abruptly.
        from PySide6.QtCore import QTimer

        lost = threading.Event()

        def watch_parent():
            try:
                from hallflame.gui_control import dispatch
                for line in sys.stdin:
                    dispatch(line, on_text=voice.send_text,
                             on_mute=overlay.mic_set_requested.emit,
                             on_stop=stop_task)
            except OSError:
                pass
            finally:
                lost.set()
        threading.Thread(target=watch_parent, daemon=True, name="bridge").start()
        timer = QTimer(app)
        timer.timeout.connect(lambda: lost.is_set() and stop())
        timer.start(200)
    code = app.exec()
    agent.stopped.set()
    agent.cancel.set()
    watcher.stop()
    if worker.is_alive() and not loop.is_closed():
        loop.call_soon_threadsafe(main_task.cancel)
    worker.join(5)
    agent._pool.shutdown(wait=False, cancel_futures=True)
    agent._feed_pool.shutdown(wait=False, cancel_futures=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
