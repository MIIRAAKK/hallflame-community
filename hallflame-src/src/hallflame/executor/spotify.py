"""Spotify Desktop only. Search URI, scoped UI Automation rows, explicit Windows media controls."""
from __future__ import annotations

import asyncio
from _ctypes import COMError
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

from hallflame.executor import win32
from hallflame.executor.names import words, latin, similarity

PLAY = re.compile(r"^(?:слушать|включить|воспроизвести|play|reproducir|écouter|wiedergeben|riproduci|tocar|播放|再生)(?:\s|$)",re.I)
TRACK = re.compile(r"^(?:трек|песня|song|track|canción|titre|titel|brano|música|utwór|曲|歌曲)\s*[•·]\s*(.+)",re.I)
VERSION = re.compile(r"\b(?:mix|remix|live|cover|karaoke|edit|instrumental|acoustic|version|remaster\w*|"
                     r"slowed|sped up|nightcore|reverb|radio|кавер|ремикс|концерт\w*|караоке)\b",re.I)
# Recent Spotify Desktop rows expose both track and performer in the Play button,
# while the outer accessibility row concatenates unrelated columns.
_PLAY_LABELS = (
    re.compile(r'^\u0432\u043a\u043b\u044e\u0447\u0438\u0442\u044c\s+\u0442\u0440\u0435\u043a\s+[\u00ab\u201c"](.+?)[\u00bb\u201d"]\s+\u0438\u0441\u043f\u043e\u043b\u043d\u0438\u0442\u0435\u043b\u044f\s+(.+)$', re.I),
    re.compile(r'^play\s+(?:track\s+)?[\u00ab\u201c"](.+?)[\u00bb\u201d"]\s+by\s+(.+)$', re.I),
    re.compile(r'^play\s+(?:track\s+)?(.+)\s+by\s+(.+)$', re.I),
)
_REMASTER_SUFFIX = re.compile(r'\s*(?:[-\u2013\u2014]\s*|\(\s*)(?:(?:19|20)\d{2}\s+)?remaster(?:ed)?(?:\s+(?:19|20)\d{2})?\s*\)?\s*$', re.I)

SP_IDS={"spotify.exe","spotify","spotifyab.spotifymusic_zpdnekdrzrea0!spotify"}


@dataclass(frozen=True)
class Track:
    title:str
    artist:str
    row:object=None
    button:object=None
    playing:bool=False


def _same_artist(wanted: str, actual: str):
    return any(words(wanted)==words(a) for a in [actual,*re.split(r", |; | feat\.? ",actual,flags=re.I)])


def same(wanted: Track, actual: Track | None):
    return bool(actual and words(wanted.title)==words(actual.title) and
                (_same_artist(wanted.artist,actual.artist) or
                 _same_artist(actual.artist,wanted.artist)))


def _title_score(a,b):
    av = set(VERSION.findall(words(a)))
    bv = set(VERSION.findall(words(b)))
    if av == bv:
        return similarity(a,b)
    # Normal releases are often available only with a remaster suffix. Prefer
    # the exact original if present, but never silently substitute a live/remix.
    if not av and bv and all(x.casefold().startswith('remaster') for x in bv):
        base = _REMASTER_SUFFIX.sub('',b)
        if base != b:
            return similarity(a,base) * .94
    return 0


def score(title: str,artist: str,hit: Track) -> float:
    if artist:
        performer=max(similarity(artist,hit.artist),max(similarity(artist,x) for x in hit.artist.split(", "))*0.92)
        track=_title_score(title,hit.title)
        return min(performer,track) if performer>=88 and track>=87 else 0
    return max(_title_score(title,x) for x in (hit.title,hit.title+" "+hit.artist,hit.artist+" "+hit.title))


