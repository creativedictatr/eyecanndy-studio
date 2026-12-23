"""Discover, inspect, and install the bundled Eyecanndy Studio agent skills suite."""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import re
import shutil
import site
import sys
import sysconfig
import tempfile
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
        raise SkillsError(f"target exists and is not a directory: {_display_path(p)}")
    return [p.resolve()]


def _display_path(path: Path) -> str:
    home = Path.home().resolve()
    p_no_follow = path.parent.resolve() / path.name
    if p_no_follow == home:
        return "~"
    if p_no_follow.is_relative_to(home):
        return f"~/{p_no_follow.relative_to(home).as_posix()}"
    return str(p_no_follow)


def _paths_overlap(src: Path, dst: Path) -> bool:
    src_r = src.resolve()
    try:
        dst_no_follow = dst.parent.resolve() / dst.name
    except OSError:
        return True
    return dst_no_follow == src_r or dst_no_follow.is_relative_to(src_r) or src_r.is_relative_to(dst_no_follow)


def _remove_path(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def _atomic_exchange_linux(a: Path, b: Path) -> bool:
    """Atomically swap two sibling paths via Linux renameat2(RENAME_EXCHANGE)."""
    if sys.platform != "linux":
        return False
    libc = ctypes.CDLL(None, use_errno=True)
    fn = getattr(libc, "renameat2", None)
    if fn is None:
        return False
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    rc = fn(-100, os.fsencode(a), -100, os.fsencode(b), 2)
    if rc == 0:
        return True
    err = ctypes.get_errno()
    if err in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
        return False
    raise OSError(err, os.strerror(err))


def _copy_skill_tree(src: Path, dst: Path, *, force: bool = False) -> None:
    if _paths_overlap(src, dst):
        raise SkillsError(f"destination overlaps bundled skill source: {_display_path(dst)}")
    if dst.is_symlink():
        if dst.resolve(strict=False) != src.resolve() and not force:
            raise SkillsError(f"destination {_display_path(dst)} is a symlink to another target; pass --force to replace")
    elif dst.exists() and not force:
        raise SkillsError(f"destination {_display_path(dst)} already exists; pass --force with --copy to replace cleanly")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Stage into a sibling temporary directory first so any copy failure never destroys dst.
    stage = Path(tempfile.mkdtemp(prefix=f".tmp_stage_{dst.name}_", dir=str(dst.parent)))
    backup: Path | None = None
    try:
        for item in sorted(src.rglob("*")):
            if not item.is_file() or "__pycache__" in item.parts or item.suffix in (".pyc", ".pyo"):
                continue
            rel = item.relative_to(src)
            target = stage / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
        if dst.is_symlink() or dst.exists():
            if not _atomic_exchange_linux(stage, dst):
                bak_path = Path(tempfile.mkdtemp(prefix=f".tmp_bak_{dst.name}_", dir=str(dst.parent)))
                bak_path.rmdir()
                dst.replace(bak_path)
                backup = bak_path
                try:
                    stage.replace(dst)
                except Exception:
                    if backup is not None and (backup.is_symlink() or backup.exists()) and not (dst.is_symlink() or dst.exists()):
                        backup.replace(dst)
                    raise
                if backup is not None and (backup.is_symlink() or backup.exists()):
                    _remove_path(backup)
        else:
            stage.replace(dst)
    finally:
        if stage.is_symlink() or stage.exists():
            _remove_path(stage)


def install_skills(
    target: str | Path,
    *,
    copy: bool = False,
    force: bool = False,
    dry_run: bool = False,
    skill_names: list[str] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Symlink or copy bundled Eyecanndy skills into target AI harness directory(s)."""
    available = list_skills(root=root)
    if not available:
        raise SkillsError(f"no bundled skills found under {_display_path(root or skills_root())}")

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
            if _paths_overlap(src, dst):
                raise SkillsError(f"destination overlaps bundled skill source: {_display_path(dst)}")
            if not dry_run:
                if dst.is_symlink() and dst.resolve(strict=False) != src.resolve() and not force:
                    raise SkillsError(
                        f"destination {_display_path(dst)} is a symlink to another target; pass --force to replace"
                    )
                if dst.exists() and not dst.is_symlink() and (not copy or not force):
                    raise SkillsError(
                        f"destination {_display_path(dst)} already exists; pass --copy --force to replace cleanly"
                    )
                if copy:
                    _copy_skill_tree(src, dst, force=force)
                else:
                    fd, tmp_s = tempfile.mkstemp(prefix=f".tmp_link_{dst.name}_", dir=str(dst.parent))
                    os.close(fd)
                    tmp_link = Path(tmp_s)
                    tmp_link.unlink()
                    try:
                        os.symlink(src, tmp_link, target_is_directory=True)
                        tmp_link.replace(dst)
                    finally:
                        if tmp_link.is_symlink() or tmp_link.exists():
                            tmp_link.unlink()
            actions.append(
                {
                    "skill": sk["dir"],
                    "source": _display_path(src),
                    "destination": _display_path(dst),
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
    inst.add_argument("--force", action="store_true", help="allow replacing existing skill files, directories, or symlinks")
    inst.add_argument("--dry-run", action="store_true", help="preview installations without touching disk")
    inst.add_argument("--skill", action="append", default=[], help="install specific skill folder name(s)")

    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.sub == "list":
        rows = [
            {**row, "path": _display_path(Path(row["path"]))}
            for row in list_skills()
        ]
        print(
            json.dumps(
                {"root": _display_path(skills_root()), "count": len(rows), "skills": rows},
                indent=2,
                ensure_ascii=False,
            )
        )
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
            force=args.force,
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
