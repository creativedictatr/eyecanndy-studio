"""Cut pauses, retakes and a spoken countdown out of a clip, from the times of its words."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import re
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path

from eyecanndy import core, media
from eyecanndy.errors import UserError

DEFAULT_PROFILE = {
    "max_gap_s": 0.6,
    "target_gap_s": 0.3,
    "lead_pad_s": 0.08,
    "tail_pad_s": 0.2,
    "split_gap_s": 0.5,
    "remove_words": True,
}
COUNT = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
SLATE = set(COUNT) | {"action", "rolling", "speed", "and"}
FILE_FORM = 'a list of words, each like {"w": "Hello", "t0": 0.2, "t1": 0.5} with times in seconds'


def norm(w: str) -> str:
    return re.sub(r"[^\w']", "", core.fold_key(w))


# Sounds and small words that change nothing about what a sentence says.
_FILLERS = "um umm uh uhh uhm er erm eh ah hm hmm mm so ok okay ee eee ıı ııı şey yani işte hani"
FILLERS = frozenset(map(norm, _FILLERS.split()))
# No phrase ends on these, so saying it again after them is a new start.
OPEN_ENDS = frozenset({"the", "a", "an", "your", "our", "their"})
# What people say between two takes.
_BETWEEN = (
    "sorry again wait no oops cut stop let let's me start over restart redo take try that this it i i'll from the top "
    "beginning one more time once hold on "
    "pardon özür dilerim tekrar tekrardan baştan yeniden dur bir daha olmadı hayır kusura bakmayın kes kestik alalım alıyorum başlıyorum"
)
BETWEEN = frozenset(map(norm, _BETWEEN.split()))


def _cut_off(raw: str) -> str:
    """The letters of a word that was broken off, written like "hou-". Empty for a whole word."""
    m = re.fullmatch(r"\W*([^\W\d_]+)[-–—]+", raw)
    return norm(m.group(1)) if m else ""


def _slate(words: list[dict], pause_s: float) -> int:
    """How many words at the very start are a countdown or a call for action. A pause has to follow them."""
    end = 0
    for n in range(1, len(words)):
        run = [norm(w["w"]) for w in words[:n]]
        if run[-1] not in SLATE:
            break
        counts = [COUNT[r] for r in run if r in COUNT]
        countdown = len(counts) >= 3 and counts[-1] == 1 and all(a - b == 1 for a, b in itertools.pairwise(counts))
        if words[n]["t0"] - words[n - 1]["t1"] >= pause_s and ((run[-1] == "action" and n >= 2) or (countdown and run[-1] in COUNT)):
            end = n
    return end


def _utterances(words: list[dict], idx: list[int], split_gap: float) -> list[list[int]]:
    out, cur = [], []
    for k, i in enumerate(idx):
        cur.append(i)
        nxt = idx[k + 1] if k + 1 < len(idx) else None
        ends = re.search(r"[.!?]$", words[i]["w"]) is not None
        if nxt is None or ends or words[nxt]["t0"] - words[i]["t1"] >= split_gap:
            out.append(cur)
            cur = []
    return out


def _takes(words: list[dict], utts: list[list[int]], pause_s: float) -> Iterator[tuple[list[int], str]]:
    """Sentences that are said again later, and the talk between the takes. The last take stays.

    Two takes say the same words. Only fillers may differ, or the earlier one breaks off. A sentence
    that is complete both times may be meant as a repeat, so it also has to be long.
    """
    said = [[t for i in u if (t := norm(words[i]["w"])) and t not in FILLERS and not _cut_off(words[i]["w"])] for u in utts]
    part = [_cut_off(words[u[-1]]["w"]) for u in utts]
    talk = [all(norm(words[i]["w"]) in BETWEEN | FILLERS | SLATE for i in u) for u in utts]

    def broke_off(u: int, v: int) -> bool:
        a, b = said[u], said[v]
        if len(b) <= len(a) or b[: len(a)] != a:
            return False
        return b[len(a)].startswith(part[u]) if part[u] else len(a) >= 2 and a[-1] in OPEN_ENDS

    def same(first: range, second: range, paused: bool) -> bool:
        if len(first) > 1 and said[first[0]] != said[second[0]]:
            return False
        *whole, last = zip(first, second, strict=True)
        if any(said[u] != said[v] or part[u] for u, v in whole):
            return False
        if broke_off(*last):
            return True
        n = sum(len(said[u]) for u in first)
        return said[last[0]] == said[last[1]] and not part[last[0]] and (n >= 8 or (n >= 6 and paused))

    gone: set[int] = set()
    for b in range(len(utts) - 1, 0, -1):
        end = 0 if b in gone else b
        while end:
            a = end
            while a and talk[a - 1]:
                a -= 1
            for k in sorted({a, end}):
                paused = k < end or words[utts[end][0]]["t0"] - words[utts[end - 1][-1]]["t1"] >= pause_s
                size = next((m for m in range(min(k, len(utts) - b), 0, -1) if same(range(k - m, k), range(b, b + m), paused)), 0)
                if size:
                    break
            if not size:
                break
            if k < end:
                yield [i for u in utts[k:end] for i in u], "between takes"
            yield [i for u in utts[k - size : k] for i in u], "earlier take"
            gone.update(range(k - size, end))
            end = k - size


def _false_starts(words: list[dict], idx: list[int]) -> Iterator[list[int]]:
    """Words that broke off and are said again at once: "I want to I want to show", "a kit- a kitchen"."""
    raw = [words[i]["w"] for i in idx]
    tok = [norm(r) for r in raw]
    k = 0
    while k < len(tok):
        part = _cut_off(raw[k])

        def said_whole(n: int, k: int = k, part: str = part) -> bool:
            again = tok[k + 1 : k + n + 2]
            return len(again) == n + 1 and tok[k - n : k] == again[:-1] and again[-1].startswith(part) and (n > 0 or len(part) >= 3)

        n = next((n for n in range(min(k, 12), -1, -1) if said_whole(n)), None) if part else None
        if n is not None:
            yield idx[k - n : k + 1]
            k += 1
            continue
        for n in (5, 4, 3, 2):
            same = 0
            while k + n + same < len(tok) and tok[k + same] == tok[k + n + same]:
                same += 1
            # "a rose is a rose is a rose" repeats too, but not in whole copies: that is a figure of speech.
            whole = same and same % n == 0 and k + n + same < len(tok) and (k == 0 or tok[k - 1] != tok[k + n - 1])
            last = raw[k + n - 1] if whole else ""
            open_end = norm(last) in OPEN_ENDS or (n >= 3 and norm(last) == "to" and last[-1:].isalpha())
            if open_end and len(set(tok[k : k + n])) == n:
                yield idx[k : k + same]
                k += same + n - 1
                break
        k += 1


_WHY = {
    "slate": "the countdown before the start",
    "earlier take": "the same words come again, and the last take stays",
    "between takes": "said between two takes",
    "false start": "the words start again right after it",
}


def _seconds(key: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise UserError(f'"{key}" in the cutting profile must be a number of seconds, 0 or more')
    return float(value)


def cut_plan(words: list[dict], duration: float, profile: dict | None = None, fps: float | None = None) -> dict:
    p = {**DEFAULT_PROFILE, **(profile or {})}
    for key in DEFAULT_PROFILE:
        if key == "remove_words":
            if not isinstance(p[key], bool):
                raise UserError('"remove_words" in the cutting profile must be true or false')
        else:
            p[key] = _seconds(key, p[key])

    gone: list[tuple[list[int], str]] = []
    left = list(range(len(words)))
    if p["remove_words"]:
        s = _slate(words, p["split_gap_s"])
        gone += [(left[:s], "slate")] if s else []
        left = left[s:]
        gone += _takes(words, _utterances(words, left, p["split_gap_s"]), p["split_gap_s"])
        cut = {i for ids, _ in gone for i in ids}
        left = [i for i in left if i not in cut]
        gone += [(ids, "false start") for ids in _false_starts(words, left)]
        cut = {i for ids, _ in gone for i in ids}
        left = [i for i in left if i not in cut]
    dropped = sorted(
        ({"t0": words[ids[0]]["t0"], "t1": words[ids[-1]]["t1"], "why": why, "text": " ".join(words[i]["w"] for i in ids)} for ids, why in gone),
        key=lambda d: d["t0"],
    )
    warnings = [f'Cut out {d["t0"]:.1f} to {d["t1"]:.1f} s, "{d["text"]}": {_WHY[d["why"]]}.' for d in dropped]
    if not left:
        return {"keep": [], "words": [], "dropped": dropped, "duration": 0.0, "profile": p, "warnings": warnings}

    half = p["target_gap_s"] / 2
    segs: list[list[float]] = []
    seg_words: list[list[int]] = []
    for k, i in enumerate(left):
        w = words[i]
        gap = max(0.0, w["t0"] - (words[i - 1]["t1"] if i else 0.0))
        joined = k > 0 and left[k - 1] == i - 1
        if joined and gap <= p["max_gap_s"]:
            segs[-1][1] = max(segs[-1][1], w["t1"])
            seg_words[-1].append(i)
            continue
        if k:  # the edge may reach up to a removed word, never into it
            j = left[k - 1]
            segs[-1][1] += min(half, gap / 2 if joined else max(0.0, words[j + 1]["t0"] - words[j]["t1"]))
        segs.append([w["t0"] - min(half if k else p["lead_pad_s"], gap / 2 if joined else gap), w["t1"]])
        seg_words.append([i])
    segs[-1][1] = min(duration, segs[-1][1] + p["tail_pad_s"])
    if fps:
        frames = [(math.floor(a * fps + 1e-6), min(round(duration * fps), math.ceil(b * fps - 1e-6))) for a, b in segs]
        segs = [[a / fps, max(b, a + 1) / fps] for a, b in frames]
    out_words, t_out = [], 0.0
    for (a, b), ids in zip(segs, seg_words, strict=True):
        for i in ids:
            w = words[i]
            out_words.append({"w": w["w"], "t0": round(t_out + w["t0"] - a, 4), "t1": round(t_out + min(w["t1"], b) - a, 4), "src_t0": w["t0"]})
        t_out += b - a
    return {
        "keep": [[round(a, 4), round(b, 4)] for a, b in segs],
        "words": out_words,
        "dropped": dropped,
        "duration": round(t_out, 4),
        "profile": p,
        "warnings": warnings,
    }


def iou(a: list[list[float]], b: list[list[float]]) -> float:
    def length(iv):
        return sum(max(0.0, y - x) for x, y in iv)

    inter = sum(max(0.0, min(y1, y2) - max(x1, x2)) for x1, y1 in a for x2, y2 in b)
    union = length(a) + length(b) - inter
    return inter / union if union > 0 else 0.0


def render_cut(src: Path, keep: list[list[float]], out: Path, fps: float = 30) -> None:
    """Join the kept parts. Each part gets exactly the frames its times name, so later words stay on their sound."""
    info = media.probe(src)
    rate = Fraction(fps).limit_denominator(1001)
    n = len(keep)
    look = [f for f in (media.sdr_filter(info), "crop=trunc(iw/2)*2:trunc(ih/2)*2" if info.coded_width % 2 or info.coded_height % 2 else None) if f]
    graph = [f"[0:v]{','.join([*look, f'fps={rate}:start_time=0'])},split={n}" + "".join(f"[v{i}]" for i in range(n))]
    if info.has_audio:
        graph.append(f"[0:a]aresample=async=1:first_pts=0,asplit={n}" + "".join(f"[a{i}]" for i in range(n)))
    for i, (a, b) in enumerate(keep):
        first = round(a * fps)
        last = max(first + 1, round(b * fps))
        graph.append(f"[v{i}]trim=start_frame={first}:end_frame={last},setpts=PTS-STARTPTS[p{i}]")
        if info.has_audio:
            fade = max(0.0, (last - first) / fps - 0.01)
            graph.append(f"[a{i}]atrim=start={first / fps:.6f}:end={last / fps:.6f},asetpts=PTS-STARTPTS,afade=t=in:d=0.01,afade=t=out:st={fade:.4f}:d=0.01[q{i}]")
    parts = "".join(f"[p{i}]" + (f"[q{i}]" if info.has_audio else "") for i in range(n))
    tail = f";[c]{media.BT709}[v]" if info.hdr else ""
    graph.append(f"{parts}concat=n={n}:v=1:a={int(info.has_audio)}[{'c' if tail else 'v'}]" + ("[a]" if info.has_audio else "") + tail)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", media.arg(src), "-filter_complex", ";".join(graph), "-map", "[v]", "-r", str(rate)]
    if info.has_audio:
        cmd += ["-map", "[a]", *media.AAC, "-ar", "48000"]
    cmd += ["-c:v", "libx264", "-crf", "16", "-preset", "medium", *media.H264_COMPAT]
    media.write(cmd, out, f"Cutting {src.name}")


def _probe(src: Path) -> tuple[float, float]:
    info = media.probe(src)
    if not info.duration_s:
        raise UserError(f"this file does not say how long it is: {src}. Save it as .mp4 and try again")
    return info.duration_s, info.fps


def read_json(path: Path) -> object:
    if not path.exists():
        raise UserError(f"file not found: {path}")
    if path.is_dir():
        raise UserError(f"this is a folder, not a JSON file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise UserError(f"not a UTF-8 text file: {path}") from exc
    except ValueError as exc:
        raise UserError(f"not valid JSON: {path} ({exc})") from exc


def _word_problem(word: object, before: float, duration: float) -> str | None:
    if not isinstance(word, dict) or not {"w", "t0", "t1"} <= word.keys():
        found = f" It has {', '.join(map(str, word))}." if isinstance(word, dict) and word else ""
        return f"a word needs \"w\", \"t0\" and \"t1\".{found} The file must be {FILE_FORM}"
    text, t0, t1 = word["w"], word["t0"], word["t1"]
    if not isinstance(text, str) or not text.strip():
        return "it has no text. Remove it from the file"
    if any(isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) for t in (t0, t1)):
        return f'"{text}" needs a number of seconds in "t0" and "t1"'
    if t0 < 0:
        return f'"{text}" starts {-t0:g} s before the clip'
    if t1 < t0:
        return f'"{text}" ends before it starts ({t0:g} to {t1:g} s)'
    if t0 < before:
        return f'"{text}" starts at {t0:g} s, before the word in front of it ({before:g} s). The words must be sorted by time'
    if t0 >= duration or t1 > duration + 0.5:
        return f'"{text}" is at {t0:g} to {t1:g} s, but the clip is only {duration:g} s long. Use the words and the length of the same clip'
    return None


def read_words(path: Path, duration: float) -> list[dict]:
    """The words of a clip, checked: numbers, order, and inside the clip."""
    data = read_json(path)
    if isinstance(data, dict):
        data = data.get("words")
    if not isinstance(data, list):
        raise UserError(f"{path} must be {FILE_FORM}")
    before = 0.0
    for n, word in enumerate(data, 1):
        problem = _word_problem(word, before, duration)
        if problem:
            raise UserError(f"{path}, word {n}: {problem}")
        before = word["t0"]
    return [{**w, "w": " ".join(w["w"].split()), "t1": min(w["t1"], duration)} for w in data]


def _made_here(plan: Path) -> bool:
    try:
        return {"keep", "dropped", "duration"} <= json.loads(plan.read_text(encoding="utf-8")).keys()
    except (OSError, ValueError, AttributeError):
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy autocut", description="Cut pauses and retakes out of a clip, from the times of its words.")
    ap.add_argument("words", metavar="WORDS.json", help='a list of words, each with "w" (text), "t0" (start) and "t1" (end) in seconds')
    ap.add_argument("--out", required=True, metavar="DIR", help="folder for cut_plan.json, words.json and cut.mp4")
    ap.add_argument("--video", metavar="CLIP", help="the clip to cut")
    ap.add_argument("--duration", type=float, metavar="SECONDS", help="length of the clip, when you only want the plan")
    ap.add_argument("--profile", metavar="FILE", help='JSON file with other values, for example {"max_gap_s": 0.6}')
    ap.add_argument("--plan-only", action="store_true", help="write the plan and leave the clip as it is")
    ap.add_argument("--keep-words", action="store_true", help="remove no words, cut only pauses")
    a = ap.parse_args(argv)
    out = Path(a.out)
    if out.exists() and not out.is_dir():
        raise UserError(f"--out must be a folder, this is a file: {out}")
    results = {(out / name).resolve() for name in ("cut_plan.json", "words.json", "cut.mp4")}
    for own in filter(None, (a.words, a.video, a.profile)):
        if Path(own).resolve() in results:
            raise UserError(f"the result would overwrite your file {own}. Give --out another folder")
    fps = None
    if a.video:
        duration, fps = _probe(Path(a.video))
    elif a.duration is None:
        ap.error("--video or --duration is needed")
    elif not math.isfinite(a.duration) or a.duration <= 0:
        raise UserError("--duration must be a number of seconds above 0")
    else:
        duration = a.duration
    words = read_words(Path(a.words), duration)
    if not words:
        raise UserError(f"no words in this file: {a.words}")
    profile = read_json(Path(a.profile)) if a.profile else {}
    if isinstance(profile, dict):
        profile = profile.get("cut", profile)
    if not isinstance(profile, dict):
        raise UserError(f'{a.profile} must hold values like {{"max_gap_s": 0.6}}')
    plan = cut_plan(words, duration, {**profile, "remove_words": False} if a.keep_words else profile, fps)
    taken = sorted(p.name for p in results if p.exists())
    if taken and not _made_here(out / "cut_plan.json"):
        raise UserError(f"{out} already holds {taken[0]}, and no earlier run made it. The cut would replace it. Give --out another folder")
    out.mkdir(parents=True, exist_ok=True)
    (out / "cut_plan.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "words.json").write_text(json.dumps([{k: w[k] for k in ("w", "t0", "t1")} for w in plan["words"]], ensure_ascii=False), encoding="utf-8")
    warnings = list(plan["warnings"])
    if warnings:
        warnings.append("If any of this was meant, run again with --keep-words. Pauses are still cut then.")
    if a.video and not a.plan_only:
        render_cut(Path(a.video), plan["keep"], out / "cut.mp4", fps or 30)
        if hdr := media.probe(a.video).hdr:
            warnings.append(f"{Path(a.video).name} is an HDR clip ({hdr}). The cut is SDR, so that its colours look right on every screen.")
    print(json.dumps({"kept_s": plan["duration"], "segments": len(plan["keep"]), "dropped": [(d["why"], d["text"]) for d in plan["dropped"]], "warnings": warnings}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
