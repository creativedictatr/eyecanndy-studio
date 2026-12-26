"""Multi-format motion planner for Eyecanndy Studio (12 presets, safe zones, face avoidance)."""

from __future__ import annotations

import bisect
import calendar as _cal
import copy
import functools
import itertools
import math
import re
import statistics
import unicodedata
from collections.abc import Callable, Container, Iterator
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageFont

from eyecanndy import core
from eyecanndy.errors import UserError

# room(t_in, t_out): left, top, right and bottom of what stays inside the safe area while the camera moves.
Room = Callable[[float, float], tuple[float, float, float, float]]

_STOP_WORDS = (
    "a an the and or but if so to of in on at for from by with as is are was were be been am i you he "
    "she it we they me him her us them my your his its our their this that these those there here "
    "what which who do does did have has had not no yes just very really can will would should could "
    "get got go going all any some more most many much one up out about into over then than also too "
    "hi hey oh okay you're it's i'm we're they're don't can't won't "
)
_STOP_WORDS_TR = (
    "bir bu şu ve veya ile ama fakat için gibi çok daha kadar mi mı mu mü de da ki ne ya hem sen biz siz "
    "bana beni sana seni size sizi bize bizi onu ona bunu buna şey evet hayır olarak olan eğer çünkü diye "
    "ise yani işte hadi şimdi sonra"
)
STOP = frozenset(_STOP_WORDS.split()) | frozenset(_STOP_WORDS_TR.split())
STOP |= frozenset(map(core.fold_key, STOP))
PALETTE = [
    ["#9be3ff", "#2f6bff"],
    ["#ffc07a", "#ff4f6d"],
    ["#c8ff9a", "#1fb866"],
    ["#f3b7ff", "#8a3dff"],
]
ZOOM_KW = 1.06
OVERSCAN = 1.03
CORNER_SIDE, CORNER_TOP, CORNER_KEEP = 0.2, 0.1, 10

FORMATS: dict[str, dict] = {
    "fast": {"words_max": 2, "keyword_gap_s": 2.0, "zoom": 1.08, "zoom_in_s": 0.12, "behind_head": True, "punch": 1.15},
    "story": {"words_max": 3, "keyword_gap_s": 2.5, "zoom": ZOOM_KW, "zoom_in_s": 0.25, "behind_head": True, "punch": 1.1},
    "tutorial": {"words_max": 3, "keyword_gap_s": 3.5, "zoom": 1.04, "zoom_in_s": 0.6, "behind_head": True, "punch": 1.06},
    "news": {"words_max": 3, "keyword_gap_s": 99.0, "zoom": 1.0, "zoom_in_s": 0.25, "behind_head": False, "punch": 1.08},
    "kinetic": {
        "words_max": 3,
        "keyword_gap_s": 2.5,
        "zoom": 1.05,
        "zoom_in_s": 0.2,
        "behind_head": True,
        "punch": 1.12,
        "style": "kinetic",
        "grade": {"contrast": 1.08, "saturation": 1.15, "warmth": 0.035},
    },
}
FORMATS["glow"] = {**FORMATS["kinetic"], "look": "glow", "transition": "whip", "opening": True}
FORMATS["ring"] = {**FORMATS["glow"], "ring": True}
FORMATS["luxe"] = {**FORMATS["kinetic"], "look": "luxe", "grade": {"contrast": 1.04, "saturation": 1.06, "warmth": 0.02}}
FORMATS["ad_pro"] = {
    **FORMATS["glow"],
    "look": "ad_pro",
    "zoom": 1.07,
    "zoom_in_s": 0.16,
    "transition": "whip",
    "default_size": [1080, 1920],
}
FORMATS["realtor_3d"] = {
    **FORMATS["luxe"],
    "look": "realtor_3d",
    "transition": "wipe",
    "default_size": [1080, 1920],
}
FORMATS["vox_collage"] = {
    **FORMATS["kinetic"],
    "look": "vox_collage",
    "zoom": 1.03,
    "punch": 1.04,
    "default_size": [1080, 1920],
}
FORMATS["podcast_16x9"] = {
    **FORMATS["tutorial"],
    "look": "podcast_16x9",
    "words_max": 4,
    "zoom": 1.03,
    "punch": 1.04,
    "behind_head": False,
    "default_size": [1920, 1080],
}

TRANSITION_MIX = ["flash", "wipe", "spin"]
TRANSITION_S = {"flash": 0.2, "wipe": 0.3, "spin": 0.36}
SKY = {"color": "#2fa8ff", "glow": "rgba(92,200,255,.95)", "glare": True}
SHADE = "rgba(0,0,0,.9)"  # behind letters without a glow of their own, for white walls and white shirts
LUXE_FILLS = [
    {"gradient": ["#f6efff", "#b47cff"]},
    {"color": "#ff5fd2", "glow": "rgba(255,95,210,.85)"},
    {"color": "#63ddd6"},
    {"color": "#ffffff"},
]
LUXE_STRONG = {"gradient": ["#ffffff", "#ff4fc8"], "glow": "rgba(255,90,210,.9)"}
LUXE_NUMBER = {"gradient": ["#f4ecff", "#b98dff"], "glow": "rgba(255,95,210,.75)"}
LUXE_NEG = {"color": "#ececf1"}
NEGATIONS = {"not", "never", "değil", "asla"}
HALO = {"color": "#ff4fd8", "glow": "rgba(255,79,216,.95)"}
HERO_GAP_S = 2.4
HERO_HOLD_S = 1.3
EXIT_S = 0.28
LEAD_OUT_S = 0.12
LEAD_RISE_S = 0.16
LEAD_READ_S = 0.3
LEAD_FLOOR_S = 0.2
LEAD_SOLO_S = 0.6
CARD_S = 0.9  # the shortest time for one card of a turning deck
PILL_PITCH = 83  # a pill and the gap below it
CARD_HALF = (335, 230)
CAL_WIDTH = 440
POP = 1.03  # how far a panel or word swings past its size when it pops in
SLIDE = 16  # how far a text rises while it fades out

FONT_DIR = Path(__file__).resolve().parent / "fonts"
# The type of the page: font file, and letter spacing in em. The first four are the lines of a combo.
TYPE = {
    "black": ("Poppins-Black.ttf", -0.03),
    "sans": ("Poppins-ExtraBold.ttf", -0.01),
    "light": ("Poppins-Light.ttf", 0.02),
    "serif": ("PlayfairDisplay-Italic.ttf", -0.01),
    "word": ("Poppins-Black.ttf", 0.0),
    "caption": ("Poppins-Light.ttf", 0.0),
    "regular": ("Poppins-Regular.ttf", 0.0),
    "plain": ("Poppins-ExtraBold.ttf", 0.0),
}

NICHES = {
    "creator": ["kinetic", "ring", "glow"],
    "realtor": ["realtor_3d", "luxe", "glow"],
    "product": ["ad_pro", "kinetic", "fast"],
    "marketer": ["ad_pro", "vox_collage", "tutorial"],
    "educator": ["vox_collage", "tutorial", "kinetic"],
    "podcaster": ["podcast_16x9", "story", "news"],
}

BIG_WORDS = {
    "not", "never", "no", "nothing", "top", "best", "awesome", "huge", "free", "only", "new",
    "değil", "asla", "hiçbir", "ücretsiz", "bedava", "yeni", "sadece",
}
FILLS = [
    {"color": "#5c1a9f"},
    {"gradient": ["#ffe36b", "#f6a300"]},
    {"gradient": ["#ffd6f0", "#ff6fc3", "#d8459f"], "glow": "rgba(255,255,255,.85)"},
]
RED = {"color": "#e8231f"}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
MONTH_AFTER = {"in", "on", "by", "until", "till", "since", "from", "of", "before", "after", "during", "through", "around"}
MONTH_ALSO_AFTER = {"this", "next", "last", "every", "each", "early", "late", "mid", "the", "our"}

LIST_LEAD = {"have", "has", "had", "with", "include", "includes", "including", "offer", "offers", "featuring", "features", "like"}
LIST_TRIM = {"and", "or", "plus", "a", "an", "the", "even", "also", "then"}
NOT_ITEM = {"i", "you", "we", "they", "he", "she", "if", "i'm", "you're", "we're", "they're", "it's", "that's", "let's", "when", "because", "but", "so", "us", "me", "ours", "mine", "yours"}
INTERJECTIONS = {"yes", "no", "so", "well", "now", "okay", "ok", "yeah", "oh", "hi", "hey", "finally", "first", "also", "plus", "then", "next", "lastly", "honestly"}
PREPS = {"in", "on", "at", "for", "with", "of", "to", "from", "into", "by"}
_DAY = re.compile(r"^(\d{1,2})(st|nd|rd|th)?$")
_TIME = re.compile(r"^(\d{1,2})(:\d{2})?$")
_TIME_GLUED = re.compile(r"^(\d{1,2}(?::\d{2})?)(am|pm)$")

TR_LETTERS = frozenset("çğıöşüÇĞİÖŞÜ")
TR_MARKERS = frozenset({"bir", "ve", "bu", "ile", "ama", "gibi", "daha", "kadar", "var", "yok", "mi", "sizi", "bizi", "beni", "bana", "bunu", "evet", "hayır"})
TR_MONTHS = ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık"]
TR_CASE = {"ta", "te", "da", "de", "tan", "ten", "dan", "den", "ın", "in", "un", "ün", "a", "e", "ya", "ye"}
TR_TRIM = {"ve", "veya", "ya", "da", "de", "hem", "bir", "ayrıca", "hatta", "artı"}
TR_TAIL = {"var", "yok", "mevcut", "olacak", "olacaktır", "olur", "oluyor", "bulunuyor", "bulunur", "bulunmakta", "bulunmaktadır", "sunuyoruz", "sunuyor", "sunulacak", "veriyoruz", "bekliyor"}
TR_NOT_ITEM = {"ben", "sen", "biz", "siz", "beni", "seni", "bizi", "sizi", "bana", "sana", "bize", "size", "bunu", "şunu", "onu", "eğer", "çünkü", "ama", "fakat", "ancak", "yani", "ki", "diye", "bence", "sizce"}
TR_INTERJECTIONS = {"evet", "hayır", "tamam", "peki", "şimdi", "sonra", "ayrıca", "önce", "son", "hadi", "merhaba", "selam", "yani", "işte"}
_TR_CLAUSE = re.compile(r"(yor(um|uz|sun|sunuz|lar)?|s[ae]n[ıi]z|[ae]c[ae]ğ[ıi][mz]|[ae]y[ıi]n([ıi]z)?|[dt][ıiuü][mk])$")
TR_NOUNS = {"yardım", "adım", "takım", "artık", "etik", "estetik", "plastik", "otomatik", "romantik", "akustik", "lojistik", "butik", "antik", "mutfak", "sayın"}
_TR_VERB = re.compile(_TR_CLAUSE.pattern[:-2] + r"|[ae]y[ıi]m|[ae]l[ıi]m)$")
_TR_PAST = re.compile(r"[dt][ıiuü]$")
TR_NOUNS_DI = {"parti", "kredi", "garanti", "çatı", "batı", "kedi", "altı", "yedi", "kutu", "ordu", "örtü", "tatlı"}
TR_POSTPOSITIONS = {"için", "gibi", "kadar", "ile", "diye", "göre", "karşı"}
TR_PLACES = {"caddesi", "bulvarı", "mahallesi", "sokağı", "meydanı", "parkı", "stadı", "stadyumu", "üniversitesi", "köprüsü", "sitesi", "apartmanı", "durağı", "istasyonu"}
_TR_CLOCK = re.compile(r"^(\d{1,2})([:.])(\d{2})$")
_CAPS = r"[\"'“”]?[A-ZÇĞİÖŞÜ]{2,}[\"'“”]?"
TR_COMMON = frozenset({"yeni", "fiyat", "fiyatı", "tl", "lira", "dakika", "metrekare", "daire", "uygun", "bina", "oda", "ev", "evi", "kat", "tapu"})
TR_CALL = {"ara", "arayın", "arayınız", "arayabilirsiniz", "arayabilirsin"}
TR_FOLLOW = {"et", "edin", "ediniz", "etmeyi", "edebilirsiniz"}
TR_SEND = {"at", "atın", "atınız", "atabilirsiniz", "gönder", "gönderin", "gönderebilirsiniz", "yaz", "yazın"}
_TR_NEG_ASK = re.compile(r"(yaz|ara|at|gönder|et|tıkla|bas|gel)(m[ae](y[ıi]n(ız|iz)?|s[ıi]n(lar|ler|ız|iz)?|m[ae]l[ıi].*|z.*)?|m[ıi]yor.*)")


def _clean(w: str) -> str:
    return re.sub(r"[^\w$%'-]", "", w)


def _bare(w: str) -> str:
    return re.sub(r"[.,!?;:]+$", "", w)


def _face(w: str) -> str:
    return re.sub(r"^[\"'“”‘’(\[]+|[\"'“”‘’)\].,!?;:]+$", "", w)


def _fold(w: str) -> str:
    return core.tr_lower(_clean(re.split(r"['’]", w)[0]))


def _key(w: str) -> str:
    return core.fold_key(_clean(w))


def _suffix(w: str) -> str:
    parts = re.split(r"['’]", _bare(w))
    return core.tr_lower(parts[1]) if len(parts) > 1 else ""


def _chest_word(word: dict) -> str:
    return word.get("shown") or _bare(word["w"])


def _said(words: list[dict], ids: list[int]) -> list[str]:
    """Words as a caption shows them: no mark at its end, but a full stop where a sentence ends inside it."""
    marks = [re.search(r"[.!?]$", words[i]["w"]) if i != ids[-1] else None for i in ids]
    return [_chest_word(words[i]) + (m.group() if m else "") for i, m in zip(ids, marks, strict=True)]


def suggest(niche: str) -> list[str]:
    if niche not in NICHES:
        raise UserError(f"unknown niche {niche!r}. Niches: {', '.join(sorted(NICHES))}")
    return list(NICHES[niche])


def is_turkish(words: list[dict]) -> bool:
    if not words:
        return False

    def hit(k: int) -> bool:
        w, f = words[k]["w"], _fold(words[k]["w"])
        prev = words[k - 1]["w"] if k else ""
        return bool(
            TR_LETTERS & set(w)
            or f in TR_MARKERS
            or f in TR_COMMON
            or (len(f) >= 6 and _TR_VERB.search(f))
            or (re.fullmatch(r"\d+\.", prev) and w[:1].islower())
            or (f in ("bin", "milyon") and re.fullmatch(r"\d{1,3}(,\d+)?", prev))
        )

    hits = sum(hit(k) for k in range(len(words)))
    return hits >= (1 if len(words) <= 5 else 2) and hits >= 0.2 * len(words)


def upper(text: str, tr: bool = False) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper() if tr else text.upper()


def _tr_tag(words: list[dict], i: int) -> bool:
    return i + 1 < len(words) and _fold(words[i]["w"]) == "değil" and _fold(words[i + 1]["w"]) in ("mi", "mı", "mi?", "mı?")


def _tr_verb(words: list[dict], i: int) -> bool:
    x = _fold(words[i]["w"])
    return len(x) >= 6 and x not in TR_NOUNS and bool(_TR_VERB.search(x)) and is_turkish(words)


def _sentences(words: list[dict]) -> list[list[int]]:
    out: list[list[int]] = [[]]
    for i, w in enumerate(words):
        out[-1].append(i)
        if re.search(r"[.!?]$", w["w"]):
            out.append([])
    return [s for s in out if s]


def _item(words: list[dict], ids: list[int]) -> dict | None:
    ids = list(ids)
    while ids and _clean(words[ids[0]]["w"]).lower() in LIST_TRIM:
        ids.pop(0)
    if len(ids) > 7:
        return None
    if len(ids) > 4:
        p = next((n for n in range(2, len(ids)) if _clean(words[ids[n]]["w"]).lower() in PREPS), None)
        ids = ids[:p] if p else ids
    low = [_clean(words[i]["w"]).lower() for i in ids]
    if not ids or len(ids) > 5 or any(x in NOT_ITEM for x in low):
        return None
    if len(ids) == 1 and low[0] in INTERJECTIONS:
        return None
    text = " ".join(_chest_word(words[i]) for i in ids)
    return {"text": text[:1].upper() + text[1:], "t": words[ids[0]]["t0"], "i0": ids[0], "i1": ids[-1]}


def _tr_item(words: list[dict], ids: list[int], last: bool) -> dict | None:
    ids = list(ids)
    colon = next((n for n, i in enumerate(ids[:-1]) if words[i]["w"].endswith(":")), None)
    if colon is not None:
        ids = ids[colon + 1 :]
    while ids and _fold(words[ids[0]]["w"]) in TR_TRIM:
        ids.pop(0)
    while last and ids and _fold(words[ids[-1]]["w"]) in TR_TAIL:
        ids.pop()
    low = [_fold(words[i]["w"]) for i in ids]
    clause = any(len(x) >= 6 and x not in TR_NOUNS and _TR_CLAUSE.search(x) for x in low)
    if not ids or len(ids) > 5 or clause or any(x in TR_NOT_ITEM | TR_TAIL | TR_POSTPOSITIONS for x in low):
        return None
    if len(ids) == 1 and (low[0] in TR_INTERJECTIONS or (_TR_PAST.search(low[0]) and low[0] not in TR_NOUNS_DI)):
        return None
    text = " ".join(_chest_word(words[i]) for i in ids)
    return {"text": upper(text[:1], True) + text[1:], "t": words[ids[0]]["t0"], "i0": ids[0], "i1": ids[-1]}


def _tr_counted(words: list[dict], sent: list[int]) -> list[list[int]] | None:
    starts = [n for n, i in enumerate(sent) if re.fullmatch(r"\d{1,3}", words[i]["w"])]
    if len(starts) < 2:
        return None
    return [sent[a:b] for a, b in zip(starts, [*starts[1:], len(sent)], strict=True)]


