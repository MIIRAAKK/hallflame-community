"""Agent core: observes the screen and runs actions on a COM-initialised worker thread, with safety checks."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Awaitable, Callable

from hallflame.executor import actions
from hallflame.perception import screen, uia
from hallflame.safety.gate import needs_approval
from hallflame.safety.intent import blocked as intent_blocked

log = logging.getLogger(__name__)

AskApproval = Callable[[str], Awaitable[bool]]
Draw = Callable[[list], None]
_com_guards: list = []

DRAW_TOOLS = {"highlight", "point_at", "clear_drawings"}
GUIDE_TOOLS = DRAW_TOOLS | {"wait_for_user"}
HIGHLIGHT_SECONDS = 0.9  # how long a click target glows in "do" mode


def _init_com() -> None:
    import uiautomation as auto

    screen.make_dpi_aware()
    _com_guards.append(auto.UIAutomationInitializerInThread())


class Observation:
    def __init__(self, text: str, jpeg: bytes | None):
        self.text = text
        self.jpeg = jpeg


class Agent:
    def __init__(self, ask_approval: AskApproval, on_status: Callable[[str], None], speed: str = "fast",
                 draw: Draw | None = None, on_state: Callable[[str], None] | None = None,
                 on_steps: Callable[[list], None] | None = None):
        self._ask = ask_approval
        self._status = on_status
        self._on_state = on_state or (lambda _s: None)
        self._on_steps = on_steps or (lambda _s: None)
        self._task_running = False
        self.steps: list[str] = []  # human-readable log of this task's actions (shown in the bar)
        self._draw = draw or (lambda _shapes: None)
        self.speed = speed
        self.mode = "do"  # "do" = act; "guide" = show the user where to click, they act
        self._guide_next = threading.Event()
        self._guide_wake = asyncio.Event()
        self._guide_click = None
        self._pending_marker = None
        self.on_guide_clear = lambda: None
        self.guide_words = ""
        self._guide_last_label = ""
        self.on_guide_hint = lambda _label: None
        self._pool = ThreadPoolExecutor(max_workers=1, initializer=_init_com, thread_name_prefix="uia")
        self._feed_pool = ThreadPoolExecutor(max_workers=1, initializer=_init_com, thread_name_prefix="feed")
        self._snapshot: uia.Snapshot | None = None
        self._shot: screen.Shot | None = None
        self._shapes: list = []
        self.paused = threading.Event()
        self.stopped = threading.Event()   # whole app stopping
        self.cancel = threading.Event()    # current task cancelled
        self.acting = threading.Event()    # set while hallflame moves the mouse
        self.last_action_end = 0.0
        self.snapshot_time = 0.0  # when the screen was last read
        self.extra_instructions: list[str] = []  # follow-ups the user adds while a task runs
        self.task_text = ""  # what the user asked for (hard rules like 'don't save' are checked against it)

    # ------------------------------------------------------------------ helpers

    @property
    def task_running(self) -> bool:
        return self._task_running

    @task_running.setter
    def task_running(self, running: bool) -> None:
        if running and not self._task_running:
            self.steps = []
            self._on_steps([])
        if not running:
            self.paused.clear()
        self._task_running = running
        self._on_state("working" if running else "idle")

    def _log_step(self, name: str, args: dict, target: str, result: str) -> None:
        text = _describe(name, args, target)
        if result.startswith(("error", "warning", "denied")):
            text += f" — {result.split(':', 1)[-1].strip()[:60]}"
        self.steps.append(text)
        self._on_steps(list(self.steps))

    @property
    def last_snapshot(self) -> uia.Snapshot | None:
        return self._snapshot

    def status(self, text: str) -> None:
        self._status(text)

    def agent_busy(self) -> bool:
        """True while hallflame itself is moving the mouse (plus a short grace period)."""
        return self.acting.is_set() or time.monotonic() - self.last_action_end < 0.6

    def add_instruction(self, text: str) -> None:
        self.extra_instructions.append(text)
        self.task_text += "\n" + text
        if self.mode == "guide" and self.task_running:
            self.advance_guide()

    def take_instructions(self) -> list[str]:
        out, self.extra_instructions = self.extra_instructions, []
        return out

    def draw(self, shapes: list, replace: bool = True) -> None:
        self._shapes = list(shapes) if replace else self._shapes + list(shapes)
        self._draw(list(self._shapes))

    def clear_drawings(self) -> None:
        self.draw([])

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    # ------------------------------------------------------------------ observe

    async def peek(self):
        """A voice frame must never replace the planner's element IDs or screenshot."""
        def work():
            from hallflame.executor import win32
            if self.stopped.is_set():
                return None,None
            hwnd = win32.target_window()
            if not hwnd:
                return None, None
            # While a task owns element IDs send pixels only. Blender's custom
            # canvas only exposes window chrome through Windows UI Automation.
            snap = None if self.task_running else (
                uia.Snapshot(win32._title(hwnd), [], hwnd) if win32.process_name(hwnd) == "blender.exe"
                else uia.capture(hwnd=hwnd, passive=True))
            if self.stopped.is_set() or win32.target_window() != hwnd:
                return None, None
            shot = screen.capture(hwnd, max_width=960, quality=67)
            return snap, shot.jpeg if shot else None
        return await asyncio.get_running_loop().run_in_executor(self._feed_pool, work)

    async def observe(self, with_screenshot: bool | None = None, step: int = 1, hint: str = "") -> Observation:
        """Read the current app. `with_screenshot=None` lets the speed mode decide."""

        def work():
            if self.mode == "guide":
                from hallflame.executor import win32
                hwnd = win32.target_window()
                if not hwnd:
                    return uia.Snapshot("(no app window)", []), None, ""
                canvas = win32.process_name(hwnd) == "blender.exe"
                snap = (uia.Snapshot(win32._title(hwnd), [], hwnd) if canvas else
                        uia.capture(hwnd=hwnd, passive=True))
                if snap.hwnd != hwnd or win32.target_window() != hwnd:
                    return uia.Snapshot("(window changed)", []), None, ""
                shot = screen.capture(hwnd, max_width=1920 if canvas else 1440, quality=82, guide=True)
                return snap, shot, ""
            snap = uia.capture()
            want = with_screenshot
            if want is None:
                want = self._wants_screenshot(snap, step, hint)
            shot = screen.capture(snap.hwnd) if (want and snap.hwnd) else None
            return snap, shot, actions.list_windows()

        self._snapshot, self._shot, windows = await self._run(work)
        self.snapshot_time = time.monotonic()
        text = (f"Open windows (front first):\n{windows}\n\n" if windows else "") + f"Current app:\n{self._snapshot.to_text()}"
        if self._shot is None:
            text += "\n(no screenshot this step — ask for one by calling wait(0) if you need to see the screen)"
        return Observation(text, self._shot.jpeg if self._shot else None)

    def _wants_screenshot(self, snap: uia.Snapshot, step: int, hint: str) -> bool:
        if self.speed == "careful" or self.mode == "guide":
            return True
        poor_tree = len(snap.elements) < 8
        unsure = any(w in hint for w in ("error", "warning", "unknown", "no movement", "still open", "wait"))
        return step == 1 or poor_tree or snap.is_browser or unsure or step % 3 == 0

    def blocked(self) -> str | None:
        if self.stopped.is_set():
            return "stopped: the user stopped hallflame. Do not continue."
        if self.cancel.is_set():
            return "cancelled: the user cancelled this task. Stop now."
        return None

    async def wait_while_paused(self, limit: float = 120.0) -> None:
        """The user grabbed the mouse: hold the next action until they let go (or cancel)."""
        waited = 0.0
        while self.paused.is_set() and not self.cancel.is_set() and not self.stopped.is_set() and waited < limit:
            await asyncio.sleep(0.1)
            waited += 0.1

    def reset_guide(self) -> None:
        self.retire_hint()
        self._guide_next.clear()
        self._guide_wake.clear()
        self._guide_click = None

    def retire_hint(self) -> None:
        self._pending_marker = None
        self._guide_last_label = ""
        self.on_guide_clear()
        if self._shapes:
            self.clear_drawings()
            self._cleared_at = time.monotonic()

    def present_hint(self) -> None:
        marker, self._pending_marker = self._pending_marker, None
        if marker and self.mode == "guide" and self.task_running and not self.blocked() and not self._guide_next.is_set():
            self.draw([marker])
            self._drawn_at = time.monotonic()

    def guide_input(self, xy=None) -> None:
        """A release is a reason to check sooner, never permission to act."""
        if self.mode == "guide" and self.task_running:
            self._guide_click = xy
            self._guide_wake.set()

    async def guide_current(self) -> bool:
        """Reject a delayed plan if its actual window or canvas changed."""
        before = getattr(self._shot, "signature", None)
        if self._guide_next.is_set() or not before:
            return False
        now = await self._run(actions.guide_fingerprint)
        return bool(now[0] and not self._guide_next.is_set() and not actions.guide_changed(before, now))

    def advance_guide(self) -> bool:
        """A fresh user 'next' requests a fresh observation, not a desktop action."""
        if self.mode != "guide" or not self.task_running or self.cancel.is_set() or self.stopped.is_set():
            return False
        self.retire_hint()
        self._guide_next.set()
        self._guide_wake.set()
        log.info("Guide continuation requested")
        return True

    async def _wait_guide(self, seconds: float) -> str:
        # Never occupy the only UIA executor for the entire wait. The live
        # screen feed and verification can take observations between polls.
        if self._guide_next.is_set():
            self._guide_next.clear()
            return "user explicitly requested next step - reobserve and verify the actual screen"
        if (b := self.blocked()):
            return b
        before = getattr(self._shot, "signature", None) or await self._run(actions.guide_fingerprint)
        painted = False
        end = time.monotonic() + min(120, max(90, seconds))
        while time.monotonic() < end:
            if (b := self.blocked()):
                return b
            if self._guide_next.is_set():
                self._guide_next.clear()
                return "user explicitly requested next step - reobserve and verify the actual screen"
            try:
                async with asyncio.timeout(.22):
                    await self._guide_wake.wait()
            except TimeoutError:
                pass
            woken = self._guide_wake.is_set()
            self._guide_wake.clear()
            xy, self._guide_click = self._guide_click, None
            if self._guide_next.is_set():
                continue
            if woken:
                await asyncio.sleep(.055)  # allow the application to render its first changed frame
            after = await self._run(actions.guide_fingerprint)
            if self._guide_next.is_set() or not after[0]:
                continue
            near = xy and any(s.x-26 <= xy[0] <= s.x+s.w+26 and s.y-26 <= xy[1] <= s.y+s.h+26
                              for s in self._shapes)
            if self._shapes and not painted and before[0] == after[0] and not near:
                # Qt's new pointer is itself visible to GDI. Refresh the
                # reference once when it appears, unless a user acted.
                if time.monotonic() - getattr(self, "_drawn_at", 0) < .080:
                    continue
                painted = True
                if not woken:
                    before = after
                    continue
            if near or actions.guide_changed(before, after):
                log.info("Guide recheck: %s", "target release" if near else "visual change")
                self.retire_hint()
                return "user input or screen change - verify actual progress on the new screenshot"
        return "guide idle timeout: no visible change and no user next command; stop instead of repeating"

    # ------------------------------------------------------------------ act

    async def call(self, name: str, args: dict) -> str:
        # Guide markers do not control the mouse; show them even while the
        # user is moving it. Waiting is specifically for user interaction.
        if self.mode == "guide":
            if (b := self.blocked()):
                return b
            if name not in GUIDE_TOOLS:
                return ("error: guide mode - don't act yourself. Highlight or point at what the user should do, "
                        "tell them in the label, then wait_for_user.")
            if name in DRAW_TOOLS:
                return self._drawing_tool(name, args)
            self.status("Your turn - follow the highlight")
            return await self._wait_guide(float(args.get("seconds", 30)))
        await self.wait_while_paused()
        if (b := self.blocked()):
            return b
        if self.paused.is_set():
            return "paused: the user has the mouse. Do not continue."

        if name in DRAW_TOOLS:
            return self._drawing_tool(name, args)
        if name == "wait_for_user":
            self.status("Your turn — follow the highlight")
            return await self._run(actions.wait_for_change, float(args.get("seconds", 30)), self.cancel)

        if name in ("click_named", "type_named"):  # instant "click Save" / "type X in the search box"
            name, args = await self._resolve_named(name, args)
            if name.startswith("error"):
                return name

        target_name, target_rect = "", None
        if name in ("click", "type_into") or (name == "scroll" and args.get("element_id") is not None):
            el = self._snapshot.elements.get(int(args.get("element_id", -1))) if self._snapshot else None
            if el is None:
                return f"error: no element [{args.get('element_id')}] on screen now"
            target_name, target_rect = el.name, el.rect
        elif name == "click_at":
            target_name = str(args.get("label", ""))
            if self._shot:
                x, y = self._shot.to_screen(float(args.get("x", 0)), float(args.get("y", 0)))
                target_rect = (x - 14, y - 14, x + 14, y + 14)

        if (why_not := intent_blocked(self.task_text, name, args, target_name)):
            log.info("Action blocked by user intent: %s", name)
            return why_not

        window = self._snapshot.window_title if self._snapshot else ""
        reason = needs_approval(name, args, target_name, window)
        if reason:
            if target_rect:
                self._flash(target_rect, f"Allow: {reason}?", ttl=0)
            self._status(f"Waiting for approval: {reason}")
            try:
                approved = await self._ask(reason)
            finally:
                self.clear_drawings()
            if not approved:
                return f"denied: the user did not approve '{reason}'. Don't try another way to do it."

        if (b := self.blocked()):
            return b
        self._status(_describe(name, args, target_name))
        self.acting.set()
        try:
            snapshot, shot = self._snapshot, self._shot

            cancelled = threading.Event()
            def should_cancel():
                return cancelled.is_set() or self.cancel.is_set() or self.stopped.is_set() or self.paused.is_set()

            def checked_dispatch():
                # Queued UIA work may start after a stop or a foreground switch.
                if (b := self.blocked()):
                    return b
                if self.paused.is_set():
                    return "paused: user took control"
                if name in ("click", "click_at", "type_into", "hotkey", "type_text", "scroll") and snapshot:
                    from hallflame.executor import win32
                    if snapshot.hwnd and win32.target_window() != snapshot.hwnd:
                        return "error: target changed. No input sent. Check the foreground window."
                if name in ("click", "click_at", "type_into") and snapshot:
                    from hallflame.config import in_beta
                    from hallflame.executor import win32
                    expected = snapshot.hwnd
                    def valid():
                        if should_cancel() or not expected or win32.target_window() != expected:
                            return False
                        if name == "click" and target_rect:
                            # Verify that a recycled UIA button still occupies
                            # the original location, including after approval.
                            el = snapshot.elements.get(int(args["element_id"]))
                            if el and el.control is not None:
                                try:
                                    r = el.control.BoundingRectangle
                                    return ((r.left, r.top, r.right, r.bottom) == target_rect
                                            and (el.control.Name or "")[:80] == target_name)
                                except Exception:
                                    return False
                        return True
                    token = win32.pointer_context.set((valid, self.speed == "fast" and in_beta()))
                    try:
                        return _dispatch(name, args, snapshot, shot, should_cancel)
                    except win32.PointerCancelled:
                        return "cancelled: input or window changed before click"
                    finally:
                        win32.pointer_context.reset(token)
                return _dispatch(name, args, snapshot, shot, should_cancel)

            try:
                result = await self._run(checked_dispatch)
            except asyncio.CancelledError:
                cancelled.set()
                raise
        except Exception as exc:  # surface failures to the model, don't crash the session
            log.warning("Action %s failed (%s)", name, type(exc).__name__)
            result = f"error: {type(exc).__name__} while executing {name}. Check the screen."
        finally:
            self.acting.clear()
            self.last_action_end = time.monotonic()
        outcome = next((k for k in ("error", "warning", "cancelled", "denied", "blocked", "paused")
                        if result.startswith(k)), "returned")
        log.info("Action %s: %s", name, outcome)
        if target_rect and name in ("click", "click_at") and not result.startswith("error"):
            self._ripple(target_rect)  # a ripple where hallflame clicked
        self._log_step(name, args, target_name, result)
        return result

    async def _resolve_named(self, name: str, args: dict) -> tuple[str, dict]:
        """Find an element by its visible name on the current screen (no AI needed)."""
        wanted = str(args.get("name") or args.get("field") or "")
        if name == "click_named" and args.get("exact"):
            snap = await self._run(uia.unique_button, wanted)
            if snap is None:
                return "error: no unique visible button with that exact name in the active window", {}
            self._snapshot, self._shot = snap, None
            self.snapshot_time = time.monotonic()
            return "click", {"element_id": 1, "double": False}
        fresh = time.monotonic() - self.snapshot_time < 1.2 and self.snapshot_time > self.last_action_end
        el = find_named(self._snapshot, wanted, text_field=name == "type_named") if fresh else None
        if el is None:  # not on the screen-feed's latest reading (or it's stale): read the screen now
            await self.observe(with_screenshot=False)
            el = find_named(self._snapshot, wanted, text_field=name == "type_named")
        if el is None and wanted.strip() and args.get("button", "left") == "left":  # only ordinary click may search other open windows
            el = await self._find_in_other_windows(wanted, text_field=name == "type_named")
        if el is None:
            return f"error: couldn't find \"{wanted}\" on screen — use do_task instead", {}
        if name == "click_named":
            return "click", {"element_id": el.id, "double": bool(args.get("double", False)),
                             **({"button": args["button"]} if "button" in args else {})}
        return "type_into", {"element_id": el.id, "text": str(args.get("text", ""))}

    async def _find_in_other_windows(self, wanted: str, text_field: bool, limit: int = 4):
        from hallflame.executor import win32

        front = self._snapshot.hwnd if self._snapshot else None
        windows = await self._run(win32.list_windows)
        for hwnd, _title in windows[:limit + 1]:
            if hwnd == front:
                continue
            snap = await self._run(uia.capture, 40, hwnd)
            el = find_named(snap, wanted, text_field=text_field)
            if el is not None:
                await self._run(win32.focus, hwnd)
                self._snapshot = await self._run(uia.capture, 40, hwnd)  # fresh ids, now in front
                self.snapshot_time = time.monotonic()
                return find_named(self._snapshot, wanted, text_field=text_field)
        return None

    def _ripple(self, rect) -> None:
        from hallflame.overlay.drawings import RIPPLE_SECONDS
        from hallflame.overlay.shapes import Shape

        left, top, right, bottom = rect
        self.draw([Shape("ripple", (left + right) / 2, (top + bottom) / 2,
                         expires=time.monotonic() + RIPPLE_SECONDS)], replace=False)

    def _flash(self, rect, text: str, ttl: float = HIGHLIGHT_SECONDS) -> None:
        from hallflame.overlay.shapes import Shape

        left, top, right, bottom = rect
        self.draw([Shape("box", left, top, right - left, bottom - top, text,
                         time.monotonic() + ttl if ttl else 0)])

    def _marker(self, shape, keep) -> None:
        if self.mode == "guide":
            label = " ".join(shape.text.split())[:220]
            if label and label != self._guide_last_label:
                self._guide_last_label = shape.text = label
                self._pending_marker = shape
                if self.on_guide_hint(label):
                    return  # the audio callback will release the same marker
                self._pending_marker = None
            elif self._pending_marker:
                return
        self.draw([shape], replace=not keep)

    def _drawing_tool(self, name: str, args: dict) -> str:
        from hallflame.overlay.shapes import Shape

        if name == "clear_drawings":
            self.clear_drawings()
            return "cleared"
        label = str(args.get("label", ""))
        if name == "highlight":
            el = self._snapshot.elements.get(int(args.get("element_id", -1))) if self._snapshot else None
            if el is None:
                return f"error: no element [{args.get('element_id')}] on screen now"
            left, top, right, bottom = el.rect
            self._marker(Shape("box", left, top, right - left, bottom - top, label), args.get("keep", False))
            return f"highlighted {el.describe()}"
        if name == "point_at":
            if self._shot is None:
                return "error: no screenshot to point on"
            x, y = self._shot.to_screen(float(args.get("x", 0)), float(args.get("y", 0)))
            self._marker(Shape("pointer", x, y, text=label), args.get("keep", False))
            return f"pointing at ({args.get('x')},{args.get('y')})"
        return f"error: unknown drawing tool {name}"


