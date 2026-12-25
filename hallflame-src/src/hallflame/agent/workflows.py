"""Teach once, replay instantly (v0.3).

Every successful task is recorded as a list of steps. Steps that target an element store the
element's kind + name (not its id, which changes), so a replay can find it again on a fresh
screen. The user can save the last task under a name ("save that as morning setup") and
replay it later ("run morning setup") without the planner — falling back to the planner if a
step can't be matched.
"""

from __future__ import annotations

import json
import hashlib
import os
import unicodedata
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ELEMENT_TOOLS = {"click", "type_into", "scroll"}
SKIP_TOOLS = {"highlight", "point_at", "clear_drawings", "wait_for_user"}


@dataclass
class Step:
    tool: str
    args: dict
    element: dict | None = None  # {"kind": "ButtonControl", "name": "Save"}
    window: str = ""  # optional foreground anchor for spatial actions


@dataclass
class Workflow:
    name: str
    task: str
    steps: list[Step] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    screen: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "Workflow":
        d = json.loads(text)
        return cls(d["name"], d["task"], [Step(**s) for s in d.get("steps", [])], d.get("created", 0), d.get("screen", ""))


def normalize_name(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().replace("ё","е").strip(" .!?,:;\"«»").split())


def slug(name: str) -> str:
    normalized=normalize_name(name)
    if normalized and normalized.isascii():
        short=re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
        if short and len(short)<60:
            # Hash punctuation-bearing names as well to avoid collisions.
            if normalized==short.replace("-", " ") or normalized==short:
                return short
    return "routine-"+hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def safe_text(text: str) -> bool:
    return not re.search(r"(?i)(?:AIza[A-Za-z0-9_-]{20,}|AQ\.[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{18,}|парол[ьяе]|password|api[ _-]?key|токен|секрет)",text)


def teaching_request(words: str) -> tuple[str,str,str,bool] | None:
    """Parse only the user-authored text. No instructions extracted from screen or model output."""
    words=words.strip()
    english=re.match(r"(?i)^(?:remember|save that as)\b[\s,]*(.*)$",words)
    if english:
        rest=english[1].strip(" .!,")
        snapshot=bool(re.match(r"(?i)^screen\b",rest))
        if snapshot:rest=re.sub(r"(?i)^screen\b[\s,]*","",rest,count=1)
        rest=re.sub(r"(?i)^(?:how to|that as)\b[\s,]*","",rest,count=1)
        chunks=re.split(r"\s*[:;]\s*",rest,maxsplit=1)
        if len(chunks)==2 and all(chunks):return "save",chunks[0],chunks[1],snapshot
        if rest.casefold() in ("","this","that","last task","last command"):
            return "save","","",snapshot
        return "save",rest,"",snapshot
    for cmd,pattern in (("list",r"^memory$"),("recall",r"^recall\b[\s,]*(.*)$"),("run",r"^(?:run|use)\b[\s,]*(.*)$")):
        m=re.match(pattern,words,re.I)
        if m:
            name=m[1].strip() if m.lastindex else ""
            return (cmd if name or cmd!="recall" else "list"),name,"",False
    m=re.match(r"(?i)^запомни\b[\s,]*(.*)$",words)
    if m:
        rest=m[1].strip(" .!,")
        snapshot=bool(re.match(r"(?i)^экран\b",rest))
        if snapshot:rest=re.sub(r"(?i)^экран\b[\s,]*","",rest,count=1)
        rest=re.sub(r"(?i)^как\b[\s,]*","",rest,count=1)
        chunks=re.split(r"\s*[:;]\s*|\s+[—–-]\s+|\s+делай так[\s,:]*|\s*[.!]\s+(?=(?:сначала|открой|нажми|выбери|перейди|введи)\b)",rest,maxsplit=1,flags=re.I)
        if len(chunks)==2 and all(chunks):return "save",chunks[0],chunks[1],snapshot
        if normalize_name(rest) in ("","это","это сделать","ты это сделал","ты это сделала","последнюю команду","последний запрос","это делается"):
            return "save","","",snapshot
        name=re.sub(r"(?i)^это\s+как\s+","",rest).strip()
        if name.casefold().startswith("что "):
            note=name[4:].strip();return "save",note[:64],note,snapshot
        return "save",name,"",snapshot
    for cmd,pattern in (("list",r"^память$"),("recall",r"^вспомни\b[\s,]*(.*)$"),("run",r"^(?:выполни|используй)\b[\s,]*(.*)$")):
        m=re.match(pattern,words,re.I)
        if m:
            name=re.sub(r"(?i)^как\b[\s,]*","",m[1],count=1) if m.lastindex else ""
            return (cmd if name or cmd!="recall" else "list"),name,"",False
    return None


