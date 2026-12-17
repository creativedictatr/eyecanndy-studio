"""Pitch missing graphics ideas from transcripts without building before approval."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from pathlib import Path

from eyecanndy import core

IDEAS = {
    "change": {
        "needs": "change",
        "pitch": "a before-to-after counter: both numbers on screen, the second growing out of the first",
        "why": "the library counts one number up from zero; nothing animates a before/after delta directly",
    },
    "compare": {
        "needs": "compare",
        "pitch": "a split card with two items side by side",
        "why": "no dedicated side-by-side comparison card exists yet",
    },
    "steps": {
        "needs": "steps",
        "pitch": "numbered steps that fill in as each one is said",
        "why": "checklist ticks items given upfront rather than live spoken steps",
    },
    "place": {
        "needs": "map",
        "pitch": "a map pin dropping on the place with its name",
        "why": "no location map element exists",
    },
    "duration": {
        "needs": "timeline",
        "pitch": "a timeline bar that fills over the period",
        "why": "calendar highlights a single date rather than a span",
    },
}
NUM = r"[$€₺£]?\d[\d.,]*%?"
NUM_WORDS = frozenset(
    map(
        core.fold_key,
        {
            "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
            "eleven", "twelve", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz",
        },
    )
)
UNITS = frozenset(
    map(
        core.fold_key,
        {
            "day", "days", "week", "weeks", "month", "months", "year", "years",
            "gün", "gündür", "hafta", "haftadır", "ay", "aydır", "yıl", "yıldır", "sene", "senedir",
        },
    )
)
STEP_WORDS = frozenset(
    map(
        core.fold_key,
        {
            "first", "firstly", "second", "secondly", "third", "thirdly", "finally", "lastly",
            "step", "birinci", "ikinci", "üçüncü", "ilk", "sonuncu",
        },
    )
)
COMPARE_WORDS = frozenset(
    map(
        core.fold_key,
        {"versus", "vs", "compared", "instead", "rather", "yerine", "kıyasla", "karşısında"},
    )
)
NOT_PLACES = frozenset(
    map(core.fold_key, {"i", "i'm", "i'll", "i've", "god", "instagram", "youtube", "tiktok", "claude"})
)
WEEKDAYS = frozenset(
    map(
        core.fold_key,
        {
            "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
            "pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi", "pazar",
        },
    )
)
NOT_PLACE_WORDS = frozenset(
    map(
        core.fold_key,
        {
            "python", "javascript", "excel", "canva", "spanish", "english", "french", "german",
            "turkish", "arabic", "italian", "portuguese", "chinese", "japanese", "russian",
            "korean", "hindi", "latin", "türkçe", "ingilizce", "almanca", "fransızca",
        },
    )
)
MONTH_NAMES = frozenset(
    map(
        core.fold_key,
        {
            "january", "february", "march", "april", "may", "june", "july", "august",
            "september", "october", "november", "december", "ocak", "şubat", "mart", "nisan",
            "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık",
        },
    )
)


def _bare(w: str) -> str:
    return re.sub(r"^[\"'“(]+|[.,!?;:\"'”)]+$", "", w)


def _low(w: str) -> str:
    return core.fold_key(_bare(w))


def _sentences(words: list[dict]) -> list[list[int]]:
    out: list[list[int]] = [[]]
    for i, w in enumerate(words):
        out[-1].append(i)
        if re.search(r"[.!?]$", w["w"]):
            out.append([])
    return [s for s in out if s]


def _is_num(tok: str) -> bool:
    return bool(re.fullmatch(NUM, _bare(tok))) or _low(tok) in NUM_WORDS


def find(words: list[dict]) -> list[dict]:
    found = []
    sents = _sentences(words)

    def add(idea: str, i: int, sent: list[int]) -> None:
        found.append({"idea": idea, "t": round(words[i]["t0"], 2), "i": i, "line": " ".join(words[k]["w"] for k in sent)})

    for sent in sents:
        low = [_low(words[i]["w"]) for i in sent]
        raw = [_bare(words[i]["w"]) for i in sent]
        for a, tok in enumerate(low):
            if tok == "from" and any(_is_num(x) for x in raw[a + 1 : a + 4]):
                rest = low[a + 2 :]
                if "to" in rest[:6]:
                    b = a + 2 + rest.index("to")
                    if any(_is_num(x) for x in raw[b + 1 : b + 5]):
                        add("change", sent[a], sent)
                        break
            if re.fullmatch(r"\d[\d.,]*'?(den|dan|ten|tan)", tok) and any(
                re.fullmatch(r"\d[\d.,]*'?(e|a|ye|ya)", x) for x in low[a + 1 : a + 6]
            ):
                add("change", sent[a], sent)
                break
        for a, tok in enumerate(low):
            if (
                tok in COMPARE_WORDS
                and (tok != "rather" or low[a + 1 : a + 2] == ["than"])
                and (tok != "instead" or low[a + 1 : a + 2] == ["of"])
            ):
                add("compare", sent[a], sent)
                break
        for a, tok in enumerate(low):
            if tok in UNITS and a and _is_num(raw[a - 1]) and low[a - 1] != "one":
                add("duration", sent[a - 1], sent)
                break
        for a, tok in enumerate(low):
            k = a + 1 + (low[a + 1 : a + 2] == ["the"])
            if (
                tok in ("in", "near")
                and k < len(raw)
                and raw[k][:1].isupper()
                and low[k] not in NOT_PLACES | MONTH_NAMES | WEEKDAYS | NOT_PLACE_WORDS
                and not re.search(r"(ish|ese)$", low[k])
            ):
                add("place", sent[k], sent)
                break
            if raw[a][:1].isupper() and re.fullmatch(r"\w+'(da|de|ta|te)", raw[a]) and tok.split("'")[0] not in NOT_PLACES:
                add("place", sent[a], sent)
                break
    opens = [s for s in sents if _low(words[s[0]]["w"]) in STEP_WORDS]
    if len(opens) >= 2:
        add("steps", opens[0][0], opens[0])
    return sorted(found, key=lambda m: m["t"])


def pitch(words: list[dict], video: str = "", ledger: str | Path | None = None) -> list[dict]:
    passed = set()
    if ledger is not None and Path(ledger).exists():
        try:
            passed = {k for k, e in _load(Path(ledger))["ideas"].items() if e.get("status") == "passed"}
        except (OSError, ValueError, KeyError, AttributeError):
            passed = set()
    out = []
    for m in find(words):
        idea = IDEAS[m["idea"]]
        if idea["needs"] in core.TYPES or m["idea"] in passed:
            continue
        out.append({**m, "video": video, "pitch": idea["pitch"], "why": idea["why"]})
    return out


def ledger_path(path: str | Path | None = None) -> Path:
    return Path(path or os.environ.get("EYECANNDY_OPPORTUNITIES") or Path.home() / ".eyecanndy" / "opportunities.json")


def _load(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"schema": "eyecanndy-opportunities.v1", "rule": "ideas only until approved", "ideas": {}}


def _save(path: Path, led: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(led, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def merge(moments: list[dict], path: str | Path | None = None) -> dict:
    p = ledger_path(path)
    led = _load(p)
    for m in moments:
        e = led["ideas"].setdefault(m["idea"], {"pitch": m["pitch"], "why": m["why"], "status": "pitched", "moments": []})
        key = (m["video"], m["line"])
        if all((x["video"], x["line"]) != key for x in e["moments"]):
            e["moments"].append({k: m[k] for k in ("video", "t", "line")})
    _save(p, led)
    return led


def decide(idea: str, status: str, path: str | Path | None = None) -> dict:
    if status not in ("approved", "passed", "pitched"):
        raise ValueError("status must be approved, passed, or pitched")
    p = ledger_path(path)
    led = _load(p)
    if idea not in led["ideas"]:
        raise KeyError(f"no idea {idea!r} in {p}")
    led["ideas"][idea].update(status=status, decided_on=dt.datetime.now(dt.UTC).date().isoformat())
    _save(p, led)
    return led["ideas"][idea]


def pulse(path: str | Path | None = None) -> str:
    led = _load(ledger_path(path))
    rows = sorted(led["ideas"].items(), key=lambda kv: (-len({m["video"] for m in kv[1]["moments"]}), -len(kv[1]["moments"])))
    out = ["# Graphics opportunities", "", "Rule: ideas only before approval.", ""]
    for name, e in rows:
        vids = {m["video"] for m in e["moments"]}
        out.append(f"## {name} [{e['status']}]: {len(e['moments'])} moments, {len(vids)} videos")
        out.append(f"- Pitch: {e['pitch']}")
        out.append(f"- Gap: {e['why']}")
        for m in e["moments"][:3]:
            out.append(f'- {m["video"]} {m["t"]:.1f} s: "{m["line"]}"')
        out.append("")
    if not rows:
        out.append("No opportunities recorded yet.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="opportunities", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("words")
    s.add_argument("--video", default="")
    s.add_argument("--ledger")
    pl = sub.add_parser("pulse")
    pl.add_argument("--ledger")
    for name in ("approve", "pass"):
        d = sub.add_parser(name)
        d.add_argument("idea")
        d.add_argument("--ledger")
    a = ap.parse_args(argv)
    if a.cmd == "scan":
        words = json.loads(Path(a.words).read_text(encoding="utf-8"))
        moments = pitch(words, a.video or Path(a.words).parent.name)
        merge(moments, a.ledger)
        print(json.dumps(moments, ensure_ascii=False, indent=1))
    elif a.cmd == "pulse":
        print(pulse(a.ledger))
    else:
        print(json.dumps(decide(a.idea, "approved" if a.cmd == "approve" else "passed", a.ledger), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
