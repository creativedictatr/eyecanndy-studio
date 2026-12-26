"""Photosensitivity flash screen (ITU-R BT.1702-3 and WCAG 2.2 SC 2.3.1, SDR only).

`python3 -m eyecanndy.flash_screen --video <file>` prints JSON and exits 0 on PASS,
1 on FAIL, 2 on ERROR or UNSUPPORTED (HDR). The file also works on its own: it needs
Python, numpy and FFmpeg, and nothing else from this package.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from collections.abc import Callable, Iterator
from fractions import Fraction
from typing import NamedTuple

import numpy as np

SWING = 0.10  # WCAG 2.3.1: opposing luminance swing >= 10% of max relative luminance
DARK_END = 0.80  # WCAG 2.3.1: the darker end of the swing is below this
AREA = 0.25  # share of the screen (ITU) or of a 10-degree field (WCAG)
MAX_TRANSITIONS = 6  # in any second; two transitions are one flash
FIELD_W, FIELD_H = 341, 256  # a 10-degree field, in pixels of a 1920x1080 picture

RULE = (
    "more than 3 flashes in any 1 s, each over 25% of the screen (ITU-R BT.1702-3) or of a "
    "10-degree field (WCAG 2.3.1, 341x256 pixels at 1080p); red per WCAG 2.0 and WCAG 2.2 note 3; "
    "flash rate and area only; SDR only"
)
NOT_CHECKED = ["regular patterns such as stripes", "flashing that goes on for more than five seconds"]
NOTE = "a screening aid for normal (SDR) video, not a certificate"
HDR = {"smpte2084": "PQ", "arib-std-b67": "HLG"}

# FFmpeg's words for a file that ends too early, for broken pictures inside it, and for frames its fps filter left out.
CUT_SHORT = re.compile(r"partial file|File ended prematurely")
DAMAGED = re.compile(r"Packet corrupt|corrupt input packet|corrupt decoded frame")
LEFT_OUT = re.compile(r"\] \d+ frames in, \d+ frames out; [1-9]\d* frames dropped")
MAX_RATE = Fraction(240)

TILE = 8
NEVER = -(10**9)
NEIGHBOURS = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]
TO_XYZ = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]], np.float32)
_CODE = np.arange(256, dtype=np.float32) / 255.0
TO_LINEAR = np.where(_CODE <= 0.04045, _CODE / 12.92, ((_CODE + 0.055) / 1.055) ** 2.4).astype(np.float32)


class _Frame:
    """What the trackers need to know about one picture of sRGB bytes."""

    def __init__(self, buf: bytes) -> None:
        raw = np.frombuffer(buf, np.uint8).reshape(-1, 3)
        self.linear = TO_LINEAR.take(raw)
        self.xyz = self.linear @ TO_XYZ.T
        self.luminance = self.xyz[:, 1].copy()
        self.has_colour = self.luminance > 1e-3
        code = raw.astype(np.float32)
        self.luma_code = code @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        self.red_code = code @ np.array([1, -0.5, -0.5], np.float32)
        # WCAG 2.2: R / (R + G + B) >= 0.8, which only pixels with more red than anything else can reach.
        self.saturated = np.zeros(len(raw), bool)
        i = np.flatnonzero(self.red_code > 0)
        light = self.linear[i]
        self.saturated[i] = light[:, 0] >= 0.8 * light.sum(axis=1)

    def uv(self, i: np.ndarray | slice) -> np.ndarray:
        """CIE 1976 u'v' of the pixels `i`."""
        xyz = self.xyz[i]
        den = xyz[:, 0] + 15 * xyz[:, 1] + 3 * xyz[:, 2]
        safe = np.where(den > 0, den, 1)
        return np.stack([4 * xyz[:, 0] / safe, 9 * xyz[:, 1] / safe], axis=1)

    def red(self, i: np.ndarray | slice) -> np.ndarray:
        """WCAG 2.0 red value, (R - G - B) x 320."""
        light = self.linear[i]
        return np.maximum(light[:, 0] - light[:, 1] - light[:, 2], 0) * 320


class _Swings:
    """The rise or fall every pixel is in, from its last turning point to its furthest value.

    A pixel that stays inside its swing changes nothing, so a step works only on the pixels
    that leave it. In ordinary video these are few, which is where the speed comes from.
    """

    def __init__(self, v: np.ndarray, swing: float) -> None:
        self.swing = swing
        self.start, self.furthest = v.copy(), v.copy()
        self.sign = np.zeros(v.size, np.float32)  # 1 rising, -1 falling, 0 before the first swing
        self.low, self.high = v.copy(), v.copy()  # range seen before the first swing
        self.moved = np.full(v.size, NEVER, np.int32)  # frame in which the swing last grew or turned

    def follow(self, v: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
        """The pixels whose swing grew in frame `k`, and those that began a new one."""
        ahead = (v - self.furthest) * self.sign
        grown, back = np.flatnonzero(ahead > 0), np.flatnonzero(ahead <= -self.swing)
        self.furthest[grown] = v[grown]
        self.start[back], self.furthest[back] = self.furthest[back], v[back]
        self.sign[back] *= -1
        new = [back]
        out = np.flatnonzero((v < self.low) | (v > self.high))
        if out.size:
            x = v[out]
            low, high = np.minimum(self.low[out], x), np.maximum(self.high[out], x)
            self.low[out], self.high[out] = low, high
            up = x - low >= self.swing
            down = ~up & (high - x >= self.swing)
            for first, start, sign in ((up, low, 1), (down, high, -1)):
                i = out[first]
                self.start[i], self.furthest[i], self.sign[i] = start[first], x[first], sign
                self.low[i], self.high[i] = -np.inf, np.inf
                new.append(i)
        turned = np.concatenate(new)
        self.moved[grown] = self.moved[turned] = k
        return grown, turned


class _Luminance:
    """General flashes: a swing of relative luminance counts once, when it is large and dark enough."""

    def __init__(self, f: _Frame) -> None:
        self.swings = _Swings(f.luminance, SWING)
        self.prev = f.luminance
        self.jump = np.zeros(self.prev.size, np.float32)  # largest change between two frames of this swing
        self.open = np.zeros(self.prev.size, bool)  # swings that have not counted yet

    def step(self, f: _Frame, k: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Pixels with a transition in this frame, its direction, and whether it was a jump and not a ramp."""
        s, y = self.swings, f.luminance
        grown, new = s.follow(y, k)
        self.jump[grown] = np.maximum(self.jump[grown], np.abs(y[grown] - self.prev[grown]))
        self.jump[new] = np.abs(y[new] - self.prev[new])
        self.prev = y
        self.open[new] = True
        i = np.concatenate([grown[self.open[grown]], new])
        i = i[np.minimum(s.furthest[i], s.start[i]) < DARK_END]
        self.open[i] = False
        return i, s.sign[i], self.jump[i] >= SWING