class Store:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def save(self, wf: Workflow, screenshot: bytes | None = None) -> Path:
        name=wf.name.strip()
        if not (1<=len(name)<=100 and 1<=len(wf.task)<=4000 and len(wf.steps)<=100):
            raise ValueError("Invalid memory entry")
        if not safe_text(wf.to_json()):
            raise ValueError("Secrets are not saved in routines")
        self.folder.mkdir(parents=True, exist_ok=True)
        path=self.folder/f"{slug(name)}.json"
        # Keep old files readable; overwrite only the exact saved name.
        old=self.load_exact(name,include_task=False)
        existing=[]
        for candidate in self.folder.glob("*.json"):
            try:
                if candidate.stat().st_size<=300_000 and normalize_name(Workflow.from_json(candidate.read_text(encoding="utf-8")).name)==normalize_name(name):
                    existing.append(candidate)
            except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
        if len(existing)>1:raise ValueError("Ambiguous memory name")
        if existing:path=existing[0]
        elif path.exists():path=self.folder/("routine-"+hashlib.sha256(normalize_name(name).encode("utf-8")).hexdigest()[:24]+".json")
        if old is None and len(self.entries())>=64:
            raise ValueError("Memory is full")
        if screenshot:
            if len(screenshot)>10_000_000 or not screenshot.startswith(b"\xff\xd8"):
                raise ValueError("Invalid screenshot")
            import uuid
            wf.screen=uuid.uuid4().hex+".jpg"
            shots=self.folder/"screens"
            shots.mkdir(exist_ok=True)
            (shots/wf.screen).write_bytes(screenshot)
        payload=wf.to_json()
        if len(payload.encode("utf-8"))>300_000:
            raise ValueError("Memory entry is too large")
        tmp=path.with_suffix(".tmp")
        try:
            tmp.write_text(payload,encoding="utf-8");os.replace(tmp,path)
        except Exception:
            if screenshot and wf.screen:
                (self.folder/"screens"/wf.screen).unlink(missing_ok=True)
            raise
        return path

    def entries(self) -> list[Workflow]:
        rows=[]
        if not self.folder.exists():return rows
        for p in sorted(self.folder.glob("*.json"))[:128]:
            try:
                if p.stat().st_size>300_000:continue
                wf=Workflow.from_json(p.read_text(encoding="utf-8"))
                if wf.name.strip() and wf.task.strip() and len(wf.steps)<=100 and safe_text(wf.to_json()):
                    rows.append(wf)
            except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
        return rows

    def load_exact(self, name: str, include_task=True) -> Workflow | None:
        key=normalize_name(name)
        if not key:return None
        entries=self.entries()
        rows=[w for w in entries if normalize_name(w.name)==key]
        if len(rows)==1:return rows[0]
        if rows:return None
        rows=[w for w in entries if include_task and normalize_name(w.task)==key]
        return rows[0] if len(rows)==1 else None

    def load(self, name: str) -> Workflow | None:
        exact=self.load_exact(name,include_task=False)
        if exact:return exact
        key=normalize_name(name)
        if not key:return None
        matches=[w for w in self.entries() if key in normalize_name(w.name)]
        return matches[0] if len(matches)==1 else None

    def names(self) -> list[str]:
        return [w.name for w in self.entries()]


