"""Automatic jump-cut and retake removal from word timestamps."""

from __future__ import annotations

import argparse
import difflib
import itertools
import json
import math
import re
import subprocess
from pathlib import Path

from eyecanndy import core

DEFAULT_PROFILE = {
    "max_gap_s": 0.6,
    "target_gap_s": 0.3,
    "lead_pad_s": 0.08,
    "tail_pad_s": 0.2,
    "split_gap_s": 0.5,
    "take_similarity": 0.75,
}
COUNT = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
SLATE = set(COUNT) | {"action", "rolling", "speed", "and"}


def norm(w: str) -> str:
    return re.sub(r"[^\w']", "", core.fold_key(w))


def _slate_end(words: list[dict]) -> int:
    i = 0
    while i < len(words) and norm(words[i]["w"]) in SLATE:
        i += 1
    run = [norm(w["w"]) for w in words[:i]]
    counts = [COUNT[r] for r in run if r in COUNT]
    countdown = len(counts) >= 2 and all(a > b for a, b in itertools.pairwise(counts))
    return i if "action" in run or countdown else 0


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


def _false_starts(words: list[dict], idx: list[int]) -> set[int]:
    drop: set[int] = set()
    k = 0
    while k < len(idx):
        for n in (5, 4, 3, 2):
            a = [norm(words[i]["w"]) for i in idx[k : k + n]]
            b = [norm(words[i]["w"]) for i in idx[k + n : k + 2 * n]]
            last = idx[k + 2 * n - 1] if k + 2 * n - 1 < len(idx) else None
            goes_on = last is not None and k + 2 * n < len(idx) and not re.search(r"[.!?]$", words[last]["w"])
            if len(a) == n and a == b and goes_on:
                drop.update(idx[k : k + n])
                k += n - 1
                break
        k += 1
    return drop


def cut_plan(words: list[dict], duration: float, profile: dict | None = None, fps: float | None = None) -> dict:
    p = {**DEFAULT_PROFILE, **(profile or {})}
    dropped: list[dict] = []

    def drop(ids: list[int], why: str) -> None:
        if ids:
            dropped.append({"t0": words[ids[0]]["t0"], "t1": words[ids[-1]]["t1"], "why": why, "text": " ".join(words[i]["w"] for i in ids)})

    s = _slate_end(words)
    drop(list(range(s)), "slate")
    idx = list(range(s, len(words)))
    utts = _utterances(words, idx, p["split_gap_s"])
    texts = [[norm(words[i]["w"]) for i in u] for u in utts]
    earlier: dict[int, int] = {}
    for a in range(len(utts)):
        if len(texts[a]) < 3:
            continue
        for b in range(len(utts) - 1, a, -1):
            if difflib.SequenceMatcher(None, texts[a], texts[b]).ratio() >= p["take_similarity"]:
                earlier[a] = b
                break
    gone: dict[int, str] = {}
    a = 0
    while a < len(utts):
        if a in earlier and a not in gone:
            start = min(earlier[x] for x in earlier if a <= x < earlier[a])
            block = [x for x in earlier if a <= x < start]
            if len(block) >= 2 or len(texts[a]) >= 6:
                last = max(block)
                for u in range(a, start):
                    gone[u] = "earlier take" if u <= last else "between takes"
                a = start
                continue
        a += 1
    keep_idx: list[int] = []
    for u, ids in enumerate(utts):
        if u in gone:
            drop(ids, gone[u])
        else:
            keep_idx.extend(ids)
    fs = sorted(_false_starts(words, keep_idx))
    run: list[int] = []
    for i in fs:
        if run and i != run[-1] + 1:
            drop(run, "false start")
            run = []
        run.append(i)
    drop(run, "false start")
    keep_idx = [i for i in keep_idx if i not in fs]
    if not keep_idx:
        return {"keep": [], "words": [], "dropped": dropped, "duration": 0.0, "profile": p}

    half = p["target_gap_s"] / 2
    segs: list[list[float]] = []
    seg_words: list[list[int]] = []
    for k, i in enumerate(keep_idx):
        w = words[i]
        if k == 0:
            segs.append([max(0.0, w["t0"] - p["lead_pad_s"]), w["t1"]])
            seg_words.append([i])
            continue
        prev = words[keep_idx[k - 1]]
        gap = w["t0"] - prev["t1"]
        adjacent = keep_idx[k - 1] == i - 1
        if adjacent and gap <= p["max_gap_s"]:
            segs[-1][1] = w["t1"]
            seg_words[-1].append(i)
        else:
            pad = min(half, max(gap, 0.0) / 2)
            segs[-1][1] = prev["t1"] + pad
            segs.append([w["t0"] - pad, w["t1"]])
            seg_words.append([i])
    segs[-1][1] = min(duration, segs[-1][1] + p["tail_pad_s"])
    if fps:
        segs = [[math.floor(a * fps) / fps, math.ceil(b * fps) / fps] for a, b in segs]
    out_words, t_out = [], 0.0
    for (a, b), ids in zip(segs, seg_words):
        for i in ids:
            w = words[i]
            out_words.append({"w": w["w"], "t0": round(t_out + w["t0"] - a, 4), "t1": round(t_out + w["t1"] - a, 4), "src_t0": w["t0"]})
        t_out += b - a
    return {"keep": [[round(a, 4), round(b, 4)] for a, b in segs], "words": out_words, "dropped": sorted(dropped, key=lambda d: d["t0"]), "duration": round(t_out, 4), "profile": p}