def _dispatch(name: str, args: dict, snapshot, shot, cancelled=lambda:False) -> str:
    a = args
    match name:
        case "click":
            return actions.click(snapshot, a["element_id"], bool(a.get("double", False)), button=a.get("button", "left"))
        case "click_at":
            return actions.click_at(shot, float(a["x"]), float(a["y"]), bool(a.get("double", False)), button=a.get("button", "left"))
        case "type_into":
            return actions.type_into(snapshot, a["element_id"], a["text"], bool(a.get("clear", True)))
        case "type_text":
            return actions.type_text(a["text"], bool(a.get("force", False)))
        case "hotkey":
            return actions.hotkey(a["keys"])
        case "scroll":
            eid = a.get("element_id")
            return actions.scroll(snapshot, a.get("direction", "down"), int(a.get("pages", 1)),
                                  int(eid) if eid is not None else None)
        case "open_app":
            return actions.open_app(a["name"], bool(a.get("new_window", False)),cancelled)
        case "spotify":
            from hallflame.executor import spotify
            return spotify.execute(a["action"],a.get("title",""),a.get("artist",""),cancelled)
        case "wait":
            return actions.wait(float(a.get("seconds", 1)))
        case "focus_window":
            return actions.focus_window(a["title"])
        case "close_window":
            return actions.close_window(a.get("title", ""))
        case "window_state":
            return actions.window_state(str(a.get("action", "")), a.get("title", ""))
        case "chrome_profiles":
            return actions.chrome_profiles()
        case "open_chrome":
            return actions.open_chrome(a["profile"], a.get("url", ""))
    return f"error: unknown tool {name}"


