"""Bridge between the 227-entry Eyecanndy film-technique atlas and Eyecanndy Studio presets."""

from __future__ import annotations

import functools
import json
import re
import site
import sys
import sysconfig
import unicodedata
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
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    return raw.get("techniques", raw) if isinstance(raw, dict) else list(raw)


def load_atlas(path: Path | None = None) -> list[dict]:
    """Load audited atlas entries from `atlas/techniques.json`."""
    p = (path or DEFAULT_ATLAS).resolve()
    return _cached_load(str(p))


def technique_by_id(tech_id: str, path: Path | None = None) -> dict | None:
    for t in load_atlas(path):
        if t.get("id") == tech_id:
            return t
    return None


def search(
    query: str | None = None,
    *,
    family: str | None = None,
    role: str | None = None,
    kind: str | None = None,
    has_ffmpeg: bool | None = None,
    limit: int = 20,
    path: Path | None = None,
) -> list[dict]:
    """Search atlas techniques by keyword, family, short_form_role, or kind."""
    entries = load_atlas(path)
    q = core.fold_key(query.strip()) if query else None
    out: list[dict] = []
    for t in entries:
        if family and core.fold_key(t.get("family", "")) != core.fold_key(family):
            continue
        if role and core.fold_key(t.get("short_form_role", "")) != core.fold_key(role):
            continue
        if kind and core.fold_key(t.get("kind", "")) != core.fold_key(kind):
            continue
        if has_ffmpeg is True and not t.get("ffmpeg"):
            continue
        if has_ffmpeg is False and t.get("ffmpeg"):
            continue
        if q:
            hay = " ".join(
                [
                    t.get("id", ""),
                    t.get("name", ""),
                    " ".join(t.get("aliases") or []),
                    t.get("definition", ""),
                    t.get("how_to_edit", ""),
                    t.get("web_mechanism") or "",
                ]
            )
            if q not in core.fold_key(hay):
                continue
        out.append(t)
        if len(out) >= limit:
            break
    return out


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


def guess_direction(brief: str) -> dict:
    """Read preset, transition and widgets out of a free sentence. For suggestions only, never for a render."""
    out: dict = {}
    if fmt := _first_cue(brief, _FORMAT_ALIASES):
        out["format"] = fmt
    if tr := _first_cue(brief, _TRANSITION_ALIASES):
        out["transition"] = tr
    if widgets := _all_cues(brief, _WIDGET_ALIASES):
        out["widgets"] = widgets
    return out


def shot_plan(brief: str, path: Path | None = None) -> dict:
    """Turn a short editing prompt into a format choice, atlas techniques, and overlays."""
    direction = {**guess_direction(brief), **parse_direction(brief)}
    fmt = direction.get("format", "story")
    techniques = suggest_for_format(fmt, path=path)
    extra = search(brief, limit=5, path=path)
    seen = {t["id"] for t in techniques}
    for t in extra:
        if t["id"] not in seen:
            techniques.append(t)
            seen.add(t["id"])
    return {
        "brief": brief,
        "format": fmt,
        "transition": direction.get("transition"),
        "widgets": direction.get("widgets", []),
        "techniques": [
            {
                "id": t["id"],
                "name": t["name"],
                "family": t["family"],
                "short_form_role": t.get("short_form_role"),
                "ffmpeg": t.get("ffmpeg"),
                "web_mechanism": t.get("web_mechanism"),
            }
            for t in techniques[:6]
        ],
    }
