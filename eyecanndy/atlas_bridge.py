"""Bridge between the 227-entry Eyecanndy film-technique atlas and Eyecanndy Studio presets."""

from __future__ import annotations

import difflib
import functools
import json
import re
import site
import sys
import sysconfig
import unicodedata
from collections.abc import Iterator
from pathlib import Path

from eyecanndy import core
from eyecanndy.errors import UserError

REPO_ROOT = Path(__file__).resolve().parent.parent
_CHECKOUT_ATLAS = REPO_ROOT / "atlas" / "techniques.json"
_ATLAS_REL = Path("share") / "eyecanndy-studio" / "atlas" / "techniques.json"
_ATLAS_CANDIDATES = (
    _CHECKOUT_ATLAS,
    Path(sysconfig.get_path("data")) / _ATLAS_REL,
    Path(site.getuserbase()) / _ATLAS_REL,
    Path(sys.prefix) / _ATLAS_REL,
)
DEFAULT_ATLAS = next((p for p in _ATLAS_CANDIDATES if p.is_file()), _CHECKOUT_ATLAS)

FORMAT_ATLAS_IDS: dict[str, list[str]] = {
    "fast": ["whip-pan", "crash-zoom", "step-print", "one-word-captions"],
    "story": ["dolly", "creator-cutout-over-broll", "kinetic-typography"],
    "tutorial": ["label-callout-box", "screen-in-screen", "split-screen"],
    "news": ["title-card", "split-screen", "inset-frame"],
    "kinetic": ["kinetic-typography", "creator-cutout-over-broll", "dolly"],
    "glow": ["halation", "whip-pan", "kinetic-typography", "creator-cutout-over-broll"],
    "ring": ["kinetic-typography", "arc", "creator-cutout-over-broll"],
    "luxe": ["slow-zoom", "label-callout-box", "one-word-captions"],
    "ad_pro": ["crash-zoom", "whip-pan", "label-callout-box", "kinetic-typography"],
    "realtor_3d": ["arc", "parallax", "dolly", "kinetic-typography"],
    "vox_collage": ["collage", "stop-motion", "mixed-media", "archival"],
    "podcast_16x9": ["split-screen", "slow-zoom", "eyeline-match", "title-card"],
}

_FORMAT_ALIASES: list[tuple[str, str]] = [
    ("ad_pro", "ad_pro"),
    ("realtor_3d", "realtor_3d"),
    ("vox_collage", "vox_collage"),
    ("podcast_16x9", "podcast_16x9"),
    ("luxe", "luxe"),
    ("glow", "glow"),
    ("ring", "ring"),
    ("kinetic", "kinetic"),
    ("tutorial", "tutorial"),
    ("story", "story"),
    ("fast", "fast"),
    ("news", "news"),
    ("reklam", "ad_pro"),
    ("ad creative", "ad_pro"),
    ("emlak", "realtor_3d"),
    ("real estate", "realtor_3d"),
    ("konut", "realtor_3d"),
    ("kolaj", "vox_collage"),
    ("collage", "vox_collage"),
    ("belgesel", "vox_collage"),
    ("podcast", "podcast_16x9"),
    ("16:9", "podcast_16x9"),
    ("yatay", "podcast_16x9"),
]

_TRANSITION_ALIASES: list[tuple[str, str]] = [
    ("zoom_blur", "zoom_blur"),
    ("whip", "whip"),
    ("flash", "flash"),
    ("wipe", "wipe"),
    ("spin", "spin"),
    ("mix", "mix"),
    ("kamçı", "whip"),
    ("flaş", "flash"),
    ("fleş", "flash"),
    ("silme", "wipe"),
    ("döndür", "spin"),
    # The two below draw nothing: a tour already carries its own fade or hard cut.
    ("fade", "fade"),
    ("solma", "fade"),
    ("none", "none"),
    ("yok", "none"),
    ("cut", "none"),
    ("kesme", "none"),
]