def _tr_lists(words: list[dict], max_items: int) -> list[dict]:
    found = []
    for sent in _sentences(words):
        segs: list[list[int]] = [[]]
        for i in sent:
            segs[-1].append(i)
            if re.search(r"[,;]$", words[i]["w"]) and i != sent[-1]:
                segs.append([])
        counted = len(segs) == 1 and _tr_counted(words, sent)
        if counted:
            segs = counted
        tail = segs[-1]
        ve = next((n for n in range(len(tail) - 1, 0, -1) if _fold(words[tail[n]]["w"]) in ("ve", "veya")), None)
        closed = _fold(words[tail[-1]]["w"]) in TR_TAIL
        if ve is None and not closed:
            continue
        if ve is not None:
            segs[-1:] = [tail[:ve], tail[ve:]]
        items = [_tr_item(words, seg, seg is segs[-1]) for seg in segs]
        if counted:
            items = [None if it and _TR_PAST.search(_fold(words[it["i1"]]["w"])) else it for it in items]
        best: list[dict] = []
        run: list[dict] = []
        for it in [*items, None]:
            if it is None:
                best, run = (run if len(run) > len(best) else best), []
            else:
                run.append(it)
        if len(best) >= 3:
            best = best[:max_items]
            end = sent[-1] if best[-1] is items[-1] else best[-1]["i1"]
            found.append({"items": best, "i0": best[0]["i0"], "i1": end})
    return found


def spoken_lists(words: list[dict], max_items: int = 5) -> list[dict]:
    if is_turkish(words):
        return _tr_lists(words, max_items)
    found = []
    for sent in _sentences(words):
        segs: list[list[int]] = [[]]
        for i in sent:
            segs[-1].append(i)
            if re.search(r"[,;]$", words[i]["w"]) and i != sent[-1]:
                segs.append([])
        plain = [_item(words, seg) for seg in segs]
        best: list[dict] = []
        for a, seg in enumerate(segs):
            leads = [n for n, i in enumerate(seg[:-1]) if _clean(words[i]["w"]).lower() in LIST_LEAD]
            first = next((it for n in leads if (it := _item(words, seg[n + 1 :]))), None) if leads else plain[a]
            if first is None:
                continue
            run = [first]
            for it in plain[a + 1 :]:
                if it is None:
                    break
                run.append(it)
            if len(run) > len(best):
                best = run
        if len(best) >= 3:
            best = best[:max_items]
            found.append({"items": best, "i0": best[0]["i0"], "i1": best[-1]["i1"]})
    return found


def _time_at(words: list[dict], i: int) -> tuple[str, int] | None:
    if i >= len(words):
        return None
    tok = _bare(words[i]["w"]).lower()
    m = _TIME_GLUED.match(tok.replace(".", ""))
    if m:
        return f"{m.group(1)} {m.group(2).upper()}", i
    if _TIME.match(tok) and i + 1 < len(words):
        ap = _bare(words[i + 1]["w"]).lower().replace(".", "")
        if ap in ("am", "pm"):
            return f"{tok} {ap.upper()}", i + 1
    return None


def _date_at(words: list[dict], i: int) -> tuple[int, int | None] | None:
    """(month, day or None) when word i names a month.

    "May" and "march" are everyday words, and June or August may be a person: they count only with a day, a year or
    a word such as "in" or "on" beside them. "March 10 miles" and "may 5 star" are no dates."""
    name = _clean(words[i]["w"]).lower()
    if name not in MONTHS:
        return None
    after = [_bare(x["w"]).lower() for x in words[i + 1 : i + 3]] if not re.search(r"[.!?;:,]$", words[i]["w"]) else []
    before = _clean(words[i - 1]["w"]).lower() if i and not re.search(r"[.!?;:,]$", words[i - 1]["w"]) else ""
    number = _DAY.match(after[0]) if after else None
    day = int(number.group(1)) if number and 1 <= int(number.group(1)) <= 31 else None
    year = next((True for x in after[: 2 if day else 1] if re.fullmatch(r"(19|20)\d{2}", x)), False)
    if day and not (number.group(2) or year):
        # A bare number is a day when nothing is counted with it: "March 12." or "March 12 at 2 PM", in capitals.
        ends = re.search(r"[.!?;:,]$", words[i + 1]["w"]) or len(after) < 2 or after[1] in {"at", "from", "to", "until", "through", "and", "for", "-", "–"}
        if not (ends and (words[i]["w"][:1].isupper() or name not in ("may", "march"))):
            day = None
    if day or year or before in MONTH_AFTER:
        return MONTHS.index(name) + 1, day
    if name in ("may", "march") or (name in ("april", "june", "august") and before not in MONTH_ALSO_AFTER):
        return None
    return MONTHS.index(name) + 1, None


def _tr_month(w: str) -> str | None:
    root = _fold(w)
    for m in TR_MONTHS:
        if root == m or (root.startswith(m) and root[len(m) :] in TR_CASE):
            return m.capitalize()
    return None


def _tr_time(words: list[dict], i: int, dot_ok: bool, bare_ok: bool) -> tuple[str, str] | None:
    if i >= len(words):
        return None
    root, suf = re.split(r"['’]", _bare(words[i]["w"]))[0], _suffix(words[i]["w"])
    m = _TR_CLOCK.match(root)
    if m and int(m.group(1)) < 24 and int(m.group(3)) < 60:
        if m.group(2) == ":" or dot_ok or suf in TR_CASE:
            return f"{m.group(1)}:{m.group(3)}", suf
        return None
    if bare_ok and root.isdigit() and int(root) < 24:
        return f"{root}:00", suf
    return None


def _tr_dates(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    low = [_fold(w["w"]) for w in words]
    closing = ("arasında", "arası", "kadar")
    i = 0
    while i < len(words):
        day = re.split(r"['’]", _bare(words[i]["w"]))[0]
        month = _tr_month(words[i + 1]["w"]) if i + 1 < len(words) else None
        place = low[i + 2 : i + 3] and low[i + 2] in TR_PLACES
        if month and day.isdigit() and 1 <= int(day) <= 31 and not place:
            off = i + 2 < len(words) and low[i + 2] == "değil" and not _tr_tag(words, i + 2)
            out.append({"text": f"{int(day)} {month}" + (" değil" if off else ""), "icon": "cal", "t": words[i]["t0"], "i0": i, "i1": i + 2 if off else i + 1, **({"negated": True} if off else {})})
            i += 3 if off else 2
            continue
        saat = low[i] == "saat" and not (i and low[i - 1].isdigit())
        j = i + 1 if saat else i
        tm = _tr_time(words, j, dot_ok=saat, bare_ok=saat)
        if tm:
            label, end = tm[0], j
            k = None
            if low[end + 1 : end + 2] and low[end + 1] in ("ile", "ve", "-", "–"):
                k = end + 2
            elif tm[1] in ("dan", "den", "tan", "ten"):
                k = end + 1
            if k is not None:
                tm2 = _tr_time(words, k, dot_ok=True, bare_ok=low[k + 1 : k + 2] != [] and low[k + 1] in closing)
                if tm2:
                    label, end = f"{label} – {tm2[0]}", k
                    if low[end + 1 : end + 2] and low[end + 1] in closing:
                        end += 1
            out.append({"text": label, "icon": "clock", "t": words[i]["t0"], "i0": i, "i1": end})
            i = end + 1
            continue
        i += 1
    return out


def said_dates(words: list[dict]) -> list[dict]:
    if is_turkish(words):
        return _tr_dates(words)
    out: list[dict] = []
    i = 0
    while i < len(words):
        date = _date_at(words, i)
        if date and date[1]:
            out.append({"text": f"{MONTHS[date[0] - 1].capitalize()} {_bare(words[i + 1]['w'])}", "icon": "cal", "t": words[i]["t0"], "i0": i, "i1": i + 1})
            i += 2
            continue
        tm = _time_at(words, i)
        if tm:
            label, end = tm
            link = _bare(words[end + 1]["w"]).lower() if end + 1 < len(words) else ""
            tm2 = _time_at(words, end + 2) if link in ("to", "until", "till", "through", "-") else None
            if tm2:
                label, end = f"{label} – {tm2[0]}", tm2[1]
            out.append({"text": label, "icon": "clock", "t": words[i]["t0"], "i0": i, "i1": end})
            i = end + 1
            continue
        i += 1
    return out


def _called_off_en(words: list[dict], low: list[str], i: int) -> bool:
    for j in range(i - 1, max(-1, i - 4), -1):
        if re.search(r"[.,!?;:]$", words[j]["w"]):
            return False
        if low[j] in ("don't", "dont", "not", "never", "no"):
            return True
    return False


def _tr_cta(words: list[dict], tail_s: float) -> dict | None:
    end = words[-1]["t1"]
    low = [_fold(w["w"]) for w in words]

    def pill(text: str, icon: str | None, i0: int, i1: int) -> dict:
        return {"text": text, "icon": icon, "t": words[i0]["t0"], "i0": i0, "i1": i1}

    for i in range(len(words) - 1):
        if words[i]["t0"] < end - tail_s:
            continue
        nxt = _bare(words[i + 1]["w"])
        caps = nxt.strip("\"'“”") if re.fullmatch(_CAPS, nxt) else None
        write = next((j for j in range(i + 2, min(i + 4, len(words))) if low[j].startswith("yaz")), None)
        if write is not None and _TR_NEG_ASK.fullmatch(low[write]):
            write = None
        if caps and write and low[i].startswith("yorum"):
            return pill(f'Yoruma "{caps}" yaz', "chat", i, write)
        if caps and write and low[i] == "dm":
            return pill(f'DM\'den "{caps}" yaz', "chat", i, write)
        off = low[i + 2 : i + 3] == ["değil"] or any(x.startswith(("tıkla", "bas")) and _TR_NEG_ASK.fullmatch(x) for x in low[i + 2 : i + 4])
        if not off and low[i + 1].startswith("link") and (low[i].startswith("profil") or low[i].startswith(("biyo", "bio"))):
            i1 = i + 2 if low[i + 2 : i + 3] and low[i + 2].startswith("tıkla") else i + 1
            return pill("Profildeki link" if low[i].startswith("profil") else "Biyodaki link", "link", i, i1)
        start = i - 1 if i and low[i - 1] in ("bana", "bize") else i
        if low[i] in ("dm", "mesaj") and low[i + 1] in TR_SEND:
            return pill("DM at" if low[i] == "dm" else "Mesaj at", "chat", start, i + 1)
        if low[i] in ("beni", "bizi") and low[i + 1] in TR_CALL:
            return pill(f"{low[i].capitalize()} ara", "phone", i, i + 1)
        if low[i] == "takip" and low[i + 1] in TR_FOLLOW:
            return pill("Takip et", None, i, i + 1)
    return None


def call_to_action(words: list[dict], tail_s: float = 10.0) -> dict | None:
    if not words:
        return None
    if is_turkish(words):
        return _tr_cta(words, tail_s)
    end = words[-1]["t1"]
    low = [_clean(w["w"]).lower() for w in words]
    for i in range(len(words)):
        if words[i]["t0"] < end - tail_s:
            continue
        nxt = _bare(words[i + 1]["w"]) if i + 1 < len(words) else ""
        caps = nxt.strip("\"'“”") if re.fullmatch(r"[\"'“”]?[A-Z]{2,}[\"'“”]?", nxt) else None
        start = i - 1 if i and low[i - 1] in ("click", "tap", "hit") else i
        if _called_off_en(words, low, i):
            continue
        if low[i] == "link" and "bio" in low[i + 1 : i + 4]:
            k = i + 1 + low[i + 1 : i + 4].index("bio")
            if any(x in ("not", "no") or x.endswith(("n't", "n’t")) for x in low[i + 1 : k]):
                continue
            back = next((j for j in range(i - 1, max(-1, i - 4), -1) if low[j] in ("click", "tap", "hit")), i)
            return {"text": "Link in bio", "icon": "link", "t": words[back]["t0"], "i0": back, "i1": k}
        if low[i] == "comment" and caps:
            return {"text": f'Comment "{caps}"', "icon": "chat", "t": words[i]["t0"], "i0": i, "i1": i + 1}
        if low[i] == "dm" and caps:
            return {"text": f'DM "{caps}"', "icon": "chat", "t": words[i]["t0"], "i0": i, "i1": i + 1}
        if low[i] in ("dm", "message") and low[i + 1 : i + 2] == ["me"]:
            return {"text": "DM me", "icon": "chat", "t": words[start]["t0"], "i0": start, "i1": i + 1}
        if low[i] == "contact" and low[i + 1 : i + 2] in (["us"], ["me"]):
            return {"text": f"Contact {low[i + 1]}", "icon": "phone", "t": words[i]["t0"], "i0": i, "i1": i + 1}
        if low[i : i + 4] == ["give", "me", "a", "call"]:
            return {"text": "Call me", "icon": "phone", "t": words[i]["t0"], "i0": i, "i1": i + 3}
    return None


def _number(text: str, tr: bool = False) -> dict | None:
    m = re.fullmatch(r"([$%€₺£]?)(\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d{3})+|\d+)([%₺€]?)", text)
    if not m or (m.group(1) and m.group(3)):
        return None
    if (tr and "," in m.group(2)) or re.match(r"0[.,\d]", m.group(2)):
        return None
    if not tr and "." in m.group(2) and (set(m.group(1) + m.group(3)) & set("$€₺£")):
        return None
    digits = re.sub(r"[.,]", "", m.group(2))
    if not m.group(1) and not m.group(3) and digits == m.group(2) and 1900 <= int(digits) <= 2100:
        return None
    out = {"to": int(digits), "comma": digits != m.group(2), "prefix": m.group(1), "suffix": m.group(3), "dur": 0.9}
    if "." in m.group(2):
        out = {"to": out["to"], "comma": True, "sep": ".", "prefix": out["prefix"], "suffix": out["suffix"], "dur": 0.9}
    return out


def _called_off(words: list[dict]) -> set[int]:
    return {k for d in said_dates(words) if d.get("negated") for k in (d["i0"], d["i0"] + 1)}


def keyword_score(words: list[dict], i: int) -> float:
    raw = words[i]["w"]
    t = _key(raw)
    if not t or t in STOP or _tr_verb(words, i):
        return 0.0
    s = 0.0
    if any(c.isdigit() for c in t):
        s += 4
    elif len(t) >= 7:
        s += 1.5
    prev = words[i - 1]["w"] if i else "."
    if raw[:1].isupper() and not re.search(r"[.!?]$", prev):
        s += 2
    if i and _clean(prev).lower() in ("number", "reason"):
        s += 2
    return s


def emphasis(words: list[dict], ids: list[int]) -> int | None:
    best, top = None, 0.0
    off = _called_off(words)
    ids = [i for i in ids if not _tr_tag(words, i) and i not in off and not words[i].get("unsure")]
    for i in ids:
        score = keyword_score(words, i)
        if _key(words[i]["w"]) in BIG_WORDS:
            score = max(score, 2.5)
        if score > top:
            best, top = i, score
    if best is None:
        cand = [i for i in ids if _key(words[i]["w"]) not in STOP and len(_clean(words[i]["w"])) >= 4 and not _tr_verb(words, i)]
        best = max(cand, key=lambda i: len(_clean(words[i]["w"])), default=None)
    return best


def pick_keywords(words: list[dict], min_gap_s: float = 2.5, threshold: float = 1.5) -> list[int]:
    off = _called_off(words) | {i for i, w in enumerate(words) if w.get("unsure")}
    ranked = sorted((i for i in range(len(words)) if i not in off and keyword_score(words, i) >= threshold), key=lambda i: (-keyword_score(words, i), words[i]["t0"]))
    chosen: list[int] = []
    for i in ranked:
        if all(abs(words[i]["t0"] - words[j]["t0"]) >= min_gap_s for j in chosen):
            chosen.append(i)
    return sorted(chosen)


def caption_chunks(words: list[dict], words_max: int = 3, gap_s: float = 0.35) -> list[list[int]]:
    chunks: list[list[int]] = []
    for i, w in enumerate(words):
        prev = words[i - 1] if i else None
        in_run = bool(prev and prev.get("unsure") and w.get("unsure") and not re.search(r"[.,!?;:]$", prev["w"]))
        run = 0
        if w.get("unsure") and not in_run:
            while i + run < len(words) and words[i + run].get("unsure"):
                run += 1
                if re.search(r"[.,!?;:]$", words[i + run - 1]["w"]):
                    break
        new = (
            not chunks
            or len(chunks[-1]) >= words_max
            or (chunks and 1 < run <= words_max and len(chunks[-1]) + run > words_max)
            or (prev and re.search(r"[.,!?;:]$", prev["w"]))
            or (prev and w["t0"] - prev["t1"] > gap_s and not in_run)
        )
        if new:
            chunks.append([i])
        else:
            chunks[-1].append(i)
    return chunks


def corner_side(person: dict, w: int, h: int) -> int:
    off = person["cx"] - w / 2
    if person["head_top"] < CORNER_TOP * h and abs(off) > CORNER_SIDE * w:
        return 1 if off > 0 else -1
    return 0


def person_box(mattes: list[Path]) -> dict:
    tops, bottoms, cxs, wide = [], [], [], []
    for p in mattes:
        m = core._mask(Image.open(p))
        box = m.getbbox()
        if not box:
            continue
        top, bottom = box[1], box[3]
        head = m.crop((0, top, m.size[0], top + max(1, int(0.12 * (bottom - top))))).getbbox()
        tops.append(top)
        bottoms.append(bottom)
        cxs.append((head[0] + head[2]) / 2 if head else m.size[0] / 2)
        wide.append(head[2] - head[0] if head else 0)
    if not tops:
        raise ValueError("no person in the matte")
    top, bottom = int(statistics.median(tops)), int(statistics.median(bottoms))
    return {"head_top": top, "bottom": bottom, "cx": round(statistics.median(cxs)), "face_rows": [top, top + int(0.3 * (bottom - top))], "probe": int(top + 0.1 * (bottom - top)), "head_w": round(statistics.median(wide))}


def _fit_counts(elements: list[dict], n_frames: int, fps: float) -> None:
    last = (n_frames - 1) / fps
    for e in elements:
        for ln in e.get("lines", []):
            c = ln.get("count")
            if not c:
                continue
            start = ln["t"] - 0.04
            whole = math.floor(min(e["t_out"] - e.get("dur_out", EXIT_S), last) * fps + 1e-6) / fps
            if start + c.get("dur", 0.9) > whole:
                c["dur"] = max(1e-4, math.floor((whole - start) * 1e4) / 1e4)


def _is_name(words: list[dict], e: int | None) -> bool:
    if e is None:
        return False
    prev = words[e - 1]["w"] if e else "."
    w = words[e]["w"]
    return w[:1].isupper() and not re.search(r"[.!?]$", prev) and not any(ch.isdigit() for ch in w)


def _hold(chunks: list[list[int]], words: list[dict], duration: float, min_s: float = 0.8, keep_sentences: bool = False) -> list[list[int]]:
    """Join a phrase that would be gone before it is read with the one after it, the last one with the one before."""
    out: list[list[int]] = []
    for ids in chunks:
        if out:
            prev = out[-1]
            shown = words[ids[0]]["t0"] - words[prev[0]]["t0"]
            ends = keep_sentences and re.search(r"[.!?]$", words[prev[-1]]["w"])
            if shown < min_s and (len(prev) + len(ids) <= 6 or shown < 0.1) and not ends:
                out[-1] = prev + ids
                continue
        out.append(list(ids))
    if len(out) > 1 and duration - words[out[-1][0]]["t0"] < min(min_s, 0.5):
        out[-2:] = [out[-2] + out[-1]]
    return out


def _in_time(e: dict, hold: float = LEAD_READ_S) -> None:
    """Bring words forward that would come up while their caption is already leaving."""
    e["dur_out"] = LEAD_OUT_S
    for x in e["words"]:
        keep = hold if x is e["words"][-1] else LEAD_READ_S
        x["t0"] = round(max(e["t_in"] + 0.05, min(x["t0"], e["t_out"] - LEAD_OUT_S - keep - LEAD_RISE_S)), 3)


@functools.cache
def _font(name: str) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / TYPE[name][0]), 1000, layout_engine=ImageFont.Layout.BASIC)


