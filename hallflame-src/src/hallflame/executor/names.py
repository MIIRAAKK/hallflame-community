"""Small local Unicode / speech normalizer shared by the app index and media search."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path
import sqlite3
from contextlib import closing

from anyascii import anyascii
from rapidfuzz import fuzz

_LAYOUT = str.maketrans("йцукенгшщзхъфывапролджэячсмитьбю", "qwertyuiop[]asdfghjkl;'zxcvbnm,.")
_DIGITS = {"two":"2", "three":"3", "four":"4", "five":"5", "six":"6", "два":"2","три":"3",
           "четыре":"4","пять":"5","шесть":"6", "ii":"2", "iii":"3", "iv":"4", "v":"5", "vi":"6"}


@lru_cache(maxsize=2048)
def words(text: str) -> str:
    s = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", s))


@lru_cache(maxsize=2048)
def latin(text: str) -> str:
    return words(anyascii(words(text))).replace(" ", "")


def layout(text: str) -> str:
    return words(text.casefold().translate(_LAYOUT))


def numbered(text: str) -> str:
    return " ".join(_DIGITS.get(t, t) for t in words(text).split())


@lru_cache(maxsize=2048)
def sound(text: str) -> str:
    s = latin(text)
    for a, b in (("ph","f"), ("shch","sh"), ("sch","sh"), ("shh","sh"), ("ck","k"),
                 ("ch","c"), ("x","ks"), ("qu","kv"), ("w","v"), ("th","t"), ("igh","ai"),
                 ("ee","i"), ("oo","u"), ("ou","au"), ("ey","i"), ("ay","ei"), ("y","i")):
        s = s.replace(a,b)
    return re.sub(r"(.)\1+", r"\1", s)


_CYR = str.maketrans({"й":"i","э":"e","ж":"zh","х":"h","ц":"ts","ч":"ch","ш":"sh","щ":"sh",
                      "ы":"i","ю":"iu","я":"ia","ь":"","ъ":""})
_LEX=Path(__file__).with_name("pronunciation.sqlite3").as_uri()+"?mode=ro&immutable=1"


@lru_cache(maxsize=1024)
def spoken(text):
    """Approximate English pronunciation only when comparing with a spoken Cyrillic name."""
    tokens=words(text).split()[:24]
    try:
        if any(t.isascii() and t.isalpha() for t in tokens):
            with closing(sqlite3.connect(_LEX,uri=True)) as db:
                for i,t in enumerate(tokens):
                    if t.isascii() and t.isalpha():
                        row=db.execute("select code from lex where word=?",(t,)).fetchone()
                        if row:tokens[i]=row[0]
    except sqlite3.Error:
        pass
    out=[]
    for token in tokens:
        s=latin(token.translate(_CYR))
        s=re.sub(r"^u([aei])",r"v\1",s)
        s=re.sub(r"([a-z])\1+",r"\1",s)
        out.append(s.replace("ou","o").replace("av","of") if s=="av" else s.replace("ou","o"))
    return "".join(out)


def similarity(a: str, b: str) -> float:
    x, y = words(a), words(b)
    if not x or not y:
        return 0
    if x == y:
        return 100
    if x.replace(" ", "") == y.replace(" ", ""):
        return 99
    if re.findall(r"\d+", x) != re.findall(r"\d+", y):
        return 0
    ax, by = latin(x), latin(y)
    if ax and ax == by:
        return 98
    if min(len(ax),len(by)) < 4:
        return 0
    best=max(fuzz.ratio(x,y), fuzz.ratio(ax,by)*0.97, fuzz.ratio(sound(x), sound(y))*0.93)
    if best<93 and bool(re.search("[а-я]",x))!=bool(re.search("[а-я]",y)):
        phonetic=spoken(x),spoken(y)
        if all(phonetic):
            best=max(best,fuzz.ratio(*phonetic)*0.97)
    return best