_WIDGET_ALIASES: list[tuple[str, str]] = [
    ("balance", "balance"),
    ("bakiye", "balance"),
    ("gelir", "balance"),
    ("clock", "clock"),
    ("saat", "clock"),
    ("searchbar", "searchbar"),
    ("arama çubuğu", "searchbar"),
    ("search bar", "searchbar"),
    ("chat", "chat"),
    ("sohbet", "chat"),
    ("comments", "comments"),
    ("yorum", "comments"),
    ("bar_chart", "bar_chart"),
    ("grafik", "bar_chart"),
    ("ribbon3d", "ribbon3d"),
    ("şerit", "ribbon3d"),
    ("orbit_cards", "orbit_cards"),
    ("dönen kart", "orbit_cards"),
    ("text3d", "text3d"),
    ("3d yazı", "text3d"),
    ("collage_scene", "collage_scene"),
    ("podcast_frame", "podcast_frame"),
]


@functools.cache
def _cached_load(path_str: str) -> list[dict]:
    p = Path(path_str)
    if not p.is_file():
        raise UserError(f"the atlas file is missing: {p}. Install Eyecanndy Studio again.")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise UserError(f"the atlas file is damaged: {p} ({exc}). Install Eyecanndy Studio again.") from exc
    return raw.get("techniques", raw) if isinstance(raw, dict) else list(raw)


def _path_key(path: Path | None) -> str:
    return str((path or DEFAULT_ATLAS).resolve())


def load_atlas(path: Path | None = None) -> list[dict]:
    """Load audited atlas entries from `atlas/techniques.json`."""
    return _cached_load(_path_key(path))


def technique_by_id(tech_id: str, path: Path | None = None) -> dict | None:
    for t in load_atlas(path):
        if t.get("id") == tech_id:
            return t
    return None


_WORD = re.compile(r"(?P<joined>(?<=\w-))?[^\W_]+(?:'[^\W_]+)*")
_NOTE = re.compile(r"\s*\([^)]*\)")
_FILLER = {"a", "an", "and", "at", "by", "for", "in", "into", "it", "my", "of", "on", "or", "the", "to", "with"}
# Maker or "with", plural, possessive, case: zoomla, zoomu, timelapseler, reklamı, emlakçı (folded: ı is i).
_TURKISH_ENDING = re.compile(r"(?:[cç][iuü]|l[iuü])?(?:l[ae]r)?(?:s?[iuü])?(?:n?[dt][ae]n?|[yn]?[ae]|[yn]?[iuü]n?|y?l[ae])?")

Phrases = dict[tuple[str, ...], list[str]]


def _tokens(text: str) -> list[re.Match[str]]:
    return list(_WORD.finditer(core.fold_key(unicodedata.normalize("NFC", text)).replace("’", "'")))


def _words(text: str) -> list[str]:
    return [m.group() for m in _tokens(text)]


def _forms(word: str, shortest: int) -> Iterator[str]:
    """A word as written, then without its ending: after an apostrophe, English plural, Turkish."""
    yield word
    stem, _, ending = word.partition("'")
    if ending:
        yield stem
        return
    if word.endswith("s"):
        yield word[:-1]
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        yield word[:-2]
    for cut in range(len(word) - 1, shortest - 1, -1):
        if _TURKISH_ENDING.fullmatch(word, cut):
            yield word[:cut]


def _find_phrases(text: str, phrases: Phrases) -> Iterator[tuple[str, list[str]]]:
    """Every phrase the text names, in order, with what it stands for. The longest one at a place wins."""
    tokens = _tokens(text)
    words = [m.group() for m in tokens]
    longest = max(map(len, phrases), default=0)
    at = 0
    while at < len(words):
        step = 1
        # The end of a hyphenated word is not a name of its own: "b-roll" is not the camera move "roll".
        shortest = 1 if tokens[at]["joined"] is None else 2
        for size in range(min(longest, len(words) - at), shortest - 1, -1):
            *lead, last = words[at : at + size]
            # Alone, "panda" must not turn into "pan" with an ending; after "whip" the case is clear.
            key = next((k for form in _forms(last, 2 if lead else 4) if (k := (*lead, form)) in phrases), None)
            if key:
                yield " ".join(key), phrases[key]
                step = size
                break
        at += step