@functools.lru_cache(maxsize=4096)
def _borrowed(c: str, font: str) -> float:
    """What a letter the font does not have is wider than its empty box, in thousandths of the type size.
    Another font of the machine draws it, so the widest usual form is taken."""
    face = _font(font)
    if (face.getbbox(c), face.getlength(c)) != (face.getbbox("\uffff"), face.getlength("\uffff")):
        return 0.0
    return (1250 if unicodedata.east_asian_width(c) in "WF" else 900) - face.getlength(c)


@functools.cache
def _ink(text: str, font: str) -> tuple[float, float, float]:
    """How the page draws a line, per pixel of type size: its width, and its reach above and below the middle of its row."""
    text = unicodedata.normalize("NFC", text)
    face, spacing = _font(font), TYPE[font][1] * 1000
    ascent, descent = face.getmetrics()
    base = (ascent - descent) / 2
    left, top, right, bottom = face.getbbox(text, anchor="ls")
    other = sum(_borrowed(c, font) for c in text)
    half = (face.getlength(text) + len(text) * spacing + other) / 2
    reach = max(half - left, right + other + (len(text) - 1) * spacing - half)
    return 2 * reach / 1000, (-top - base) / 1000, (bottom + base) / 1000


def _wide(ln: dict) -> float:
    """Drawn width of a line in pixels, with a little spare: browsers round, and join the letters of the italic."""
    font, size, text = ln["font"], ln["size"], ln["text"]
    if ln.get("count"):
        text = re.sub(r"\d", max("0123456789", key=_font(font).getlength), text)
    badge = 10 + max(22, 0.35 * size) if ln.get("badge") else 0
    return _ink(text, font)[0] * size * (1.05 if font == "serif" else 1.01) + badge + 4


def _reach(lines: list[dict]) -> tuple[float, float]:
    """How far a stack of lines is drawn above and below its middle."""
    tall = [0.96 * ln["size"] + 4 for ln in lines]
    y = -(sum(tall) + 4 * (len(tall) - 1)) / 2
    up = down = 0.0
    for ln, one in zip(lines, tall, strict=True):
        _, above, below = _ink(ln["text"], ln["font"])
        up, down = max(up, above * ln["size"] - y - one / 2), max(down, y + one / 2 + below * ln["size"])
        y += one + 4
    return up, down


def _fit(lines: list[dict], wide: float, high: float, least: int) -> None:
    """Make type smaller until every line fits the width and the stack the height. Only text that is still too wide
    at the smallest readable size is cut short."""
    for ln in lines:
        while _wide(ln) > wide and ln["size"] > least:
            ln["size"] = max(least, min(ln["size"] - 1, int(ln["size"] * wide / _wide(ln))))
        text = ln["text"]
        while _wide(ln) > wide and len(text) > 1:
            text = text[:-1].rstrip()
            ln["text"] = text + "…"
    while (tall := sum(_reach(lines))) > high and any(ln["size"] > least for ln in lines):
        for ln in (ln for ln in lines if ln["size"] > least):
            ln["size"] = max(least, min(ln["size"] - 1, int(ln["size"] * high / tall)))


def _lead_em(texts: list[str]) -> float:
    """Width of a caption line per pixel of type size, with one gap to spare."""
    return sum(_ink(t, "caption")[0] + 0.28 for t in texts)


def _small(words: list[dict], ids: list[int], size: int, wide: float, font: str = "serif", **look) -> list[dict]:
    """The words beside a stressed one: on one line, or on two when one line would get much smaller than the rest."""

    def line(part: list[int]) -> dict:
        return {"text": " ".join(_said(words, part)), "font": font, "size": size, "t": words[part[0]]["t0"], **look}

    if len(ids) < 2 or 0.6 * _wide(line(ids)) <= wide:
        return [line(ids)]
    cut = min(range(1, len(ids)), key=lambda k: max(_wide(line(ids[:k])), _wide(line(ids[k:]))))
    return [line(ids[:cut]), line(ids[cut:])]


def _head(person: dict) -> tuple[float, float]:
    """Left and right edge of the head, as measured in the matte, else as wide as heads of this height are."""
    half = (person.get("head_w") or 0.75 * (person["face_rows"][1] - person["head_top"])) / 2
    return person["cx"] - half, person["cx"] + half


def _behind(ln: dict, person: dict, box: tuple[float, float, float, float], grow_to: int, captioned: bool = False) -> int | None:
    """The row where a big word can stand behind the speaker and still be read, or None if there is none.

    Enough of it has to show beside the head; a short word may grow for that. Hidden digits, and the many letters of
    small type that a head hides, cannot be guessed: they are only covered when the captions show the word too
    (`captioned`). What cannot stand behind the head may stand above it."""
    x0, y0, x1, y1 = box
    left, right = _head(person)
    x = (x0 + x1) / 2
    for size in (ln["size"], max(ln["size"], grow_to)):
        half = _wide({**ln, "size": size}) / 2
        covered = max(0.0, min(right, x + half) - max(left, x - half))
        clear = captioned or (4 * size >= right - left and not re.search(r"\d", ln["text"]))
        if clear and 2 * half <= x1 - x0 and covered <= 1.1 * half:
            ln["size"] = size
            up, down = _reach([ln])
            y = person["head_top"] + 0.06 * (person["bottom"] - person["head_top"])
            return round(min(max(y, y0 + up + SLIDE), y1 - down))
    up, down = _reach([ln])
    y = person["head_top"] - 8 - down
    return round(y) if y - up - SLIDE >= y0 else None


def _drawn(t_in: float, t_out: float, fps: float, n_all: int) -> range:
    a = max(0, math.ceil(t_in * fps))
    b = min(n_all, math.ceil(t_out * fps))
    return range(a, max(a, b))


def _shift_word_off_faces(e: dict, boxes: list, lim_y0: float, lim_y1: float, default_span: float) -> None:
    """Shift a keyword element vertically clear of 2D face intersections when a free band exists."""
    if not boxes:
        return
    sz = float(e.get("size") or default_span)
    half_h = sz * 0.62 + 12.0
    half_w = _wide({"text": e["text"], "font": "word", "size": sz}) * 0.5 + 16.0
    wx = float(e.get("x", 540))
    ex0, ex1 = wx - half_w, wx + half_w
    hit_boxes = [bx for bx in boxes if bx[0] < ex1 and ex0 < bx[2]]
    if not hit_boxes:
        return
    y = float(e.get("y", (lim_y0 + lim_y1) / 2))

    def overlaps(yc: float) -> bool:
        ey0, ey1 = yc - half_h, yc + half_h
        return any(bx[1] < ey1 and ey0 < bx[3] for bx in hit_boxes)

    if not overlaps(y):
        return
    lo, hi = lim_y0 + half_h, lim_y1 - half_h
    if hi < lo:
        return
    step = max(14, int(half_h * 0.35))
    candidates = sorted(
        {
            *(y + off for off in range(step, int(hi - y) + step + 1, step) if lo <= y + off <= hi),
            *(y - off for off in range(step, int(y - lo) + step + 1, step) if lo <= y - off <= hi),
        },
        key=lambda c: abs(c - y),
    )
    clear = next((c for c in candidates if not overlaps(c)), None)
    if clear is not None:
        e["y"] = round(clear)


def _off_faces(
    elements: list[dict],
    faces: list | None,
    fps: float,
    lim_y0: float,
    lim_y1: float,
    default_span: float,
    face_rows: list[int] | tuple[int, int] | None = None,
) -> None:
    """Shift front-layer captions and floating widgets clear of EVERY face box and speaker face_rows."""
    if not faces and not face_rows:
        return
    n = len(faces) if faces else 0
    for e in elements:
        is_word = e.get("type") == "word"
        if e.get("layer") == "back" and not is_word:
            continue
        if not is_word and e.get("type") not in ("lead", "combo", "ad_widget", "podcast_frame", "pill", "pills", "collage_scene"):
            continue
        boxes: list = []
        if faces and n > 0:
            a = max(0, math.floor(e["t_in"] * fps))
            b = min(n, math.ceil(e["t_out"] * fps))
            boxes = [bx for f in range(a, b) for bx in faces[f]]
        if not boxes and not face_rows:
            continue
        if is_word:
            _shift_word_off_faces(e, boxes, lim_y0, lim_y1, default_span)
            continue
        if e.get("h"):
            half_h = float(e["h"]) * 0.56 + 12.0
        elif e.get("type") == "combo":
            half_h = sum(ln["size"] for ln in e.get("lines", [])) * 0.54 + 14.0
        elif e.get("type") == "pills":
            half_h = len(e["items"]) * PILL_PITCH / 2
        else:
            half_h = max(34.0, float(e.get("size") or default_span) * 0.72 + 8.0)
        y = float(e.get("y", (lim_y0 + lim_y1) / 2))
        eff_y0 = max(lim_y0 + half_h, float(face_rows[1]) + half_h + 4.0) if (face_rows and y >= face_rows[1]) else (lim_y0 + half_h)

        def overlaps(yc: float, hh: float = half_h, bxs: list = boxes) -> bool:
            ey0, ey1 = yc - hh, yc + hh
            hit_box = any(bx[1] < ey1 and ey0 < bx[3] for bx in bxs)
            hit_rows = bool(face_rows and face_rows[0] < ey1 and ey0 < face_rows[1] + 4.0)
            return hit_box or hit_rows

        if not overlaps(y, half_h, boxes):
            continue
        step = max(14, int(half_h * 0.35))
        candidates = sorted(
            [cand for offset in range(step, int(lim_y1 - eff_y0) + step, step) for cand in (y + offset, y - offset) if eff_y0 <= cand <= lim_y1 - half_h],
            key=lambda c: abs(c - y),
        )
        clear = next((c for c in candidates if not overlaps(c, half_h, boxes)), None)
        if clear is None and e.get("type") == "combo" and e.get("lines"):
            sizes = [ln["size"] for ln in e["lines"]]
            for smaller in (0.58, 0.4):
                for ln, was in zip(e["lines"], sizes, strict=True):
                    ln["size"] = min(was, max(48, round(was * smaller)))
                half_h = sum(ln["size"] for ln in e["lines"]) * 0.54 + 14.0
                eff_y0 = max(lim_y0 + half_h, float(face_rows[1]) + half_h + 4.0) if (face_rows and y >= face_rows[1]) else (lim_y0 + half_h)
                candidates = sorted(
                    [cand for offset in range(4, int(lim_y1 - eff_y0) + 4, 4) for cand in (y + offset, y - offset) if eff_y0 <= cand <= lim_y1 - half_h],
                    key=lambda c: abs(c - y),
                )
                clear = next((c for c in candidates if not overlaps(c, half_h, boxes)), None)
                if clear is not None:
                    break
            else:
                for ln, was in zip(e["lines"], sizes, strict=True):  # small letters would not free the face either
                    ln["size"] = was
        if clear is not None:
            e["y"] = round(clear)


def _covered_faces(elements: list[dict], faces: list, fps: float) -> list[str]:
    """One sentence for every text that has to stand on another face, because the picture has no free row for it."""
    notes = []
    for e in (e for e in elements if e["layer"] == "front" and e["type"] in ("lead", "combo")):
        up, down = _reach(e["lines"]) if e["type"] == "combo" else [0.6 * e["size"]] * 2
        if any(b[1] < e["y"] + down and e["y"] - up < b[3] for f in faces[max(0, math.floor(e["t_in"] * fps)) : math.ceil(e["t_out"] * fps)] for b in f):
            text = " ".join(x["w"] for x in e["words"]) if e["type"] == "lead" else " ".join(ln["text"] for ln in e["lines"])
            notes.append(f"The text “{text}” at {e['t_in']:.1f} s covers another face, because the picture has no free row for it. Choose another preset or crop the clip.")
    return notes


def _drop_crowded_facts(elements: list[dict], faces: list, fps: float, notes: list[str]) -> None:
    """Leave out a fact for which another face has left no free row: it would cover that face or the captions."""
    for e in [e for e in elements if e["type"] == "combo" and str(e["id"]).startswith("fact")]:
        top, end = e["y"] - e["h"] / 2, e["y"] + e["h"] / 2
        near = [(b[1], b[3]) for f in faces[max(0, math.floor(e["t_in"] * fps)) : math.ceil(e["t_out"] * fps)] for b in f]
        near += [(c["y"] - 0.6 * c["size"], c["y"] + 0.6 * c["size"]) for c in elements if c["type"] == "lead" and c["t_in"] < e["t_out"] and e["t_in"] < c["t_out"]]
        if any(a < end and top < b for a, b in near):
            elements.remove(e)
            notes.append(f"{' '.join(ln['text'] for ln in e['lines'])} is not shown as a panel, because another face is in its place. The captions still show what is said.")


def _calendar(words: list[dict], duration: float, person: dict, size: tuple[int, int], room: Room, year: int | None) -> dict | None:
    """The first month that is spoken of, beside the head and on the side where the marked day stays in sight."""
    for i in range(len(words)):
        date = _date_at(words, i)
        if not date:
            continue
        month, day = date
        said = next((int(_bare(x["w"])) for x in words[i + 1 : i + 4] if re.fullmatch(r"(19|20)\d{2}", _bare(x["w"]))), None)
        if not (said or year):
            continue
        first, days = _cal.monthrange(said or year, month)
        t_in = round(max(0.0, words[i]["t0"] - 0.1), 3)
        t_out = round(min(t_in + 2.6, duration), 3)
        x0, y0, x1, y1 = room(t_in, t_out)
        half, high = 0.5 * CAL_WIDTH * POP, (118 + 54 * math.ceil((first + days) / 7)) * POP
        if x1 - x0 < 2 * half or y1 - y0 < high or core.min_text_px(*size) > 32:
            return None
        left, right = _head(person)
        beside = [(x0 + left) / 2 if left - x0 >= 2 * half + 16 else x0 + half, (right + x1) / 2 if x1 - right >= 2 * half + 16 else x1 - half]
        cell = 57 * ((first + day - 1) % 7 - 3) if day and day <= days else 0
        # The name of the month is at the left of the card, so the card goes left of the head unless that hides the day.
        x = next((c for c in beside if abs(c + cell - person["cx"]) >= (right - left) / 2 + 30), None)
        if x is None:
            return None  # the captions say the date, and a card that hides its marked day behind the head says nothing
        cal = {"id": "cal0", "type": "calendar", "layer": "back", "month": list(MONTHS)[month - 1][:3].upper(), "year": said or year, "days": days, "first_weekday": first, "x": round(x), "y": round(y0 + high / 2), "t_in": t_in, "t_out": t_out, "preset": "popIn", "sync": i}
        if day and day <= days:
            cal.update(day=day, t_mark=words[i + 1]["t0"])
        return cal
    return None


def _on_ring(turn: float, radius: float, tilt: float) -> tuple[float, float, float]:
    """Where the page draws a word of the ring: offset from its middle, and scale. At turn 0 it is in front."""
    near = radius * math.cos(turn)
    scale = 950 / (950 - 0.45 * near * math.cos(tilt))
    return radius * math.sin(turn) * scale, near * math.sin(tilt), scale