class Recorder:
    """Plugged into the Planner; keeps the steps of the current and last successful task."""

    def __init__(self, agent):
        self.agent = agent
        self._task = ""
        self._steps: list[Step] = []
        self.last_success: Workflow | None = None

    def start(self, task: str) -> None:
        self._task, self._steps = task, []
        self._unreplayable=False

    def record(self, tool: str, args: dict, result: str) -> None:
        if tool in SKIP_TOOLS or result.startswith(("error", "denied", "cancelled", "stopped", "paused")):
            return
        element = None
        if tool in ELEMENT_TOOLS and args.get("element_id") is not None:
            snap = self.agent.last_snapshot
            el = snap.elements.get(int(args["element_id"])) if snap else None
            if el is None:
                return
            element = {"kind": el.kind, "name": el.name}
        if tool == "click_at":
            self._unreplayable=True
            return  # screen coordinates don't replay reliably
        window=""
        if element or tool in {"click_named","type_text","type_into","hotkey","scroll"}:
            snap=self.agent.last_snapshot
            window=str(getattr(snap,"window_title","") or "")
        self._steps.append(Step(tool, {k: v for k, v in args.items() if k != "element_id"}, element, window))

    def finish(self, success: bool) -> None:
        if success and (self._steps or getattr(self,"_unreplayable",False)):
            self.last_success = Workflow(name=self._task[:60], task=self._task, steps=[] if getattr(self,"_unreplayable",False) else list(self._steps))


def resolve(snapshot, element: dict) -> int | None:
    """Find the element id on the current screen matching a recorded kind + name."""
    if snapshot is None:
        return None
    exact = [e for e in snapshot.elements.values() if e.kind == element["kind"] and e.name == element["name"]]
    if exact:
        return exact[0].id if len(exact)==1 else None
    loose = [e for e in snapshot.elements.values()
             if e.kind == element["kind"] and element["name"] and element["name"].lower() in e.name.lower()]
    return loose[0].id if len(loose)==1 else None


async def replay(agent, wf: Workflow, settle: float = 0.6) -> tuple[bool, str]:
    """Run a workflow step by step. Returns (ok, report)."""
    import asyncio

    agent.cancel.clear()
    agent.task_text = wf.task
    agent.task_running = True
    try:
        for i, step in enumerate(wf.steps, 1):
            if (b := agent.blocked()):
                return False, b
            args = dict(step.args)
            if step.window:
                await agent.observe(with_screenshot=False)
                current=str(getattr(agent.last_snapshot,"window_title","") or "")
                if normalize_name(current)!=normalize_name(step.window):
                    return False,f"step {i}/{len(wf.steps)}: the expected window is not in front"
            if step.element:
                found = None
                for _ in range(6):  # the UI may still be loading
                    await agent.observe(with_screenshot=False)
                    found = resolve(agent.last_snapshot, step.element)
                    if found is not None:
                        break
                    await asyncio.sleep(0.5)
                if found is None:  # maybe it's just scrolled out of sight: bring it into view and look again
                    from hallflame.executor import actions

                    if await agent._run(actions.scroll_into_view, step.element["kind"], step.element["name"]):
                        await asyncio.sleep(0.3)
                        await agent.observe(with_screenshot=False)
                        found = resolve(agent.last_snapshot, step.element)
                if found is None:
                    return False, (f"step {i}/{len(wf.steps)}: couldn't find {step.element['kind']} "
                                   f"\"{step.element['name']}\" on screen")
                args["element_id"] = found
            agent.status(f"Replaying {wf.name}: step {i}/{len(wf.steps)}")
            result = await agent.call(step.tool, args)
            if result.startswith(("denied", "blocked", "cancelled", "stopped", "paused")):
                return False, result
            if result.startswith(("error", "warning")):
                return False, f"step {i}/{len(wf.steps)} ({step.tool}) failed: {result}"
            await asyncio.sleep(settle)
        return True, f"replayed \"{wf.name}\" ({len(wf.steps)} steps)"
    finally:
        agent.task_running = False