@functools.cache
def _name_phrases(path_str: str) -> Phrases:
    """The words of every id, name and alias, also run together ("crashzoom"), with the ids they stand for.

    A note in brackets, as in "fixed cam (Eyecandy)", says who uses the name so; it is left out here.
    """
    entries = _cached_load(path_str)
    owners = [(n, t["id"]) for t in entries for n in (t["id"], t["name"])]
    owners += [(n, t["id"]) for t in entries for n in t.get("aliases") or []]
    phrases: Phrases = {}
    for name, tech_id in owners:
        words = tuple(_words(_NOTE.sub("", name)))
        for key in (words, ("".join(words),)):
            ids = phrases.setdefault(key, [])
            if tech_id not in ids:
                ids.append(tech_id)
    return phrases


@functools.cache
def _search_texts(path_str: str) -> list[tuple[dict, list[tuple[int, str]]]]:
    """Every entry with its texts as " word word ", each with a weight: a name says more than a description."""

    def plain(*texts: str | None) -> str:
        return "|".join(f" {' '.join(_words(x))} " for x in texts if x)

    return [
        (
            t,
            [
                (12, plain(t["id"], t["name"])),
                (8, plain(*(t.get("aliases") or []))),
                (5, plain(t.get("family"), t.get("short_form_role"))),
                (4, plain(t.get("definition"))),
                (2, plain(t.get("how_to_shoot"), t.get("how_to_edit"), t.get("web_mechanism"), *(t.get("risk_notes") or []))),
            ],
        )
        for t in _cached_load(path_str)
    ]


def _rank(query: str, path_str: str) -> tuple[list[dict], bool]:
    """Entries that fit the query, best first, and whether they fit all of it."""
    index = _search_texts(path_str)
    words = _words(query)
    phrase = f" {' '.join(words)} "
    named = {i for _, ids in _find_phrases(query, _name_phrases(path_str)) for i in ids}

    def fit(word: str, texts: list[tuple[int, str]]) -> int:
        # Whole word, start of a word, and in names the middle too: "lapse" finds timelapse, "roll" does not find scroll.
        return max(w * (4 if f" {word} " in x else 3 if f" {word}" in x else 2 if w >= 8 and word in x else 0) for w, x in texts)

    fits: list[dict[str, int]] = []
    for word in dict.fromkeys([w for w in words if w not in _FILLER] or words):
        for form in (word, word.removesuffix("s")):
            scores = {t["id"]: score for t, texts in index if (score := fit(form, texts))}
            if scores:
                break
        fits.append(scores)
    whole = named | (set.intersection(*map(set, fits)) if fits else set())
    chosen = whole or set().union(*fits)

    def key(row: tuple[dict, list[tuple[int, str]]]) -> tuple[bool, int, float]:
        tech_id = row[0]["id"]
        in_a_row = max((w for w, x in row[1] if phrase in x), default=0)
        # A rare word says more than a common one: of "glitch effect" it is "glitch" that counts.
        return tech_id in named, in_a_row, sum(f[tech_id] / len(f) for f in fits if tech_id in f)

    rows = sorted((row for row in index if row[0]["id"] in chosen), key=key, reverse=True)
    return [t for t, _ in rows], bool(whole)


def _left_out(query: str, found: list[dict], path_str: str) -> list[str]:
    """Words of the query that none of the entries found has, and that are no part of a name in it."""
    ids = {t["id"] for t in found}
    names = {w for phrase, _ in _find_phrases(query, _name_phrases(path_str)) for w in phrase.split()}
    words = [w for w in dict.fromkeys(_words(query)) if w not in _FILLER and not names & {w, *_forms(w, 4)}]
    return [w for w in words if not ids & {t["id"] for t in _rank(w, path_str)[0]}]