def choose(title,artist,hits):
    rated={}
    for hit in hits:
        if not hit.title or not hit.artist:continue
        value=score(title,artist,hit)
        if value<88:continue
        key=words(hit.title),words(hit.artist)
        if key not in rated or (not rated[key][1].button and hit.button):
            rated[key]=(value,hit)
    order=sorted(rated.values(),key=lambda x:-x[0])
    if not order:
        return None,"error: no verified matching Spotify track. Ask for the exact title and artist. Do not retry."
    if len(order)>1 and order[0][0]-order[1][0]<5:
        examples=" / ".join(f"{h.title[:50]} — {h.artist[:50]}" for _,h in order[:3])
        return None,"question for the user: Which Spotify track? "+examples
    return order[0][1],""


def _row(ctrl):
    import uiautomation as auto
    # Match the explicit Play button, then corroborate both extracted fields
    # against separate labels in the very same row. Never use a blind toggle.
    parts = [part for part,_ in auto.WalkControl(ctrl,maxDepth=6)]
    labels = [p.Name.strip() for p in parts if p.ControlTypeName in ('TextControl','HyperlinkControl')]
    for btn in parts:
        if btn.ControlTypeName != 'ButtonControl' or not btn.IsEnabled:
            continue
        for pattern in _PLAY_LABELS:
            match = pattern.fullmatch(btn.Name.strip())
            if not match:
                continue
            title,artist = (x.strip() for x in match.groups())
            if title and artist and any(words(x)==words(title) for x in labels) and any(
                    _same_artist(artist,x) or _same_artist(x,artist) for x in labels if x):
                return Track(title,artist,ctrl,btn)
    title=ctrl.Name.strip()
    artist=""
    button=None
    has_title=False
    for part in parts:
        kind=part.ControlTypeName
        if kind not in ("DataItemControl","ButtonControl","HyperlinkControl"): continue
        name=part.Name.strip()
        if kind=="DataItemControl" and (m:=TRACK.match(name)):
            artist=m[1].strip()
        elif kind=="HyperlinkControl" and words(name)==words(title):
            has_title=True
        elif kind=="ButtonControl" and PLAY.match(name) and part.IsEnabled:
            button=part
    if artist and has_title:
        return Track(title,artist,ctrl,button)
    return None


def _window():
    return next((h for h,_ in win32.list_windows() if win32.process_name(h)=="spotify.exe"),None)


def _rows(hwnd, cancelled, deadline, title='', artist=''):
    import uiautomation as auto
    root=auto.ControlFromHandle(hwnd)
    hits=[]
    for n,(c,_) in enumerate(auto.WalkControl(root,maxDepth=24)):
        if cancelled():return []
        if n>750 or time.monotonic()>deadline:break
        if c.ControlTypeName!="DataGridControl" or words(c.Name) not in (
                "", "search results","\u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u044b \u043f\u043e\u0438\u0441\u043a\u0430","songs","\u0442\u0440\u0435\u043a\u0438"):
            continue
        for r in c.GetChildren()[:14]:
            if cancelled():return []
            if time.monotonic()>deadline:return hits
            if r.ControlTypeName!="DataItemControl":continue
            hit=_row(r)
            if hit:
                hits.append(hit)
                if artist and score(title,artist,hit)==100 and hit.button:
                    return hits
    return hits


def search(title,artist,cancelled):
    query=" ".join(x for x in (title,artist) if x)
    if cancelled():return None,"cancelled"
    os.startfile("spotify:search:"+quote(query,safe=""))
    end=time.monotonic()+7.5
    problem=""
    while time.monotonic()<end:
        if cancelled():return None,"cancelled"
        time.sleep(.15)
        hwnd=_window()
        if not hwnd:continue
        try:
            hits=_rows(hwnd,cancelled,end,title,artist)
            hit,problem=choose(title,artist,hits)
            if hit:return (hwnd,hit),""
            if hits and time.monotonic()>end-5.0:
                break
        except (COMError,OSError,LookupError,RuntimeError,AttributeError):
            continue  # Chromium replaced the accessibility subtree during navigation.
    return None,problem or "error: Spotify results unavailable. No playback requested."


