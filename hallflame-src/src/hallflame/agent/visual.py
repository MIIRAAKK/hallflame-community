"""Read-only guide shortcuts. Match a visible control, never a remembered position."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
from functools import lru_cache

log = logging.getLogger(__name__)

_REQUEST = re.compile(
    r"^(?:(?:пожалуйста|можешь|подскажи|объясни|скажи|слушай|а|ну)[,\s]+)*"
    r"(?:(?:покажи|укажи|подсвети|выдели указателем|проведи меня|научи меня|научи)"
    r"(?: мне)?(?:[, ]+|$)|где (?:мне |тут |здесь )?(?:нажать|кликнуть|искать|найти|находится|кнопка|меню|вкладка|пункт|иконка|значок)\b"
    r"|(?:на что|куда|что) (?:мне )?(?:нажать|нажимать|кликнуть|нажимаю|жать|ткнуть)\b"
    r"|как (?:мне )?(?:(?:в|на) .{1,40} )?(?:включить|создать|настроить|открыть|добавить|найти|выбрать|поменять|отключить|перейти|изменить|сделать на экране|переключить|убрать|сохранить|экспортировать|импортировать)\b"
    r"|(?:как|где) (?:мне )?(?:(?:в|на) )?(?:blender|блендер\w*|spotify|спотифай|windows|этой программе|этом окне|этом меню)\b"
    r"|(?:как|где) .{1,80}\b(?:в (?:blender|блендере|spotify|спотифай|windows|этом окне)|на экране)\b"
    r"|(?:show me (?:how|where)|where (?:do i click|is the button)|guide me)\b)", re.I)
_VERBAL = re.compile(
    r"\b(?:не (?:показывай|подсвечивай)|без (?:подсказок|указателя|подсветки|экрана)|"
    r"(?:только|просто) (?:скажи|объясни|словами|голосом)|расскажи словами|не (?:трогай экран|ставь указатель)|"
    r"что (?:на экране|ты видишь)|мои (?:команды|способы)|память|список (?:команд|способов))\b", re.I)
_UI = re.compile(r"\b(?:где|куда|наж\w+|клик\w+|как|экран\w*|кнопк\w*|меню|пункт\w*|панел\w*|вкладк\w*|"
                 r"указател\w*|пошагово|шаг за шагом|знач\w+|иконк\w*|интерфейс\w*|подсказ\w*)\b", re.I)
_SIMPLE = re.compile(
    r"(?:(?:покажи|подсвети|укажи|найди)(?: мне)?[ ,]+)?(?:где (?:здесь |тут |находится )?)?"
    r"(?P<kind>кнопк[ау]|меню|вкладк[ау]|значок|иконк[ау]|пункт(?: меню)?|панель|поле) "
    r"[«\"“]?([\w+ -]{1,42})[»\"”]?", re.I)
_CHAIN = re.compile(r"\b(?:и|затем|далее|потом|если|когда|после|чтобы|почему|сначала|не|без|and|then)\b", re.I)


def requested(words: str) -> bool:
    """A UI question cannot silently turn into a desktop action or a verbal tutorial."""
    text = words.strip(" \n.!?…")
    if _VERBAL.search(text) or not _REQUEST.match(text):
        return False
    if re.match(r"^(?:покажи|укажи)(?: мне)?\b", text, re.I):
        return bool(_UI.search(text) or _SIMPLE.fullmatch(text))
    return True


def _simple(text: str):
    text = text.strip(" .!?…")
    if not _CHAIN.search(text) and not _VERBAL.search(text):
        return _SIMPLE.fullmatch(text)


def lookup_only(text: str) -> bool:
    return bool(requested(text) and _simple(text))


def _blender_path(words: str):
    # Only small, unambiguous navigation requests. Extra goals, conditions and
    # subpanels require a planner. Labels are verified on the live canvas below.
    text = words.casefold().strip(" .!?…")
    text = re.sub(r"[.!?]\s*дождись,? пока я сам(?:а)? нажму$|[.!?]\s*включи режим подсказок$", "", text)
    if _CHAIN.search(text) or _VERBAL.search(text):
        return None
    rest = re.sub(r"\b(?:покажи|показывай|мне|пожалуйста|как|где|открыть|найти|зайти|перейти|"
                  r"пошагово|шаг за шагом|указателем|в|на|через|меню|пункт|программы|"
                  r"blender|блендер[ае]?|edit|правка|правку|эдит)\b", " ", text)
    if " ".join(rest.strip(" ,").split()) in {"настройки", "настройках", "preferences", "параметры"}:
        return ("Edit", "Preferences")
    return None


@lru_cache(maxsize=2)
def _engine(lang):
    from winrt.windows.media.ocr import OcrEngine

    language = next((item for item in OcrEngine.available_recognizer_languages
                     if item.language_tag.split("-")[0] == lang), None)
    return OcrEngine.try_create_from_language(language) if language else None


def _read(jpeg: bytes, lang: str):
    """Run on a worker. PyWinRT and the OS language pack are optional."""
    from PIL import Image
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import Buffer

    engine = _engine(lang)
    if not engine:
        return []
    with Image.open(io.BytesIO(jpeg)) as image:
        gray = image.convert("L")
    data = gray.tobytes()
    buf = Buffer(len(data))
    buf.length = len(data)
    memoryview(buf)[:] = data
    bitmap = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.GRAY8, *gray.size)

    async def read():
        result = await engine.recognize_async(bitmap)
        items = []
        for line in result.lines:
            for word in line.words:
                r = word.bounding_rect
                items.append((word.text.strip(" .…:").casefold(),
                              round((r.x + r.width / 2) * 1000 / gray.width),
                              round((r.y + r.height / 2) * 1000 / gray.height)))
        return items
    try:
        return asyncio.run(read())
    finally:
        bitmap.close()


def _unique(items, text):
    hits = [(x, y) for name, x, y in items if name == text.casefold()]
    return hits[0] if len(hits) == 1 else None


def _blender_menu(items):
    edit = _unique(items, "Edit")
    pref = _unique(items, "Preferences")
    # Hovering or selecting Edit may hide the word under the cursor. Match
    # the dropdown itself by three distinct, vertically ordered labels.
    if pref:
        px, py = pref
        upper = [y for n,x,y in items if n in {"undo", "history"} and abs(x-px)<100 and y<py]
        lower = [y for n,x,y in items if n in {"rename", "lock", "modes"} and abs(x-px)<100 and y<py]
        if upper and lower and min(upper) < max(lower) and px < 400:
            return "Preferences", pref
    if not edit:
        return None
    # Verify the neighbouring menu bar and an open Edit dropdown. A stray
    # word in a viewport or an obscured menu is not enough.
    ex, ey = edit
    if not (ey < 160 and any(n == "file" and x < ex and abs(y-ey) < 14 for n,x,y in items)
            and any(n in {"render","window","help"} and x > ex and abs(y-ey) < 14 for n,x,y in items)):
        return None
    if pref and pref[1] > ey and abs(pref[0] - ex) < 215:
        if any(n in {"undo","history","rename","lock","modes","search","repeat"}
               and abs(x-pref[0]) < 160 and ey < y < pref[1] for n,x,y in items):
            return "Preferences", pref
        return None
    if any(n in {"undo","history","rename","repeat"} and abs(x-ex)<200 and y>ey for n,x,y in items):
        return None
    return "Edit", edit


async def locate(words, snap, jpeg):
    """Returns a validated drawing only. No desktop automation and no fuzzy matches."""
    if not snap or not snap.hwnd or not jpeg:
        return None
    from hallflame.executor import win32
    blender = win32.process_name(snap.hwnd) == "blender.exe"
    path = _blender_path(words) if blender else None
    simple = _simple(words)
    if not (path or simple):
        return None
    target = simple[2].strip() if simple else ""
    kind = simple["kind"].casefold() if simple else ""
    kind = {"кнопку":"кнопка", "вкладку":"вкладка", "иконку":"иконка"}.get(kind, kind)
    if target:
        hits = [e for e in snap.elements.values()
                if e.name.strip(" .…").casefold() == target.casefold() and "disabled" not in e.states
                and e.kind in {"ButtonControl","TabItemControl","MenuItemControl","EditControl","HyperlinkControl"}]
        if len(hits) == 1:
            return "highlight", {"element_id": hits[0].id, "label": f"Вот {kind} «{target}»."}
        if hits or not blender or not re.fullmatch(r"[a-zA-Zа-яА-ЯёЁ]{3,24}", target):
            return None
    t = time.perf_counter()
    try:
        items = await asyncio.wait_for(asyncio.to_thread(
            _read, jpeg, "ru" if re.search("[а-яё]", target, re.I) else "en"), .65)
    except Exception as exc:
        log.info("Local OCR unavailable (%s)", type(exc).__name__)
        return None
    log.info("Guide OCR ms=%d", (time.perf_counter()-t)*1000)
    if path:
        found = _blender_menu(items)
        if not found:
            return None
        name, pos = found
        label = ("Нажми " if re.search(r"[а-яё]", words, re.I) else "Click ") + name
    else:
        pos = _unique(items, target)
        label = f"Вот {kind} «{target}»."
    if pos:
        return "point_at", {"x": pos[0], "y": pos[1], "label": label}
    return None
