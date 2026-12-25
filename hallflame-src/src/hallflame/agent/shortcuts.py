"""Strict single-intent shortcuts. A complex, negative or uncertain request stays with the planner."""
from __future__ import annotations

import re
from hallflame.executor import catalog

_MUSIC=r"(?:spotify|спот[ие]фай|спотифаи|спатифай|споти\s*фай|спотифи)"
_MUSIC_MARKER=re.compile(rf"\b{_MUSIC}\b",re.I)
_CHAIN=re.compile(r"\b(?:затем|потом|далее|после|когда|если|сначала|также|открой и|расскажи|покажи как|научи|"
                  r"помоги|не|не надо|без|and then|then|after|if|do not|don't|show how|how to)\b|[\n;?]",re.I)
_PLAY=re.compile(r"^(включи|поставь|проиграй|запусти|воспроизведи|найди|поищи|play|find|search for)\s+(.+)$",re.I)
_APP=re.compile(r"^(?:открой|запусти|открыть|включи|запустить|open|launch|start)\s+"
                r"(?:(?:программу|приложение|игру|клиент|the app|the game)\s+)?(.{1,88})$",re.I)
_CONTROLS={
    "pause":r"(?:поставь (?:музыку )?на паузу|пауза|останови музыку|pause(?: music)?)",
    "resume":r"(?:продолжи(?: воспроизведение| музыку)?|возобнови(?: музыку)?|сними с паузы|resume(?: music)?)",
    "next":r"(?:следующий трек|следующую песню|переключи трек|дальше|next(?: song| track)?|skip)",
    "previous":r"(?:предыдущий трек|предыдущую песню|previous(?: song| track)?)",
    "status":r"(?:что играет|что сейчас играет|what is playing)",
}


def _music_phrase(phrase):
    phrase=re.sub(rf"^(?:(?:в|на|in|on)\s+)?{_MUSIC}[,:\s]+","",phrase,flags=re.I)
    phrase=re.sub(rf"\s+(?:(?:в|на|in|on)\s+)?{_MUSIC}$","",phrase,flags=re.I)
    return re.sub(rf"^(\S+)\s+(?:в|на|in|on)\s+{_MUSIC}\s+",r"\1 ",phrase,flags=re.I).strip()


def parse(text: str):
    s=text.strip(" .!?…")
    if len(s)>245 or _CHAIN.search(s):
        return None
    s=re.sub(r"^(?:пожалуйста|можешь|пожалуйста можешь|please)[, ]+","",s,flags=re.I)
    s=re.sub(r"[, ]+(?:пожалуйста|please)$","",s,flags=re.I)
    button = re.fullmatch(r'(?:нажми|кликни на) (?:на )?кнопку (?:[«„“]([^»”“]{1,60})[»”“]|"([^"]{1,60})"|([\w+-]{1,32}))', s, re.I)
    if button:
        return "click_on", {"name": next(v for v in button.groups() if v), "exact": True}
    if _MUSIC_MARKER.search(s):
        m=_music_phrase(s)
        for action,pattern in _CONTROLS.items():
            if re.fullmatch(pattern,m,re.I):
                return "spotify",{"action":action}
        if (match:=_PLAY.fullmatch(m)):
            t=re.sub(r"^(?:трек|песню|композицию|track|song)\s+","",match[2],flags=re.I)
            if re.search(r"\s+(?:и|and)\s+(?:открой|включи|начни|поставь|найди|open|play|start)\b",t,re.I):
                return None
            parts=re.split(r"\s+(?:от|исполнителя|группы|by|—|–|-)\s+",t,maxsplit=1,flags=re.I)
            action="search" if match[1].casefold() in ("найди","поищи","find","search for") else "play"
            if t.lower() in ("музыку","музыка","music"):
                return "spotify",{"action":"resume"}
            if not _MUSIC_MARKER.search(t):
                return "spotify",{"action":action,"title":parts[0].strip(' "«»'),"artist":parts[1].strip(' "«»') if len(parts)>1 else ""}
    match=_APP.fullmatch(s)
    if match:
        name=match[1].strip(' "«»')
        if any(c in name for c in r":/\<>|*") or re.search(r"\s+(и|and)\s+",name,flags=re.I):
            return None
        found=catalog.resolve(name)
        if found.app or found.alternatives:
            return "open_app",{"name":name}
    action={"сверни окно":"minimize","разверни окно":"maximize","восстанови окно":"restore",
            "minimize window":"minimize","maximize window":"maximize","restore window":"restore"}.get(s.lower())
    if action:return "window_state",{"action":action}
    return None