def close_names(text: str, path: Path | None = None, limit: int = 4) -> list[str]:
    """Ids of the entries whose name or alias comes nearest to a text, for "did you mean" messages."""
    owners: dict[str, set[str]] = {}
    for words, ids in _name_phrases(_path_key(path)).items():
        for part in ("".join(words), *words):
            if len(part) > 3:
                owners.setdefault(part, set()).update(ids)
    near = difflib.get_close_matches("".join(_words(text)), owners, n=limit, cutoff=0.75)
    ranked = [t["id"] for part in near for t in _rank(part, _path_key(path))[0] if t["id"] in owners[part]]
    return list(dict.fromkeys(ranked))[:limit]


def search_report(
    query: str | None = None,
    *,
    family: str | None = None,
    role: str | None = None,
    kind: str | None = None,
    has_ffmpeg: bool | None = None,
    limit: int | None = 20,
    path: Path | None = None,
) -> dict:
    """Search, and say what a reader needs to judge the list: `total`, `close_names` and `warnings`."""
    if limit is not None and limit < 1:
        raise UserError(f"the limit must be 1 or more, not {limit}")
    entries = load_atlas(path)
    query = (query or "").strip()
    found, whole = _rank(query, _path_key(path)) if query else (entries, True)
    hits = found
    for label, field, wanted in (("family", "family", family), ("role", "short_form_role", role), ("kind", "kind", kind)):
        if not wanted:
            continue
        known = {core.fold_key(t[field]): t[field] for t in entries if t.get(field)}
        if core.fold_key(wanted) not in known:
            raise UserError(f"the atlas has no {label} {wanted!r}. Use one of: {', '.join(known[k] for k in sorted(known))}")
        hits = [t for t in hits if t.get(field) == known[core.fold_key(wanted)]]
    if has_ffmpeg is not None:
        hits = [t for t in hits if bool(t.get("ffmpeg")) is has_ffmpeg]

    out = {"count": len(hits[:limit]), "total": len(hits), "techniques": hits[:limit], "warnings": []}
    if found and not hits:
        out["warnings"].append(f"{len(found)} entries match, but none passes the filters. Leave out --family, --role or --ffmpeg.")
    elif not whole:
        out["close_names"] = close_names(query, path)
        near = f" Close names: {', '.join(out['close_names'])}." if out["close_names"] else ""
        if found:
            out["warnings"].append(f"No entry has all the words of {query!r}; these have some of them.{near}")
        else:
            out["warnings"].append(f"Nothing in the atlas matches {query!r}. It is written in English, so use English words.{near}")
    elif lost := _left_out(query, found, _path_key(path)) if query else []:
        near = list(dict.fromkeys(n for w in lost for n in close_names(w, path)))
        out["warnings"].append(f"Not in these entries: {', '.join(lost)}.{' Close names: ' + ', '.join(near) + '.' if near else ''}")
    return out


def search(
    query: str | None = None,
    *,
    family: str | None = None,
    role: str | None = None,
    kind: str | None = None,
    has_ffmpeg: bool | None = None,
    limit: int | None = 20,
    path: Path | None = None,
) -> list[dict]:
    """Atlas entries for a few English words, best first. `limit=None` returns all of them."""
    report = search_report(query, family=family, role=role, kind=kind, has_ffmpeg=has_ffmpeg, limit=limit, path=path)
    return report["techniques"]


def suggest_for_format(fmt: str, path: Path | None = None) -> list[dict]:
    """Return matching atlas techniques referenced by a studio format."""
    by_id = {t["id"]: t for t in load_atlas(path)}
    ids = FORMAT_ATLAS_IDS.get(fmt, FORMAT_ATLAS_IDS["story"])
    return [by_id[i] for i in ids if i in by_id]


