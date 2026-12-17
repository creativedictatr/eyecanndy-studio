"""Discover, inspect, and install the bundled Eyecanndy Studio agent skills suite."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import site
import sys
import sysconfig
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
_SKILLS_REL = Path("share") / "eyecanndy-studio" / "skills"
URL_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


class SkillsError(ValueError):
    """Validation or installation error in `eyecanndy skills`."""


def skills_root() -> Path:
    """Locate bundled skills directory in checkout or wheel data installation."""
    candidates = (
        REPO_ROOT / "skills",
        Path(sysconfig.get_path("data")) / _SKILLS_REL,
        Path(site.getuserbase()) / _SKILLS_REL,
        Path(sys.prefix) / _SKILLS_REL,
    )
    for cand in candidates:
        if cand.is_dir() and any((p / "SKILL.md").is_file() for p in cand.iterdir() if p.is_dir()):
            return cand.resolve()
    return (REPO_ROOT / "skills").resolve()


def _parse_frontmatter(skill_md: Path) -> dict[str, str]:
    text = skill_md.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not m:
        return {}
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key in ("name", "description"):
                meta[key] = val
    return meta


def list_skills(root: Path | None = None) -> list[dict[str, Any]]:
    """List all bundled skills cleanly with name, description, and bundled files."""
    base = (root or skills_root()).resolve()
    if not base.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for sub in sorted(base.iterdir()):
        if not sub.is_dir():
            continue
        md = sub / "SKILL.md"
        if not md.is_file():
            continue
        meta = _parse_frontmatter(md)
        files = sorted(
            p.relative_to(sub).as_posix()
            for p in sub.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo")
        )
        out.append(
            {
                "name": meta.get("name") or sub.name,
                "dir": sub.name,
                "path": str(sub),
                "description": meta.get("description", ""),
                "files": files,
            }
        )
    order = {"eyecanndy-studio": 0, "eyecanndy-effects": 1, "eyecanndy-realtor": 2}
    out.sort(key=lambda s: (order.get(s["dir"], 99), s["dir"]))
    return out


def _named_targets() -> dict[str, Path]:
    home = Path.home()
    return {
        "agents": home / ".agents" / "skills",
        "claude": home / ".claude" / "skills",
        "codex": home / ".codex" / "skills",
        "antigravity": home / ".gemini" / "antigravity-cli" / "skills",
    }


def resolve_targets(target: str | Path) -> list[Path]:
    """Resolve a target keyword (agents|claude|codex|antigravity|all) or directory path."""
    raw = str(target).strip()
    if not raw:
        raise SkillsError("target cannot be empty")
    if URL_PREFIX_RE.match(raw) or "://" in raw:
        raise SkillsError(f"target URLs are not permitted: {raw}")
    named = _named_targets()
    key = raw.lower()
    if key == "all":
        return list(named.values())
    if key in named:
        return [named[key]]
    p = Path(raw).expanduser()
    if p.exists() and not p.is_dir():
        raise SkillsError(f"target exists and is not a directory: {p}")
    return [p.resolve()]


def _copy_skill_tree(src: Path, dst: Path) -> None:
    if dst.is_symlink():
        dst.unlink()
    elif dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.rglob("*")):
        if not item.is_file() or "__pycache__" in item.parts or item.suffix in (".pyc", ".pyo"):
            continue
        rel = item.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)


def install_skills(
    target: str | Path,
    *,
    copy: bool = False,
    dry_run: bool = False,
    skill_names: list[str] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Symlink or copy bundled Eyecanndy skills into target AI harness directory(s)."""
    available = list_skills(root=root)
    if not available:
        raise SkillsError(f"no bundled skills found under {root or skills_root()}")

    selected = available
    if skill_names:
        wanted = {s.strip() for s in skill_names if s.strip()}
        known = {s["dir"] for s in available} | {s["name"] for s in available}
        unknown = sorted(wanted - known)
        if unknown:
            raise SkillsError(f"unknown skill(s): {', '.join(unknown)}")
        selected = [s for s in available if s["dir"] in wanted or s["name"] in wanted]

    target_dirs = resolve_targets(target)
    mode = "copy" if copy else "symlink"
    actions: list[dict[str, Any]] = []

    for base_dir in target_dirs:
        if not dry_run:
            base_dir.mkdir(parents=True, exist_ok=True)
        for sk in selected:
            src = Path(sk["path"]).resolve()
            dst = base_dir / sk["dir"]
            if not dry_run:
                if dst.exists() and not dst.is_symlink() and not copy:
                    raise SkillsError(
                        f"destination {dst} already exists as a directory; pass --copy to replace cleanly"
                    )
                if copy:
                    _copy_skill_tree(src, dst)
                else:
                    if dst.is_symlink():
                        dst.unlink()
                    os.symlink(src, dst, target_is_directory=True)
            actions.append(
                {
                    "skill": sk["dir"],
                    "source": str(src),
                    "destination": str(dst),
                    "mode": mode,
                }
            )

    return {
        "status": "DRY_RUN" if dry_run else "INSTALLED",
        "mode": mode,
        "skills": [s["dir"] for s in selected],
        "count": len(actions),
        "installations": actions,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy skills", description="List and install bundled Eyecanndy Studio skills.")
    sub = ap.add_subparsers(dest="sub", required=True)

    ls = sub.add_parser("list", help="list all bundled agent skills")
    ls.add_argument("--json", action="store_true", help="accepted for compatibility (JSON output is always emitted)")

    pt = sub.add_parser("path", help="print filesystem path to bundled skills root or named skill")
    pt.add_argument("name", nargs="?", default=None)

    inst = sub.add_parser("install", help="install all bundled skills via symlink or --copy")
    inst.add_argument(
        "--target",
        required=True,
        help="agents | claude | codex | antigravity | all | <custom directory path>",
    )
    inst.add_argument("--copy", action="store_true", help="copy skill files instead of creating symlinks")
    inst.add_argument("--dry-run", action="store_true", help="preview installations without touching disk")
    inst.add_argument("--skill", action="append", default=[], help="install specific skill folder name(s)")

    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.sub == "list":
        rows = list_skills()
        print(json.dumps({"root": str(skills_root()), "count": len(rows), "skills": rows}, indent=2, ensure_ascii=False))
        return 0

    if args.sub == "path":
        root = skills_root()
        if not args.name:
            print(root)
            return 0
        cand = root / args.name
        if not (cand / "SKILL.md").is_file():
            print(json.dumps({"error": f"skill not found: {args.name}"}), file=sys.stderr)
            return 2
        print(cand)
        return 0

    try:
        res = install_skills(
            args.target,
            copy=args.copy,
            dry_run=args.dry_run,
            skill_names=args.skill or None,
        )
    except (SkillsError, OSError) as exc:
        print(json.dumps({"status": "ERROR", "exit_code": 2, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
