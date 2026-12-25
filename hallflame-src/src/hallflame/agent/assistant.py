"""The voice layer's tool handlers, independent of audio so they can be tested and reused.

do_task runs the planner in the background (so the voice session keeps listening for "stop"
or follow-ups); the rest answer immediately.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from hallflame.agent.core import Agent
from hallflame.agent.exact import exact_in_task, exact_text
from hallflame.agent.planner import Planner
from hallflame.agent.shortcuts import parse
from hallflame.agent.tools import INSTANT_TOOLS
from hallflame.agent.workflows import Recorder, Store, Workflow, replay, teaching_request, normalize_name, safe_text

log = logging.getLogger(__name__)

Reply = Callable[[str], Awaitable[None]]


class Assistant:
    def __init__(self, agent: Agent, planner: Planner, store: Store):
        self.agent = agent
        self.planner = planner
        self.store = store
        self.recorder = planner.recorder or Recorder(agent)
        planner.recorder = self.recorder
        self._task: asyncio.Task | None = None
        self.on_action = lambda: None  # called after each instant command (the screen feed takes a fresh look)
        self.shown = lambda: None      # the snapshot whose numbered list the voice model last saw
        self.user_words = ""           # what the user actually typed/said (keeps dictated text exact)
        self._accepting = True
        self._instant_lock = asyncio.Lock()
        self._generation = 0

    def stop(self) -> None:
        """Call on the event loop. Never cancel a thread in the middle of a keypress."""
        self._generation += 1
        self.agent.cancel.set()
        self.planner.stop_inference()

    async def shutdown(self) -> None:
        self._accepting = False
        self.stop()
        if self.busy:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    async def handle(self, name: str, args: dict, reply: Reply) -> None:
        """Run a voice tool call; `reply(result)` is awaited exactly once with the result text."""
        if not self._accepting or self.agent.stopped.is_set():
            await reply("stopped")
            return
        try:
            if name == "memory":
                await self._memory(args["route"], reply)
            elif name == "do_task":
                task = exact_in_task(str(args.get("task", "")), self.user_words)
                original = self.user_words
                generation = self._generation
                mode = str(args.get("mode", "do"))
                command = await asyncio.to_thread(parse, self.user_words or task) if mode == "do" else None
                if generation != self._generation:
                    await reply("cancelled: stopped before dispatch")
                    return
                if command:
                    await reply(await self._instant(*command))
                else:
                    await self._start(lambda: self._do_task(task, mode, original), reply)
            elif name == "run_workflow":
                await self._start(lambda: self._run_workflow(str(args.get("name", ""))), reply)
            elif name == "add_to_task":
                if self.busy:
                    self.agent.add_instruction(str(args.get("text", "")))
                    await reply("added to the running task")
                else:
                    await reply("no task is running; use do_task instead")
            elif name == "stop_task":
                active = self.busy or self.agent.task_running
                self.stop()
                await reply("cancelling" if active else "nothing was running")
            elif name == "save_workflow":
                await reply(await asyncio.to_thread(self._save, str(args.get("name", ""))))
            elif name == "list_workflows":
                names = await asyncio.to_thread(self.store.names)
                await reply("saved routines: " + ", ".join(names) if names else "no saved routines yet")
            elif name in INSTANT_TOOLS:
                await reply(await self._instant(name, args))
            else:
                await reply(f"error: unknown tool {name}")
        except Exception as exc:  # never leave the voice model waiting
            log.warning("Voice tool failed (%s)", type(exc).__name__)
            await reply(f"error: {type(exc).__name__}. No further action.")

    async def _instant(self, name: str, args: dict) -> str:
        """One-step commands straight from the voice model: no planner, no screenshots."""
        if self._instant_lock.locked():
            return "cancelled: another local action is still completing"
        async with self._instant_lock:
            return await self._run_instant(name, args)

    async def _run_instant(self, name, args):
        if not await self._replace_running("a new command"):
            return "cancelled: previous command is still stopping. Ask before trying again."
        self.agent.cancel.clear()
        self.agent.task_running = True
        try:
            return await self._execute(name, args)
        finally:
            self.agent.task_running = False

    async def _execute(self, name: str, args: dict) -> str:
        tool = INSTANT_TOOLS[name]
        args = dict(args)
        said = str(args.pop("said", "") or "")
        if (name == "click_on" and args.get("button", "left") == "left" and not args.get("double")
                and not args.get("exact") and self.user_words):
            explicit = await asyncio.to_thread(parse, self.user_words)
            if explicit and explicit[0] == "click_on":
                args = explicit[1]
        if name == "spotify":
            # Preserve a clear search vs playback request, even if the voice
            # model chose the wrong action or mistranscribed the title.
            explicit = await asyncio.to_thread(parse, self.user_words or said)
            if explicit and explicit[0] == "spotify":
                args = dict(explicit[1])
        if "text" in args:  # the model may miscopy dictated text: use the user's exact words when it does
            args["text"] = exact_text(str(args["text"]), self.user_words or said)
        if name == "click_mark":  # a number from the screen update the model was shown
            resolved = await self._resolve_mark(int(args.get("mark", -1)))
            if isinstance(resolved, str):
                return resolved
            args = {"element_id": resolved, "double": bool(args.get("double", False)),
                    **({"button": args["button"]} if "button" in args else {})}
        if name == "open_url":
            url = str(args.pop("url", "")).strip()
            if url and "://" not in url:
                url = "https://" + url
            args = {"name": url}
        self.agent.task_text = self.user_words or said or name
        if tool in ("type_text", "hotkey", "scroll"):  # these act on the foreground window
            await self.agent.observe(with_screenshot=False)
        result = await self.agent.call(tool, args)
        if not result.startswith(("blocked", "cancelled", "denied", "error")):
            self.on_action()
        if self.recorder:
            self.recorder.start(self.user_words or said or f"{name} {args}")
            self.recorder.record(tool, args, result)
            self.recorder.finish(not result.startswith(("error", "denied", "warning", "blocked", "cancelled",
                                                        "paused", "stopped")))
        return result

    async def _resolve_mark(self, mark: int) -> int | str:
        """Map a number from the list the model SAW to the same element on the screen NOW.

        Never clicks by a stale number: the element must still be in the same window, which must still be
        in front, with the same kind and name. Otherwise the model is told to look again.
        """
        shown = self.shown()
        el = shown.elements.get(mark) if shown is not None else None
        if el is None:
            return f"error: there's no [{mark}] in the latest screen update — look at the screen again"
        await self.agent.observe(with_screenshot=False)
        now = self.agent.last_snapshot
        if now is None or now.hwnd != shown.hwnd:
            title = now.window_title if now is not None else "another window"
            return (f"error: [{mark}] was in \"{shown.window_title}\", but \"{title}\" is in front now. "
                    "Nothing was clicked — switch to the right window or look again.")
        same = [e for e in now.elements.values() if e.kind == el.kind and e.name == el.name]
        if not same:
            return f"error: {el.describe()} isn't on the screen anymore — nothing was clicked; look again"
        cx, cy = (el.rect[0] + el.rect[2]) / 2, (el.rect[1] + el.rect[3]) / 2
        best = min(same, key=lambda e: abs((e.rect[0] + e.rect[2]) / 2 - cx) + abs((e.rect[1] + e.rect[3]) / 2 - cy))
        return best.id

    async def _replace_running(self, why: str) -> bool:
        """A new request replaces the running task instead of queueing behind it."""
        if not self.busy:
            return True
        log.info("cancelling the running task for %s", why)
        self.agent.cancel.set()
        done, _ = await asyncio.wait({self._task}, timeout=0.2)
        if not done:
            self.stop()
            done, _ = await asyncio.wait({self._task}, timeout=1.0)
        return bool(done)

    async def _start(self, make_coro, reply: Reply) -> None:
        if not await self._replace_running("a new request"):
            await reply("cancelled: previous task is still stopping")
            return
        self.agent.cancel.clear()

        async def run():
            try:
                result = self.agent.blocked() or await make_coro()
            except Exception as exc:
                from hallflame.agent.backends import PlanError
                log.warning("Task failed (%s)", type(exc).__name__)
                result = "error: " + (str(exc) if isinstance(exc, PlanError) else type(exc).__name__)
            log.info("Task finished (ok=%s)", result.startswith("done:"))
            self.agent.status(result[:90])
            await reply(result)

        self._task = asyncio.create_task(run())

    async def _do_task(self, task: str, mode: str, original: str = "") -> str:
        log.info("Planner started (guide=%s)", mode == "guide")
        self.agent.guide_words = original if mode == "guide" else ""
        return await self.planner.run(task, mode=mode)

    async def _run_workflow(self, name: str) -> str:
        wf = await asyncio.to_thread(self.store.load, name)
        if (blocked := self.agent.blocked()):
            return blocked
        if wf is None:
            names = ", ".join(await asyncio.to_thread(self.store.names)) or "none"
            return f"no routine called '{name}'. Saved routines: {names}"
        if not wf.steps:
            if wf.task.startswith(("Справочный снимок.", "Reference screenshot.")):
                return "This screenshot is a reference; it has no recorded actions."
            return await self.planner.run(wf.task, mode="do")
        ok, report = await replay(self.agent, wf)
        if ok:
            return "done: " + report
        if self.agent.blocked() or report.startswith(("denied", "blocked", "cancelled", "stopped", "paused")):
            return report
        # The screen changed since it was recorded: let the planner finish the job.
        log.info("Replay failed. Asking the planner.")
        self.agent.status("Routine didn't match the screen — figuring it out")
        return await self.planner.run(f"{wf.task}\n(Replaying the saved routine failed at: {report}. "
                                      "Check what is already done on screen and finish the rest.)")

    def memory_route(self, words: str):
        explicit=teaching_request(words)
        if explicit:
            if explicit[0]=="run" and not self.store.load_exact(explicit[1],include_task=False):
                return None  # ordinary new "выполни ..." commands are not memory requests
            return explicit
        # Exact reuse only; never expand a question, and never match an ambiguous phrase.
        if not words.strip() or "?" in words or words.strip().lower().startswith(("как ","почему ","что ","где ","сколько ","можешь ли ")):
            return None
        wf=self.store.load_exact(words)
        if wf and normalize_name(wf.task)==normalize_name(words):
            return "run",wf.name,"",False
        return None

    async def _memory(self, route, reply: Reply) -> None:
        action,name,instruction,snapshot=route
        if action=="list":
            names=await asyncio.to_thread(self.store.names)
            await reply("Memory: "+", ".join(names) if names else "Memory is empty.")
            return
        if action=="recall":
            wf=await asyncio.to_thread(self.store.load,name)
            await reply(("Saved: "+wf.name+" — "+wf.task) if wf else "No matching routine found.")
            return
        if action=="run":
            if not name.strip():
                await reply("Name a saved routine.");return
            await self._start(lambda:self._run_workflow(name),reply);return
        if self.busy or self.agent.task_running:
            await reply("Wait for the current action to finish, then say “remember”.");return
        if instruction:
            wf=Workflow(name.strip(),instruction.strip())
        else:
            previous=self.recorder.last_success
            if previous is None:
                if not snapshot:
                    await reply("Complete a task first or say “remember name: instruction”.");return
                wf=Workflow(name or "Screen reference "+__import__("time").strftime("%H:%M:%S"),"Reference screenshot. No actions saved.")
            else:
                wf=Workflow(name.strip() or previous.name,previous.task,list(previous.steps))
        if not safe_text(wf.to_json()):
            await reply("I do not save passwords or keys in memory.");return
        image=None
        if snapshot:
            obs=await self.agent.observe(with_screenshot=True)
            image=obs.jpeg
            if not image:
                await reply("Could not capture the active window.");return
        try:
            await asyncio.to_thread(self.store.save,wf,image)
        except (ValueError,OSError) as exc:
            await reply("Could not save memory: "+str(exc));return
        await reply("Saved “"+wf.name+"”"+(" with a screenshot." if image else ".")+" Say “run "+wf.name+"”.")

    def _save(self, name: str) -> str:
        wf = self.recorder.last_success
        if wf is None:
            return "nothing to save yet: finish a task successfully first"
        wf.name = name or wf.name
        path = self.store.save(wf)
        return f"saved routine '{wf.name}' ({len(wf.steps)} steps) to {path}"