def _describe(name: str, args: dict, target: str) -> str:
    return {
        "click": f'{"Right-clicking" if args.get("button") == "right" else "Clicking"} "{target}"',
        "click_at": f"Clicking {args.get('label') or 'on screen'}",
        "type_into": f'Typing into "{target}"',
        "type_text": "Typing",
        "hotkey": f"Pressing {args.get('keys', '')}",
        "scroll": f"Scrolling {args.get('direction', 'down')}",
        "open_app": f"Opening {args.get('name', '')}",
        "spotify": "Spotify · "+str(args.get("action","")),
        "wait": "Waiting",
        "focus_window": f"Switching to {args.get('title', '')}",
        "close_window": f"Closing {args.get('title') or 'window'}",
        "window_state": f"{str(args.get('action', '')).capitalize()} {args.get('title') or 'window'}",
        "chrome_profiles": "Checking Chrome profiles",
        "open_chrome": f"Opening Chrome ({args.get('profile', '')})",
    }.get(name, name)


TEXT_KINDS = {"EditControl", "DocumentControl", "ComboBoxControl"}
CLICK_KINDS = {"ButtonControl", "HyperlinkControl", "MenuItemControl", "ListItemControl", "TabItemControl",
               "CheckBoxControl", "RadioButtonControl", "TreeItemControl", "SplitButtonControl", "DataItemControl"}


