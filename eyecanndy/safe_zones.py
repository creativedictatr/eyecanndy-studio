"""Aspect-ratio aware safe zones and audio loudness envelopes for Eyecanndy Studio."""

from __future__ import annotations

from dataclasses import dataclass

LUFS_MIN = -16.0
LUFS_MAX = -12.0
TARGET_LUFS = -14.0
MAX_TRUE_PEAK_DBTP = -1.0

# Clearance in percent (top, bottom, left, right) per aspect class.
#
# Upright video is shown under the name, the caption and the buttons of an app. The box is the area that the guides for
# upright adverts leave free, in pixels of 1080x1920: TikTok 240 to 1260 and 120 to 960, Reels 269 to 1248 and 65 to
# 1015, YouTube Shorts 288 to 1248 and 48 to 888. Numbers as listed on 2026-10-13 in packages/core/src/safeAreas.ts of
# github.com/heygen-com/hyperframes. One thing is not covered: below 840 the buttons of TikTok can start at 780.
# Apps move these things, and a normal post has less of them than an advert.
SAFE_ZONE_PCT: dict[str, dict[str, float]] = {
    "vertical_9_16": {"top": 15.0, "bottom": 35.0, "left": 100 / 9, "right": 160 / 9},
    "portrait_4_5": {"top": 10.0, "bottom": 12.0, "left": 6.0, "right": 6.0},
    "square_1_1": {"top": 8.0, "bottom": 10.0, "left": 6.0, "right": 6.0},
    "landscape_16_9": {"top": 6.0, "bottom": 12.0, "left": 5.0, "right": 5.0},
}


@dataclass(frozen=True)
class SafeRect:
    """Usable pixel box [x0, y0, x1, y1] inside a frame after platform UI overlays."""

    aspect_class: str
    width: int
    height: int
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def safe_width(self) -> int:
        return max(1, self.x1 - self.x0)

    @property
    def safe_height(self) -> int:
        return max(1, self.y1 - self.y0)

    def contains_box(self, bx0: float, by0: float, bx1: float, by1: float) -> bool:
        """Return True when the normalized or pixel bounding box stays inside the safe rectangle."""
        return bx0 >= self.x0 and by0 >= self.y0 and bx1 <= self.x1 and by1 <= self.y1

    def as_dict(self) -> dict[str, int | str]:
        return {
            "aspect_class": self.aspect_class,
            "width": self.width,
            "height": self.height,
            "x0": self.x0,
            "y0": self.y0,
            "x1": self.x1,
            "y1": self.y1,
        }


def classify_aspect(width: int, height: int) -> str:
    """Classify pixel dimensions into vertical_9_16, portrait_4_5, square_1_1, or landscape_16_9."""
    if width <= 0 or height <= 0:
        raise ValueError(f"frame dimensions must be positive, got {width}x{height}")
    ratio = width / height
    if ratio < 0.70:
        return "vertical_9_16"
    if ratio < 0.90:
        return "portrait_4_5"
    if ratio < 1.15:
        return "square_1_1"
    return "landscape_16_9"


def safe_rect(width: int, height: int) -> SafeRect:
    """Compute the pixel safe rectangle for a video canvas size."""
    cls = classify_aspect(width, height)
    pct = SAFE_ZONE_PCT[cls]
    x0 = round(width * pct["left"] / 100.0)
    x1 = round(width * (100.0 - pct["right"]) / 100.0)
    y0 = round(height * pct["top"] / 100.0)
    y1 = round(height * (100.0 - pct["bottom"]) / 100.0)
    return SafeRect(aspect_class=cls, width=width, height=height, x0=x0, y0=y0, x1=x1, y1=y1)
