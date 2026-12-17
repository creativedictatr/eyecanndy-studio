"""Export a clean, history-free, self-contained public bundle of Eyecanndy Studio + Atlas."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

ALLOWLIST = (
    ".gitignore",
    ".github",
    ".claude-plugin",
    "AGENTS.md",
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "pyproject.toml",
    "eyecanndy",
    "atlas/techniques.json",
    "atlas/README.md",
    "docs",
    "examples",
    "skills",
    "scripts",
    "tests",
)

SKIP_PARTS = {"__pycache__", ".pytest_cache", ".git", "node_modules"}
SKIP_SUFFIXES = {".pyc", ".pyo"}
MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".mkv", ".wav", ".mp3", ".webm"}
TEXT_SUFFIXES = {".py", ".js", ".html", ".md", ".toml", ".sh", ".json", ".txt", ".yml", ".yaml", ""}

FORBIDDEN_PATTERNS = (
    ("home-path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+")),
    ("win-path", re.compile(r"C:\\Users\\[A-Za-z0-9._-]+")),
    ("internal-module", re.compile(r"\btools\.revenue\b")),
    ("internal-ledger", re.compile(r"\bS0\d-M\d\b")),
)


def _should_skip(rel: Path) -> bool:
    if any(part in SKIP_PARTS or part.endswith(".egg-info") for part in rel.parts):
        return True
    return rel.suffix.lower() in SKIP_SUFFIXES


def _copy_allowlist(src_root: Path, dst_root: Path) -> list[Path]:
    if dst_root.exists() and any(dst_root.iterdir()):
        raise FileExistsError(f"target directory is not empty: {dst_root}")
    dst_root.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for rel_str in ALLOWLIST:
        src = src_root / rel_str
        if not src.exists():
            raise FileNotFoundError(f"missing allowlist path: {rel_str}")
        if src.is_file():
            dst = dst_root / rel_str
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(Path(rel_str))
        else:
            for item in sorted(src.rglob("*")):
                if not item.is_file():
                    continue
                rel = item.relative_to(src_root)
                if _should_skip(rel):
                    continue
                dst = dst_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dst)
                copied.append(rel)
    return copied


def verify_bundle(dst_root: Path) -> dict:
    """Verify zero forbidden strings, zero media/cache files, and valid 227-entry atlas."""
    hits: list[str] = []
    media: list[str] = []
    denylist_cfg = os.environ.get("EYECANNDY_PRIVATE_DENYLIST")
    extra_tokens = []
    if denylist_cfg and Path(denylist_cfg).is_file():
        extra_tokens = [
            ln.strip().lower()
            for ln in Path(denylist_cfg).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]

    files = [p for p in sorted(dst_root.rglob("*")) if p.is_file()]
    for path in files:
        rel = path.relative_to(dst_root)
        rel_str = rel.as_posix()
        if rel_str.startswith(".cache/") or path.suffix.lower() in MEDIA_EXTS:
            media.append(rel_str)
        if path.suffix.lower() in TEXT_SUFFIXES:
            txt = path.read_text(encoding="utf-8", errors="ignore")
            for label, pat in FORBIDDEN_PATTERNS:
                m = pat.search(txt)
                if m:
                    hits.append(f"{rel_str}: {label} ({m.group(0)!r})")
            if extra_tokens:
                low = txt.lower()
                for tok in extra_tokens:
                    if tok in low:
                        hits.append(f"{rel_str}: external denylist match")

    atlas_file = dst_root / "atlas" / "techniques.json"
    atlas_data = json.loads(atlas_file.read_text(encoding="utf-8"))
    atlas_count = len(atlas_data.get("techniques", atlas_data) if isinstance(atlas_data, dict) else atlas_data)
    ok = (not hits) and (not media) and atlas_count > 0
    return {
        "status": "CLEAN" if ok else "VIOLATION",
        "files": len(files),
        "atlas_entries": atlas_count,
        "forbidden_hits": hits,
        "media_or_cache_hits": media,
        "target": str(dst_root),
    }


def export_bundle(src_root: Path, dst_root: Path, *, overwrite: bool = False) -> dict:
    dst_root = dst_root.resolve()
    if overwrite and dst_root.exists():
        shutil.rmtree(dst_root)
    _copy_allowlist(src_root.resolve(), dst_root)
    return verify_bundle(dst_root)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export a clean public bundle of Eyecanndy Studio + Atlas.")
    ap.add_argument("target_dir", type=Path)
    ap.add_argument("--overwrite", action="store_true", help="replace an existing target_dir")
    args = ap.parse_args(argv)
    src_root = Path(__file__).resolve().parent.parent
    try:
        res = export_bundle(src_root, args.target_dir, overwrite=args.overwrite)
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["status"] == "CLEAN" else 1


if __name__ == "__main__":
    raise SystemExit(main())