def iou(a: list[list[float]], b: list[list[float]]) -> float:
    def length(iv):
        return sum(max(0.0, y - x) for x, y in iv)

    inter = sum(max(0.0, min(y1, y2) - max(x1, x2)) for x1, y1 in a for x2, y2 in b)
    union = length(a) + length(b) - inter
    return inter / union if union > 0 else 0.0


def _has_audio(src: Path) -> bool:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(src)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return bool(out.strip())


def render_cut(src: Path, keep: list[list[float]], out: Path, fps: float = 30) -> None:
    audio = _has_audio(src)
    parts, labels = [], []
    for i, (a, b) in enumerate(keep):
        parts.append(f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS,fps={fps}[v{i}]")
        labels.append(f"[v{i}]")
        if audio:
            fade = max(0.0, b - a - 0.01)
            parts.append(f"[0:a]atrim=start={a}:end={b},asetpts=PTS-STARTPTS,afade=t=in:d=0.01,afade=t=out:st={fade:.4f}:d=0.01[a{i}]")
            labels.append(f"[a{i}]")
    n = len(keep)
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={n}:v=1:a={int(audio)}[v]" + ("[a]" if audio else "")
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-filter_complex", graph, "-map", "[v]"]
    if audio:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p", str(out)]
    subprocess.run(cmd, check=True)


def _probe(src: Path) -> tuple[float, float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate:format=duration", "-of", "json", str(src)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    j = json.loads(out)
    num, den = j["streams"][0]["r_frame_rate"].split("/")
    return float(j["format"]["duration"]), float(num) / float(den)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Automatic cuts from word timings.")
    ap.add_argument("words")
    ap.add_argument("--out", required=True)
    ap.add_argument("--video")
    ap.add_argument("--duration", type=float)
    ap.add_argument("--profile")
    ap.add_argument("--plan-only", action="store_true")
    a = ap.parse_args(argv)
    words = json.loads(Path(a.words).read_text(encoding="utf-8"))
    if isinstance(words, dict):
        words = words["words"]
    fps = None
    if a.video:
        duration, fps = _probe(Path(a.video))
    elif a.duration is not None:
        duration = a.duration
    else:
        ap.error("--video or --duration is needed")
    profile = json.loads(Path(a.profile).read_text(encoding="utf-8")) if a.profile else None
    if profile and "cut" in profile:
        profile = profile["cut"]
    plan = cut_plan(words, duration, profile, fps)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "cut_plan.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "words.json").write_text(json.dumps([{k: w[k] for k in ("w", "t0", "t1")} for w in plan["words"]], ensure_ascii=False), encoding="utf-8")
    if a.video and not a.plan_only and plan["keep"]:
        render_cut(Path(a.video), plan["keep"], out / "cut.mp4", fps or 30)
    print(json.dumps({"kept_s": plan["duration"], "segments": len(plan["keep"]), "dropped": [(d["why"], d["text"]) for d in plan["dropped"]]}, ensure_ascii=False))
    return 0 if plan["keep"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