def _ring(words: list[dict], ids: list[int], t_in: float, t_out: float, person: dict, size: tuple[int, int], room: Room) -> dict | None:
    """The words on a ring around the head, or None when they do not fit. The ring turns at the pace of the speech,
    so that every word passes in front of the chest while it is said."""
    s, n = min(size), len(ids)
    x0, y0, x1, y1 = room(t_in, t_out)
    chin, eyes = person["face_rows"][1], person["probe"]
    texts = [_bare(words[i]["w"]) for i in ids]
    at = [words[i]["t0"] - t_in for i in ids]
    step = 2 * math.pi / n
    pace = step * sum(k * t for k, t in enumerate(at)) / sum(t * t for t in at)

    def free(type_px: int, radius: float, tilt: float, mid: float) -> bool:
        for q in range(int((t_out - t_in) * 12) + 1):
            boxes = []
            for k, text in enumerate(texts):
                if q / 12 < at[k] - 0.04:
                    break
                dx, dy, scale = _on_ring(k * step - pace * q / 12, radius, tilt)
                wide, up, down = (v * type_px * scale for v in _ink(text, "plain"))
                boxes.append((person["cx"] + dx - wide / 2 - 6, mid + dy - up - SLIDE, person["cx"] + dx + wide / 2 + 6, mid + dy + down))
            if any(b[0] < x0 or b[1] < y0 or b[2] > x1 or b[3] > y1 for b in boxes):
                return False
            if any(a[0] < b[2] and b[0] < a[2] and a[1] + SLIDE < b[3] and b[1] + SLIDE < a[3] for a, b in itertools.combinations(boxes, 2)):
                return False
        return True

    for type_px in range(round(0.06 * s), math.ceil(1.3 * core.min_text_px(*size)) - 1, -2):
        rise = (chin + 1.2 * type_px - eyes) / 2
        for radius in (0.34 * s, 0.31 * s, 0.28 * s, 0.25 * s, 0.22 * s, 0.2 * s):
            if rise <= 0.9 * radius and free(type_px, radius, tilt := math.asin(rise / radius), eyes + rise):
                e = emphasis(words, ids)
                return {"id": "ring0", "type": "ring", "layer": "both", "x": round(person["cx"]), "y": round(eyes + rise), "radius": round(radius), "tilt": -round(math.degrees(tilt), 2), "spin": -round(pace / 0.22, 2), "size": type_px, "front_below": chin, "words": [{"text": t, "t": words[i]["t0"], **({"color": SKY["color"], "glow": SKY["glow"]} if i == e else {})} for i, t in zip(ids, texts, strict=True)], "t_in": t_in, "t_out": t_out, "preset": "slideUp", "sync": ids[0]}
    return None


def _ring_run(chunks: list[list[int]], words: list[dict], duration: float, person: dict, size: tuple[int, int], room: Room, cal: dict | None) -> tuple[int, dict] | None:
    """Turn the longest plain stretch of speech that fits into one phrase on a ring: its place in the chunks, and the ring."""

    def plain(ids: list[int]) -> bool:
        a, b = words[ids[0]]["t0"], words[ids[-1]]["t1"]
        return not _is_name(words, emphasis(words, ids)) and not (cal and a < cal["t_out"] and b > cal["t_in"])

    runs = []
    for a in range(len(chunks)):
        for b in range(a, len(chunks)):
            ids = [i for c in chunks[a : b + 1] for i in c]
            if not plain(chunks[b]) or len(ids) > 9:
                break
            long = words[ids[-1]]["t1"] - words[ids[0]]["t0"]
            if len(ids) >= 4:
                runs.append((-min(long, 4.0), a, b + 1, ids))
    for _, a, b, ids in sorted(runs):
        nxt = words[chunks[b][0]]["t0"] - 0.05 if b < len(chunks) else duration
        ring = _ring(words, ids, round(max(0.0, words[ids[0]]["t0"] - 0.05), 3), round(min(words[ids[-1]]["t1"] + 0.8, nxt), 3), person, size, room)
        if ring:
            chunks[a:b] = [ids]
            return a, ring
    return None


def _kinetic(words: list[dict], duration: float, person: dict, size: tuple[int, int], room: Room, fmt: dict, profile: dict, warnings: list[str]) -> list[dict]:
    """One stressed word per phrase, large and behind the speaker, and the words around it in front of the chest."""
    tr, glow, s = is_turkish(words), fmt.get("look") == "glow", min(size)
    big, small = round(0.28 * s), round(0.1 * s)
    least = math.ceil(core.min_text_px(*size))
    side = {"font": "sans", "color": "#ffffff"} if glow else {"font": "serif"}
    cal = _calendar(words, duration, person, size, room, profile.get("year"))
    card = profile.get("person_card")
    if card and not {"handle", "posts", "followers", "following"} <= set(card):
        warnings.append("The profile card was left out: it needs a handle, posts, followers and following, and no number is made up.")
        card = None
    chunks = _hold(caption_chunks(words, 3), words, duration)
    ring = _ring_run(chunks, words, duration, person, size, room, cal) if fmt.get("ring") else None
    if fmt.get("ring") and not ring:
        warnings.append("No phrase was plain and short enough for the ring of words, so this video has none.")
    elements: list[dict] = [cal] if cal else []

    def show(id_: str, layer: str, lines: list[dict], t_in: float, t_out: float, sync: int, y: int | None = None) -> None:
        x0, _, x1, y1 = room(t_in, t_out)
        if y is None:
            panels = [e["y"] + (e["y"] - room(e["t_in"], e["t_out"])[1]) for e in elements if e["type"] in ("calendar", "profile") and e["t_in"] < t_out and t_in < e["t_out"]]
            top = max([person["face_rows"][1], *panels]) + round(0.02 * s)
            _fit(lines, x1 - x0, max(y1 - top, len(lines) * 1.4 * least), least)
            up, down = _reach(lines)
            y = round(min(top + up, y1 - down))
        for ln in lines:
            ln.setdefault("glow", SHADE)
        elements.append({"id": id_, "type": "combo", "layer": layer, "x": round((x0 + x1) / 2), "y": y, "maxWidth": round(x1 - x0), "lines": lines, "t_in": t_in, "t_out": t_out, "preset": "slideUp", "dur_in": 0.01, "sync": sync})

    n_big = 0
    for k, ids in enumerate(chunks):
        if ring and k == ring[0]:
            elements.append(ring[1])
            continue
        last = words[ids[-1]]
        t_in = round(max(0.0, words[ids[0]]["t0"] - 0.05), 3)
        nxt = words[chunks[k + 1][0]]["t0"] - 0.05 if k + 1 < len(chunks) else duration
        t_out = round(min(last["t1"] + 0.35, nxt), 3)
        box = room(t_in, t_out)
        wide = box[2] - box[0]
        e = emphasis(words, ids)
        if e is None:
            show(f"ph{k}", "front", _small(words, ids, round(1.4 * small), wide, **side), t_in, t_out, ids[0])
            continue
        text, at = _bare(words[e]["w"]), words[e]["t0"]
        is_name = _is_name(words, e)
        if is_name:
            accent = {"text": text, "font": "serif", "size": round(0.95 * big), "t": at, **({"badge": True} if glow and card and card.get("verified") is True else {})}
        else:
            text = upper(text, tr) if len(text) <= 5 else upper(text[:1], tr) + text[1:]
            strong = _key(words[e]["w"]) in BIG_WORDS
            look = RED if strong else FILLS[n_big % len(FILLS)]
            if glow:
                look = {**SKY, "outline_at": round(at + 0.35, 3)} if strong and at + 0.65 <= t_out - EXIT_S else SKY
            accent = {"text": text, "font": "black", "size": big, "t": at, **look}
            n_big += 1
        _fit([accent], wide, math.inf, least)
        beside = min(small, max(round(1.2 * least), round(0.6 * accent["size"])))
        before, after = [i for i in ids if i < e], [i for i in ids if i > e]
        if card and is_name and not any(el["type"] == "profile" for el in elements):
            c_out = round(min(at + 2.2, nxt, duration), 3)
            x0, y0, x1, _ = room(t_in, c_out)
            if c_out - t_in >= 0.7 and not (cal and cal["t_in"] < c_out and t_in < cal["t_out"]) and x1 - x0 >= 2 * CARD_HALF[0] and core.min_text_px(*size) <= 32:
                elements.append({"id": "card0", "type": "profile", "layer": "back", **{f: card[f] for f in card if f in ("handle", "name", "posts", "followers", "following", "avatar")}, "x": round(x0 + CARD_HALF[0]), "y": round(y0 + CARD_HALF[1]), "t_in": t_in, "t_out": c_out, "preset": "popIn", "rot0": -12, "rot": -6, "sync": ids[0]})
                if glow and c_out - t_in >= 1.0:
                    elements[-1]["click_at"] = round(c_out - 0.4, 3)
        beside_cal = cal is not None and t_in < cal["t_out"] and cal["t_in"] < t_out
        y = None if is_name or beside_cal else _behind(accent, person, box, big)
        if y is None:
            lines = [*(_small(words, before, beside, wide, **side) if before else []), accent, *(_small(words, after, beside, wide, **side) if after else [])]
            show(f"ph{k}", "front", lines, t_in, t_out, ids[0])
            continue
        show(f"ph{k}", "back", [accent], round(max(0.0, at - 0.05), 3), t_out, e, y)
        turn = round(words[after[0]]["t0"] - 0.05, 3) if after else t_out
        if before:
            show(f"ph{k}a", "front", _small(words, before, beside, wide, **side), t_in, turn, before[0])
        if after:
            show(f"ph{k}b", "front", _small(words, after, beside, wide, **side), turn, t_out, after[0])
    return elements


def _at_cuts(seq: list[dict], words: list[dict], cuts: list[float], fps: float, chest: int, width: float, duration: float) -> list[dict]:
    """Split captions where the picture cuts, as long as every part can still be read."""
    marks = sorted(cuts)
    first = [math.ceil((c - 1e-9) * fps) for c in marks]

    def until(c: int) -> float:
        return math.ceil((first[c] - 1) / fps * 1000) / 1000

    def ways(e: dict) -> Iterator[list[dict]]:
        seg = [sum(c <= x["t0"] + 1e-9 for c in marks) for x in e["words"]]
        early = seg[0] > 0 and e["t_in"] < math.floor(first[seg[0] - 1] / fps * 1000) / 1000
        late = sum(until(c) < e["t_out"] for c in range(seg[-1], len(marks)))
        there = list(range(seg[0] - early, seg[-1] + late))
        for r in range(len(there), 0, -1) if len(there) <= 6 else [len(there)]:
            for clear in itertools.combinations(there, r):
                groups: list[list[int]] = [[0]]
                for n in range(1, len(seg)):
                    if any(seg[n - 1] <= c < seg[n] for c in clear):
                        groups.append([])
                    groups[-1].append(n)
                parts, at = [], e["sync"]
                for g in groups:
                    part = [e["words"][n] for n in g]
                    at = next(n for n in range(at, len(words)) if words[n]["t0"] == part[0]["t0"])
                    t_in = e["t_in"] if g[0] == 0 else part[0]["t0"] - 0.05
                    before = [c for c in clear if c < seg[g[0]]]
                    if before:
                        t_in = max(t_in, math.floor(first[before[-1]] / fps * 1000) / 1000)
                    t_out = e["t_out"]
                    behind = [c for c in clear if c >= seg[g[-1]]]
                    if behind:
                        t_out = min(t_out, until(behind[0]))
                    fit = e["size"] if len(part) == len(e["words"]) else min(chest, math.floor(width / _lead_em([x["w"] for x in part])))
                    parts.append({**e, "id": e["id"] if g[0] == 0 else f"{e['id']}_c{seg[g[0]]}", "size": max(e["size"], fit), "t_in": round(t_in, 3), "t_out": t_out, "sync": at, "words": part})
                yield parts
        yield [e]

    def read(p: dict, starts: list[float], alone: bool = True) -> bool:
        if alone and sum(abs(t - p["t_in"]) <= 1e-6 for t in starts) > 1:
            return False
        nxt = next((t for t in starts if t > p["t_in"] + 1e-6), None)
        t_out = round(min(p["t_out"], nxt - 0.03 if nxt is not None else duration, duration), 3)
        latest = t_out - LEAD_OUT_S - LEAD_READ_S - LEAD_RISE_S
        last = max(round(max(p["t_in"] + 0.05, min(x["t0"], latest)), 3) for x in p["words"])
        return t_out - LEAD_OUT_S - LEAD_RISE_S - last >= LEAD_FLOOR_S - 1e-6

    made: list[list[dict]] = [[e] for e in seq]
    for i in sorted(range(len(seq)), key=lambda n: -seq[n]["t_in"]):
        rest = [p["t_in"] for n, parts in enumerate(made) if n != i for p in parts]
        made[i] = next(parts for parts in ways(seq[i]) if parts == [seq[i]] or all(read(p, sorted(rest + [q["t_in"] for q in parts])) for p in parts))
    was = sorted(e["t_in"] for e in seq)
    now = sorted(p["t_in"] for parts in made for p in parts)
    for e, parts in zip(seq, made, strict=True):
        if (parts != [e] or read(e, was, False)) and not all(read(p, now, False) for p in parts):
            return list(seq)
    return [p for parts in made for p in parts]