_LANGUAGES = {"tr": "tr", "turkish": "tr", "turkce": "tr", "en": "en", "english": "en", "ingilizce": "en"}
# Every field of the brief with its English spellings, then its Turkish ones. Letters are folded
# before the look-up, so "Başlık", "BASLIK" and "baslik" are one key.
_FIELDS: dict[str, tuple[str, str]] = {
    "format": ("format template", "bicim"),
    "transition": ("transition", "gecis"),
    "widgets": ("widgets widget", "bilesenler"),
    "music": ("music", "muzik"),
    "language": ("language", "dil"),
    "speaker": ("speaker", "konusmaci"),
    "role": ("role", "unvan rol"),
    "headline": ("headline", "baslik"),
    "target": ("target revenue", "hedef"),
    "price": ("price", "fiyat"),
    "area": ("area m2 sqft", "metrekare alan"),
    "rooms": ("rooms layout plan", "oda"),
    "location": ("location district address", "konum semt ilce adres"),
    "floor": ("floor", "kat"),
    "features": ("features feature highlights", "ozellikler ozellik"),
    "cta": ("cta", "iletisim"),
    "agent": ("agent broker", "danisman"),
    "phone": ("phone", "telefon"),
    "cards": ("cards", "kartlar"),
    "callouts": ("callouts rooms_timeline", "odalar"),
    "search": ("search", "arama"),
    "clock": ("clock", "saat"),
    "chart": ("chart", "grafik"),
    "chat": ("chat", "sohbet"),
    "comments": ("comments", "yorumlar"),
}
_FIELD_OF = {key: (field, lang) for field, pair in _FIELDS.items() for lang, keys in zip(("en", "tr"), pair, strict=True) for key in keys.split()}
_PLAIN_LETTERS = str.maketrans("çğöşü²", "cgosu2")
# "Price: 5", also as a list item or a quote, with spaces before the colon and with bold marks.
_LINE = re.compile(r"\s*(?:(?:[-+*•>]|\d+[.)])\s+|[-+•>])*(\*\*|__|[*_`])?([^\W_][\w² ]{0,31}?)\s*(?:\1)?\s*:\s*(?:\1)?\s*(.*?)\s*")
_STAMP = r"(?:\d{1,3}:)?\d{1,4}(?:[.,]\d{1,3})?"
_STAMP_END = r"\s*(?:s|sn|sec|saniye)?\s*[=:]"
_CALLOUT = re.compile(rf"(?:^|[,;|])\s*({_STAMP}){_STAMP_END}\s*([^;|]+?)\s*(?=[;|]|,\s*{_STAMP}{_STAMP_END}|$)", re.IGNORECASE)


def _field_of(key: str) -> tuple[str, str] | None:
    return _FIELD_OF.get(core.fold_key(key).translate(_PLAIN_LETTERS).strip("_ ").replace(" ", "_"))


def _pair(text: str) -> tuple[str, str]:
    """"Label = value" or "Label: value"; the colon of 10:30 is part of the value."""
    m = re.fullmatch(r"(.*?)\s*(?:=|(?<!\d):|:(?!\d))\s*(.*)", text.strip())
    return (m.group(1), m.group(2)) if m else ("", text.strip())


def _split_list(val: str) -> list[str]:
    """Items between commas, semicolons or bars. The comma inside 3,5 or 1,250 belongs to the number."""
    return [x for x in re.split(r"\s*(?:[|;]|,(?!\d)|(?<!\d),)\s*", val.strip()) if x]


def _parse_cards_spec(val: str) -> list[dict]:
    cards: list[dict] = []
    for part in filter(None, re.split(r"\s*[|;]\s*", val.strip())):
        m = re.fullmatch(r"(.*?)\s*\[([^\]]+)\]", part)
        text, badge = (m.group(1), m.group(2).strip()) if m else (part, "")
        title, value = _pair(text)
        if not title:
            title, value = value, ""
        if title:
            cards.append({"title": title} | ({"value": value} if value else {}) | ({"badge": badge} if badge else {}))
    return cards


def _parse_callouts_spec(val: str) -> tuple[list[dict], str]:
    """Labels with their time in seconds, and the part of the line that has no time."""
    items = []
    for m in _CALLOUT.finditer(val):
        minutes, _, seconds = m.group(1).rpartition(":")
        items.append({"t": round(int(minutes or 0) * 60 + float(seconds.replace(",", ".")), 3), "label": m.group(2)})
    return items, _CALLOUT.sub("", val).strip(" ,;|")


