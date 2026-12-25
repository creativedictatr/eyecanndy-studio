"""List, install and remove the bundled Eyecanndy Studio agent skills."""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import site
import sys
import sysconfig
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
_SKILLS_REL = Path("share") / "eyecanndy-studio" / "skills"
URL_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
# Written into every copy: the checksums of its files, so `uninstall` knows its own work and sees later changes.
MARKER = ".eyecanndy-skill.json"
_JUNK = {"__pycache__", ".DS_Store"}


class SkillsError(ValueError):
    """Validation or installation error in `eyecanndy skills`. `details` go into the printed JSON."""

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.details = details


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


def _entries(folder: Path) -> list[Path]:
    """Everything in a skill folder except plain folders and the files that programs leave behind."""
    return sorted(
        p
        for p in folder.rglob("*")
        if (p.is_symlink() or not p.is_dir()) and p.name != MARKER and not _JUNK.intersection(p.relative_to(folder).parts) and p.suffix not in (".pyc", ".pyo")
    )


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
        files = sorted(p.relative_to(sub).as_posix() for p in _entries(sub))
        out.append(
            {
                "name": meta.get("name") or sub.name,
                "dir": sub.name,
                "path": str(sub),
                "description": meta.get("description", ""),
                "files": files,
            }
        )
    order = {"eyecanndy-studio": 0, "eyecanndy-effects": 1, "eyecanndy-realtor": 2, "eyecanndy-qc": 3}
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
    """Resolve a target keyword (agents|claude|codex|antigravity|all) or directory path.

    A folder must look like a path. Otherwise a mistyped name would quietly become a folder.
    """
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
    if raw not in (".", "..", "~") and not {"/", os.sep}.intersection(raw):
        raise SkillsError(f"unknown target: {raw}. Known targets: {', '.join(named)}, all. For a folder of your own write a path, for example ./{raw}")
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


class Place(NamedTuple):
    """What stands at a destination: "free", "link" or "copy" (both made by this command), or "other" with the reason."""

    kind: str
    why: str = ""


def _checksums(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): f"link to {os.readlink(p)}" if p.is_symlink() else hashlib.sha256(p.read_bytes()).hexdigest()
        for p in _entries(folder)
    }


def _look(dst: Path, src: Path) -> Place:
    if _paths_overlap(src, dst):
        return Place("source", "lies in the folder that the skills are installed from")
    if dst.is_symlink():
        target = dst.resolve(strict=False)
        # A link that leads nowhere is left over from an installation that was moved or removed.
        if target == src.resolve() or (not dst.exists() and target.parts[-2:] == ("skills", dst.name)):
            return Place("link")
        return Place("other", f"is a link to another folder ({_display_path(target)})")
    if not dst.exists():
        return Place("free")
    if not dst.is_dir():
        return Place("other", "is a file")
    try:
        made = dict(json.loads((dst / MARKER).read_text(encoding="utf-8"))["files"])
        now = _checksums(dst)
    except (OSError, ValueError, KeyError, TypeError):
        return Place("other", "is a folder that this command cannot recognise as its own")
    changed = sorted(name for name in {*made, *now} if made.get(name) != now.get(name))
    if changed:
        return Place("other", f"is a copy that was changed later ({', '.join(changed[:3])}{', ...' if len(changed) > 3 else ''})")
    return Place("copy")


def _blocked(folder: Path) -> str | None:
    """Why nothing can be put into a folder that perhaps does not exist yet."""
    there = next(p for p in (folder, *folder.parents) if p.exists() or p.is_symlink())
    if not there.is_dir():
        return f"{_display_path(there)} is not a folder"
    return None if os.access(there, os.W_OK | os.X_OK) else f"{_display_path(there)} cannot be written to"


def _copy_skill_tree(src: Path, dst: Path) -> None:
    # Stage into a sibling temporary directory first so any copy failure never destroys dst.
    stage = Path(tempfile.mkdtemp(prefix=f".tmp_stage_{dst.name}_", dir=str(dst.parent)))
    backup: Path | None = None
    try:
        for item in _entries(src):
            target = stage / item.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
        (stage / MARKER).write_text(json.dumps({"made_by": "eyecanndy skills install --copy", "files": _checksums(stage)}, indent=1), encoding="utf-8")
        shutil.copymode(src, stage)  # a temporary folder is private to this account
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


def _link_skill_tree(src: Path, dst: Path) -> None:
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


def _select(names: list[str] | None, root: Path | None) -> list[dict[str, Any]]:
    available = list_skills(root=root)
    if not available:
        raise SkillsError(f"no bundled skills found under {_display_path(root or skills_root())}")
    wanted = {s.strip() for s in names or [] if s.strip()}
    unknown = sorted(wanted - {s["dir"] for s in available} - {s["name"] for s in available})
    if unknown:
        raise SkillsError(f"unknown skill(s): {', '.join(unknown)}. Known skills: {', '.join(s['dir'] for s in available)}")
    return [s for s in available if not wanted or s["dir"] in wanted or s["name"] in wanted]