def find_named(snapshot, wanted: str, text_field: bool = False):
    """Best element whose name matches what the user said ("save", "search box", "Item 150")."""
    if snapshot is None:
        return None
    if not wanted.strip():  # "type X here" with no field named: use the only text box, if there's one
        fields = [e for e in snapshot.elements.values() if e.kind in TEXT_KINDS]
        return fields[0] if text_field and len(fields) == 1 else None
    w = wanted.lower().strip()
    for filler in (" button", " box", " field", " link", " tab", "the "):
        w = w.replace(filler, " ")
    w = " ".join(w.split())
    kinds = TEXT_KINDS if text_field else CLICK_KINDS
    best, best_score = None, 0
    for el in snapshot.elements.values():
        name = (el.name or "").lower().strip()
        if not name:
            continue
        if name == w:
            score = 100
        elif name.startswith(w) or w.startswith(name):
            score = 70
        elif w in name:
            score = 50
        elif all(part in name for part in w.split()):
            score = 40
        else:
            continue
        if el.kind in kinds:
            score += 20
        elif text_field:
            continue  # typing needs a text field
        if "disabled" in el.states:
            score -= 30
        if score > best_score:
            best, best_score = el, score
    if best is None and text_field:  # "type X in the search box" with an unnamed box: use the only field
        fields = [e for e in snapshot.elements.values() if e.kind in TEXT_KINDS]
        if len(fields) == 1:
            return fields[0]
    return best