class _Red:
    """Red flashes: opposing changes to or from a saturated red.

    A change is large when the red value moves by more than 20 (WCAG 2.0) or the colour by more
    than 0.2 in the u'v' diagram (WCAG 2.2 note 3). It is measured from the last transition
    (`at`) and from the last saturated red (`ref`).
    """

    def __init__(self, f: _Frame) -> None:
        red, uv = f.red(slice(None)), f.uv(slice(None))
        self.at_red, self.at_uv, self.at_colour, self.at_sat = red.copy(), uv.copy(), f.has_colour.copy(), f.saturated.copy()
        self.ref_red, self.ref_uv, self.ref_colour, self.ref_on = red.copy(), uv.copy(), f.has_colour.copy(), f.saturated.copy()
        self.last = np.zeros((red.size, 3), np.float32)  # the last change, as a direction in red, u' and v'

    @staticmethod
    def _gap(now: tuple, then: tuple) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        d_red = now[0] - then[0]
        d_uv = np.where((now[2] & then[2])[:, None], now[1] - then[1], 0.0)
        by_uv = np.hypot(d_uv[:, 0], d_uv[:, 1]) > 0.2
        return d_red, d_uv, (np.abs(d_red) > 20) | by_uv, by_uv

    def step(self, f: _Frame, k: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Pixels with a transition in this frame, its direction, and whether WCAG 2.2 sees it too."""
        lit = np.flatnonzero(f.has_colour & ~self.at_colour)
        self.at_uv[lit], self.at_colour[lit] = f.uv(lit), True
        c = np.flatnonzero(f.saturated | self.at_sat | self.ref_on)
        now = red, uv, colour = f.red(c), f.uv(c), f.has_colour[c]
        sat, at_sat, ref_on, last = f.saturated[c], self.at_sat[c], self.ref_on[c], self.last[c]
        red_a, uv_a, far_a, by_uv_a = self._gap(now, (self.at_red[c], self.at_uv[c], self.at_colour[c]))
        red_r, uv_r, far_r, by_uv_r = self._gap(now, (self.ref_red[c], self.ref_uv[c], self.ref_colour[c]))
        from_at = (sat | at_sat) & far_a
        past = from_at | (ref_on & far_r)
        d_red, d_uv = np.where(from_at, red_a, red_r), np.where(from_at[:, None], uv_a, uv_r)
        change = np.concatenate([(d_red / 20)[:, None], d_uv / 0.2], axis=1)
        hit = past & (~last.any(axis=1) | ((change * last).sum(axis=1) < 0))
        sign = np.where(d_red != 0, np.sign(d_red), np.sign(d_uv[:, 0]))[hit]
        by_uv = np.where(from_at, by_uv_a, by_uv_r)[hit]

        i = c[past]
        self.last[i] = change[past]
        self.at_red[i], self.at_uv[i], self.at_colour[i], self.at_sat[i] = red[past], uv[past], colour[past], sat[past]
        self.ref_on[c] = np.where(past, sat, ref_on | sat)
        seen = sat | past
        i = c[seen]
        self.ref_red[i], self.ref_uv[i], self.ref_colour[i] = red[seen], uv[seen], colour[seen]
        return c[hit], sign, by_uv


class _Mask:
    """Changed pixels, and at their edge the pixels that count with a part share."""

    def __init__(self, full: np.ndarray, edge: np.ndarray, part: np.ndarray) -> None:
        self.full, self.edge, self.part = full, edge, part
        self.total = np.count_nonzero(full) + float(part.sum())
        self.fields: np.ndarray | None = None  # filled by _Field, so that it adds up only once

    def dense(self) -> np.ndarray:
        m = self.full.astype(np.float64)
        m[self.edge] = self.part
        return m


class _Edges:
    """Gives the edge of a flashing shape its part share.

    Scaling the picture down mixes the edge of a shape with what is around it. Such a pixel
    changes too little to count by itself, so it counts with its share of the strongest change
    next to it, when both go the same way.
    """

    def __init__(self, swings: _Swings, k: int, recent: int, height: int, width: int) -> None:
        self.change = swings.furthest - swings.start
        self.strong = np.abs(self.change) >= 8.0
        self.live = k - swings.moved < recent
        self.height, self.width = height, width

    def mask(self, group: np.ndarray, skip: np.ndarray) -> _Mask:
        """`group` as a mask, with part shares for the pixels around it that are not in `skip`."""
        h, w = self.height, self.width
        strong = np.zeros((h + 2, w + 2), bool)
        strong[1:-1, 1:-1] = (group & self.strong).reshape(h, w)
        near = strong[:-2] | strong[1:-1] | strong[2:]
        near = near[:, :-2] | near[:, 1:-1] | near[:, 2:]
        i = np.flatnonzero(near.ravel() & self.live & ~skip)
        if not i.size:
            return _Mask(group, i, np.empty(0))
        around = np.zeros((h + 2, w + 2), np.float32)
        around[1:-1, 1:-1] = self.change.reshape(h, w)
        around = (around * strong).ravel()
        at = (i // w + 1) * (w + 2) + i % w + 1
        best = np.zeros(i.size, np.float32)
        for dy, dx in NEIGHBOURS:
            beside = around[at - dy * (w + 2) - dx]
            best = np.where(np.abs(beside) > np.abs(best), beside, best)
        own, most = np.abs(self.change[i]), np.abs(best)
        part = (np.sign(self.change[i]) == np.sign(best)) & (own < most)
        return _Mask(group, i[part], own[part].astype(np.float64) / most[part])


class _Changes:
    """The transitions one frame adds, for one kind of flash. Masks that are rarely needed are made on demand."""

    def __init__(self, edges: _Edges, groups: tuple[np.ndarray, ...], twice: np.ndarray, plain: np.ndarray) -> None:
        self._edges, self._groups, self._twice, self._plain = edges, groups, twice, plain
        self.up, self.down, self.now = (edges.mask(g, g) for g in groups)

    @functools.cached_property
    def again(self) -> _Mask:
        """Pixels that changed twice in a short time."""
        return self._edges.mask(self._twice, self._twice)

    @functools.cached_property
    def plain(self) -> list[_Mask]:
        """The same transitions without those that only the stricter reading counts."""
        pairs = zip(self._groups, (self.up, self.down, self.now), strict=True)
        return [self._edges.mask(g & self._plain, g) if (g & ~self._plain).any() else m for g, m in pairs]


class _Screen:
    """Changed share of the whole picture."""

    def __init__(self, height: int, width: int) -> None:
        self.height, self.width = height, width

    def share(self, mask: _Mask, above: float) -> np.ndarray | None:
        """The share, or None when it is not above `above`."""
        share = mask.total / (self.height * self.width)
        return np.array([share]) if share > above else None

    def inside(self, j: int, group: np.ndarray) -> np.ndarray:
        """The part of `group` that lies in place `j`."""
        return group

    def leave(self, share: np.ndarray, j: int) -> None:
        """Take place `j` and those that are nearly the same out of `share`."""
        share[:] = 0

    def tiles(self, new: _Changes) -> np.ndarray:
        """Changed share of every small tile, to see whether the same places flash again."""
        m = np.maximum(np.maximum(new.up.dense(), new.down.dense()), new.now.dense())
        return m.reshape(self.height // TILE, TILE, self.width // TILE, TILE).mean(axis=(1, 3)).ravel().astype(np.float32)


class _Field:
    """Changed share of a 10-degree field, for every place in the picture where the field fits."""

    def __init__(self, height: int, width: int, field_h: float, field_w: float) -> None:
        self.height, self.width, self.h, self.w = height, width, field_h, field_w
        self.rows, self.cols = int(height - field_h) + 1, int(width - field_w) + 1
        # The field is not a whole number of pixels: it is tried with its top left on the pixel grid and with its bottom right on it.
        self.tops, self.lefts = sorted({0.0, -field_h % 1.0}), sorted({0.0, -field_w % 1.0})

    def share(self, mask: _Mask, above: float) -> np.ndarray | None:
        """The share at every place, or None when it is above `above` nowhere."""
        if mask.fields is None:
            limit = above * self.h * self.w
            if mask.total <= limit:
                return None
            if mask.total == mask.full.size:
                return np.ones(self.rows * self.cols)
            m = mask.dense().reshape(self.height, self.width)
            if self._at_most(m) <= limit - 1e-6:
                return None
            mask.fields = self._sums(m) / (self.h * self.w)
        return mask.fields

    def inside(self, j: int, group: np.ndarray) -> np.ndarray:
        """The part of `group` that lies in place `j`."""
        y, x = divmod(j, self.cols)
        part = np.zeros((self.height, self.width), bool)
        here = np.s_[y : y + math.ceil(self.h), x : x + math.ceil(self.w)]
        part[here] = group.reshape(part.shape)[here]
        return part.ravel()

    def leave(self, share: np.ndarray, j: int) -> None:
        """Take place `j` and those that are nearly the same out of `share`."""
        y, x = divmod(j, self.cols)
        h, w = int(self.h / 2), int(self.w / 2)
        share.reshape(self.rows, self.cols)[max(0, y - h) : y + h, max(0, x - w) : x + w] = 0

    def tiles(self, new: _Changes) -> None:
        return None

    def _at_most(self, m: np.ndarray) -> float:
        """No field holds more than this: the sum of the whole tiles that cover a field, which is quick to get."""
        t = np.zeros((self.height // TILE + 1, self.width // TILE + 1))
        t[1:, 1:] = m.reshape(self.height // TILE, TILE, self.width // TILE, TILE).sum(axis=(1, 3)).cumsum(0).cumsum(1)
        r, c = math.ceil(self.h / TILE) + 1, math.ceil(self.w / TILE) + 1
        return float((t[r:, c:] - t[:-r, c:] - t[r:, :-c] + t[:-r, :-c]).max())

    def _sums(self, m: np.ndarray) -> np.ndarray:
        """Sum of `m` inside the field, for every place."""
        total = np.zeros((self.height + 3, self.width + 3))  # running sums; the last row and column are there three times
        total[1:-2, 1:-2] = m.cumsum(0).cumsum(1)
        total[-2:] = total[-3]
        total[:, -2:] = total[:, -3:-2]
        best = np.zeros((self.rows, self.cols))
        for top in self.tops:
            rows = _lines(total, top + self.h, self.rows) - _lines(total, top, self.rows)
            for left in self.lefts:
                here = _lines(rows, left + self.w, self.cols, 1) - _lines(rows, left, self.cols, 1)
                np.maximum(best, here, out=best)
        return best.ravel()


def _lines(a: np.ndarray, start: float, count: int, axis: int = 0) -> np.ndarray:
    """`count` rows (or columns) of `a` from `start` on; a start between two of them mixes both."""
    i, part = int(start), start - int(start)
    first = a[i : i + count] if axis == 0 else a[:, i : i + count]
    if not part:
        return first
    second = a[i + 1 : i + 1 + count] if axis == 0 else a[:, i + 1 : i + 1 + count]
    return first * (1 - part) + second * part


class _Event(NamedTuple):
    frame: int
    here: np.ndarray  # the places with a transition
    plain: np.ndarray  # those that a milder reading counts too
    tiles: np.ndarray | None


class _Count:
    """Transitions in the last second, at every place one area rule looks at."""

    def __init__(self, rule: _Screen | _Field, fps: float, hold: int) -> None:
        self.rule, self.fps, self.hold = rule, fps, hold
        self.peak = 0.0  # largest changed share so far
        self.worst, self.since = 0, None  # most transitions in one second, and the time of the first of them
        self.plain, self.apart = 0, 0  # the most by the milder readings, for "strict_only"
        self.events: deque[_Event] = deque()
        self.seen: np.ndarray | None = None  # transitions at every place, by the strict and by the milder reading
        self.last: np.ndarray | None = None  # frame of the last one

    def step(self, k: int, new: _Changes) -> None:
        share = self.rule.share
        floor = min(self.peak, AREA)
        shares = [x for m in (new.up, new.down, new.now) if (x := share(m, floor)) is not None]
        if not shares:
            return
        area = np.maximum.reduce(shares)
        self.peak = max(self.peak, float(area.max()))
        here = area > AREA
        if not here.any() or (added := share(new.now, 0.0)) is None:
            return
        here &= added > 0
        if self.seen is None:
            self.seen = np.zeros((2, here.size), np.int16)
            self.last = np.full(here.size, NEVER, np.int32)
        soon = k - self.last < self.hold
        if (here & soon).any():  # so soon after the last one it counts only where the same pixels changed again
            twice = share(new.again, AREA)
            here &= ~soon if twice is None else ~soon | (twice > AREA)
        if not here.any():
            return
        while self.events and (k - self.events[0].frame) / self.fps >= 1.0:
            old = self.events.popleft()
            self.seen -= (old.here, old.plain)
        plain = np.zeros(here.size, bool)
        for m in new.plain:
            if (x := share(m, AREA)) is not None:
                plain |= x > AREA
        self.events.append(_Event(k, here, plain & here, self.rule.tiles(new)))
        self.seen += (here, plain & here)
        self.last[here] = k
        self.plain = max(self.plain, int(self.seen[1].max()))
        self.apart = max(self.apart, self._in_the_same_place())
        now = np.where(here, self.seen[0], 0)
        j = int(now.argmax())
        if now[j] > self.worst:
            self.worst = int(now[j])
            self.since = next(e.frame for e in self.events if e.here[j]) / self.fps

    def fail(self, area: float, first: int) -> None:
        """An area flashes together once more than is allowed, `first` being the frame of its first transition."""
        self.peak = max(self.peak, area)
        self.worst = self.apart = MAX_TRANSITIONS + 1
        self.since = first / self.fps

    def _in_the_same_place(self) -> int:
        """How often a quarter of the picture flashed, when it has to be the same quarter every time."""
        if self.events[-1].tiles is None:
            return 0
        tiles = np.stack([e.tiles for e in self.events])
        often = (tiles > 0).sum(axis=0)
        order = np.argsort(-often, kind="stable")
        enough = np.flatnonzero(np.cumsum(tiles.max(axis=0)[order]) / tiles.shape[1] > AREA)
        return int(often[order[enough[0]]]) if enough.size else 0


class _Flashes:
    """Finds the transitions of one kind of flash, general or red, and counts them by both area rules."""

    def __init__(self, tracker: _Luminance | _Red, code: np.ndarray, screen: _Screen, field: _Field, fps: float) -> None:
        self.tracker, self.code, self.screen = tracker, _Swings(code, 1.5), screen
        self.hold = max(1, round(fps * 0.1))
        # Pixels that change within a twentieth of a second flash together. Rounded up, so that at 24 or 29.97 frames
        # a second a part of the picture that is one frame late still counts with the rest, as it does at 30.
        self.recent = max(1, math.ceil(fps * 0.05))
        self.at = np.full(code.size, NEVER, np.int32)  # frame of the last transition of every pixel
        self.sign = np.zeros(code.size, np.float32)
        self.plain = np.zeros(code.size, bool)
        self.newest = NEVER
        self.together = _Together(code.size, fps)
        self.counts = {"screen": _Count(screen, fps, self.hold), "field": _Count(field, fps, self.hold)}

    def step(self, f: _Frame, code: np.ndarray, k: int) -> None:
        self.code.follow(code, k)
        i, sign, plain = self.tracker.step(f, k)
        if i.size:
            self.newest = k
        if k - self.newest >= self.recent:
            return
        twice = np.zeros(code.size, bool)
        twice[i[k - self.at[i] < self.hold]] = True
        self.at[i], self.sign[i], self.plain[i] = k, sign, plain
        recent = k - self.at < self.recent
        groups = recent & (self.sign > 0), recent & (self.sign < 0), self.at == k
        edges = _Edges(self.code, k, self.recent, self.screen.height, self.screen.width)
        new = _Changes(edges, groups, twice, self.plain)
        for count in self.counts.values():
            count.step(k, new)
        self.together.step(self, i, k)



class _Together:
    """Finds areas that flash together whatever the fade looks like.

    `_Count` adds up pixels that change in the same twentieth of a second. In a slow fade the bright parts of a picture
    have changed by 10 % long before the dark ones, so parts that dim together never add up there. Here the question is
    another one: is there an area whose pixels are all light, then all dark, and so on, more often than allowed in one
    second? In a scrolling text every pixel changes as often, but never the same ones together.
    """

    PLACES, SAMPLES = 8, 8  # fields to try in one frame, and pixels to try in each

    def __init__(self, size: int, fps: float) -> None:
        self.fps = fps
        self.old = 0  # how many of the frames kept are older than a second
        self.second: deque[tuple[int, np.ndarray, np.ndarray]] = deque()  # frame, pixels with a transition, state of all pixels
        self.seen = np.zeros(size, np.int16)  # transitions of every pixel in the last second
        self.over = np.full(size, NEVER, np.int32)  # frame in which that was last more than allowed
        # Bright and dark parts get there at different moments of the same fade, so the frames of one fade more are kept.
        self.fade = max(1, round(fps / 6))

    def step(self, flashes: _Flashes, i: np.ndarray, k: int) -> None:
        while self.old < len(self.second) and (k - self.second[self.old][0]) / self.fps >= 1.0:
            self.seen[self.second[self.old][1]] -= 1
            self.old += 1
        while self.second and (k - self.second[0][0] - self.fade) / self.fps >= 1.0:
            self.second.popleft()
            self.old -= 1
        self.second.append((k, i, flashes.sign.astype(np.int8)))
        self.seen[i] += 1
        self.over[self.seen > MAX_TRANSITIONS] = k
        open_counts = [c for c in flashes.counts.values() if c.worst <= MAX_TRANSITIONS]
        # In a fade all parts are still on the move when the last one has changed by 10 %. In a moving pattern they are not.
        often = (k - self.over < self.fade) & (k - flashes.code.moved < flashes.recent)
        if not i.size or not open_counts or not often.any():
            return
        height, width = flashes.screen.height, flashes.screen.width
        edges = _Edges(flashes.code, k, self.fade, height, width)
        for count in open_counts:
            share = count.rule.share(edges.mask(often, often), AREA)
            for _ in range(self.PLACES):
                if share is None or share.max() <= AREA:
                    break
                j = int(share.argmax())
                group = self._largest(np.flatnonzero(count.rule.inside(j, often)), often.size)
                area = count.rule.share(edges.mask(group, group), AREA)
                if area is not None and area.max() > AREA:
                    count.fail(float(area.max()), self.second[0][0])
                    break
                count.rule.leave(share, j)

    def _largest(self, i: np.ndarray, size: int) -> np.ndarray:
        """The most of the pixels `i` that were in the same state at `MAX_TRANSITIONS + 1` moments, light and dark in turn."""
        states = np.stack([state[i] for _, _, state in self.second])
        best = np.zeros(i.size, bool)
        for sample in np.unique(np.linspace(0, i.size - 1, self.SAMPLES).astype(int)):
            own = states[:, sample]
            turns = np.flatnonzero(np.diff(own)) + 1
            group = np.ones(i.size, bool)
            for run, moment in list(zip(np.split(states, turns), np.split(own, turns), strict=True))[-MAX_TRANSITIONS - 1 :]:
                same = (run == moment[0]) & group
                group = same[same.sum(axis=1).argmax()]
            if group.sum() > best.sum():
                best = group
        mask = np.zeros(size, bool)
        mask[i[best]] = True
        return mask


class _Average:
    """Finds flashing by the average brightness of the screen and of fields spread over it.

    `_Together` follows single pixels, and when the camera moves, other lights pass over them. The average of a field
    goes down and up with its lights all the same. A swing of the average is a transition when more than a quarter of
    the field changed with it by 10 %. A movement alone keeps the average steady.

    Lights that go up while others go down would hide them in the average. So it is taken again with everything brighter
    than a cap counted as the cap: there only the darker lights move it.
    """

    STEP = 4  # fields start a quarter of their size apart
    CAPS = (1.0, 0.4, 0.2)

    def __init__(self, counts: dict[str, _Count], height: int, width: int, fps: float) -> None:
        self.fps, self.height, self.width = fps, height, width
        self.counts, self.places = counts, [("screen", np.s_[:, :])]
        h, w = math.ceil(counts["field"].rule.h), math.ceil(counts["field"].rule.w)
        for y in self._starts(height - h, h):
            self.places += [("field", np.s_[y : y + h, x : x + w]) for x in self._starts(width - w, w)]
        self.box = np.array([(*p[0].indices(height)[:2], *p[1].indices(width)[:2]) for _, p in self.places])
        self.places *= len(self.CAPS)
        self.swings: _Swings | None = None
        # For the last transitions of every place: the frame it started from, and the one in which the average had changed enough.
        self.turns: list[deque[tuple[int, int]]] = [deque(maxlen=MAX_TRANSITIONS + 1) for _ in self.places]
        self.pictures: dict[int, np.ndarray] = {}  # the frames that a turning point can still name

    def _starts(self, room: int, size: int) -> list[int]:
        return sorted({round(v) for v in np.linspace(0, max(0, room), 1 + math.ceil(max(0, room) * self.STEP / size))})

    def _averages(self, picture: np.ndarray) -> np.ndarray:
        total = np.zeros((self.height + 1, self.width + 1))
        total[1:, 1:] = picture.cumsum(0, dtype=np.float64).cumsum(1)
        top, bottom, left, right = self.box.T
        return (total[bottom, right] - total[top, right] - total[bottom, left] + total[top, left]) / ((bottom - top) * (right - left))

    def step(self, luminance: np.ndarray, k: int) -> None:
        picture = luminance.reshape(self.height, self.width)
        average = np.concatenate([self._averages(picture if cap == 1.0 else np.minimum(picture, cap)) for cap in self.CAPS])
        self.pictures[k] = picture
        while (first := next(iter(self.pictures))) < k - 1.5 * self.fps:
            del self.pictures[first]
        if self.swings is None:
            self.swings = _Swings(average, AREA * SWING)
            return
        peak = self.swings.moved.copy()
        grown, turned = self.swings.follow(average, k)
        for j in turned:
            self.turns[j].append((int(peak[j]) if peak[j] > NEVER else k - 1, k))
        for j in (*grown, *turned):
            rule, place = self.places[j]
            turns = self.turns[j]
            if len(turns) <= MAX_TRANSITIONS or (k - turns[0][1]) / self.fps >= 1.0 or self.counts[rule].worst > MAX_TRANSITIONS:
                continue
            # Panels that enter the field shift these moments, but hardly the turning points. Three flashes in one second are allowed.
            if (turns[-1][0] - turns[1][0] + 1) / self.fps * MAX_TRANSITIONS / (MAX_TRANSITIONS - 1) >= 1.0:
                continue
            ends = [start for start, _ in turns] + [k]
            sign, areas = -self.swings.sign[j], []
            for a, b in itertools.pairwise(reversed(ends)):  # backwards in time
                now, then = self.pictures.get(a), self.pictures.get(b)
                if now is None or then is None:
                    break
                now, then = now[place], then[place]
                areas.append(float((((then - now) * sign >= SWING) & (np.minimum(now, then) < DARK_END)).mean()))
                if areas[-1] <= AREA:
                    break
                sign = -sign
            else:
                self.counts[rule].fail(min(areas), turns[0][1])


class _Problem(Exception):
    """Why a file cannot be judged, in one sentence."""


def complaints(log: str) -> str:
    """The warnings and errors in what `ffmpeg -v level+...` wrote, without the lines that only repeat names and titles."""
    return "\n".join(re.findall(r"^(?:\[[^\]]* @ [^\]]*\] )*\[(?:warning|error|fatal)\] (.*)", log, flags=re.MULTILINE))


def _fraction(raw: object) -> Fraction | None:
    try:
        f = Fraction(str(raw).replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


def _video_streams(path: str) -> tuple[list[dict], float | None]:
    """The video streams of a file as ffprobe describes them, and the length the file claims."""
    if not os.path.exists(path):
        raise _Problem(f"file not found: {path}")
    if os.path.isdir(path):
        raise _Problem(f"this is a folder, not a video: {path}")
    if os.path.getsize(path) == 0:
        raise _Problem(f"the file is empty: {path}")
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    if missing:
        raise _Problem(f"{' and '.join(missing)} not found on PATH. Install FFmpeg: https://ffmpeg.org/download.html")
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", os.path.abspath(path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if r.returncode:
        raise _Problem(f"not a readable video: {path}")
    info = json.loads(r.stdout or "{}")
    pictures = [
        s
        for s in info.get("streams") or []
        if s.get("codec_type") == "video" and s.get("width") and s.get("height") and not (s.get("disposition") or {}).get("attached_pic")
    ]
    if not pictures:
        raise _Problem(f"no video picture in this file: {path}")
    length = _fraction((info.get("format") or {}).get("duration"))
    return pictures, float(length) if length else None


def scan_rate(real: Fraction | None, average: Fraction | None) -> Fraction:
    """A steady clip is read at its own rate. Any other is read faster, so that no frame falls between two steps."""
    if real and average and real <= MAX_RATE and abs(real - average) * 1000 <= average:
        return real
    return min(Fraction(120), max(Fraction(60), real or Fraction(0), average or Fraction(0)))


def _layout(stream: dict) -> tuple[int, int, float, float, str]:
    """Width and height of the scan picture, height and width of the 10-degree field on it, and how to scale.

    The field covers 341x256 pixels of a wide picture 1920x1080 and of an upright or square one that is 1080 wide.
    """
    w, h = stream["width"], stream["height"]
    pixel = _fraction(stream.get("sample_aspect_ratio")) or Fraction(1)
    side = next((d["rotation"] for d in stream.get("side_data_list") or [] if "rotation" in d), None)
    turn = side if side is not None else (stream.get("tags") or {}).get("rotate", 0)
    if round(float(turn) / 90) % 2:
        w, h, pixel = h, w, 1 / pixel
    shape = float(w * pixel / h)
    if shape > 1:
        width, height = 384, 216
        field_h, field_w = height * FIELD_H / 1080, width * FIELD_W / 1920
    else:
        width, height = 216, TILE * round(216 / TILE / shape)
        field_h, field_w = height * FIELD_H * shape / 1080, width * FIELD_W / 1080
    return width, height, field_h, field_w, "area" if w >= width and h >= height else "neighbor"


def _scan_stream(path: str, stream: dict, file_s: float | None, progress: Callable[[float], None] | None, rate: Fraction | None = None) -> dict:
    rate = rate or scan_rate(_fraction(stream.get("r_frame_rate")), _fraction(stream.get("avg_frame_rate")))
    fps = float(rate)
    own_s = _fraction(stream.get("duration"))
    length = float(own_s) if own_s else file_s
    width, height, field_h, field_w, flags = _layout(stream)
    screen, field = _Screen(height, width), _Field(height, width, field_h, field_w)
    size = width * height * 3
    # `fps` comes last: a repeated frame is then only a copy, and copies are skipped below.
    chain = f"scale={width}:{height}:flags={flags}+accurate_rnd+full_chroma_int,format=rgb24,fps={rate}"
    source = ["-i", os.path.abspath(path), "-map", f"0:{stream['index']}"]
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-v", "level+verbose", *source, "-vf", chain, "-f", "rawvideo", "-"]
    k, last, kinds = 0, b"", {}
    with tempfile.TemporaryFile() as log:
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log) as ff:
            while len(buf := ff.stdout.read(size)) == size:
                if buf != last:
                    last, f = buf, _Frame(buf)
                    codes = {"general": f.luma_code, "red": f.red_code}
                    if not kinds:
                        trackers = {"general": _Luminance(f), "red": _Red(f)}
                        kinds = {kind: _Flashes(trackers[kind], codes[kind], screen, field, fps) for kind in trackers}
                        average = _Average(kinds["general"].counts, height, width, fps)
                    else:
                        for kind, flashes in kinds.items():
                            flashes.step(f, codes[kind], k)
                    average.step(f.luminance, k)
                k += 1
                if progress and length:
                    progress(min(1.0, k / fps / length))
        log.seek(0)
        said = log.read().decode("utf-8", "replace")
    trouble = complaints(said)
    if k == 0:
        return {"verdict": "ERROR", "error": f"FFmpeg could not read the picture of {path} ({trouble.partition(chr(10))[0][:300] or 'it gave no reason'})"}

    counts = {f"{kind}_{rule}": c for kind, flashes in kinds.items() for rule, c in flashes.counts.items()}
    failed = [gate for gate, c in counts.items() if c.worst > MAX_TRANSITIONS]
    if not failed and rate < MAX_RATE and LEFT_OUT.search(said):
        # Some files state a rate they do not keep. A strobe could hide in the frames that were left out.
        return _scan_stream(path, stream, file_s, progress, MAX_RATE)
    warnings = []
    seconds = k / fps
    if ff.returncode or CUT_SHORT.search(trouble) or (own_s is not None and float(own_s) - seconds > max(0.25, 2 / fps)):
        of = f" of {length:.1f} s" if length and length - seconds >= 0.1 else ""
        cut = f"the file is cut short or damaged: only {seconds:.1f} s{of} could be read. Copy or export it again and check the new file"
        if not failed:
            return {"verdict": "ERROR", "error": cut}
        warnings.append(f"T{cut[1:]}.")
    elif DAMAGED.search(trouble):
        warnings.append("Some pictures in this file are damaged, so another player may show something else. Export the video again and check the new file.")
    return {
        "frames": k,
        "fps": round(fps, 3),
        "verdict": "FAIL" if failed else "PASS",
        "failed": failed,
        "itu_fail": any(gate.endswith("_screen") for gate in failed),
        "wcag_fail": any(gate.endswith("_field") for gate in failed),
        "max_flashes_in_1s": {gate: c.worst / 2 for gate, c in counts.items()},
        "max_transitions_in_1s": {gate: c.worst for gate, c in counts.items()},
        "worst_window_first_transition_s": {gate: round(c.since, 2) for gate, c in counts.items() if c.since is not None},
        "max_concurrent_area": {gate: round(c.peak, 3) for gate, c in counts.items()},
        "strict_only": {
            gate: {"summed_ramp" if gate.startswith("general") else "wcag20_red_only": c.worst - c.plain}
            | ({"separate_areas": max(0, c.worst - c.apart)} if gate.endswith("_screen") else {})
            for gate, c in counts.items()
            if c.worst
        },
        "rule": RULE,
        "not_checked": NOT_CHECKED,
        "note": NOTE,
        "warnings": warnings,
    }


def scan_video(path: str, *, progress: Callable[[float], None] | None = None) -> dict:
    """Look for flashing in every video stream of a file.

    The answer always has a "verdict": PASS, FAIL, UNSUPPORTED (HDR) or ERROR; the last two
    come with an "error" that says why. `progress` is called with the share that is done, 0 to 1.
    """
    try:
        streams, file_s = _video_streams(path)
    except _Problem as exc:
        return {"verdict": "ERROR", "error": str(exc)}
    hdr = next((HDR[s["color_transfer"]] for s in streams if s.get("color_transfer") in HDR), None)
    if hdr:
        return {
            "verdict": "UNSUPPORTED",
            "error": f"this is an HDR clip ({hdr}) and the limits for flashing are for normal (SDR) video. Export an SDR version and check that",
        }
    runs = []
    for i, s in enumerate(streams):
        part = progress and (lambda share, i=i: progress((i + share) / len(streams)))
        runs.append(_scan_stream(path, s, file_s, part) | {"stream_index": s["index"]})
    per_stream = [{"stream_index": r["stream_index"], "verdict": r["verdict"]} for r in runs]
    unread = [r for r in runs if r["verdict"] == "ERROR"]
    worst = unread[0] if unread else max(runs, key=lambda r: (r["verdict"] == "FAIL", max(r["max_flashes_in_1s"].values())))
    if len(runs) == 1:
        del worst["stream_index"]
        return worst
    return worst | {"streams": len(runs), "per_stream": per_stream}


@contextlib.contextmanager
def percent_line(what: str) -> Iterator[Callable[[float], None] | None]:
    """A running percentage for a person at a terminal. Without one it gives None and prints nothing."""
    if not sys.stderr.isatty():
        yield None
        return
    shown = -1

    def show(share: float) -> None:
        nonlocal shown
        if int(share * 100) != shown:
            shown = int(share * 100)
            print(f"\r{what}: {shown} %", end="", file=sys.stderr, flush=True)

    try:
        yield show
    finally:
        print("\r" + " " * (len(what) + 7) + "\r", end="", file=sys.stderr, flush=True)


def _scan_table(path: str) -> int:
    """The same count for a list of average brightness values, without areas and without red."""
    rows = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                with contextlib.suppress(ValueError):
                    t, y = map(float, line.split())
                    rows.append((t, (y - 16) / 219))
    except OSError as exc:
        print(f"eyecanndy flash-scan: cannot read {path}: {exc.strerror}", file=sys.stderr)
        return 2
    if not rows:
        print(f"eyecanndy flash-scan: no brightness values in {path}. Each line needs a time in seconds and a value from 16 to 235", file=sys.stderr)
        return 2
    rows.sort()
    times, y = zip(*rows, strict=True)
    turns: list[float] = []
    furthest, direction = y[0], 0
    for t, v in rows[1:]:
        if (direction >= 0 and v > furthest) or (direction <= 0 and v < furthest):
            furthest = v
            if direction == 0 and abs(v - y[0]) >= SWING:
                direction = 1 if v > y[0] else -1
                turns.append(t)
        elif abs(v - furthest) >= SWING:
            turns.append(t)
            direction = 1 if v > furthest else -1
            furthest = v
    worst = max((sum(s <= t < s + 1.0 for t in turns) + 1) // 2 for s in times)
    print(f"frames {len(rows)} luma_range {min(y):.2f}-{max(y):.2f} transitions {len(turns)} max_flashes_in_1s {worst}")
    return 1 if worst > MAX_TRANSITIONS // 2 else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="eyecanndy flash-scan",
        description=f"Check a video for flashing that can cause seizures: {RULE}. This is {NOTE}. Not checked: {'; '.join(NOT_CHECKED)}.",
        epilog="Prints one line of JSON. Exit code: 0 no flashing above the limits, 1 flashing found, 2 could not check (the JSON says why).",
    )
    ap.add_argument("video", nargs="?", metavar="VIDEO", help="the video file")
    ap.add_argument("--video", dest="option", metavar="VIDEO", help="the same, as an option")
    ap.add_argument(
        "--table", metavar="FILE", help="read a text file instead: on each line a time in seconds and the average brightness (16 black, 235 white)"
    )
    a = ap.parse_args(argv)
    given = [x for x in (a.video, a.option, a.table) if x is not None]
    if len(given) != 1:
        ap.error("give one VIDEO")
    if a.table is not None:
        return _scan_table(a.table)
    with percent_line("Flash check") as progress:
        res = scan_video(given[0], progress=progress)
    print(json.dumps(res))
    return {"PASS": 0, "FAIL": 1}.get(res["verdict"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
