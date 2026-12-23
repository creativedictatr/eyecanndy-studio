"""Bridge between the 227-entry Eyecanndy film-technique atlas and Eyecanndy Studio presets."""

from __future__ import annotations

import functools
import json
import re
import site
import sys
import sysconfig
from pathlib import Path

from eyecanndy import core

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


def _parse_cards_spec(val: str) -> list[dict]:
    cards: list[dict] = []
    for chunk in re.split(r"\s*[|;]\s*", val):
        part = chunk.strip()
        if not part:
            continue
        badge = ""
        m_badge = re.search(r"\s*\[([^\]]+)\]\s*$", part)
        if m_badge:
            badge = m_badge.group(1).strip()[:18]
            part = part[: m_badge.start()].strip()
        if ":" in part:
            title, value = part.split(":", 1)
        elif "=" in part:
            title, value = part.split("=", 1)
        else:
            title, value = part, ""
        title_s = title.strip()[:28]
        val_s = value.strip()[:24]
        if not title_s:
            continue
        card: dict = {"title": title_s}
        if val_s:
            card["value"] = val_s
        if badge:
            card["badge"] = badge
        cards.append(card)
    return cards


def _parse_callouts_spec(val: str) -> list[dict]:
    items: list[dict] = []
    for chunk in re.split(r"\s*[,;|]\s*", val):
        part = chunk.strip()
        if not part:
            continue
        m_c = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:s|sn)?\s*[:=]\s*(.+?)\s*$", part, re.IGNORECASE)
        if not m_c:
            continue
        items.append({"t": round(float(m_c.group(1)), 3), "label": m_c.group(2).strip()[:36]})
    return sorted(items, key=lambda x: x["t"])


def parse_direction(source: str | Path) -> dict:
    """Parse a director brief (`yon.md` path or inline text) into studio overrides."""
    if isinstance(source, Path) or (isinstance(source, str) and "\n" not in source and len(source) < 260 and Path(source).is_file()):
        text = Path(source).read_text(encoding="utf-8")
    else:
        text = str(source)
    low = core.fold_key(text)
    out: dict = {"notes": [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]}
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]?\s*([A-Za-z0-9ÇĞİÖŞÜçğıöşü_ ]{2,32}):\s*(.+?)\s*$", line)
        if not m:
            continue
        key = core.fold_key(m.group(1)).replace(" ", "_")
        val = m.group(2).strip()
        if key in ("format", "bicim", "biçim", "template"):
            vlow = core.fold_key(val)
            for cue, fmt in _FORMAT_ALIASES:
                if core.fold_key(cue) in vlow:
                    out["format"] = fmt
                    break
        elif key in ("transition", "gecis", "geçiş"):
            vlow = core.fold_key(val)
            for cue, tr in _TRANSITION_ALIASES:
                if core.fold_key(cue) in vlow:
                    out["transition"] = tr
                    break
        elif key in ("music", "muzik", "müzik"):
            out["music"] = val
        elif key in ("speaker", "konusmaci", "konuşmaci", "konuşmacı"):
            out["speaker"] = val
        elif key in ("role", "unvan", "ünvan", "rol"):
            out["role"] = val
        elif key in ("headline", "baslik", "başlik", "başlık"):
            out["headline"] = val
        elif key in ("target", "hedef", "revenue"):
            out["target"] = val
        elif key in ("price", "fiyat"):
            out["price"] = val
        elif key in ("area", "metrekare", "m2", "alan", "sqft"):
            out["area"] = val
        elif key in ("rooms", "oda", "layout", "plan"):
            out["rooms"] = val
        elif key in ("location", "konum", "district", "semt", "ilce", "ilçe"):
            out["location"] = val
        elif key in ("floor", "kat"):
            out["floor"] = val
        elif key in ("feature", "features", "ozellik", "özellik", "ozellikler", "özellikler", "highlights"):
            feats = [x.strip() for x in re.split(r"\s*[,|;]\s*", val) if x.strip()]
            if feats:
                out["features"] = feats
        elif key in ("cta", "iletisim", "iletişim"):
            out["cta"] = val
        elif key in ("agent", "danisman", "danişman", "danışman", "broker"):
            out["agent"] = val
        elif key in ("phone", "telefon"):
            out["phone"] = val
        elif key in ("cards", "kartlar"):
            cards = _parse_cards_spec(val)
            if cards:
                out["cards"] = cards
        elif key in ("callouts", "odalar", "rooms_timeline"):
            callouts = _parse_callouts_spec(val)
            if callouts:
                out["callouts"] = callouts

    if "format" not in out:
        for cue, fmt in _FORMAT_ALIASES:
            if core.fold_key(cue) in low:
                out["format"] = fmt
                break
    if "transition" not in out:
        for cue, tr in _TRANSITION_ALIASES:
            if re.search(r"\b" + re.escape(core.fold_key(cue)) + r"\b", low):
                out["transition"] = tr
                break
    widgets: list[str] = []
    for cue, wk in _WIDGET_ALIASES:
        if core.fold_key(cue) in low and wk not in widgets:
            widgets.append(wk)
    if widgets:
        out["widgets"] = widgets
    return out


def shot_plan(brief: str, path: Path | None = None) -> dict:
    """Turn a short editing prompt into a format choice, atlas techniques, and overlays."""
    direction = parse_direction(brief)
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
