"""The task brain: observe → decide one action → act → verify, until done.

Model-agnostic: talks to a `backends.Backend` (Gemini, Claude, OpenAI-compatible / Ollama),
separate from the Live voice model, which is good at talking but weak at multi-step work.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time

from hallflame.agent.backends import Backend, ToolCall, Turn
from hallflame.agent.core import Agent
from hallflame.agent.tools import GUIDE_PROMPT
from hallflame.agent import visual

log = logging.getLogger(__name__)

MAX_STEPS = 30
KEEP_SCREENSHOTS = 1  # only the latest image stays in history (cost + focus)
KEEP_STATES = 2       # full screen-state text kept for the last N turns


class Planner:
    def __init__(self, agent: Agent, backend: Backend, recorder=None):
        self.agent = agent
        self.backend = backend
        self.recorder = recorder  # optional workflows.Recorder (teach-once / replay)
        self.timings: list[tuple[float, float, float]] = []  # (look, think, act) seconds per step
        self._inference: asyncio.Task | None = None

    def stop_inference(self) -> None:
        if self._inference and not self._inference.done():
            self._inference.cancel()

    async def run(self, task: str, mode: str = "do") -> str:
        self.agent.cancel.clear()
        self.agent.task_text = task
        self.timings.clear()
        self.agent.take_instructions()  # drop stale follow-ups
        self.agent.mode = "guide" if mode == "guide" else "do"
        if self.agent.mode == "guide":
            getattr(self.agent, "reset_guide", lambda: None)()
        self.agent.task_running = True
        try:
            return await self._run(task)
        finally:
            self.agent.task_running = False
            if self.agent.mode == "guide":getattr(self.agent,"reset_guide",lambda:None)()
            self.agent.mode = "do"
            self.agent.guide_words = ""
            self.agent.clear_drawings()

    async def _run(self, task: str) -> str:
        agent = self.agent
        history: list[Turn] = []
        recent: list[str] = []
        clicks: list[tuple] = []
        media_done = False
        empty = 0
        progress: list[str] = []
        pending: list[tuple[ToolCall, str]] = []
        nudge = ""
        last_result = ""
        mode_text = GUIDE_PROMPT if agent.mode == "guide" else ""
        guided = agent.mode == "guide" and getattr(self.backend, "plan", False)
        source = getattr(agent, "guide_words", "") or task
        stale = 0
        if self.recorder:
            self.recorder.start(task)

        for step in range(1, MAX_STEPS + 1):
            if (b := agent.blocked()):
                return self._finish(b, False)

            agent.status("Looking" if step == 1 else f"Checking (step {step})")
            if guided:
                agent.reset_guide()
                # A previous Qt pointer must have left the desktop before OCR.
                delay = getattr(agent, "_cleared_at", 0) + .050 - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
            want_shot = True if last_result.startswith("waited 0") else None
            t0 = time.perf_counter()
            obs = await agent.observe(with_screenshot=want_shot, step=step, hint=last_result)
            if (b := agent.blocked()):
                return self._finish(b, False)
            t_obs = time.perf_counter() - t0
            for extra in agent.take_instructions():
                source = ""
                progress.append(f"User added: {extra}")
                clicks.clear()
                recent.clear()
                media_done = False

            note = ""
            if len(recent) >= 3 and len(set(recent[-3:])) == 1:
                note = ("\n\nWARNING: your last 3 actions were identical and the screen did not change. "
                        "That approach is not working — do something different or ask_user.")
            done_so_far = "\n".join(progress[-12:]) or "(nothing yet)"
            text = (f"{mode_text}TASK: {task}\n\nProgress so far:\n{done_so_far}\n\n"
                    f"Current state (step {step}):\n{obs.text}{note}{nudge}")
            nudge = ""
            if guided:
                # Guide progress is already present in text. Keep exactly one
                # authoritative screenshot; never feed an old menu back as current.
                history.clear()
                pending = []
                if obs.jpeg is None:
                    return self._finish("question for the user: Show the intended window again.", False)
            history.append(Turn(role="user", text=text, image=obs.jpeg, tool_results=pending,
                                lookup_only=bool(guided and step == 1 and visual.lookup_only(source))))
            if agent.mode=="guide" and len(history)>5:
                # The current turn already includes the task and recent progress.
                # Preserve complete tool-call pairs and drop dangling results.
                history=history[-5:]
                history[0].tool_results=[]
            _shrink(history)

            t0 = time.perf_counter()
            local = await visual.locate(source, agent.last_snapshot, obs.jpeg) if guided and source else None
            if (b := agent.blocked()):
                return self._finish(b, False)
            if guided and agent._guide_next.is_set():
                continue
            if local:
                reply = Turn(role="model", tool_calls=[ToolCall(f"visible{step}", *local)])
            else:
                self._inference = asyncio.create_task(self.backend.next_actions(history))
            try:
                if self._inference:
                    reply = await self._inference
            except asyncio.CancelledError:
                if (b := agent.blocked()):
                    return self._finish(b, False)
                if guided and agent._guide_next.is_set():
                    continue
                raise
            finally:
                self._inference = None
            if (b := agent.blocked()):
                return self._finish(b, False)
            t_model = time.perf_counter() - t0
            if getattr(self.backend, "name", "").startswith("gemini:") and getattr(self.backend, "plan", False):
                agent.status("Fallback: Gemini")
            if guided:
                if not await agent.guide_current():
                    stale += 1
                    log.info("Discarded outdated guide frame (%d)", stale)
                    if stale >= 3:
                        return self._finish("question for the user: Show the screen at the intended step.", False)
                    continue
                stale = 0
                log.info("Guide ready route=%s observe_ms=%d decide_ms=%d",
                         "local" if local else "model", t_obs * 1000, t_model * 1000)
            history.append(reply)
            pending = []
            if not reply.tool_calls:
                empty += 1
                if empty >= 2:
                    return self._finish("failed: missing action. Stopped.", False)
                nudge = "\n\nRespond with a tool call."
                continue
            empty = 0

            t0 = time.perf_counter()
            right_click_changed = False
            guide_waited = False
            for n, call in enumerate(reply.tool_calls):
                if guide_waited:
                    pending.append((call, "The guide already waited after drawing the hint. Observe the fresh screen now."))
                    continue
                if right_click_changed:
                    pending.append((call, "skipped: observe the new context menu first"))
                    continue
                if (b := agent.blocked()):
                    return self._finish(b, False)
                if n and pending and _failed(pending[-1][1]):
                    # an earlier action in this batch failed: don't run the rest blind
                    pending.append((call, "skipped: an earlier action in this batch failed"))
                    continue
                args = dict(call.args)
                if call.name == "done":
                    ok = args.get("success") is True
                    agent.status("Done" if ok else "Couldn't finish")
                    return self._finish(("done: " if ok else "failed: ") + str(args.get("summary", "")), ok)
                if call.name == "ask_user":
                    agent.status("Question for you")
                    return self._finish("question for the user: " + str(args.get("question", "")), False)

                why = str(args.pop("why", ""))
                fingerprint = _fingerprint(call.name, args, obs.text)
                if len(recent) >= 3 and recent[-3:] == [fingerprint] * 3:
                    return self._finish("failed: the same action did not change the screen. Stopped.", False)
                if media_done and call.name in ("click", "click_at", "hotkey", "spotify"):
                    from hallflame.executor import win32
                    hwnd = getattr(getattr(agent,"last_snapshot",None),"hwnd",None)
                    if call.name=="spotify" or (hwnd and win32.process_name(hwnd)=="spotify.exe"):
                        pending.append((call,"skipped: Spotify playback already verified. Leave the player alone."))
                        nudge="\n\nPlayback verified. Do not toggle, pause or replay. Finish or proceed to the next requested task."
                        continue
                if call.name in ("click_at","click"):
                    snap = getattr(agent,"last_snapshot",None)
                    win = getattr(snap,"hwnd",None)
                    if call.name=="click_at":
                        x,y = float(args.get("x",0)),float(args.get("y",0))
                        label = ""
                    else:
                        el = snap.elements.get(args.get("element_id")) if snap else None
                        label = (el.name,el.kind) if el else str(args.get("element_id"))
                        x,y = el.rect[:2] if el else (0,0)
                    repeated=sum(1 for w,l,a,b in clicks[-5:] if w==win and l==label and
                                 abs(a-x)<20 and abs(b-y)<20)
                    if repeated>=2:
                        return self._finish("failed: repeated click target. Stopped before another click.", False)
                    clicks.append((win,label,x,y))
                elif call.name!="wait":
                    clicks.clear()
                if call.name=="wait" and len(recent)>=3 and all(i.startswith("wait:") for i in recent[-3:]):
                    return self._finish("failed: no progress after waiting. Stopped.", False)
                result = await agent.call(call.name, args)
                if agent.mode == "guide" and call.name in ("highlight", "point_at") and result.startswith(("highlighted", "pointing at")):
                    log.info("Guide marker prepared: look %.1fs, think %.1fs", t_obs, t_model)
                    waited = await agent.call("wait_for_user", {"seconds": 90})
                    guide_waited = True
                    if waited.startswith("guide idle timeout"):
                        return self._finish("question for the user: guide paused; ask what step is difficult, do not invent the next step.", False)
                    if waited.startswith(("blocked", "denied", "cancelled", "stopped", "paused")):
                        return self._finish(waited, False)
                    result += "\n" + waited
                if call.name=="spotify":
                    if result.startswith("done:") and args.get("action") in ("play","resume"):
                        media_done=True
                    elif not result.startswith("done:"):
                        return self._finish(result,False)
                if call.name=="open_app" and result.startswith(("question","warning")):
                    return self._finish(result,False)
                if self.recorder:
                    self.recorder.record(call.name, args, result)
                recent.append(fingerprint)
                progress.append(f"{len(progress) + 1}. {call.name} {_short(args)} — {why} → "
                                f"{result.splitlines()[0][:140] if result else ''}")
                pending.append((call, result))
                last_result = result
                if agent.mode=="guide" and result.startswith("guide idle timeout"):
                    return self._finish("question for the user: guide paused because the screen did not change; ask what step is difficult, do not invent the next step.",False)
                if call.name in ("click", "click_at") and args.get("button") == "right" and not _failed(result):
                    right_click_changed = True
                    nudge = "\n\nRight-click completed. Observe the context menu; do not repeat or select anything unless the task requires it."
                if (b := agent.blocked()):
                    return self._finish(b, False)
                if result.startswith(("blocked", "denied", "cancelled", "stopped", "paused")):
                    return self._finish(result, False)
            t_act = time.perf_counter() - t0
            if guide_waited:
                log.info("Guide wait (includes user) ms=%d", t_act * 1000)
                self.timings.append((t_obs, t_model, 0.0))
                continue
            self.timings.append((t_obs, t_model, t_act))
            log.info("step %d: look %.1fs, think %.1fs, act %.1fs (%s) [%s]", step, t_obs, t_model, t_act,
                     ", ".join(c.name for c in reply.tool_calls), self.backend.name)
        return self._finish(f"failed: gave up after {MAX_STEPS} steps without finishing", False)

    def _finish(self, result: str, success: bool) -> str:
        if self.recorder:
            self.recorder.finish(success)
        return result


def _failed(result: str) -> bool:
    return result.startswith(("error", "warning", "denied", "blocked", "cancelled", "stopped", "paused",
                              "skipped", "no movement"))


def _short(args: dict) -> str:
    return "{" + ", ".join(f"{k}={str(v)[:60]!r}" for k, v in args.items()) + "}"


def _fingerprint(name: str, args: dict, screen_text: str) -> str:
    h = hashlib.sha1(screen_text.encode("utf-8", "replace")).hexdigest()[:12]
    return f"{name}:{sorted((k, str(v)) for k, v in args.items())}:{h}"


def _shrink(history: list[Turn]) -> None:
    """Keep only the latest screenshot and the last few full screen states."""
    seen_img = seen_state = 0
    for turn in reversed(history):
        if turn.role != "user":
            continue
        if turn.image is not None:
            seen_img += 1
            if seen_img > KEEP_SCREENSHOTS:
                turn.image = None
        if turn.text and "Current state (step" in turn.text:
            seen_state += 1
            if seen_state > KEEP_STATES:
                window = next((ln for ln in turn.text.splitlines() if ln.startswith("Window:")), "")
                turn.text = f"[older state: {window}]"