def install_skills(
    target: str | Path,
    *,
    copy: bool = False,
    force: bool = False,
    dry_run: bool = False,
    skill_names: list[str] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Link or copy the bundled skills into the folders of AI tools. Every destination is checked before the first one is written."""
    selected = _select(skill_names, root)
    mode = "copy" if copy else "symlink"
    plan: list[tuple[Path, Path, dict[str, Any]]] = []
    conflicts: list[dict[str, str]] = []
    ways: list[str] = []

    for base_dir in resolve_targets(target):
        if blocked := _blocked(base_dir):
            conflicts.append({"destination": _display_path(base_dir), "problem": blocked})
            continue
        for sk in selected:
            src = Path(sk["path"]).resolve()
            dst = base_dir / sk["dir"]
            place = _look(dst, src)
            shown = {"skill": sk["dir"], "source": _display_path(src), "destination": _display_path(dst), "mode": mode}
            if place.kind == "copy" and not copy:
                place = Place("other", "is a copy that this command made")
                ways.append("run `eyecanndy skills uninstall` first, or add --copy")
            elif place.kind == "other" and not (force and (copy or dst.is_symlink())):
                ways.append("move it away, or replace it with " + ("--force" if copy or dst.is_symlink() else "--copy --force"))
            elif place.kind != "source":
                plan.append((src, dst, {**shown, "result": "already there" if place.kind == "link" and not copy and dst.exists() else "copied" if copy else "linked"}))
                continue
            conflicts.append({"destination": shown["destination"], "problem": f"{shown['destination']} {place.why}"})

    if conflicts:
        way = f". What helps: {'; '.join(dict.fromkeys(ways))}" if ways else ""
        raise SkillsError(f"nothing was changed: {'; '.join(c['problem'] for c in conflicts)}{way}", conflicts=conflicts)

    done: list[dict[str, Any]] = []
    for src, dst, shown in plan:
        if not dry_run and shown["result"] != "already there":
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                (_copy_skill_tree if copy else _link_skill_tree)(src, dst)
            except OSError as exc:
                raise SkillsError(f"stopped at {shown['destination']}: {exc.strerror or exc}. Those before it are in place", installations=done) from exc
        done.append(shown)

    return {
        "status": "DRY_RUN" if dry_run else "INSTALLED",
        "mode": mode,
        "skills": [s["dir"] for s in selected],
        "count": len(done),
        "installations": done,
    }


def uninstall_skills(
    target: str | Path = "all", *, dry_run: bool = False, skill_names: list[str] | None = None, root: Path | None = None
) -> dict[str, Any]:
    """Remove the links and unchanged copies that `install_skills` made. Anything else stays and is named in "warnings"."""
    selected = _select(skill_names, root)
    removals: list[dict[str, str]] = []
    warnings: list[str] = []
    for base_dir in resolve_targets(target):
        for sk in selected:
            dst = base_dir / sk["dir"]
            place = _look(dst, Path(sk["path"]).resolve())
            shown = _display_path(dst)
            result = {"free": "not installed", "link": "removed", "copy": "removed"}.get(place.kind, "left alone")
            if result == "left alone":
                advice = "" if place.kind == "source" else " Delete it yourself if you do not need it."
                warnings.append(f"{shown} {place.why}, so it was left there.{advice}")
            elif result == "removed" and not dry_run:
                try:
                    _remove_path(dst)
                except OSError as exc:
                    raise SkillsError(f"stopped at {shown}: {exc.strerror or exc}", removals=removals) from exc
            removals.append({"skill": sk["dir"], "destination": shown, "result": result})
    return {
        "status": "DRY_RUN" if dry_run else "UNINSTALLED",
        "skills": [s["dir"] for s in selected],
        "count": sum(r["result"] == "removed" for r in removals),
        "removals": removals,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy skills", description="List, install and remove the bundled Eyecanndy Studio skills.")
    sub = ap.add_subparsers(dest="sub", required=True)

    ls = sub.add_parser("list", help="list all bundled agent skills")
    ls.add_argument("--json", action="store_true", help="accepted for compatibility (JSON output is always emitted)")

    pt = sub.add_parser("path", help="print filesystem path to bundled skills root or named skill")
    pt.add_argument("name", nargs="?", help="one skill (default: the folder of all of them)")

    places = "agents | claude | codex | antigravity | all | a path such as ./skills"
    inst = sub.add_parser("install", help="put links to the bundled skills, or copies with --copy, into the folder of an AI tool")
    inst.add_argument("--target", required=True, help=places)
    inst.add_argument("--copy", action="store_true", help="copy the files instead of linking to them")
    inst.add_argument("--force", action="store_true", help="replace a foreign link; with --copy also a file or folder that stands there")
    inst.add_argument("--dry-run", action="store_true", help="check and show what would be done without writing anything")
    inst.add_argument("--skill", action="append", default=[], help="only this skill (can be given several times)")

    un = sub.add_parser("uninstall", help="remove the links and unchanged copies that install made, and nothing else")
    un.add_argument("--target", default="all", help=f"{places} (default: all)")
    un.add_argument("--dry-run", action="store_true", help="show what would be removed without removing anything")
    un.add_argument("--skill", action="append", default=[], help="only this skill (can be given several times)")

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
        if args.sub == "uninstall":
            res = uninstall_skills(args.target, dry_run=args.dry_run, skill_names=args.skill)
        else:
            res = install_skills(args.target, copy=args.copy, force=args.force, dry_run=args.dry_run, skill_names=args.skill)
    except (SkillsError, OSError) as exc:
        print(json.dumps({"status": "ERROR", "exit_code": 2, "error": str(exc), **getattr(exc, "details", {})}, indent=2, ensure_ascii=False))
        return 2
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