class Media:
    def __init__(self):
        self.manager=None

    async def session(self):
        if self.manager is None:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
            self.manager=await Manager.request_async()
        # Never target the current session by default. It might be a browser or another player.
        sessions=[s for s in self.manager.get_sessions() if s.source_app_user_model_id.lower() in SP_IDS]
        return sessions[0] if len(sessions)==1 else None

    async def current(self):
        session=await self.session()
        if session is None:return None
        p=await session.try_get_media_properties_async()
        if p is None:return None
        return Track(p.title,p.artist,playing=session.get_playback_info().playback_status.name=="PLAYING")

    async def control(self,action,cancelled):
        s=await self.session()
        if not s:return "error: no unique Spotify media session. Open Spotify first."
        old=await self.current()
        if not old:return "error: Spotify metadata unavailable."
        if action=="status":
            return f"Spotify: {old.title[:100]} — {old.artist[:100]} ({'playing' if old.playing else 'paused'})"
        if action in ("resume","pause") and old.playing==(action=="resume"):
            return "done: Spotify already "+("playing" if old.playing else "paused")+". No action."
        method={"resume":s.try_play_async,"pause":s.try_pause_async,"next":s.try_skip_next_async,
                "previous":s.try_skip_previous_async}[action]
        if cancelled():return "cancelled"
        if not await method():return "error: Spotify declined the command. Do not retry."
        for _ in range(12):
            if cancelled():return "cancelled"
            await asyncio.sleep(.14)
            new=await self.current()
            if not new:continue
            if (new.playing==(action=="resume") if action in ("pause","resume") else not same(old,new)):
                return "done: Spotify "+action+" verified."
        return "warning: Spotify accepted the command. Could not verify its result. Do not repeat."


def _invoke(hwnd,track,cancelled):
    import uiautomation as auto
    if not track.button or cancelled() or win32.process_name(hwnd)!="spotify.exe":return False
    # Re-read the same row immediately before Invoke. A new search may have recycled it.
    fresh=_row(track.row)
    if not fresh or not same(track,fresh) or not fresh.button:return False
    if fresh.button.ProcessId!=auto.ControlFromHandle(hwnd).ProcessId:return False
    inv=fresh.button.GetPattern(auto.PatternId.InvokePattern)
    if not inv or cancelled() or not PLAY.match(fresh.button.Name.strip()):return False
    inv.Invoke()
    return True


def execute(action,title="",artist="",cancelled=lambda:False,*,media=None,lookup=search,invoke=_invoke):
    """Run on a COM-initialized worker. No blind keyboard input and no play/pause toggles."""
    if action not in ("search","play","pause","resume","previous","next","status"):
        return "error: unknown Spotify command"
    title,artist=title.strip(),artist.strip()
    if action in ("search","play") and (not words(title) or len(title)+len(artist)>225 or
                                       any(ord(c)<32 for c in title+artist)):
        return "error: missing or invalid track title"
    media=media or Media()
    if cancelled():return "cancelled"
    with asyncio.Runner() as loop:
        async def bounded(coro,seconds):
            async with asyncio.timeout(seconds):
                return await coro
        def read():
            return loop.run(bounded(media.current(),1.7))
        if action not in ("search","play"):
            return loop.run(bounded(media.control(action,cancelled),5))
        if action=="play" and artist:
            current=read()
            if current and current.playing and same(Track(title,artist),current):
                return "done: requested track is already playing. No action."
        pair,problem=lookup(title,artist,cancelled)
        if cancelled():return "cancelled"
        if not pair:return problem
        hwnd,track=pair
        label=f"{track.title[:110]} — {track.artist[:110]}"
        if action=="search":return "done: Spotify search verified "+label+". Playback unchanged."
        current=read()
        if not current or not same(track,current) or not current.playing:
            if not invoke(hwnd,track,cancelled):
                return "error: the Spotify result changed or has no Play control. Nothing pressed."
            for _ in range(20):
                if cancelled():return "cancelled: playback already requested"
                time.sleep(.16)
                current=read()
                if current and current.playing and same(track,current):break
            else:
                return "warning: playback requested once but the expected title and artist were not confirmed. Stop here."
        return "done: Spotify is playing "+label+". Verified. Do not press Play or Pause again."