def _parse_chart_spec(val: str) -> dict | None:
    parts = _split_list(val)
    pairs = [_pair(p) for p in parts]
    bars = [{"label": label, "value": value} for label, value in pairs if label and value]
    return {"headline": parts[0] if not pairs[0][0] else "", "bars": bars} if bars else None


def _parse_messages(field: str, val: str) -> list[dict]:
    texts = [x for x in re.split(r"\s*\|\s*", val.strip()) if x]
    if field == "chat":
        return [{"from": "out" if k % 2 else "in", "text": x} for k, x in enumerate(texts)]
    pairs = [_pair(x) for x in texts]
    return [{"user": user, "text": said} if said and len(user.split()) <= 3 else {"user": "", "text": x} for x, (user, said) in zip(texts, pairs, strict=True)]


def _all_cues(text: str, aliases: list[tuple[str, str]]) -> list[str]:
    """Every choice named in the text, as whole words, in the order they appear."""
    low = core.fold_key(text)
    found: dict[str, int] = {}
    for cue, choice in aliases:
        m = re.search(r"(?<!\w)" + re.escape(core.fold_key(cue)) + r"(?!\w)", low)
        if m and (choice not in found or m.start() < found[choice]):
            found[choice] = m.start()
    return sorted(found, key=found.__getitem__)


def _first_cue(text: str, aliases: list[tuple[str, str]]) -> str | None:
    return next(iter(_all_cues(text, aliases)), None)


def _read_value(field: str, key: str, val: str) -> tuple[object, str]:
    """The value of one field, empty when it cannot be read, and what was left over of the line."""
    if field == "format":
        return _first_cue(val, _FORMAT_ALIASES), ""
    if field == "transition":
        return _first_cue(val, _TRANSITION_ALIASES), ""
    if field == "language":
        return _LANGUAGES.get(core.fold_key(val).translate(_PLAIN_LETTERS)), ""
    if field == "widgets":
        return _all_cues(val, _WIDGET_ALIASES), ", ".join(x for x in _split_list(val) if not _all_cues(x, _WIDGET_ALIASES))
    if field == "features":
        return _split_list(val), ""
    if field == "cards":
        return _parse_cards_spec(val), ""
    if field == "callouts":
        return _parse_callouts_spec(val)
    if field == "clock":
        label, value = _pair(val)
        return {"headline": label or key, "value": value} if value else None, ""
    if field == "chart":
        return _parse_chart_spec(val), ""
    if field in ("chat", "comments"):
        return _parse_messages(field, val), ""
    return val, ""


