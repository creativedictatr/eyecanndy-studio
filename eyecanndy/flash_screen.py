"""Photosensitivity flash screen (ITU-R BT.1702-3 and WCAG 2.2 SC 2.3.1, SDR only).

`python3 -m eyecanndy.flash_screen --video <file>` prints JSON and exits 0 on PASS,
1 on FAIL, 2 on ERROR or UNSUPPORTED (HDR).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

SWING = 0.10  # WCAG 2.3.1: opposing luminance swing >= 10% of max relative luminance


def scan_video(path: str, width: int = 384, height: int = 216, stream: int | None = None) -> dict:
    """Run ITU-R BT.1702-3 & WCAG 2.2 SC 2.3.1 general-flash and red-flash scan on SDR video."""
    import numpy as np

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "stream=index,width,height,avg_frame_rate,color_transfer:stream_disposition=attached_pic",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        streams = json.loads(probe.stdout or "{}").get("streams") or []
    except ValueError:
        streams = []
    streams = [s for s in streams if not (s.get("disposition") or {}).get("attached_pic")]
    if probe.returncode or not streams:
        return {"verdict": "ERROR", "error": f"no video stream in {path}"}
    if any(s.get("color_transfer") in ("smpte2084", "arib-std-b67") for s in streams):
        return {
            "verdict": "UNSUPPORTED",
            "error": "HDR (PQ/HLG) input: this SDR sRGB screen cannot judge it",
        }
    if stream is None and len(streams) > 1:
        runs = [scan_video(path, width, height, stream=s["index"]) | {"stream_index": s["index"]} for s in streams]
        per = [{"stream_index": r["stream_index"], "verdict": r["verdict"]} for r in runs]
        bad = [r for r in runs if r["verdict"] not in ("PASS", "FAIL")]
        worst = bad[0] if bad else max(
            runs, key=lambda r: (r["verdict"] == "FAIL", max(r["max_flashes_in_1s"].values()))
        )
        return worst | {"streams": len(streams), "per_stream": per}

    st = streams[0] if stream is None else next(s for s in streams if s.get("index") == stream)
    try:
        num, den = st.get("avg_frame_rate", "0/0").split("/")
        fps = float(num) / float(den)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    if not fps > 0:
        return {"verdict": "ERROR", "error": "unknown frame rate"}

    n = width * height
    hold = max(1, round(fps * 0.1))
    union = max(1, round(fps * 0.05))

    bh, bw = height * 256 / 1080, width * 341 / 1920
    ny, nx = max(1, int(height - bh) + 1), max(1, int(width - bw) + 1)
    offs = [(oy, ox) for oy in sorted({0.0, -bh % 1.0}) for ox in sorted({0.0, -bw % 1.0})]

    def _interp(c, ys, xs):
        ys = np.clip(ys, 0, height)
        xs = np.clip(xs, 0, width)
        yi = np.minimum(ys.astype(np.int64), height - 1)
        xi = np.minimum(xs.astype(np.int64), width - 1)
        fy, fx = (ys - yi)[:, None], (xs - xi)[None, :]
        rows0, rows1 = c[yi], c[yi + 1]
        r = rows0 * (1 - fy) + rows1 * fy
        return r[:, xi] * (1 - fx) + r[:, xi + 1] * fx

    def _box(c, oy, ox):
        ys0, xs0 = np.arange(ny) + oy, np.arange(nx) + ox
        ys1, xs1 = ys0 + bh, xs0 + bw
        s = _interp(c, ys1, xs1) - _interp(c, ys0, xs1) - _interp(c, ys1, xs0) + _interp(c, ys0, xs0)
        return s / (bw * bh)

    def field_boxes(mask):
        lo = float(mask.min())
        if lo == float(mask.max()):
            return np.full(nx * ny, lo, dtype=np.float64)
        c = np.zeros((height + 1, width + 1), np.float64)
        c[1:, 1:] = mask.reshape(height, width).cumsum(0).cumsum(1)
        return np.max([_box(c, oy, ox) for oy, ox in offs], axis=0).ravel()

    def screen_box(mask):
        return np.array([mask.mean()])

    class Luma:
        """Relative-luminance extreme tracker with 0.80 darker-end gate."""

        def __init__(self, v):
            self.ext, self.lo, self.hi, self.start = v.copy(), v.copy(), v.copy(), v.copy()
            self.dirn = np.zeros(n, np.int8)
            self.counted = np.ones(n, bool)
            self.prev = v.copy()
            self.mstep = np.zeros(n, np.float32)
            self.tchg = np.full(n, -(10**9), np.int64)

        def step(self, v, swing=SWING, gate=0.80, k=0):
            d, und = self.dirn, self.dirn == 0
            self.lo = np.where(und & (v < self.lo), v, self.lo)
            self.hi = np.where(und & (v > self.hi), v, self.hi)
            up0 = und & (v - self.lo >= swing)
            dn0 = und & ~up0 & (self.hi - v >= swing)
            extend = ~und & (((d > 0) & (v > self.ext)) | ((d < 0) & (v < self.ext)))
            rev = ~und & ~extend & (np.abs(v - self.ext) >= swing)
            self.start = np.where(
                up0,
                self.lo,
                np.where(dn0, self.hi, np.where(rev, self.ext, self.start)),
            )
            self.dirn = np.where(
                up0, 1, np.where(dn0, -1, np.where(rev, -d, d))
            ).astype(np.int8)
            new = up0 | dn0 | rev
            stepv = np.abs(v - self.prev)
            self.mstep = np.where(new, stepv, np.where(extend, np.maximum(self.mstep, stepv), self.mstep))
            self.prev = v
            self.tchg[new | extend] = k
            self.ext = np.where(new | extend, v, self.ext)
            self.counted &= ~new
            hit = (
                ~self.counted
                & (np.abs(self.ext - self.start) >= swing)
                & (np.minimum(self.ext, self.start) < gate)
            )
            self.counted |= hit
            return hit, self.dirn

    class Red:
        """WCAG 2.0 + WCAG 2.2 u'v' saturated-red flash tracker."""

        def __init__(self, redv, uv, ok, sat):
            self.redv, self.uv, self.ok, self.sat = redv.copy(), uv.copy(), ok.copy(), sat.copy()
            self.r_redv, self.r_uv, self.r_ok, self.r_on = redv.copy(), uv.copy(), ok.copy(), sat.copy()
            self.last = np.zeros((n, 3), np.float32)
            self.pol = np.zeros(n, np.int8)
            self.by_uv = np.zeros(n, bool)

        @staticmethod
        def _gap(redv, uv, ok, r_redv, r_uv, r_ok):
            dr = redv - r_redv
            duv = np.where((ok & r_ok)[:, None], uv - r_uv, 0.0)
            far_uv = np.hypot(duv[:, 0], duv[:, 1]) > 0.2
            return dr, duv, (np.abs(dr) > 20) | far_uv, far_uv

        def step(self, redv, uv, ok, sat):
            take0 = ok & ~self.ok
            self.uv[take0] = uv[take0]
            self.ok[take0] = True
            cand = np.flatnonzero(sat | self.sat | self.r_on)
            hit = np.zeros(n, bool)
            if cand.size:
                hit[cand] = self._step(cand, redv[cand], uv[cand], ok[cand], sat[cand])
            return hit, self.pol

        def _step(self, c, redv, uv, ok, sat):
            g = lambda a: a[c]
            s_redv, s_uv, s_ok, s_sat = g(self.redv), g(self.uv), g(self.ok), g(self.sat)
            r_redv, r_uv, r_ok, r_on = g(self.r_redv), g(self.r_uv), g(self.r_ok), g(self.r_on)
            last, pol0 = g(self.last), g(self.pol)
            dra, duva, fara, uva = self._gap(redv, uv, ok, s_redv, s_uv, s_ok)
            drr, duvr, farr, uvr = self._gap(redv, uv, ok, r_redv, r_uv, r_ok)
            from_a = (sat | s_sat) & fara
            past = from_a | (r_on & farr)
            dr = np.where(from_a, dra, drr)
            duv = np.where(from_a[:, None], duva, duvr)
            stepv = np.concatenate([(dr / 20)[:, None], duv / 0.2], axis=1)
            new = ~last.any(axis=1) | ((stepv * last).sum(axis=1) < 0)
            hit = past & new
            pol = np.where(dr != 0, np.sign(dr), np.sign(duv[:, 0])).astype(np.int8)
            self.pol[c] = np.where(hit, pol, pol0)
            self.by_uv[c] = np.where(hit, np.where(from_a, uva, uvr), g(self.by_uv))
            self.last[c] = np.where(past[:, None], stepv, last)
            self.redv[c] = np.where(past, redv, s_redv)
            self.uv[c] = np.where(past[:, None], uv, s_uv)
            self.ok[c] = np.where(past, ok, s_ok)
            self.sat[c] = np.where(past, sat, s_sat)
            seen = sat | past
            self.r_on[c] = np.where(past, sat, r_on | sat)
            self.r_redv[c] = np.where(seen, redv, r_redv)
            self.r_uv[c] = np.where(seen[:, None], uv, r_uv)
            self.r_ok[c] = np.where(seen, ok, r_ok)
            return hit

    to_xyz = np.array(
        [[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]],
        np.float32,
    )
    code = np.arange(256, dtype=np.float32) / 255.0
    to_lin = np.where(code <= 0.04045, code / 12.92, ((code + 0.055) / 1.055) ** 2.4).astype(np.float32)

    def features(buf):
        raw = np.frombuffer(buf, np.uint8).reshape(n, 3)
        lin = to_lin[raw]
        xyz = lin @ to_xyz.T
        den = xyz[:, 0] + 15 * xyz[:, 1] + 3 * xyz[:, 2]
        ok = xyz[:, 1] > 1e-3
        safe = np.where(den > 0, den, 1)
        uv = np.stack([4 * xyz[:, 0] / safe, 9 * xyz[:, 1] / safe], axis=1)
        tot = lin.sum(axis=1)
        sat = (tot > 0) & (lin[:, 0] >= 0.8 * tot)
        redv = np.maximum(lin[:, 0] - lin[:, 1] - lin[:, 2], 0) * 320
        code_f = raw.astype(np.float32)
        ycode = code_f @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        rcode = code_f[:, 0] - 0.5 * (code_f[:, 1] + code_f[:, 2])
        return xyz[:, 1], redv, uv, ok, sat, ycode, rcode

    class Screen:
        """Rolling 1 s window transition counter per area rule."""

        RING = 64

        def __init__(self, boxes, local=False):
            self.boxes, self.ring, self.worst, self.at, self.peak = boxes, None, 0, None, 0.0
            self.max_plain = 0
            self.local, self.max_local = local, 0

        def step(self, k, up, dn, now, again, plain, busy=True):
            if not busy:
                return
            a_up, a_dn = self.boxes(up), self.boxes(dn)
            a_now = self.boxes(now)
            area = np.maximum(np.maximum(a_up, a_dn), a_now)
            if self.ring is None:
                self.ring = np.full((area.size, self.RING), -(10**9), np.int64)
                self.kind = np.zeros((area.size, self.RING), bool)
                self.idx = np.zeros(area.size, np.int64)
                self.last_ev = np.full(area.size, -(10**9), np.int64)
            self.peak = max(self.peak, float(area.max()))
            ev = (area > 0.25) & (a_now > 0) & ((k - self.last_ev >= hold) | (self.boxes(again) > 0.25))
            if not ev.any():
                return
            i = np.nonzero(ev)[0]
            p_up, p_dn, p_now = (self.boxes(x)[i] for x in plain)
            slot = self.idx[i] % self.RING
            self.ring[i, slot] = k
            self.kind[i, slot] = np.maximum(np.maximum(p_up, p_dn), p_now) > 0.25
            if self.local:
                cov = np.maximum(np.maximum(up, dn), now).reshape(height, width)
                cov = cov[: height // 8 * 8, : width // 8 * 8].reshape(
                    height // 8, 8, width // 8, 8
                ).mean(axis=(1, 3))
                if not hasattr(self, "occ"):
                    self.occ = np.zeros((self.RING, cov.size), np.float32)
                self.occ[slot[0]] = cov.ravel()
            self.idx[i] += 1
            self.last_ev[i] = k
            inwin = (k - self.ring[i]) / fps < 1.0
            cnt = inwin.sum(axis=1)
            self.max_plain = max(self.max_plain, int((inwin & self.kind[i]).sum(axis=1).max()))
            if self.local:
                o = self.occ[inwin[0]]
                cnt_b = (o > 0).sum(axis=0)
                order = np.argsort(-cnt_b, kind="stable")
                cum = np.cumsum(o.max(axis=0)[order]) / o.shape[1]
                reach = np.nonzero(cum > 0.25)[0]
                self.max_local = max(self.max_local, int(cnt_b[order[reach[0]]]) if reach.size else 0)
            j = int(cnt.argmax())
            if cnt[j] > self.worst:
                self.worst, self.at = int(cnt[j]), self.ring[i[j]][inwin[j]].min() / fps

    shifts = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]

    def edge_credit(group, sw, live, skip, cap):
        ref = np.where(group, sw, 0.0).reshape(height, width)
        best = np.zeros_like(ref)
        for dy, dx in shifts:
            sh = np.zeros_like(ref)
            sh[max(dy, 0) : height + min(dy, 0), max(dx, 0) : width + min(dx, 0)] = ref[
                max(-dy, 0) : height + min(-dy, 0), max(-dx, 0) : width + min(-dx, 0)
            ]
            best = np.where(np.abs(sh) > np.abs(best), sh, best)
        best = best.ravel()
        own = np.abs(sw)
        ok = live & ~skip & (np.abs(best) >= 8.0) & (np.sign(sw) == np.sign(best)) & (own < np.abs(best)) & cap
        return np.where(ok, own / np.where(ok, np.abs(best), 1.0), 0.0)

    screens = {
        "general_screen": Screen(screen_box, local=True),
        "general_field": Screen(field_boxes),
        "red_screen": Screen(screen_box, local=True),
        "red_field": Screen(field_boxes),
    }
    last = {m: {s: np.full(n, -(10**9)) for s in (1, -1)} for m in ("general", "red")}
    big = (st.get("width") or 0) >= width and (st.get("height") or 0) >= height
    flags = "area" if big else "neighbor"
    ff = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            path,
            "-map",
            f"0:{st.get('index', 0)}",
            "-vf",
            f"scale={width}:{height}:flags={flags},format=rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
    )
    k, luma, red, weak = 0, None, None, {}
    plain_hit = {"general": np.zeros(n, bool), "red": np.zeros(n, bool)}
    while True:
        buf = ff.stdout.read(n * 3)
        if len(buf) < n * 3:
            break
        y, redv, uv, ok, sat, ycode, rcode = features(buf)
        if luma is None:
            luma, red = Luma(y), Red(redv, uv, ok, sat)
            weak = {"general": Luma(ycode), "red": Luma(rcode)}
        else:
            sws, lives = {}, {}
            for m, v in (("general", ycode), ("red", rcode)):
                weak[m].step(v, swing=1.5, gate=float("inf"), k=k)
                sws[m] = (weak[m].ext - weak[m].start) * (weak[m].dirn != 0)
                lives[m] = k - weak[m].tchg < union
            for m, (hit, dirn) in (
                ("general", luma.step(y, k=k)),
                ("red", red.step(redv, uv, ok, sat)),
            ):
                plain_hit[m] = np.where(hit, luma.mstep >= SWING if m == "general" else red.by_uv, plain_hit[m])
                again = hit & (k - np.maximum(last[m][1], last[m][-1]) < hold)
                now = {}
                for s in (1, -1):
                    now[s] = hit & (dirn == s)
                    last[m][s][now[s]] = k
                up = (last[m][1] > last[m][-1]) & (k - last[m][1] < union)
                dn = (last[m][-1] > last[m][1]) & (k - last[m][-1] < union)
                busy = bool(up.any() or dn.any() or hit.any())
                if not busy:
                    for key in (f"{m}_screen", f"{m}_field"):
                        screens[key].step(k, None, None, None, None, None, busy=False)
                    continue
                nw = now[1] | now[-1]
                sw, live = sws[m], lives[m]
                cap = True
                w = [g + edge_credit(g, sw, live, g, cap) for g in (up, dn, nw)]
                pw = [
                    (g & plain_hit[m]) + edge_credit(g & plain_hit[m], sw, live, g, cap)
                    for g in (up, dn, nw)
                ]
                aw = again + edge_credit(again, sw, live, again, cap)
                for key in (f"{m}_screen", f"{m}_field"):
                    screens[key].step(k, w[0], w[1], w[2], aw, pw, busy)
        k += 1
    if ff.wait() != 0 or k == 0:
        return {"verdict": "ERROR", "error": f"ffmpeg could not decode {path}"}

    fails = [key for key, sc in screens.items() if sc.worst > 6]
    return {
        "frames": k,
        "fps": round(fps, 3),
        "verdict": "FAIL" if fails else "PASS",
        "failed": fails,
        "itu_fail": any(screens[x].worst > 6 for x in ("general_screen", "red_screen")),
        "wcag_fail": any(screens[x].worst > 6 for x in ("general_field", "red_field")),
        "max_flashes_in_1s": {key: float(sc.worst) / 2 for key, sc in screens.items()},
        "max_transitions_in_1s": {key: int(sc.worst) for key, sc in screens.items()},
        "worst_window_first_transition_s": {
            key: round(float(sc.at), 2) for key, sc in screens.items() if sc.at is not None
        },
        "max_concurrent_area": {key: round(float(sc.peak), 3) for key, sc in screens.items()},
        "strict_only": {
            key: {("summed_ramp" if key.startswith("general") else "wcag20_red_only"): int(sc.worst - sc.max_plain)}
            | ({"separate_areas": max(0, int(sc.worst - sc.max_local))} if sc.local else {})
            for key, sc in screens.items()
            if sc.worst
        },
        "rule": (
            "more than 3 flashes in any 1 s, each over 25% of the screen (ITU-R BT.1702-3) or of a "
            "10-degree field (WCAG 2.3.1); red per WCAG 2.0 and WCAG 2.2 note 3; SDR only"
        ),
    }


def _scan_yavg_tsv(tsv_path: str) -> int:
    with open(tsv_path) as fh:
        rows = [tuple(map(float, line.split())) for line in fh if len(line.split()) == 2]
    if not rows:
        print("frames 0 max_flashes_in_1s 0")
        return 0
    rows.sort()
    t = [r[0] for r in rows]
    y = [(r[1] - 16) / 219 for r in rows]
    turns: list[float] = []
    ext_v, direction = y[0], 0
    for ti, yi in zip(t[1:], y[1:]):
        if direction >= 0 and yi > ext_v or direction <= 0 and yi < ext_v:
            ext_v = yi
            if direction == 0 and abs(yi - y[0]) >= SWING:
                direction = 1 if yi > y[0] else -1
                turns.append(ti)
            continue
        if abs(yi - ext_v) >= SWING:
            turns.append(ti)
            direction = 1 if yi > ext_v else -1
            ext_v = yi
    worst = 0
    for s in t:
        cnt = sum(1 for x in turns if s <= x < s + 1.0)
        worst = max(worst, (cnt + 1) // 2)
    print(f"frames {len(rows)} luma_range {min(y):.2f}-{max(y):.2f} transitions {len(turns)} max_flashes_in_1s {worst}")
    return 1 if worst > 3 else 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "--video":
        if not os.path.isfile(args[1]):
            print(json.dumps({"verdict": "ERROR", "error": f"no such file: {args[1]}"}))
            return 2
        res = scan_video(args[1])
        print(json.dumps(res))
        return {"PASS": 0, "FAIL": 1}.get(res["verdict"], 2)
    if len(args) == 1 and os.path.isfile(args[0]):
        return _scan_yavg_tsv(args[0])
    print("Usage: python3 -m eyecanndy.flash_screen --video <file> | <yavg.tsv>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
