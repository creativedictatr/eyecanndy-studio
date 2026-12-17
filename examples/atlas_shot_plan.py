"""Offline example: query the 227-entry film atlas and inspect aspect safe zones."""

from __future__ import annotations

import json

from eyecanndy import atlas_bridge, safe_zones


def main() -> int:
    techniques = atlas_bridge.load_atlas()
    hooks = atlas_bridge.search(role="hook", has_ffmpeg=True, limit=5)
    plan = atlas_bridge.shot_plan("ecommerce ad creative with 3D typography and balance counter")
    rect_vertical = safe_zones.safe_rect(1080, 1920).as_dict()
    rect_landscape = safe_zones.safe_rect(1920, 1080).as_dict()

    payload = {
        "atlas_entries": len(techniques),
        "sample_ffmpeg_hooks": [t["id"] for t in hooks],
        "shot_plan": {
            "format": plan["format"],
            "techniques": [t["id"] for t in plan["techniques"]],
        },
        "safe_rects": {
            "vertical_9_16": rect_vertical,
            "landscape_16_9": rect_landscape,
        },
    }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