def _read_brief(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UserError(f"{path.name} is not plain text in UTF-8. Save it again from a text editor with the encoding UTF-8.") from None
    except OSError as exc:
        raise UserError(f"cannot read the brief {path}: {exc.strerror}") from None


def parse_direction(source: str | Path) -> dict:
    """Parse a director brief (`yon.md` path or inline text) into studio overrides.

    Only `Key: value` lines count. A preset, transition or widget is never guessed from other
    words, so "Spring sale" cannot turn into the `ring` preset. Lines that are not used come back
    in `unread`; `keys` holds each field's key as the person wrote it.
    """
    is_file = isinstance(source, Path) or ("\n" not in source and len(source) < 260 and Path(source).is_file())
    text = _read_brief(Path(source)) if is_file else str(source).removeprefix("\ufeff")
    text = unicodedata.normalize("NFC", text)  # macOS can store "İ" as two characters
    out: dict = {"notes": [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]}
    unread: list[str] = []
    keys: dict[str, str] = {}
    used: dict[str, str] = {}
    langs: set[str] = set()
    for line in out["notes"]:
        m = _LINE.fullmatch(line)
        if not m:
            first = re.search(r"[^\W_][\w²]*", line)
            if first and _field_of(first.group()):
                unread.append(line)  # "Price $5": the key is there, the colon is not
            continue
        mark, key, val = m.group(1) or "", m.group(2).strip("_ "), m.group(3)
        val = re.sub(r"^(\*\*|__|`)(.+)\1$", r"\2", val)
        if mark and val.count(mark) % 2:  # "**Price: $5**" closes its mark after the value
            val = val.removesuffix(mark)
        if not val:
            continue
        field, lang = _field_of(key) or ("", "")
        got, rest = _read_value(field, key, val) if field else (None, "")
        if not got:
            unread.append(line)
            continue
        if rest:
            unread.append(f"{key}: {rest}")
        if isinstance(got, list) and field in out:
            got = out[field] + got
        elif field in out:
            unread.append(used[field])
        out[field] = sorted(got, key=lambda c: c["t"]) if field == "callouts" else got
        keys[field], used[field] = key, line
        langs.add(lang)
    if keys:
        out["keys"] = keys
    if "tr" in langs:
        out.setdefault("language", "tr")
    if unread:
        out["unread"] = unread
    return out


def _choices(text: str, aliases: list[tuple[str, str]]) -> list[str]:
    found = _find_phrases(text, {tuple(_words(cue)): [choice] for cue, choice in aliases})
    return list(dict.fromkeys(choice for _, (choice,) in found))


def guess_direction(brief: str) -> dict:
    """Read preset, transition and widgets out of a free sentence. For suggestions only, never for a render."""
    out: dict = {}
    if formats := _choices(brief, _FORMAT_ALIASES):
        out["format"] = formats[0]
    if transitions := _choices(brief, _TRANSITION_ALIASES):
        out["transition"] = transitions[0]
    if widgets := _choices(brief, _WIDGET_ALIASES):
        out["widgets"] = widgets
    return out


def shot_plan(brief: str, path: Path | None = None) -> dict:
    """Turn an editing sentence into the techniques it names, in order, plus the usual ones of the preset."""
    settings = parse_direction(brief)
    if not settings["notes"]:
        raise UserError('say what should happen, for example: eyecanndy atlas plan "a whip pan into a match cut, then a speed ramp"')
    # "Transition: whip" is a setting and "Headline: Freeze" is text for the screen; neither names a technique.
    text = "\n".join(line for line in settings["notes"] if parse_direction(f"{line}\n").keys() <= {"notes", "unread"})
    direction = {**guess_direction(text), **settings}
    fmt = direction.get("format", "story")

    phrases = _name_phrases(_path_key(path))
    named: dict[str, str] = {}
    warnings: list[str] = []
    for words, ids in _find_phrases(text, phrases):
        if len(ids) > 1 and ids[0] not in named:
            warnings.append(f"'{words}' is the name of more than one technique: {', '.join(ids)}. Keep the one you mean.")
        for i in ids:
            named.setdefault(i, words)
    if not named:
        warnings.append(
            f"No technique of the atlas is named in this text, so the list holds only the usual ones of the {fmt} preset. "
            "Write names in English, such as whip pan, or look one up: eyecanndy atlas search WORDS"
        )
    for line in settings.get("unread", []):
        if not any(_find_phrases(line, phrases)):
            warnings.append(f"Not a known setting, so it was read as plain text: {line}")

    by_id = {t["id"]: t for t in load_atlas(path)}
    usual = [t["id"] for t in suggest_for_format(fmt, path) if t["id"] not in named]
    return {
        "brief": brief,
        "format": fmt,
        "format_from": "sentence" if "format" in direction else "default",
        "transition": direction.get("transition"),
        "widgets": direction.get("widgets", []),
        "techniques": [
            {
                "id": i,
                "from": "sentence" if i in named else "preset",
                "words": named.get(i),
                "name": by_id[i]["name"],
                "family": by_id[i]["family"],
                "short_form_role": by_id[i].get("short_form_role"),
                "ffmpeg": by_id[i].get("ffmpeg"),
                "web_mechanism": by_id[i].get("web_mechanism"),
            }
            for i in [*named, *usual]
        ],
        "warnings": warnings,
    }
