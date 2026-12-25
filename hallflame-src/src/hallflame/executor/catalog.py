"""Windows shell registrations and game manifests. Never evaluate command lines."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import winreg
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz, process

from hallflame.executor.names import latin, layout, numbered, sound, spoken, words

log = logging.getLogger(__name__)

# Pronunciations only. Each alias must resolve to a real, installed catalogue entry.
_PRONOUNCE = {
    "steam": "стим|стимм|стим клиент|стим клиент виндовс",
    "spotify": "спотифай|спотифаи|споти фай|спотифи|спатифай|споти|спотефай",
    "blender": "блендер|блэндер|блендэр|блэндер 3д|blender 3d",
    "unity": "юнити|ю нити|юнити эдитор|unity editor|юнети",
    "unity hub": "юнити хаб|юнити хабб|ю нити хаб|юнети хаб",
    "firefox": "фаерфокс|файрфокс|файерфокс|файр фокс|мазила|мозилла|мозила фаерфокс|mozilla firefox",
    "google chrome": "хром|гугл хром|chrome|гугл кром",
    "microsoft edge": "эдж|edge|майкрософт эдж",
    "яндекс": "yandex|яндекс браузер|yandex browser|яндекс браузэр",
    "telegram": "телеграм|телеграмм|телега|telegram desktop",
    "discord": "дискорд|дис корд",
    "visual studio code": "вс код|висуал студио код|ви эс код|vs code|vscode",
    "epic games launcher": "эпик геймс|эпик геймс лаунчер|epic games",
    "counter strike 2": "контр страйк 2|каунтер страйк 2|кс 2|кс го|кс два|cs 2|cs go|ка эс 2|си эс ту|кс ту",
    "dota 2": "дота 2|дота|дотка|дота ту",
    "grand theft auto v": "гта 5|gta 5|гта файв|джи ти эй 5",
    "grand theft auto v enhanced": "гта 5 энхансед|gta 5 enhanced|гта 5 улучшенная",
    "grand theft auto v legacy": "гта 5 легаси|gta 5 legacy",
    "red dead redemption 2": "рдр 2|rdr 2|ред дед редемпшн 2",
    "minecraft launcher": "майнкрафт|майнкрафт лаунчер|minecraft",
    "euro truck simulator 2":"евро трак симулятор 2|евротрак 2|етс 2|ets 2",
    "detroit become human":"детройт|детроит|detroit|детройт биком хьюман",
    "max payne 2 the fall of max payne":"макс пейн 2|макс пэйн 2|max payne 2",
    "riders republic":"райдерс репаблик|райдерс републик",
    "assassin s creed unity":"ассасинс крид юнити|ассасин крид юнити|ассасин юнити|assassins creed unity",
    "the elder scrolls v skyrim special edition":"скайрим|skyrim|скайрим специальное издание",
    "heroes of might magic iii hd edition":"герои 3|герои меча и магии 3|heroes 3",
    "sid meier s civilization v":"цивилизация 5|цивилизация пять|civilization 5|civ 5",
    "city car driving":"сити кар драйвинг",
    "half life alyx":"халф лайф аликс|халф лайф алекс",
    "factorio":"факторио", "fpv kamikaze drone":"фпв камикадзе дрон|фпв дрон",
    "vinyl desktop":"винил десктоп",
    "rocket league": "рокет лига|рокет лиг",
    "wallpaper engine": "волпейпер энджин|волпейпер|валпейпер энжин",
    "roblox player": "роблокс|roblox",
    "obs studio": "обс|о би эс|обс студио|obs",
    "adobe photoshop": "фотошоп|photoshop|адоб фотошоп",
    "notepad": "блокнот", "calculator":"калькулятор|calc", "paint":"пейнт|пэйнт",
    "file explorer":"проводник|explorer", "settings":"параметры|настройки|настройки виндовс",
}
_BUILTIN = {
    "notepad":"notepad.exe", "calculator":"calc.exe", "paint":"mspaint.exe",
    "file explorer":"explorer.exe", "settings":"ms-settings:",
}
_CANON = {words(alias):name for name,aliases in _PRONOUNCE.items()
          for alias in aliases.split("|") if alias in ("блокнот","калькулятор","проводник","параметры",
                                                        "mozilla firefox","telegram desktop","яндекс браузер",
                                                        "yandex browser","unity editor")}
_SKIP = re.compile(r"\b(?:unins\w*|install(?:er)?|setup|support|repair|remove|release notes|help|"
                   r"documentation|readme|report a problem|bug reporter|dedicated server|"
                   r"redistributables|удален\w*|удалить|деинстал\w*|установщик|справка)\b",re.I)
_DANGEROUS = re.compile(r"(?i)\b(?:cmd|powershell\w*|pwsh|python\w*|terminal|regedit|cscript|wscript|"
                        r"windowsterminal|bash|wsl|rundll32|mshta|msiexec|терминал|командная строка)\b")
_GAME = re.compile(r"steam://(?:run|rungameid)/(\d{1,12})/?$",re.I)
# Only an Epic launch action, no arbitrary protocol, path or extra parameters.
_EPIC_GAME = re.compile(r"com\.epicgames\.launcher://apps/([A-Za-z0-9._:-]{1,200})\?action=launch(?:&silent=true)?$", re.I)


def game_shortcut(line: str) -> str | None:
    key, equal, value = line.partition("=")
    if equal != "=" or key.strip().casefold() != "url":
        return None
    value = value.strip()
    if game := _GAME.fullmatch(value):
        return "steam://rungameid/" + game[1]
    if _EPIC_GAME.fullmatch(value):
        return value
    return None


def game_shortcut_targets(path: Path):
    try:
        if path.stat().st_size > 32768:
            return
        raw = path.read_bytes()
        if len(raw) > 32768:
            return
        text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        for line in text.splitlines():
            if target := game_shortcut(line):
                yield target
    except (OSError, UnicodeError):
        return


_AUMID = re.compile(r"^[A-Za-z0-9._-]+![A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class App:
    name: str
    target: str
    proc: str = ""
    priority: int = 0


@dataclass(frozen=True)
class Match:
    app: App | None = None
    alternatives: tuple[str,...] = ()


def key(s: str) -> str:
    s = re.sub(r"(?i)\.(?:exe|lnk)$","",s.strip())
    s = re.sub(r"(?i)\s*\((?:x64|x86|64.bit|32.bit|x64 [a-z-]+)\)\s*$","",s)
    s = words(s.replace("™","").replace("®",""))
    return _CANON.get(s,s)


def _forms(name: str):
    yield name
    for alias in _PRONOUNCE.get(name,"").split("|"):
        if alias:
            yield alias
    if len(name.split())>=3:
        yield "".join(t if t.isdigit() else t[0] for t in numbered(name).split())
    # One unqualified name can point to several installed versions. Leave ties to the user.
    version=re.sub(r"\s+(?:20\d\d|[1-9]\d? \d+(?: \d+)?)$","",name)
    if version != name:
        yield version
        yield from filter(None,_PRONOUNCE.get(version,"").split("|"))


def _safe(app: App) -> bool:
    return bool(key(app.name)) and not _SKIP.search(app.name) and not _DANGEROUS.search(
        " ".join((app.name,app.proc,Path(app.target).stem)))


class Index:
    def __init__(self, apps):
        by_name={}
        for app in apps:
            if not _safe(app):
                continue
            name=key(app.name)
            old=by_name.get(name)
            if old is None or app.priority>old.priority:
                by_name[name]=App(app.name,app.target,app.proc or (old.proc if old else ""),app.priority)
            elif not old.proc and app.proc:
                by_name[name]=App(old.name,old.target,app.proc,old.priority)
        self.names=by_name
        self.exact={}
        self.fuzzy={}
        for name,app in by_name.items():
            for alias in _forms(name):
                for candidate in {words(alias),numbered(alias)}:
                    plain=candidate.replace(" ","")
                    if not plain:continue
                    self.exact.setdefault(plain,set()).add(name)
                    for variant in (latin(candidate),sound(candidate)):
                        if len(variant)>=4:
                            self.fuzzy.setdefault(variant,set()).add(name)
        self.choices=tuple(self.fuzzy)
        self.pronounced={}
        for name in self.names:
            if name.isascii() and len(name)>=5:
                self.pronounced.setdefault(spoken(numbered(name)),set()).add(name)

    def choose(self, matches) -> Match:
        hits=[self.names[n] for n in sorted(matches)]
        if len(hits)==1:
            return Match(hits[0])
        return Match(alternatives=tuple(a.name[:68] for a in hits[:4]))

    @lru_cache(maxsize=256)
    def lookup(self, query: str) -> Match:
        name=key(query)
        if not name or len(name)>100 or _SKIP.search(name) or _DANGEROUS.search(name):
            return Match()
        if name in self.names:
            return Match(self.names[name])
        for alias in (name,numbered(name),layout(name)):
            hits=self.exact.get(alias.replace(" ",""))
            if hits:
                return self.choose(hits)
        if re.search("[а-я]",name) and len(name)>=5:
            hits=self.pronounced.get(spoken(numbered(name)))
            if hits:
                return self.choose(hits)
        # Compare whole names. Do not truncate suffixes like Hub, Studio, 2 or Legacy.
        scores={}
        q=numbered(name)
        numbers=re.findall(r"\d+",q)
        for variant in {latin(q),sound(q)}:
            if len(variant)<4:continue
            for candidate,score,_ in process.extract(variant,self.choices,scorer=fuzz.ratio,
                                                       limit=12,score_cutoff=78):
                if numbers!=re.findall(r"\d+",candidate):continue
                if min(len(variant),len(candidate))<5 and score<88:continue
                if score<81 or abs(len(variant)-len(candidate))>max(1,len(variant)//5):continue
                for item in self.fuzzy[candidate]:
                    scores[item]=max(scores.get(item,0),score)
        if scores:
            best=max(scores.values())
            margin=5
            return self.choose(n for n,v in scores.items() if v>=best-margin)
        return Match()


def _reg(root, branch, name=""):
    try:
        with winreg.OpenKey(root,branch) as k:
            return str(winreg.QueryValueEx(k,name)[0])
    except OSError:
        return ""


def _exe(path: str) -> str:
    path=os.path.expandvars(path.strip().strip('"'))
    if path.lower().endswith(".exe") and re.match(r"^[a-zA-Z]:[\\/]",path) and Path(path).is_file():
        return path
    return ""


def _registered():
    for root in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for sub in ("SOFTWARE",r"SOFTWARE\WOW6432Node"):
            for branch in ("App Paths","Uninstall"):
                base=rf"{sub}\Microsoft\Windows\CurrentVersion\{branch}"
                try:
                    with winreg.OpenKey(root,base) as k:
                        items=[winreg.EnumKey(k,i) for i in range(winreg.QueryInfoKey(k)[0])]
                except OSError:
                    continue
                for item in items:
                    full=base+"\\"+item
                    if branch=="App Paths":
                        name=Path(item).stem
                        path=_exe(_reg(root,full))
                    else:
                        name=_reg(root,full,"DisplayName")
                        path=_exe(re.sub(r",\s*-?\d+$","",_reg(root,full,"DisplayIcon")))
                    if name and path and not _SKIP.search(Path(path).stem):
                        yield App(name,path,Path(path).name.lower(),25 if branch=="App Paths" else 15)


def _steam():
    root=_reg(winreg.HKEY_CURRENT_USER,r"Software\Valve\Steam","SteamPath")
    if not root:return
    libs={Path(root)}
    try:
        cfg=(Path(root)/"steamapps/libraryfolders.vdf").read_text(encoding="utf-8-sig")
        libs.update(Path(s.replace("\\\\","\\")) for s in re.findall(r'"path"\s+"([A-Za-z]:[^"]+)"',cfg))
    except OSError:pass
    for folder in libs:
        for m in (folder/"steamapps").glob("appmanifest_*.acf"):
            try:
                d=dict(re.findall(r'"(appid|name|installdir|StateFlags)"\s+"([^"]+)"',m.read_text(encoding="utf-8-sig")))
                if not d["appid"].isdigit() or int(d["StateFlags"]) & 4 == 0:continue
                if not (m.parent/"common"/d["installdir"]).is_dir():continue
                yield App(d["name"],"steam://rungameid/"+d["appid"],"",45)
            except (OSError,ValueError,KeyError):continue


def _epic():
    folder=Path(os.environ["ProgramData"])/"Epic/EpicGamesLauncher/Data/Manifests"
    for m in folder.glob("*.item"):
        try:
            d=json.loads(m.read_text(encoding="utf-8-sig"))
            ident=d["AppName"]
            if d.get("bIsIncompleteInstall") or not re.fullmatch(r"[\w.-]+",ident):continue
            path=_exe(str(Path(d["InstallLocation"])/d["LaunchExecutable"]))
            if path:
                yield App(d["DisplayName"],"com.epicgames.launcher://apps/"+ident+"?action=launch&silent=true",
                          Path(path).name.lower(),44)
        except (OSError,ValueError,KeyError,TypeError):continue


def _shortcut_info(shell, item):
    try:
        # Open an existing shortcut read-only. Never execute its Arguments through a shell.
        shortcut=shell.CreateShortcut(str(item))
        target=shortcut.TargetPath
        if not isinstance(target,str) or not re.match(r"^[A-Za-z]:[\\/]",target):return None
        if not target.lower().endswith(".exe") or _DANGEROUS.search(Path(target).stem):return None
        if _SKIP.search(Path(target).stem) or not os.path.isfile(target):return None
        if Path(target).name.lower() in {"explorer.exe","regsvr32.exe","conhost.exe","schtasks.exe",
                                         "powershell_ise.exe","msiexec.exe","cmd.exe","wt.exe",
                                         "wsl.exe","mshta.exe","rundll32.exe","node.exe","pwsh.exe"}:
            return None
        return target
    except Exception:
        return None


def _shortcuts():
    from comtypes.client import CreateObject
    shell=CreateObject("WScript.Shell",dynamic=True)
    roots=[Path(os.environ[k])/"Microsoft/Windows/Start Menu/Programs" for k in ("APPDATA","ProgramData")]
    roots+=[Path(os.environ[k])/"Desktop" for k in ("USERPROFILE","PUBLIC")]
    for i,base in enumerate(roots):
        for item in (base.rglob("*") if i<2 else base.glob("*")):
            if item.suffix.lower()==".lnk":
                target=_shortcut_info(shell,item)
                if target:
                    yield App(item.stem,str(item),Path(target).name.lower(),40-i)
            elif item.suffix.lower()==".url":
                for target in game_shortcut_targets(item):
                    yield App(item.stem,target,"",42)


def _shell_apps():
    # Fixed script, no user text in the command. No Start menu process per lookup.
    script=("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    ps=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        out=subprocess.run([str(ps),"-NoLogo","-NoProfile","-NonInteractive","-Command",script],
                           capture_output=True,timeout=12,creationflags=subprocess.CREATE_NO_WINDOW,check=True)
        for item in json.loads(out.stdout.decode("utf-8-sig")):
            ident=item["AppID"]
            if _AUMID.fullmatch(ident):
                yield App(item["Name"],"shell:AppsFolder\\"+ident,"",41)
            elif (p:=_exe(ident)):
                yield App(item["Name"],p,Path(p).name.lower(),39)
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        log.warning("Windows apps partial: %s",type(exc).__name__)


_lock=threading.Lock()
_index=None
_last_refresh=0.


def refresh():
    import comtypes
    comtypes.CoInitialize()
    try:
        return _build_index()
    finally:
        comtypes.CoUninitialize()


def _build_index():
    global _index,_last_refresh
    with _lock:
        t=time.monotonic()
        apps=[App(n,p,"",30) for n,p in _BUILTIN.items()]
        for source in (_shortcuts,_steam,_epic,_registered,_shell_apps):
            try: apps.extend(source())
            except (OSError,ValueError,KeyError,ImportError) as e:
                log.warning("Catalogue source skipped: %s",type(e).__name__)
            if source==_shortcuts and _index is None:
                _index=Index(apps)
        _index=Index(apps)
        _last_refresh=time.monotonic()
        log.info("App index ready: %d names in %.2fs",len(_index.names),_last_refresh-t)
        return _index


def warm():
    if not _lock.locked() and (_index is None or time.monotonic()-_last_refresh>900):
        threading.Thread(target=refresh,daemon=True,name="app-index").start()


def resolve(name: str) -> Match:
    if _index is None:
        if _lock.locked():
            with _lock:pass
        else:refresh()
    result=_index.lookup(name)
    if not result.app and time.monotonic()-_last_refresh>180:
        warm()
    return result