def _luxe(
    words: list[dict],
    duration: float,
    person: dict,
    size: tuple[int, int],
    room: Room,
    faces: list | None = None,
    fps: float = 30.0,
    cuts: list[float] | None = None,
    small_only: frozenset[int] = frozenset(),
) -> list[dict]:
    """Stressed words in a soft serif behind the speaker, facts on pills, and every other word in a thin caption.

    The captions keep one line below the face. Pills and numbers stand under it, so nothing shares a place.
    The words in `small_only` stay in the captions, because another face has left no free place for them."""
    (w, h), s, tr = size, min(size), is_turkish(words)
    box = room(0.0, duration)
    x0, lim_y0, x1, lim_y1 = box
    x_mid, width = round((x0 + x1) / 2), x1 - x0
    big, small, most = round(0.2 * s), round(0.075 * s), round(0.28 * s)
    least, floor = math.ceil(core.min_text_px(w, h)), math.ceil(core.min_text_px(w, h) * 1.2)
    chest = max(math.ceil(core.min_text_px(w, h) * 1.5), round(0.046 * s))
    y_cap = round(min(person["face_rows"][1] + 0.05 * h + chest / 2, lim_y1 - chest))
    top = y_cap + chest
    rows = int((lim_y1 - top) // PILL_PITCH)

    def pill_width(it: dict) -> float:
        return _ink(it["text"], "plain")[0] * 34 + (97 if it.get("icon") else 55)

    def on_pills(its: list[dict]) -> bool:
        """Pills are drawn in one size: they need a frame they are readable in, and room for the longest text."""
        return rows > 0 and least <= 34 and max(map(pill_width, its)) <= width

    groups = []
    for L in spoken_lists(words):
        its = L["items"][:rows]
        if on_pills(its):
            groups.append({"items": [{"text": it["text"], "t": it["t"]} for it in its], "i0": L["i0"], "i1": L["i1"] if its == L["items"] else its[-1]["i1"]})
    lists = list(groups)
    for d in said_dates(words):
        if any(g["i0"] <= d["i1"] and d["i0"] <= g["i1"] for g in lists) or not on_pills([d]):
            continue
        last = groups[-1] if groups else None
        if last and last.get("dates") and len(last["items"]) < rows and d["t"] - words[last["i1"]]["t1"] <= 4.0:
            last["items"].append({"text": d["text"], "t": d["t"], "icon": d["icon"]})
            last["i1"] = d["i1"]
        else:
            groups.append({"items": [{"text": d["text"], "t": d["t"], "icon": d["icon"]}], "i0": d["i0"], "i1": d["i1"], "dates": True})
    groups = sorted((g for g in groups if g["i0"] not in small_only), key=lambda g: g["i0"])
    cta = call_to_action(words)
    if cta and not on_pills([cta]):
        cta = None
    if cta:
        groups = [g for g in groups if g["i1"] < cta["i0"]]
    blocked: set[int] = {i for g in groups for i in range(g["i0"], g["i1"] + 1)}
    stacks: list[dict] = []
    for n, g in enumerate(groups):
        its = g["items"]
        nxt = groups[n + 1]["items"][0]["t"] - 0.15 if n + 1 < len(groups) else (cta["t"] - 0.15 if cta else duration)
        half = max(map(pill_width, its)) / 2
        stacks.append({"id": f"pills{n}", "type": "pills", "layer": "front", "x": round(min(max(person["cx"], x0 + half), x1 - half)), "y": round(top + len(its) * PILL_PITCH / 2), "items": its, "t_in": round(max(0.0, its[0]["t"] - 0.1), 3), "t_out": round(min(words[g["i1"]]["t1"] + 1.2, nxt, duration), 3), "preset": "popIn", "dur_in": 0.01, "sync": g["i0"]})
    if cta:
        blocked |= set(range(cta["i0"], cta["i1"] + 1))

    chunks = _hold(caption_chunks(words, 3), words, duration, keep_sentences=True)
    free = [[i for i in ids if i not in blocked] for ids in chunks]
    cands = []
    for k, ids in enumerate(free):
        plain = [i for i in ids if not words[i].get("shown") and i not in small_only]
        e = emphasis(words, plain) if plain else None
        weak = e is not None and keyword_score(words, e) <= 0 and len(_clean(words[e]["w"])) < 5 and _key(words[e]["w"]) not in BIG_WORDS
        if e is None or weak or any(st["t_in"] - 0.6 < words[e]["t0"] and words[ids[0]]["t0"] < max(words[g["i1"]]["t1"], st["items"][-1]["t"] + 0.6) for st, g in zip(stacks, groups, strict=True)):
            continue
        score = keyword_score(words, e) + (2.5 if _key(words[e]["w"]) in BIG_WORDS else 0.0)
        cands.append((score + (1.0 if k == 0 else 0.0), words[ids[0]]["t0"], k, e))
    heroes: dict[int, int] = {}

    def closes(e: int) -> bool:
        low = _fold(words[e]["w"]) if tr else _clean(words[e]["w"]).lower()
        return low in NEGATIONS and bool(re.search(r"[.!?]$", words[e]["w"]))

    def after_closing(j: int, k: int) -> bool:
        a, b = sorted((j, k))
        ea, eb = (heroes | {k: e})[a], (heroes | {k: e})[b]
        return closes(ea) and words[eb]["t0"] - words[ea]["t0"] >= 1.0

    late: set[int] = set()
    for _score, t, k, e in sorted(cands, key=lambda c: (-c[0], c[1])):
        if all(abs(t - words[free[j][0]]["t0"]) >= HERO_GAP_S or after_closing(j, k) for j in heroes):
            late |= {max(j, k) for j in heroes if abs(t - words[free[j][0]]["t0"]) < HERO_GAP_S}
            heroes[k] = e

    def type_px(part: list[int]) -> int:
        return min(chest, math.floor(width / _lead_em(_said(words, part))))

    bigs: list[dict] = []
    lines: list[list[int]] = []  # the words of every caption
    n_fill = 0
    for k, ids in enumerate(free):
        parts = [ids]
        if k in heroes:
            e = heroes[k]
            text = _bare(words[e]["w"])
            low = _fold(words[e]["w"]) if tr else _clean(words[e]["w"]).lower()
            root = re.split(r"['’]", text)[0]
            count = _number(root, tr=True) if tr else _number(text)
            text = root if tr and count else text
            if count:
                accent = {"text": text, "font": "black", "size": round(big * 1.1), "count": count, **LUXE_NUMBER}
            elif low in NEGATIONS:
                accent = {"text": upper(text, tr), "font": "black", "size": big, **LUXE_NEG}
                if not tr:
                    accent["strike_at"] = round(words[e]["t0"] + (0.15 if closes(e) else 0.3), 3)
            elif low in BIG_WORDS:
                accent = {"text": upper(text, tr), "font": "black", "size": round(big * 1.1), **LUXE_STRONG}
            elif _is_name(words, e):
                accent = {"text": text, "font": "serif", "size": big, "color": "#ffffff"}
            else:
                accent = {"text": text, "font": "serif", "size": big, **LUXE_FILLS[n_fill % len(LUXE_FILLS)]}
                n_fill += 1
            accent["t"] = words[e]["t0"]
            _fit([accent], width, max(1.0, lim_y1 - top), 1)
            before, after = [i for i in ids if i < e], [i for i in ids if i > e]
            stack, y = [accent], _behind(accent, person, box, most)
            layer = "front" if y is None else "back"
            if y is None:
                y = round(top + _reach(stack)[0])
            elif before:
                over = _small(words, before, min(small, max(floor, round(0.6 * accent["size"]))), width, "light")
                _fit(over, width, math.inf, least)
                up, _ = _reach([*over, accent])
                y_up = person["head_top"] - 8 + up - sum(_reach(over))
                if y_up - up - SLIDE >= lim_y0:
                    before, stack, y = [], [*over, accent], round(y_up)
            if accent["size"] >= 1.5 * chest and y + _reach(stack)[1] <= lim_y1:
                for ln in stack:
                    ln.setdefault("glow", SHADE)
                first = ids[0] if len(stack) > 1 and k not in late else e
                bigs.append({"id": f"ph{k}", "type": "combo", "layer": layer, "x": x_mid, "y": y, "maxWidth": round(width), "lines": stack, "t_in": round(max(0.0, words[first]["t0"] - 0.05), 3), "t_out": round(words[ids[-1]]["t1"] + 0.35, 3), "preset": "slideUp", "dur_in": 0.01, "sync": first})
                parts = [before, after]
        for part in parts:
            pairs = [part[a : a + 2] for a in range(0, len(part), 2)]
            if len(pairs) > 1 and len(pairs[-1]) == 1 and type_px(pairs[-2] + pairs[-1]) >= floor:
                pairs[-2:] = [pairs[-2] + pairs[-1]]
            lines += pairs

    def both(a: int, b: int) -> list[int] | None:
        """Two captions as one, with the big word between them, unless pills stand between them or it gets too small."""
        span = [i for i in range(lines[a][0], lines[b][-1] + 1)] if 0 <= a and b < len(lines) else []
        return span if span and not blocked & set(span) and type_px(span) >= floor else None

    n = 0
    while n < len(lines):
        until = words[lines[n + 1][0]]["t0"] if n + 1 < len(lines) else duration
        if until - words[lines[n][0]]["t0"] < LEAD_SOLO_S:
            if span := both(n, n + 1):
                lines[n : n + 2] = [span]
                continue
            if span := both(n - 1, n):
                n -= 1
                lines[n : n + 2] = [span]
        n += 1

    closing = {i: words[ids[-1]]["t1"] for ids in free for i in ids}
    leads: list[dict] = []
    for part in lines:
        t_in = round(max(0.0, words[part[0]]["t0"] - 0.05), 3)
        shown = [{"w": x, "t0": words[i]["t0"]} for i, x in zip(part, _said(words, part), strict=True)]
        leads.append({"id": f"cap{part[0]}", "type": "lead", "layer": "front", "font": "light", "x": x_mid, "y": y_cap, "size": type_px(part), "t_in": t_in, "t_out": round(max(closing[part[-1]] + 0.3, t_in + LEAD_SOLO_S), 3), "preset": "slideUp", "dur_in": 0.12, "sync": part[0], "words": shown})

    n_all = round(duration * fps)

    def stop(t: float) -> int:
        return _drawn(0.0, t, fps, n_all).stop

    def ends(es: list[dict]) -> dict[str, float]:
        """When each caption goes: when it is read, or when the next one takes its line."""
        starts = sorted(e["t_in"] for e in es)
        return {e["id"]: round(min(e["t_out"], next((x for x in starts if x > e["t_in"] + 1e-6), duration + 0.03) - 0.03, duration), 3) for e in es}

    cut_short: set[str] = set()
    out = ends(leads)
    if cuts:
        uncut = out
        leads = _at_cuts(leads, words, cuts, fps, chest, width, duration)
        cut_short = {e["id"] for e in leads if stop(e["t_out"]) < stop(uncut[e["id"].rpartition("_c")[0] or e["id"]])}
        out = ends(leads)
    for e in leads:
        soon = e["id"] in cut_short and stop(e["t_out"]) == stop(out[e["id"]])
        e["t_out"] = out[e["id"]]
        _in_time(e, LEAD_FLOOR_S if soon else LEAD_READ_S)

    taken = sorted([e["t_in"] for e in bigs] + [st["t_in"] for st in stacks])
    for e in bigs:
        acc = max(e["lines"], key=lambda ln: ln["size"])
        settle = acc["t"] + HERO_HOLD_S
        if acc.get("count"):
            settle = max(settle, acc["t"] + acc["count"]["dur"] + 0.5)
        if acc.get("strike_at") is not None:
            settle = max(settle, acc["strike_at"] + 0.22 + 0.5)
        nxt = next((x for x in taken if x > e["t_in"] + 1e-6), None)
        e["t_out"] = round(min(max(e["t_out"], settle + EXIT_S), nxt - 0.03 if nxt is not None else duration, duration), 3)
    for st in stacks:
        nxt = min((e["t_in"] for e in bigs if e["t_in"] > st["t_in"]), default=duration + 0.03)
        st["t_out"] = round(min(st["t_out"], nxt - 0.03), 3)
    if cta:
        stacks.append({"id": "cta0", "type": "pills", "layer": "front", "x": x_mid, "y": round(lim_y1 - PILL_PITCH / 2), "items": [{"text": cta["text"], "t": cta["t"], "icon": cta["icon"], "cta": True}], "t_in": round(max(0.0, cta["t"] - 0.1), 3), "t_out": round(duration, 3), "preset": "popIn", "dur_in": 0.01, "sync": cta["i0"]})
    if faces:
        _off_faces(leads, faces, fps, lim_y0, lim_y1 - chest, chest, face_rows=person["face_rows"])
        busy = [list(f) for f in faces]
        for e in leads:
            for f in _drawn(e["t_in"], e["t_out"], fps, len(busy)):
                busy[f].append([x0, e["y"] - chest, x1, e["y"] + chest])
        _off_faces([*bigs, *stacks], busy, fps, lim_y0, lim_y1, chest, face_rows=person["face_rows"])

        def covers(e: dict) -> bool:
            up, down = _reach(e["lines"]) if e["type"] == "combo" else [len(e["items"]) * PILL_PITCH / 2] * 2
            return e["layer"] == "front" and any(b[1] < e["y"] + down and e["y"] - up < b[3] for f in _drawn(e["t_in"], e["t_out"], fps, len(busy)) for b in busy[f])

        crowded = {heroes[int(e["id"][2:])] for e in bigs if covers(e)} | {g["i0"] for g, e in zip(groups, stacks, strict=False) if covers(e)}
        if crowded:
            return _luxe(words, duration, person, size, room, faces, fps, cuts, small_only | crowded)
    halos = []
    for e in bigs:
        if any(ln.get("count") for ln in e["lines"]):
            cy = (person["face_rows"][0] + person["face_rows"][1]) / 2
            r = min(0.3 * s, person["cx"] - x0 - 20, x1 - person["cx"] - 20, cy - lim_y0 - 20)
            if 2 * r >= _head(person)[1] - _head(person)[0]:
                halos.append({"id": f"halo{e['id']}", "type": "halo", "layer": "back", "x": round(person["cx"]), "y": round(cy), "radius": round(r), "t_in": e["t_in"], "t_out": e["t_out"], "preset": "draw", "dur_in": 0.2, "sync": e["sync"], **HALO})
    return [*stacks, *halos, *bigs, *leads]


def _basic_captions(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    words_max: int,
    cap_font_px: int | None = None,
) -> list[dict]:
    least = math.ceil(core.min_text_px(w, h))
    cap_size = cap_font_px or max(math.ceil(core.min_text_px(w, h) * 1.45), round(0.044 * min(w, h)))
    face_end = person["face_rows"][1]
    y_cap = round(min(face_end + 0.06 * h + cap_size / 2, lim_y1 - cap_size))

    def width_em(ids: list[int]) -> float:
        return _lead_em(_said(words, ids))

    def narrow(ids: list[int]) -> list[list[int]]:
        if len(ids) < 2 or least * width_em(ids) <= max_w:
            return [ids]
        half = (len(ids) + 1) // 2
        return [*narrow(ids[:half]), *narrow(ids[half:])]

    chunks = [part for ids in _hold(caption_chunks(words, words_max), words, duration, min_s=0.5) for part in narrow(ids)]
    els: list[dict] = []
    for k, ids in enumerate(chunks):
        t_in = round(max(0.0, words[ids[0]]["t0"] - 0.05), 3)
        nxt = words[chunks[k + 1][0]]["t0"] - 0.04 if k + 1 < len(chunks) else duration
        t_out = round(min(max(words[ids[-1]]["t1"] + 0.28, t_in + LEAD_SOLO_S), nxt, duration), 3)
        if t_out <= t_in:
            continue
        els.append({
            "id": f"cap{k}",
            "type": "lead",
            "layer": "front",
            "font": "light",
            "x": round(w / 2),
            "y": y_cap,
            "size": min(cap_size, math.floor(max_w / width_em(ids))),
            "t_in": t_in,
            "t_out": t_out,
            "preset": "slideUp",
            "dur_in": 0.12,
            "sync": ids[0],
            "words": [{"w": x, "t0": words[i]["t0"]} for i, x in zip(ids, _said(words, ids), strict=True)],
        })
        _in_time(els[-1])
    return els


class _Amount(NamedTuple):
    first: int  # the words it spans
    last: int
    text: str  # as it was said or written, without a Turkish case ending
    value: float
    currency: str


_SCALES = {"k": 1e3, "bin": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "milyon": 1e6, "million": 1e6, "bn": 1e9, "milyar": 1e9, "billion": 1e9}
_CURRENCIES = {
    "₺": "₺", "tl": "₺", "try": "₺", "lira": "₺",
    "$": "$", "usd": "$", "dolar": "$", "dollar": "$", "dollars": "$",
    "€": "€", "eur": "€", "euro": "€", "euros": "€", "avro": "€",
    "£": "£", "gbp": "£", "sterlin": "£",
}  # fmt: skip
_NUM = r"\d+(?:[.,]\d+)*"
_SCALED = rf"{_NUM}(?:\s?(?:{'|'.join(sorted(_SCALES, key=len, reverse=True))})(?!\w))?"
_ENDING = r"(?:['’]\w{1,6}|y?[ae]|[dt][ae]n?|l[iu]k|s[iu]|n[iu]n|l[ae]r\w*)?(?!\w)"
_AMOUNT = re.compile(
    rf"(?<![\w.,-])(?:([$€£₺])\s?|((?-i:TL|USD|EUR|GBP|TRY))\s)?({_SCALED}(?:\s{_SCALED})*)"
    rf"(?:\s?([$€£₺])|\s?((?-i:TRY)|TL|USD|EUR|GBP|lira|dolar|dollars?|euros?|avro|sterlin){_ENDING})?(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
_BETWEEN = r"(?:[-–—]|to|and|or|ile|ila|veya|ya da)"
_RANGE_ENDS = re.compile(rf"\d\S*(?:\s+\w+)?\s*{_BETWEEN}\s*$", re.IGNORECASE)
_RANGE_GOES_ON = re.compile(rf"\s*{_BETWEEN}\s*[$€£₺]?\s?\d", re.IGNORECASE)
_NUMBER_WORD = re.compile(rf"(?<!\w)(?:{'|'.join(_SCALES)}|hundred|yüz|buçuk|\d+)$", re.IGNORECASE)


def _digits(num: str) -> float | None:
    """48.500 and 48,500 are the same figure, 2,5 and 2.5 too. 1.299.50 is neither: None."""
    m = re.fullmatch(r"([1-9]\d{0,2}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?", num) or re.fullmatch(r"([1-9]\d{0,2}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?", num)
    return float(re.sub(r"\D", "", m.group(1)) + "." + (m.group(2) or "0")) if m else None


def _scaled_sum(body: str) -> float | None:
    """2,5 milyon, 12 milyon 500 bin. Several numbers in a row need falling scales, otherwise they are not one amount."""
    total, below = 0.0, math.inf
    for m in re.finditer(rf"({_NUM})(?:\s?([^\W\d]+))?", body):
        number = _digits(m.group(1))
        scale = _SCALES[core.fold_key(m.group(2))] if m.group(2) else 1.0
        if number is None or scale >= below or number * scale >= below:
            return None
        total, below = total + number * scale, scale
    return total


def _amounts(texts: list[str]) -> list[_Amount]:
    """Every amount of money in a run of words: 48.500 TL, $4.200, 2,5 milyon TL, €1,299.50.

    A range, a number without a currency and one that can be read in two ways give nothing:
    no figure is better than a wrong one.
    """
    line = " ".join(texts)
    starts = [0, *itertools.accumulate(len(t) + 1 for t in texts)]
    out: list[_Amount] = []
    for m in _AMOUNT.finditer(line):
        sign = next((g for g in m.group(1, 2, 4, 5) if g), None)
        before = line[: m.start()].rstrip()
        value = _scaled_sum(m.group(3))
        if not sign or value is None or _NUMBER_WORD.search(before) or _RANGE_ENDS.search(before) or _RANGE_GOES_ON.match(line, m.end()):
            continue
        end = max(m.end(k) for k in (3, 4, 5))
        first, last = (bisect.bisect_right(starts, at) - 1 for at in (m.start(), end - 1))
        out.append(_Amount(first, last, line[m.start() : end], value, _CURRENCIES[core.fold_key(sign)]))
    return out


@functools.lru_cache(maxsize=4096)
def _text_w(text: str, font: str, size: float) -> float:
    """Room that one line of plain text takes in a box, with 3 % to spare because browsers set letters a little differently."""
    text = unicodedata.normalize("NFC", text)
    return (_font(font).getlength(text) + sum(_borrowed(c, font) for c in text)) / 1000 * size * 1.03


def _glue(text: str) -> str:
    """Keep a figure and its unit on one line: 185 m², 2,5 milyon TL, +90 555 000 0000."""
    words = text.split()
    out = words[:1]
    for a, b in itertools.pairwise(words):
        unit = len(b) <= 3 or core.fold_key(_clean(b)) in {*_SCALES, *_CURRENCIES} or re.match(r"\(?\d", b)
        out.append(("\u00a0" if unit and re.search(r"\d", a) else " ") + b)
    return "".join(out)


def _wrap(text: str, face: str, size: float, width: float, cut: bool = False) -> list[str] | None:
    """Lines of about the same length, none wider than `width`. None when a word is too wide and may not be cut."""

    def lines(limit: float) -> list[str] | None:
        out = [""]
        for word in text.split(" "):
            joined = f"{out[-1]} {word}".strip(" ")
            if _text_w(joined, face, size) <= limit:
                out[-1] = joined
                continue
            if out[-1]:
                out.append("")
            while _text_w(word, face, size) > limit and len(word) > 1:
                if not cut:
                    return None
                k = next((k for k in range(len(word) - 1, 1, -1) if _text_w(word[:k], face, size) <= limit), 1)
                out[-1:] = [word[:k], ""]
                word = word[k:]
            out[-1] = word
        return out

    best = lines(width)
    for limit in range(round(width) - 8, 0, -8) if best and not cut else ():
        tighter = lines(limit)
        if not tighter or len(tighter) > len(best):
            break
        best = tighter
    return best


class _Stage(NamedTuple):
    """The one place where a preset shows its panels, one after the other."""

    x: int
    y: int
    w: float
    h: float
    small: int  # the smallest letters that can be read
    unit: float  # 1.0 in a picture that is 1080 px on its short side


def _stage(person: dict, w: int, h: int, max_w: float, top: float, bottom: float) -> _Stage:
    """The free band under the face, or the one above it when that is higher."""
    face_top, face_end = person["face_rows"]
    y0, y1 = max(((max(top, face_end + 4.0), bottom), (top, min(bottom, face_top - 4.0))), key=lambda band: band[1] - band[0])
    # A panel overshoots by 3 % when it pops in, and `_off_faces` wants 12 % and 12 px around it.
    return _Stage(round(w / 2), round((y0 + y1) / 2), max_w / 1.03 - 12, max(0.0, (y1 - y0 - 24) / 1.12), math.ceil(core.min_text_px(w, h)), min(w, h) / 1080)


def _fit_rows(st: _Stage, rows: list[tuple[str, str, float, str]], width: float) -> tuple[list[dict], int] | None:
    """Rows of (text, font, size, colour) as lines and their height, made smaller together until all of the text fits.

    Letters up to a fifth smaller are fine when that saves a line.
    """
    found: list[tuple[int, int, list[dict], int]] = []
    for step in range(25):
        lines: list[dict] = []
        for text, face, size, color in rows:
            px = max(st.small, round(size * st.unit * (1 - 0.04 * step)))
            parts = _wrap(_glue(text), face, px, width, cut=step == 24 and not found)
            if parts is None:
                break
            lines += [{"text": part, "font": face, "size": px, "color": color} for part in parts]
        else:
            tall = round(sum(ln["size"] * 0.96 + 8 for ln in lines) - 4)
            if tall <= st.h:
                found.append((len(lines), step, lines, tall))
        if found and step >= found[0][1] + 5:
            break
    return min(found)[2:] if found else None


def _block(st: _Stage, rows: list[tuple[str, str, float, str]]) -> dict | None:
    """Text on the footage, with a dark glow so that it can be read on a bright picture."""
    fitted = _fit_rows(st, rows, st.w)
    return fitted and {"type": "combo", "lines": [{**ln, "glow": "rgba(0,0,0,0.9)"} for ln in fitted[0]], "maxWidth": round(st.w + 12), "h": fitted[1]}


def _fact(st: _Stage, label: str, value: str) -> dict | None:
    return _block(st, [*([(label, "sans", 44, "#e2e8f0")] if label else []), (value, "black", 150, "#ffffff")])


def _title(st: _Stage, text: str) -> dict | None:
    """The headline in 3D letters that fly in, on as many lines as it needs. They end up 6 % larger than their size."""
    fitted = _fit_rows(st, [(text, "black", 104, "#ffffff")], st.w / 1.06)
    if not fitted:
        return None
    lines, tall = fitted
    return {
        "type": "text3d",
        "mode": "flythrough",
        "words": [{"text": ln["text"], "color": ln["color"]} for ln in lines],
        "size": lines[0]["size"],
        "extrude": max(3, round(12 * st.unit)),
        "perspective": 920,
        "h": tall,
    }


def _rows(st: _Stage, rows: list[tuple[str, str]], sizes: list[tuple[str, float, str]], cta: bool = False) -> dict | None:
    """Rows of (text, icon) as pills, or as plain text where pills of their fixed size do not fit."""
    if len(rows) > 4:
        return None
    tall = 82 * len(rows) - 14
    if st.small > 34 or tall > st.h or any(_text_w(text, "sans", 34) + 97 > st.w for text, _ in rows):
        return _block(st, [(text if cta or len(rows) == 1 else f"• {text}", *size) for (text, _), size in zip(rows, sizes, strict=True)])
    if len(rows) == 1:
        return {"type": "pill", "text": rows[0][0], "icon": rows[0][1], "h": tall}
    return {"type": "pills", "items": [{"text": text, "icon": icon, **({"cta": True} if cta and not k else {})} for k, (text, icon) in enumerate(rows)], "h": tall}


def _pages(items: list, build: Callable[[list], dict | None]) -> list[dict | None]:
    """As many items on one panel as fit, the rest on the next ones."""
    out, page = [], items[:1]
    for item in items[1:]:
        if build([*page, item]):
            page = [*page, item]
        else:
            out.append(build(page))
            page = [item]
    return [*out, build(page)] if page else []


class _Panel(NamedTuple):
    name: str  # the line of the brief it shows; empty for something that was said
    el: dict | None  # None when it does not fit the stage
    main: bool = False  # goes first when time is short, and may then be shown more briefly
    word: int | None = None  # the word it belongs to


def _shown_s(p: _Panel) -> tuple[float, float]:
    """The shortest time in which a panel can be read, and a comfortable one."""
    el = p.el or {}
    if "cards" in el:
        return CARD_S * len(el["cards"]), 1.5 * len(el["cards"])
    parts = [el, *(x for key in ("lines", "words", "items", "messages", "bars", "strips") if isinstance(el.get(key), list) for x in el[key])]
    letters = sum(len(str(x.get(key) or "")) for x in parts for key in ("text", "headline", "accent", "query", "value", "suffix", "user", "label", "caption"))
    return max(0.6, 0.25 + letters / 30), max(1.0, 0.5 + letters / 20)


def _sequence(panels: list[_Panel], closing: _Panel | None, st: _Stage, duration: float, words: list[dict], notes: list[str]) -> list[dict]:
    """Show the panels one after the other in one place, each long enough to be read.

    A panel that belongs to a word starts with it, the closing ends with the clip, and the others
    share the time in between, in their order. What is written in the brief goes before what is only
    said, and what finds no room is named in `notes`.
    """
    gap, cap = 0.04, 3.0 if words else 4.0
    every = [p for p in (*panels, closing) if p and p.el]
    last = len(every) - 1 if closing and closing.el else None
    times = [_shown_s(p) for p in every]
    slots: list[tuple[float, list[int]]] = [(0.0, [])]
    end = duration - (times[last][0] + gap if last is not None else 0.0)
    free = [k for k, p in enumerate(every) if p.word is None and k != last]
    for k in sorted((k for k, p in enumerate(every) if p.word is not None), key=lambda k: every[k].word or 0):
        at, (before, inside) = max(0.0, words[every[k].word or 0]["t0"] - 0.05), slots[-1]
        if end - at >= times[k][0] + gap and (not inside or at - before >= times[inside[0]][0] + gap):
            slots.append((at, [k]))
        elif every[k].name:
            free.append(k)
    timed = {inside[0] for _, inside in slots[1:]}
    if last is not None:
        slots[-1][1].append(last)
    ends = [*(at for at, _ in slots[1:]), duration]
    left = []
    for k in sorted(free, key=lambda k: (not every[k].main, k)):
        slot = next((s for s, b in zip(slots, ends, strict=True) if sum(times[j][not (every[k].main or every[j].main)] + gap for j in [*s[1], k]) <= b - s[0]), None)
        if slot:
            slot[1].append(k)
        else:
            left.append(every[k].name)
    spoken = [p for p in every if not p.name]
    if left and spoken:
        return _sequence([p for p in panels if p is not spoken[-1]], closing, st, duration, words, notes)
    large = [p.name for p in (*panels, closing) if p and not p.el and p.name]
    if large:
        notes.append(f"These lines of the brief do not fit a picture of this size and are not in the video: {', '.join(dict.fromkeys(', '.join(large).split(', ')))}. Use fewer words, or a larger size such as 1080x1920.")
    if left:
        notes.append(f"The clip is too short for these lines of the brief, so they are not in the video: {', '.join(dict.fromkeys(', '.join(left).split(', ')))}. Make it longer, or remove lines you do not need.")
    out: list[dict] = []
    for (a, inside), b in zip(slots, ends, strict=True):
        if not inside:
            continue
        inside.sort(key=lambda k: (k not in timed, k))
        short, long = (sum(times[k][pace] for k in inside) for pace in (0, 1))
        ease = (b - a - gap * len(inside) - short) / (long - short)
        lengths = [min(max(cap, times[k][1]), times[k][0] + (times[k][1] - times[k][0]) * ease) for k in inside]
        pause = (b - a - sum(lengths)) / max(1, len(inside) - (last in inside))
        t = a
        for k, length in zip(inside, lengths, strict=True):
            t = b - length if k == last else t
            out.append(_timed(every[k], st, len(out), t, t + length, k in timed))
            t += length + pause
    return out


def _timed(p: _Panel, st: _Stage, n: int, t_in: float, t_out: float, synced: bool) -> dict:
    """The element of a panel in its window. Messages and pills come in one by one during the first half."""
    el = {"id": f"fact{n}", "layer": "front", "x": st.x, "y": st.y, "preset": "popIn", **(p.el or {}), "t_in": round(t_in, 3), "t_out": round(t_out, 3)}
    for key in ("lines", "words", "items", "messages"):
        if key in el:
            step = 0.1 if key in ("lines", "words") else (t_out - t_in) * 0.5 / len(el[key])
            el[key] = [{**x, "t": round(t_in + i * step, 3)} for i, x in enumerate(el[key])]
    return {**el, "sync": p.word} if synced else el


_LABELS = {"price": ("Price", "Fiyat"), "area": ("Area", "Alan"), "rooms": ("Layout", "Oda"), "location": ("Location", "Konum"), "floor": ("Floor", "Kat")}
_ENGLISH = {"the", "and", "of", "with", "for", "your", "our", "you", "is", "to", "in", "from", "near"}


def _in_turkish(direction: dict, words: list[dict]) -> bool:
    """The language of the few words the presets add. The brief says it, or its text shows it, or the speech does.

    Places and names are left out of the text: a Turkish street does not make a listing Turkish.
    """
    if direction.get("language"):
        return direction["language"] == "tr"
    lines = [direction.get(k) or "" for k in ("headline", "price", "target", "cta")] + (direction.get("features") or [])
    texts = " ".join(map(str, [*lines, *(c.get("label", "") for c in direction.get("callouts") or [])])).split()
    keys = {core.fold_key(_clean(t)) for t in texts}
    hits = sum(bool(TR_LETTERS & set(t)) or core.tr_lower(_clean(t)) in TR_MARKERS | TR_COMMON for t in texts)
    return not keys & _ENGLISH and (hits >= 2 or is_turkish(words))


def _caps(text: str, tr: bool) -> str:
    """Capitals by the rules of the language: İSTANBUL İÇİNDE. A word with Turkish letters follows them in any text."""
    return " ".join(upper(t, tr or bool(set("ığşİĞŞ") & set(t))) for t in text.split(" "))


def _key_name(direction: dict, field: str) -> str:
    """The key of a field as the person wrote it in the brief."""
    return (direction.get("keys") or {}).get(field) or {"cta": "CTA"}.get(field, field.capitalize())


def _closing(st: _Stage, direction: dict) -> _Panel | None:
    """What to do and whom to call, at the end of the clip: on one row when it fits, the phone number is never cut."""
    parts = [(str(direction[k]).strip(), "phone" if k == "phone" else "spark") for k in ("cta", "agent", "phone") if str(direction.get(k) or "").strip()]
    if not parts:
        return None
    phone, head = [p for p in parts if p[1] == "phone"], [p for p in parts if p[1] != "phone"]

    def one(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return [(" · ".join(text for text, _ in rows), rows[-1][1])] if rows else []

    choices = (one(parts), one(head) + phone, parts)
    rows = next((c for c in choices if all(_text_w(text, "sans", 34) + 97 <= st.w for text, _ in c)), parts)
    sizes = [("black", 88, "#7dd3fc") if icon == "phone" else ("sans", 44 if k else 64, "#ffffff") for k, (_, icon) in enumerate(rows)]
    el = _rows(st, rows, sizes, cta=True)
    return _Panel(", ".join(_key_name(direction, k) for k in ("cta", "agent", "phone") if direction.get(k)), el and {"id": "cta_pill", **el})


def _widget(st: _Stage, kind: str, wide: float, tall: float, **data: object) -> dict | None:
    """An ad widget. Its letters have one size, so it only goes where that can be read and the panel fits."""
    if wide > st.w or tall > st.h or st.small > 32:
        return None
    return {"type": "ad_widget", "widget": kind, "w": round(max(wide, min(420, st.w))), "h": round(tall), **data}


def _counter(st: _Stage, label: str, value: str) -> dict | None:
    """A figure that counts up and ends exactly as it was written. Only its first group of digits moves."""
    if len(re.findall(_NUM, value)) != 1:
        return None
    digits = re.search(r"[1-9]\d*|\d", value)
    a = digits.start()
    b = a + (len(digits.group()) % 3 or 3)
    wide = max(_text_w(label, "sans", 32), _text_w(value, "black", 66)) + 51
    return _widget(st, "balance", wide, 278, headline=label, target=int(value[a:b]), prefix=value[:a], suffix=value[b:])


def _search(st: _Stage, label: str, query: str) -> dict | None:
    bar = _widget(st, "searchbar", _text_w(f"{query}|", "sans", 34) + 150, 131, query=query)
    return bar or (_fact(st, label, f"“{query}”") if label else None)


def _clock(st: _Stage, label: str, value: str) -> dict | None:
    wide = 170 + max(_text_w(label, "sans", 32), _text_w(value, "black", 44))
    return _widget(st, "clock", wide, 165, headline=label, value=value) or _fact(st, label, value)


def _chart(st: _Stage, title: str, bars: list[dict]) -> dict | None:
    column = max(60.0, *(_text_w(b["label"], "sans", 32) for b in bars))
    wide = max(_text_w(title, "sans", 34), len(bars) * (column + 18) - 18) + 51
    return _widget(st, "bar_chart", wide, 265, headline=title or "\u00a0", bars=bars)


def _bars(chart: dict, notes: list[str]) -> list[dict]:
    """The bars of a chart with their values as numbers. One value that is not a number would make the others wrong."""
    out = []
    for bar in chart["bars"]:
        figure = re.fullmatch(rf"[^\d-]*({_SCALED}(?:\s{_SCALED})*)\D*", str(bar["value"]), re.IGNORECASE)
        value = _scaled_sum(figure.group(1)) if figure else None
        if value is None:
            notes.append(f"The chart is not in the video: its value {str(bar['value'])!r} is not a number. Write it like 1200, 12,5 or 2.5M.")
            return []
        out.append({"label": str(bar["label"]), "value": value})
    return out


def _bubbles(st: _Stage, kind: str, items: list[dict]) -> dict | None:
    """A chat or a list of comments, with room for every line of every message."""
    wide = min(680.0, st.w)
    room, lead = (0.85 * (wide - 51) - 44, 28) if kind == "chat" else (wide - 89, 30)
    tall = 39.0
    for item in items:
        lines = _wrap(item["text"], "sans" if kind == "chat" else "regular", 32, room)
        user = _wrap(item["user"], "sans", 32, room) if item.get("user") else []
        if lines is None or user is None:
            return None
        tall += lead + 48 * (len(lines) + len(user)) + 12
    return _widget(st, kind, wide, tall, **{"messages" if kind == "chat" else "items": items})


def _captioned(words: list[dict], duration: float, person: dict, w: int, h: int, max_w: float, lim_y0: float, lim_y1: float, words_max: int, top: float = 0) -> tuple[list[dict], _Stage]:
    """Captions along the bottom of the safe area, and the stage for the panels above them."""
    captions = _basic_captions(words, duration, person, w, h, max_w, lim_y0, lim_y1, words_max)
    cap_px = max((c["size"] for c in captions), default=0)
    for c in captions:
        c["y"] = round(lim_y1 - cap_px)
    return captions, _stage(person, w, h, max_w, max(top, lim_y0), lim_y1 - cap_px - max(36, cap_px * 0.72 + 2) if captions else lim_y1)


def _stretch(elements: list[dict], types: set[str], duration: float) -> None:
    """Keep the large scenes on the screen until the next panel comes, instead of leaving a gap."""
    for e in (e for e in elements if e["type"] in types):
        e["t_out"] = round(min((o["t_in"] - 0.04 for o in elements if o["t_in"] > e["t_in"]), default=duration), 3)


def _facts(direction: dict, tr: bool, skip: Container[str] = ()) -> list[tuple[str, str, str]]:
    """(key, title, value) of every fact of the brief, the most asked for first. A feature is a title without a value."""
    out = [("cards", str(c["title"]), str(c.get("value") or "")) for c in direction.get("cards") or []]
    out += [(k, _LABELS[k][tr], str(direction[k]).strip()) for k in _LABELS if direction.get(k)]
    out += [("features", str(x), "") for x in direction.get("features") or []]
    return [f for f in out if f[0] not in skip]


def _fact_rows(st: _Stage, direction: dict, facts: list[tuple[str, str, str]]) -> list[_Panel]:
    """Facts as rows of text, up to four at a time."""
    panels = []
    for page in range(0, len(facts), 4):
        part = facts[page : page + 4]
        names = ", ".join(dict.fromkeys(_key_name(direction, field) for field, _, _ in part))
        rows = [(f"{title}: {value}" if value else title, "check" if field in ("features", "cards") else "home") for field, title, value in part]
        panels += [_Panel(names, el) for el in _pages(rows, lambda rows: _rows(st, rows, [("sans", 56, "#ffffff")] * len(rows)))]
    return panels


_WIDGETS = {
    "balance": ("target", "Target: $48,500"),
    "searchbar": ("search", "Search: best bakery near me"),
    "clock": ("clock", "Clock: Delivery = 30 min"),
    "bar_chart": ("chart", "Chart: Orders | Jan=120 | Feb=240"),
    "chat": ("chat", "Chat: Are you open on Sunday? | Yes, from nine to five"),
    "comments": ("comments", "Comments: @ayse: Best bread in town | @mert: I come every day"),
}


def _ad_pro(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
    notes: list[str],
) -> list[dict]:
    """Social ad: a 3D title, then the facts of the brief and the amounts that are said, one panel at a time, over captions."""
    tr = _in_turkish(direction, words)
    captions, st = _captioned(words, duration, person, w, h, max_w, lim_y0, lim_y1, 3)
    said = [a for a in _amounts([str(x["w"]) for x in words]) if not any(x.get("unsure") for x in words[a.first : a.last + 1])]

    def when_said(value: str) -> int | None:
        """The word at which an amount of the brief is spoken. It is shown then, and only once."""
        own = [(a.value, a.currency) for a in _amounts(value.split())][:1]
        same = [a for a in said if [(a.value, a.currency)] == own]
        said[:] = [a for a in said if a not in same]
        return same[0].first if same else None

    asked = [k for k in direction.get("widgets") or [] if k in _WIDGETS]
    given = {k: str(direction[k]).strip() for k in ("headline", "price", "target", "search") if str(direction.get(k) or "").strip()}
    panels: list[_Panel] = []

    def add(field: str, *els: dict | None, main: bool = False, word: int | None = None) -> None:
        panels.extend(_Panel(_key_name(direction, field), el, main, word) for el in els)

    if "headline" in given:
        add("headline", _title(st, given["headline"]), main=True)
    if "price" in given:
        label, count = _LABELS["price"][tr], "balance" in asked and "target" not in given
        add("price", (count and _counter(st, label, given["price"])) or _fact(st, label, given["price"]), main=True, word=when_said(given["price"]))
    if "target" in given:
        label = _key_name(direction, "target")
        label = _caps(label[:1], tr) + label[1:]
        add("target", _counter(st, label, given["target"]) or _fact(st, label, given["target"]), main=True, word=when_said(given["target"]))
    question = next((s for s in _sentences(words) if words[s[-1]]["w"].endswith("?") and not any(words[i].get("unsure") for i in s)), None)
    for kind in dict.fromkeys([*asked, *_WIDGETS]):
        field, example = _WIDGETS[kind]
        data = direction.get(field)
        if kind == "searchbar" and "search" in given:
            add(field, _search(st, _key_name(direction, field), given["search"]))
        elif kind == "searchbar" and question:
            panels.append(_Panel("", _search(st, "", " ".join(words[i]["w"] for i in question)), word=question[0]))
        elif kind == "clock" and data:
            add(field, _clock(st, str(data["headline"]), str(data["value"])))
        elif kind == "bar_chart" and data:
            bars = _bars(data, notes)
            if bars:
                add(field, _chart(st, str(data["headline"]), bars))
        elif kind in ("chat", "comments") and data:
            add(field, *_pages(data, lambda page, kind=kind: _bubbles(st, kind, page)))
        elif kind in asked and not (given.keys() & {"price", "target"} if kind == "balance" else data):
            notes.append(f"The brief asks for the widget {kind} but has no data for it, so it is not in the video. Add a line such as: {example}")
    panels += _fact_rows(st, direction, _facts(direction, tr, skip={"price"}))
    panels += [_Panel("", _fact(st, "", a.text), word=a.first) for a in said]

    elements = _sequence(panels, _closing(st, direction), st, duration, words, notes)
    until = min([3, *(a.first for a in _amounts([str(x["w"]) for x in words])), *(i for i, x in enumerate(words) if x.get("unsure"))])
    opening = _fit_rows(st._replace(h=110 * st.unit), [(_caps(" ".join(_bare(x["w"]) for x in words[:until]), tr), "black", 108, "#ffffff")], max_w / 1.09 - 12)
    if words[:until] and "headline" not in given and opening and duration >= 0.6:
        t_in = round(max(0.0, words[0]["t0"] - 0.05), 3)
        lines, tall = opening
        elements.insert(0, {
            "id": "t3d_open",
            "type": "text3d",
            "layer": "back",
            "mode": "flythrough",
            "x": st.x,
            "y": round(max(lim_y0 + tall / 2 + 8, min(person["head_top"] + 45, person["face_rows"][1] - 20))),
            "size": lines[0]["size"],
            "extrude": max(3, round(12 * st.unit)),
            "perspective": 920,
            "words": [{"text": ln["text"], "t": words[0]["t0"], "color": ln["color"]} for ln in lines],
            "t_in": t_in,
            "t_out": round(min(duration, t_in + 1.5), 3),
            "preset": "popIn",
            "sync": 0,
        })
    return elements + captions


# A sum of money is the price only when the words right before it say so. "The price includes $5,000 of furniture" and "the
# taxes are $3,200" name no price, and nor is a garden the home.
_PRICE_SAID = re.compile(
    r"\b(?:(?:price|priced|asking|listed|for sale)(?: (?:of|for) (?:this|the|our) (?:home|house|property|flat|apartment|villa|residence|condo|place))?"
    r"(?: (?:is|at|for|of|set|now|today|currently|just|only|exactly))*"
    r"|at|(?:fiyat\w*|satılık|satış\w*)(?: (?:şu an|şimdi|bugün|sadece|yalnızca|tam))*)$",
    re.IGNORECASE,
)
_NO_PRICE = re.compile(
    r"\b(rent\w*|leas\w*|deposit|down|tax\w*|fees?|dues|hoa|insurance|month\w*|year\w*|annual\w*|week\w*|nights?|nightly|per|save\w*|spent|"
    r"invested|not|similar|comparable|next door|neighbou?r\w*|cash ?back|değil|benzer|komşu\w*|discount\w*|cheaper|less|more|under|below|above|over|was|were|used to|starting|from|"
    r"kira\w*|depozito\w*|kapora\w*|peşinat\w*|taksit\w*|aidat\w*|vergi\w*|masraf\w*|sigorta\w*|ay|ayda|aylık|yıl|yılda|yıllık|hafta\w*|gece\w*|"
    r"indirim\w*|ucuz\w*|önce|eski|altında|üstünde|başlayan|itibaren)\b",
    re.IGNORECASE,
)
_PART_OF_HOME = re.compile(
    r"\b(garden|yard|terrace|balcony|patio|deck|plot|land|lot|garage|basement|attic|pool|kitchen|living room|bathroom|office|shop|"
    r"bahçe\w*|teras\w*|balkon\w*|arsa\w*|arazi\w*|garaj\w*|bodrum\w*|havuz\w*|mutfa\w*|salon\w*|banyo\w*|depo\w*|ofis\w*|dükk[aâ]n\w*)\b",
    re.IGNORECASE,
)
# "Two bedrooms downstairs" counts one floor, not the home.
_PART_OF_ROOMS = re.compile(r"\b(upstairs|downstairs|(?:ground|first|second|third|top|upper|lower|each) (?:floor|level)|üst kat\w*|alt kat\w*|her katta)\b", re.IGNORECASE)


def _by_sentence(words: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = [[]]
    for x in words:
        out[-1].append(x)
        if str(x["w"]).rstrip("\"'”’)").endswith((".", "!", "?", "…")):
            out.append([])
    return [s for s in out if s]


def _spoken_price(sentence: list[dict]) -> str | None:
    texts, start = [str(x["w"]) for x in sentence], 0
    for a in _amounts(texts):
        before = " ".join(_bare(t) for t in texts[start : a.first])
        rest = [] if texts[a.last].endswith((",", ";")) else texts[a.last + 1 : a.last + 3]
        after = re.split(r"\b(?:and|but|ve|ama)\b", " ".join(_bare(t) for t in rest), maxsplit=1, flags=re.IGNORECASE)[0]
        start = a.last + 1
        if any(x.get("unsure") for x in sentence[a.first : a.last + 1]) or _NO_PRICE.search(f"{before} . {after}"):
            continue
        if _PRICE_SAID.search(before) or re.match(r"fiyat|satılık", after, re.IGNORECASE):
            return a.text
    return None


def _spoken_facts(words: list[dict], known: set[str], tr: bool) -> list[tuple[str, str, str]]:
    """Price, size and rooms of a home, as they were said. When two values were said for one of them, it is left out."""
    said = _by_sentence(words)
    found = {"price": {p for s in said if (p := _spoken_price(s))}}
    for field, part, form in (
        ("area", _PART_OF_HOME, r"(?<![\w.,])(\d{2,5}(?:[.,]\d+)?\s?(?:m2|m²|metrekare|square (?:met(?:er|re)s?|f(?:ee|oo)t)|sq\s?(?:ft|m)))(?!\w)"),
        ("rooms", _PART_OF_ROOMS, r"(?<![\w.,+])([1-9]\+[0-2]|\d{1,2} (?:bed(?:room)?s?|oda)|\d{1,2}br)(?!\w)"),
    ):
        lines = [" ".join("" if x.get("unsure") else _bare(x["w"]) for x in s) for s in said]
        found[field] = {m.group(1) for line in lines if not part.search(line) for m in re.finditer(form, line, re.IGNORECASE)}
    return [("", _LABELS[f][tr], values.pop()) for f, values in found.items() if len(values) == 1 and f not in known]


def _deck(st: _Stage, facts: list[tuple[str, str, str]], badges: dict[str, str]) -> dict | None:
    """Cards that turn around the middle of the stage, wide and high enough for all of their text."""
    if not facts or st.small > 32:
        return None
    type_of = {"title": ("sans", 32), "value": ("black", 38), "badge": ("sans", 32)}
    line = {"title": 35.2, "value": 38.0, "badge": 48.0}
    cards = [{k: v for k, v in (("title", title), ("value", value), ("badge", badges.get(title))) if v} for _, title, value in facts]
    texts = [(k, v) for c in cards for k, v in c.items()]
    longest = max(_text_w(word, *type_of[k]) for k, v in texts for word in _glue(v).split(" "))
    inner = max(170.0, min(max(_text_w(v, *type_of[k]) for k, v in texts), max(longest, 0.5 * st.w - 60))) + 1
    wide = inner + 60  # its padding and border, and the padding of the badge
    cards = [{k: v if _text_w(v, *type_of[k]) <= inner else _glue(v) for k, v in c.items()} for c in cards]
    tall = max(sum(len(_wrap(v, *type_of[k], inner) or [""]) * line[k] + 7 for k, v in c.items()) + (8 if "badge" in c else 0) + 34 for c in cards)
    zoom = max(1.0, min(1.8, 0.75 * st.w / (1.06 * wide), 0.8 * st.h / (1.06 * tall)))
    radius = min(0.26 * st.w, (st.w - wide * zoom) / 2)
    tilt = min(0.22, (st.h / 2 - 0.53 * tall * zoom) / max(radius, 1))
    if radius < 0 or tilt < 0.02:
        return None
    return {"id": "orb0", "type": "orbit_cards", "layer": "both", "w": math.ceil(wide), "h": math.ceil(tall), "radius": max(1, math.floor(radius)), "tilt": round(tilt, 3), "zoom": round(zoom, 3), "cards": cards}


def _turn(deck: dict) -> None:
    """Bring every card to the front once, in its order, for the same time each."""
    each = (deck["t_out"] - deck["t_in"]) / len(deck["cards"])
    for k, card in enumerate(deck["cards"]):
        card["t"] = round(deck["t_in"] + k * each, 3)


def _realtor_3d(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
    notes: list[str],
) -> list[dict]:
    """Property tour: a 3D headline, the facts on turning cards, the contact at the end, and room names above."""
    tr = _in_turkish(direction, words)
    rooms, unit = direction.get("callouts") or [], min(w, h) / 1080
    # A room name rises a little while it fades out and needs that room as well.
    lane = max(72.0, 92 * unit) + SLIDE if rooms else 0.0
    captions, st = _captioned(words, duration, person, w, h, max_w, lim_y0, lim_y1, 2, lim_y0 + lane)
    headline = str(direction.get("headline") or "").strip()
    closing = _closing(st, direction)
    panels = [_Panel(_key_name(direction, "headline"), _title(st, headline), main=True)] if headline else []

    facts = _facts(direction, tr)
    facts += _spoken_facts(words, {f[0] for f in facts} | ({"price", "area", "rooms"} if direction.get("cards") else set()), tr)
    if not (facts or panels or closing or rooms or words):
        notes.append("There is no brief and no speech, so there is nothing to show. Add lines such as: Headline: Sea-view flat, Price: $420,000, Area: 145 m², Phone: +90 555 000 0000")
        return []
    badges = {str(c["title"]): str(c["badge"]) for c in direction.get("cards") or [] if c.get("badge")}
    left = duration - sum(_shown_s(p)[0] + 0.04 for p in (*panels, closing) if p and p.el)
    decks = [facts[:n] for n in range(min(4, len(facts), max(1, int(left / CARD_S))), 0, -1)]
    on_cards, deck = next(((part, el) for part in decks if (el := _deck(st, part, badges))), ([], None))
    if deck:
        panels.append(_Panel(", ".join(dict.fromkeys(_key_name(direction, f[0]) for f in on_cards if f[0])), deck, main=True))
    panels += _fact_rows(st, direction, facts[len(on_cards) :])
    elements = _sequence(panels, closing, st, duration, words, notes)
    _stretch(elements, {"orbit_cards"}, duration)

    deck = next((e for e in elements if e["type"] == "orbit_cards"), None)
    if deck:
        _turn(deck)
    a = max((e["t_out"] for e in elements if e["type"] == "text3d"), default=0.0)
    b = min((e["t_in"] - 0.04 for e in elements if e["type"] != "text3d"), default=duration)
    # The ribbon has 26 places for letters. It fills the time without a panel; behind the cards nobody could read it.
    name = next((t for t in (_caps(str(direction.get(k) or "").strip(), tr) for k in ("headline", "location")) if 0 < len(t) <= 26), "")
    if name and not deck and b - a >= 0.6:
        text = "   •   ".join([name] * ((26 + 7) // (len(name) + 7))).ljust(26)
        elements.insert(0, {
            "id": "rib0",
            "type": "ribbon3d",
            "layer": "back",
            "text": text,
            "x": st.x,
            "y": st.y,
            "radius": max(48, min(round(0.28 * w), round(st.w / 2.3))),
            "h": round(min(460 * unit + 60, st.h)),
            "turns": 1.15,
            "speed": 0.25,
            "tint": "rgba(56,189,248,0.28)",
            "t_in": round(a, 3),
            "t_out": round(b, 3),
            "preset": "draw",
            "dur_in": 0.25,
        })

    above, missed = st._replace(y=round(lim_y0 + (lane + SLIDE) / 2), h=lane - SLIDE), []
    for k, room in enumerate(rooms):
        start, label = float(room["t"]), str(room["label"]).strip()
        until = min(float(rooms[k + 1]["t"]) - 0.05 if k + 1 < len(rooms) else duration, duration)
        el = _rows(above, [(label, "home")], [("sans", 44, "#ffffff")])
        if not el or until - start < 0.45:
            missed.append(f"{start:g}={label}")
            continue
        elements.append(_timed(_Panel("", {"id": f"room_{k}", **el, "preset": "slideUp"}), above, k, start, min(until, start + max(2.2, 0.5 + len(label) / 15)), False))
    if missed:
        notes.append(f"These room names are not in the video: {', '.join(missed)}. A name needs half a second before the next one or the end of the clip, and has to fit the width of the picture.")
    return elements + captions


def _collage(st: _Stage, layer: str, headline: str, accent: str, strips: list[dict]) -> dict | None:
    """A paper collage as high as its text needs. Its letters have one size, so it only goes where they can be read."""
    if st.small > 32 or not strips or len(strips) > 4:
        return None
    wide = min(740.0, st.w)
    column = (wide - 48 - 12) / 2 - 28
    head = _wrap(_glue(headline), "black", 44, wide - 48)
    mark = _wrap(_glue(accent), "serif", 38, wide - 68) if accent else []
    papers = [(_wrap(_glue(s["label"]), "black", 32, column), _wrap(_glue(s["caption"]), "regular", 32, column) if s["caption"] else []) for s in strips]
    if head is None or mark is None or any(label is None or caption is None for label, caption in papers):
        return None
    heights = [24 + 34 * len(label or []) + 48 * len(caption or []) for label, caption in papers]
    tall = 40 + 44 * len(head) + (12 + 52 * len(mark) if mark else 0) + sum(max(heights[k : k + 2]) + 24 for k in range(0, len(heights), 2)) + 8
    if tall > st.h:
        return None
    strips = [{"label": _glue(s["label"]), "caption": _glue(s["caption"])} for s in strips]
    return {"id": "col0", "type": "collage_scene", "layer": layer, "w": round(wide), "h": round(max(tall, min(260.0, st.h))), "headline": _glue(headline), "accent": _glue(accent), "strips": strips}


def _opening_words(words: list[dict], limit: int) -> str:
    """The first sentence as it was said. A longer one ends in an ellipsis, so that nobody takes a part for the whole."""
    sentence = next((s for s in _sentences(words) if not any(words[i].get("unsure") for i in s)), [])
    texts = [words[i]["w"] for i in sentence]
    n = next((n for n in range(len(texts), 0, -1) if len(" ".join(texts[:n])) <= limit), min(1, len(texts)))
    return " ".join(texts) if n == len(texts) else " ".join(texts[:n]).rstrip(",;:–—- ") + "…"


def _vox_collage(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
    notes: list[str],
) -> list[dict]:
    """Paper collage: a headline, one highlighted figure and strips of paper with the facts, over captions."""
    tr = _in_turkish(direction, words)
    captions, st = _captioned(words, duration, person, w, h, max_w, lim_y0, lim_y1, 3)
    # A body that fills the frame would hide a collage behind it. Without a speaker both layers look the same.
    layer = "front" if person.get("head_w") else "back"
    marked = next((k for k in ("price", "target") if direction.get(k)), "")
    accent = str(direction[marked]).strip() if marked else next((a.text for a in _amounts([str(x["w"]) for x in words]) if not any(x.get("unsure") for x in words[a.first : a.last + 1])), "")
    facts = _facts(direction, tr, skip={marked})
    if marked == "price" and direction.get("target"):
        facts.insert(0, ("target", _caps(_key_name(direction, "target")[:1], tr) + _key_name(direction, "target")[1:], str(direction["target"]).strip()))
    given = str(direction.get("headline") or "").strip()
    headline = given or _opening_words(words, 60)
    strips = [{"label": title, "caption": value} if field == "cards" or not value else {"label": value, "caption": title} for field, title, value in facts]
    if words and not facts:
        first = {core.fold_key(_clean(t)) for t in headline.split()}
        keys = pick_keywords(words, 1.0) or [max(range(len(words)), key=lambda i: len(_clean(words[i]["w"])))]
        keys = [i for i in keys if core.fold_key(_clean(words[i]["w"])) not in first and not re.search(r"\d", words[i]["w"]) and not words[i].get("unsure")][:4] or keys[:1]
        strips = [{"label": _caps(_bare(words[i]["w"]), tr), "caption": ""} for i in keys]
    if not headline and strips:
        headline = " ".join(filter(None, strips.pop(0).values()))
    names = [f[0] for f in facts]
    panels: list[_Panel] = []
    if headline and strips and _collage(st, layer, headline, accent, strips[:1]):
        done = 0
        for scene in _pages(strips, lambda page: _collage(st, layer, headline, accent, page)):
            count = len(scene["strips"]) if scene else 1
            fields = [*(["headline"] if given and not done else []), *([marked] if marked and not done else []), *names[done : done + count]]
            panels.append(_Panel(", ".join(dict.fromkeys(_key_name(direction, k) for k in fields)), scene and {**scene, "id": f"col{len(panels)}"}, main=not done))
            done += count
    elif headline or accent:
        if headline:
            panels.append(_Panel(_key_name(direction, "headline") if given else "", _title(st, headline), main=True))
        if marked:
            label = _LABELS["price"][tr] if marked == "price" else _key_name(direction, marked)
            panels.append(_Panel(_key_name(direction, marked), _fact(st, label, accent), main=True))
        panels += _fact_rows(st, direction, facts)
        if not strips:
            notes.append("The collage needs something to write on its strips of paper, so only the headline is in the video. Add a line such as: Cards: 1912 = The first tram | 1961 = The last one")
    elements = _sequence(panels, _closing(st, direction), st, duration, words, notes)
    _stretch(elements, {"collage_scene"}, duration)
    if not elements and not words:
        notes.append("There is no speech and no brief, so there is nothing to show. Add lines such as: Headline: The last tram, Cards: 1912 = The first tram | 1961 = The last one")
    return elements + captions


def _name_bar(st: _Stage, tag: str, speaker: str, role: str, quote: str) -> dict | None:
    """The bar with the speaker on the left and a sentence on the right, as high as its text needs."""
    if st.small > 32:
        return None
    wide = min(1680.0, st.w)
    bars = 12 if wide >= 1000 else 5
    left = 0.34 * (wide - 67) - 25
    right = wide - 67 - 0.34 * (wide - 67) - 56 - (16 * bars - 6)
    parts = [_wrap(_glue(t), face, px, room) if t else [] for t, face, px, room in ((tag, "sans", 32, left), (speaker, "black", 40, left), (role, "regular", 32, left), (f"“{quote}”", "serif", 44, right))]
    if any(p is None for p in parts):
        return None
    a, b, c, d = (len(p or []) for p in parts)
    tall = 51 + max(48 * a + 44 * b + 48 * c, 51 * d, 68)
    if tall > st.h:
        return None
    bar = {"id": "pod0", "type": "podcast_frame", "w": round(wide), "h": tall, "speaker": _glue(speaker), "quote": _glue(quote), "bars": bars}
    return {**bar, **({"tag": _glue(tag)} if tag else {}), **({"role": _glue(role)} if role else {})}


def _podcast_16x9(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
    notes: list[str],
    card: dict | None = None,
) -> list[dict]:
    """Interview in a wide frame: a bar with the name of the speaker and the first sentence, under the captions."""
    tr = _in_turkish(direction, words)
    card = card if isinstance(card, dict) else {}
    cap_px = max(42, math.ceil(core.min_text_px(w, h) * 1.4))
    st = _stage(person, w, h, max_w, person["face_rows"][1] + 4.0, lim_y1 - (2.2 * cap_px if words else 0))
    st = st._replace(w=max_w / 1.12 - 12)
    headline, speaker, role = (str(v or "").strip() for v in (direction.get("headline"), direction.get("speaker") or card.get("name"), direction.get("role") or card.get("handle")))
    names = [_key_name(direction, k) for k in ("speaker", "role", "headline") if direction.get(k)]
    panels: list[_Panel] = []
    if speaker or headline:
        # Without a name the headline takes its place. The bar puts the sentence in quotation marks, so it is only for what was said.
        tag = _caps(headline, tr) if speaker and words else ""
        quotes = dict.fromkeys(_opening_words(words, n) for n in (90, 60, 40, 24)) if words else []
        bar = next((el for q in quotes if q and (el := _name_bar(st, tag, speaker or headline, role, q))), None)
        rows = [(speaker or headline, "black", 72, "#ffffff"), *([(role, "sans", 40, "#e2e8f0")] if role else []), *([(headline, "sans", 40, "#e2e8f0")] if speaker and headline else [])]
        panels.append(_Panel(", ".join(names), bar or _block(st, rows), main=True))
    else:
        notes.append("The brief names no speaker, so the bar with the name is not in the video. Add lines such as: Speaker: Ada Demir, Role: Architect")
    elements = _sequence(panels, _closing(st, direction), st, duration, words, notes)
    _stretch(elements, {"podcast_frame", "combo"}, duration)
    top = lim_y1
    for e in elements:
        tall = float(e.get("h") or 0)
        e["y"] = round(lim_y1 - 0.52 * tall - 12)
        top = min(top, e["y"] - 0.52 * tall)
    captions = _basic_captions(words, duration, person, w, h, max_w, lim_y0, top - 12, 4, cap_font_px=cap_px)
    for c in captions:
        c["y"] = round(min(c["y"], top - 12 - 0.8 * cap_px))
    return elements + captions


_CONTACT = {"cta", "agent", "phone"}
_PROPERTY = {"headline", "price", "area", "rooms", "location", "floor", "features", "cards", *_CONTACT}
_USES = {
    "ad_pro": {*_PROPERTY, "target", "widgets", *(field for field, _ in _WIDGETS.values())},
    "realtor_3d": {*_PROPERTY, "callouts"},
    "vox_collage": {*_PROPERTY, "target"},
    "podcast_16x9": {"headline", "speaker", "role", *_CONTACT},
}


def _unused(direction: dict, preset: str) -> list[str]:
    """One sentence about the lines of the brief that this preset has no place for."""
    given = {k for k, v in direction.items() if v}
    if not set(direction.get("widgets") or []) & {*_WIDGETS}:
        given.discard("widgets")
    fields = [k for k in dict.fromkeys(k for uses in _USES.values() for k in sorted(uses)) if k in given - _USES.get(preset, set())]
    if not fields:
        return []
    names = ", ".join(_key_name(direction, k) for k in fields)
    others = [name for name, uses in _USES.items() if set(fields) <= uses]
    return [f"The preset {preset} does not show these lines of the brief: {names}." + (f" These presets do: {', '.join(others)}." if others else "")]


def make_plan(
    words: list[dict],
    n_frames: int,
    fps: float,
    size: tuple[int, int],
    person: dict,
    profile: dict,
    cuts: list[float] | None = None,
    faces: list | None = None,
    direction: dict | None = None,
    explicit: dict | None = None,
) -> dict:
    """Build the full motion plan for one clip.

    `explicit` holds choices given as command flags (`format`, `transition`). They win over the
    brief (`direction`), which wins over the profile.
    """
    w, h = size
    cx, cy = w / 2, h / 2
    explicit = {k: v for k, v in (explicit or {}).items() if v}
    dir_cfg = {**(direction or profile.get("direction") or {}), **explicit}
    fmt_name = dir_cfg.get("format") or profile.get("format", "story")
    if fmt_name not in FORMATS:
        raise UserError(f"unknown preset {fmt_name!r}. Presets: {', '.join(sorted(FORMATS))}")
    if fmt_name == "podcast_16x9" and h > w:
        raise UserError(f"podcast_16x9 needs a wide frame, and {w}x{h} is upright. Use --size 1920x1080, or choose another preset")
    fmt = FORMATS[fmt_name]
    warnings: list[str] = []
    words_max = min(profile.get("captions", {}).get("words_max", 4), fmt["words_max"])
    margin = (round(0.05 * w), round(0.05 * h), w - round(0.05 * w), h - round(0.05 * h))
    safe, _ = core.effective_safe(list(margin), w, h)
    duration = n_frames / fps

    kinetic = fmt.get("style") == "kinetic"
    kws = (
        pick_keywords(words, fmt["keyword_gap_s"], threshold=3.0)
        if kinetic
        else (pick_keywords(words, fmt["keyword_gap_s"]) if fmt["behind_head"] else [])
    )
    push: list[list] = [[0, 1.0]]
    opening = bool(fmt.get("opening")) and (not kws or words[kws[0]]["t0"] > 0.6)
    if opening:
        push = [[0, 1.12], [0.45, 1.0, "outExpo"]]
    shake, sfx, kw_times = [], [], []
    for n, i in enumerate(kws):
        t = round(max(0.0, words[i]["t0"] - 0.05), 3)
        nxt = words[kws[n + 1]]["t0"] - 0.1 if n + 1 < len(kws) else duration
        t_out = round(min(t + 1.3, nxt, duration), 3)
        kw_times.append((i, t, t_out))
        if fmt["zoom"] > 1.0:
            t_top = round(t + fmt["zoom_in_s"], 3)
            ease = "outExpo" if fmt["zoom_in_s"] <= 0.15 else "outCubic"
            push += [[t, 1.0], [t_top, fmt["zoom"], ease], [round(t_out - 0.1, 3), fmt["zoom"]], [round(min(t_out + 0.2, duration), 3), 1.0, "inOutCubic"]]
            shake.append({"t": t_top, "amp": 3, "decay": 8})
        sfx.append({"kind": "pop", "t": t})
    camera: dict = {"overscan": OVERSCAN, "zoom": push, "shake": shake}

    punch = bool(cuts) and fmt["punch"] > 1.0
    side = corner_side(person, w, h)
    face_x: list[list] = []
    face_y: list[list] = []
    if punch or side:
        fx, fy = person["cx"], person["probe"]
        zs, px, py = [], [], []
        for f in range(n_frames):
            t = f / fps
            k = sum(c <= t + 1e-9 for c in cuts) if punch else 0
            zf = (fmt["punch"] if k % 2 else 1.0) * core.keyed(push, t, 1.0)
            gain = 1 - 1 / (zf * OVERSCAN)
            if side:
                x = side * max(0.0, cx * gain - CORNER_KEEP)
                y = min(0.0, CORNER_KEEP - cy * gain)
            else:
                x, y = (fx - cx) * gain, (fy - cy) * gain
            zs.append([round(t, 4), round(zf, 5)])
            px.append([round(t, 4), round(x, 3)])
            py.append([round(t, 4), round(y, 3)])
            face_x.append([round(t, 4), round((fx - cx) * gain, 3) if punch else 0.0])
            face_y.append([round(t, 4), round((fy - cy) * gain, 3) if punch else 0.0])
        camera.update(zoom=zs, panx=px, pany=py)

    params = [core.camera_params(camera, f / fps) for f in range(n_frames)]
    edge_x, edge_y = 14 * min(w, h) / 1080, 12 * min(w, h) / 1080

    def room(t_in: float, t_out: float) -> tuple[float, float, float, float]:
        first = min(n_frames - 1, max(0, math.floor(t_in * fps)))
        seen = params[first : max(first + 1, math.ceil(t_out * fps))]
        return (
            max(cx + x + (safe[0] - cx) / z for z, x, _, _ in seen) + edge_x,
            max(cy + y + (safe[1] - cy) / z for z, _, y, _ in seen) + edge_y,
            min(cx + x + (safe[2] - cx) / z for z, x, _, _ in seen) - edge_x,
            min(cy + y + (safe[3] - cy) / z for z, _, y, _ in seen) - edge_y,
        )

    lim_x0, lim_y0, lim_x1, lim_y1 = map(round, room(0.0, duration))
    max_w = 2.0 * min(cx - lim_x0, lim_x1 - cx)

    look = fmt.get("look")
    if look == "luxe":
        elements = _luxe(words, duration, person, (w, h), room, faces=faces, fps=fps, cuts=cuts)
    elif look == "ad_pro":
        elements = _ad_pro(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg, warnings)
    elif look == "realtor_3d":
        elements = _realtor_3d(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg, warnings)
    elif look == "vox_collage":
        elements = _vox_collage(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg, warnings)
    elif look == "podcast_16x9":
        elements = _podcast_16x9(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg, warnings, profile.get("person_card"))
    elif kinetic:
        elements = _kinetic(words, duration, person, (w, h), room, fmt, profile, warnings)
    else:
        elements, tr = [], is_turkish(words)
        for idx, (wi, t, t_out) in enumerate(kw_times):
            box = room(t, t_out)
            ln = {"text": upper(_face(words[wi]["w"]), tr), "font": "word", "size": round(0.16 * min(w, h))}
            _fit([ln], (box[2] - box[0]) / POP, math.inf, 1)
            y = _behind(ln, person, box, round(0.28 * min(w, h)), captioned=True)
            # The captions show the word anyway, so one that cannot be large, or not be seen, is left to them.
            if y is not None and ln["size"] >= 0.06 * min(w, h):
                elements.append({"id": f"kw{idx}", "type": "word", "layer": "back", "text": ln["text"], "x": round((box[0] + box[2]) / 2), "y": y, "size": ln["size"], "maxWidth": round(box[2] - box[0]), "gradient": PALETTE[idx % len(PALETTE)], "t_in": t, "t_out": t_out, "preset": "popIn", "sync": wi})
            else:
                sfx.remove({"kind": "pop", "t": t})
        elements.extend(_basic_captions(words, duration, person, w, h, max_w, lim_y0, lim_y1, words_max))

    if faces and look != "luxe":
        chest_span = max(math.ceil(core.min_text_px(w, h) * 1.4), round(0.045 * min(w, h)))
        _off_faces(elements, faces, fps, lim_y0, lim_y1, chest_span, face_rows=person["face_rows"])
        _drop_crowded_facts(elements, faces, fps, warnings)
        # Prevent lead captions from landing on top of shifted ad_widget or collage_scene panels
        panels = [e for e in elements if e.get("layer") != "back" and e.get("type") in ("ad_widget", "collage_scene", "podcast_frame")]
        for c in (e for e in elements if e.get("type") == "lead"):
            c_h = max(34.0, float(c.get("size", chest_span)) * 0.72)
            for p in panels:
                if p["t_in"] < c["t_out"] and c["t_in"] < p["t_out"]:
                    p_h = float(p.get("h") or 220) * 0.56 + 12.0
                    if abs(c["y"] - p["y"]) < (c_h + p_h):
                        c["y"] = round(min(lim_y1 - c_h, p["y"] + p_h + c_h + 10))

    if faces:
        warnings += _covered_faces(elements, faces, fps)
    warnings += _unused(dir_cfg, fmt_name)
    if not words and not elements:
        needs = "needs a brief" if fmt_name in _USES else f"shows what is said. For a clip without speech use {', '.join(_USES)} with a brief"
        warnings.append(f"The clip has no words, so the plan has no graphics. The preset {fmt_name} {needs}.")
    _fit_counts(elements, n_frames, fps)
    trans_choice = dir_cfg.get("transition") or profile.get("transition") or fmt.get("transition")
    transitions = []
    for k, ct in enumerate([] if trans_choice in ("none", "fade", "cut") else cuts or []):
        kind = TRANSITION_MIX[k % len(TRANSITION_MIX)] if trans_choice == "mix" else (trans_choice or "zoom_blur")
        transitions.append({"kind": kind, "t": round(ct, 3), "dur": TRANSITION_S.get(kind, 0.24)})
        peak_s = core.sfx_peak_s("whoosh")
        sfx.append({"kind": "whoosh", "t": round(max(0.0, ct - peak_s), 3)})
    flash = [{"t": 0.0, "dur": min(0.28, duration * 0.4)}] if opening else []

    plan: dict = {
        "fps": fps,
        "duration": round(duration, 4),
        "size": [w, h],
        "format": fmt_name,
        "camera": camera,
        "elements": elements,
        "sfx": sfx,
        "transitions": transitions,
        "flash": flash,
        "black": [],
        "qa": {"face_rows": list(person["face_rows"]), "safe": list(safe)},
    }
    if fmt.get("grade"):
        plan["grade"] = dict(fmt["grade"])
    if warnings:
        plan["warnings"] = warnings
    return plan


def repair(plan: dict, rec: dict) -> dict | None:
    g = rec.get("gates", {})
    w, h = plan["size"]
    req = (rec.get("text") or {}).get("required_px", core.min_text_px(w, h))
    p = copy.deepcopy(plan)
    caps = [e for e in p["elements"] if e["type"] == "lead"]
    kws = [e for e in p["elements"] if e["type"] == "word"]
    changed = False

    def less(e: dict, key: str, factor: float, least: float = req) -> None:
        if key in e:
            e[key] = min(e[key], max(math.ceil(least), round(e[key] * factor)))

    if g.get("inside_safe") == "FAIL":
        for c in caps:
            less(c, "size", 0.88)
            c["y"] = round(c["y"] - 0.02 * h)
        for k in kws:
            less(k, "size", 0.86)
            less(k, "maxWidth", 0.9)
        for c in (e for e in p["elements"] if e["type"] == "combo"):
            for ln in c["lines"]:
                less(ln, "size", 0.88)
            less(c, "maxWidth", 0.92)
        for w_el in (e for e in p["elements"] if e["type"] in ("ad_widget", "collage_scene", "podcast_frame")):
            less(w_el, "w", 0.9, 260)
            less(w_el, "h", 0.9, 120)
        for r_el in (e for e in p["elements"] if e["type"] in ("ring", "text3d", "ribbon3d", "orbit_cards")):
            less(r_el, "radius", 0.88, 120)
        changed = True
    qa = rec.get("qa", {})
    if g.get("face_clear") == "FAIL" and (
        qa.get("face_covered_frames_over_2pct", 0)
        or qa.get("faces_covered_frames_over_2pct", 0)
        or not qa.get("faces_measured")
    ):
        for c in caps:
            c["y"] = round(c["y"] + 0.03 * h)
        for k in kws:
            k["y"] = round(k["y"] + 0.03 * h)
        changed = True
    if g.get("text_readable") == "FAIL":
        for c in caps:
            c["size"] = max(c["size"], math.ceil(req * 1.2))
        changed = True
    if g.get("sync_ok") == "FAIL":
        late = {r["id"]: r["word_t0"] for r in rec.get("sync", []) if not r["ok"]}
        for e in p["elements"]:
            if e["id"] in late:
                e["t_in"] = round(max(0.0, late[e["id"]] - 0.05), 3)
        changed = bool(late)
    return p if changed and p != plan else None
