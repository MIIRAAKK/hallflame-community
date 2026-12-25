"""Hard rules from what the user actually asked for — enforced in code, not left to the model.

- Saving (Ctrl+S, a "Save" / "Save as" button) is allowed only if the request mentions saving,
  and never if it says "don't save" / "without saving".
- Closing a window (close_window, Alt+F4, Ctrl+W) is allowed only if the request mentions closing,
  quitting or exiting — "minimize" never closes anything.
"""

from __future__ import annotations

import re

NO_SAVE = re.compile(r"\b(don'?t|do not|dont|without|no need to|never|not)\s+(be\s+)?sav(e|ing)\b", re.I)
WANTS_SAVE = re.compile(r"\bsav(e|ing)\b", re.I)
WANTS_CLOSE = re.compile(r"\b(close|closing|quit|exit|kill|shut)\b", re.I)
NO_CLOSE = re.compile(r"\b(don'?t|do not|dont|without|never|not)\s+(clos(e|ing)|quit|exit)\b", re.I)

NO_SAVE = re.compile(NO_SAVE.pattern + r"|\b(не\s+(?:надо\s+)?сохран\w*|без сохранения)\b", re.I)
WANTS_SAVE = re.compile(WANTS_SAVE.pattern + r"|\bсохран(?:и|ить|ите|яй)\b", re.I)
NO_CLOSE = re.compile(NO_CLOSE.pattern + r"|\bне\s+(?:надо\s+)?(?:закр\w*|выход\w*|вый\w*)\b", re.I)
WANTS_CLOSE = re.compile(WANTS_CLOSE.pattern + r"|\b(?:закрой(?:те)?|закрыть|выйди(?:те)?|выйти)\b", re.I)

SAVE_KEYS = {"ctrl+s", "ctrl+shift+s", "f12"}
CLOSE_KEYS = {"alt+f4", "ctrl+w", "ctrl+f4", "ctrl+shift+w"}
SAVE_TARGET = re.compile(r"^\s*save(\s+as|\s+all)?\b", re.I)  # "Save", "Save as" — but not "Don't save"


def _keys(args: dict) -> str:
    return str(args.get("keys", "")).lower().replace(" ", "")


def blocked(task: str, tool: str, args: dict, target_name: str = "") -> str | None:
    """Return why this action isn't allowed for this request, or None."""
    if tool in ("click", "click_at") and re.fullmatch(r"\s*(?:подтвердить|confirm)\s*", target_name, re.I):
        explicit = re.search(r"\b(?:нажм\w*|клик\w*|щёлк\w*|щелк\w*|press|click|tap)\s+"
                             r"(?:(?:кнопк\w*|на|по|the|button)\s+)*[«\"'“]?(?:подтвердить|подтверждения|confirm)\b",
                             task, re.I)
        negative = re.search(r"\b(?:не|don['’]?t|do not|never)\s+(?:наж\w*|клик\w*|press|click|tap|подтверждай|confirm)\b",
                             task, re.I)
        if not explicit or negative:
            return "blocked: confirm verbally only. Do not click Confirm without an explicit request."
    is_save = ((tool == "hotkey" and _keys(args) in SAVE_KEYS)
               or (tool in ("click", "click_at") and bool(SAVE_TARGET.match(target_name or ""))))
    is_save |= tool in ("click", "click_at") and bool(re.match(r"^\s*сохранить\b", target_name, re.I))
    if is_save:
        if NO_SAVE.search(task):
            return "blocked: the user said NOT to save. Don't save; if a save dialog is open, choose \"Don't save\"."
        if not WANTS_SAVE.search(task):
            return ("blocked: the user didn't ask to save, so don't save anything. "
                    "Leave the text unsaved and finish the task.")
    is_close = tool == "close_window" or (tool == "hotkey" and _keys(args) in CLOSE_KEYS)
    is_close |= tool in ("click", "click_at") and bool(re.match(r"^\s*(?:close|закрыть)\b", target_name, re.I))
    if is_close and (NO_CLOSE.search(task) or not WANTS_CLOSE.search(task)):
        return ("blocked: the user didn't ask to close anything. To minimize use window_state('minimize'); "
                "otherwise leave the window open.")
    return None
