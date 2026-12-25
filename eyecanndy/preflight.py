"""Checks that run before a long job, so a missing part is named at the start and not after minutes of work."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from eyecanndy import media, station
from eyecanndy.errors import UserError

REPO = "git+https://github.com/creativedictatr/eyecanndy-studio.git"
ML_MODULES = {"faster_whisper": "faster-whisper", "rembg": "rembg", "onnxruntime": "onnxruntime"}


def ml_install_command() -> str:
    """The package is not on PyPI, so the command names the repository."""
    if importlib.util.find_spec("pip") is None:
        return "bash scripts/install.sh --ml"
    return f'{sys.executable} -m pip install "eyecanndy-studio[ml] @ {REPO}"'


def missing_ml() -> list[str]:
    return [name for module, name in ML_MODULES.items() if importlib.util.find_spec(module) is None]


def require_ml(why: str = "Editing a talking head", *, speech: bool = True) -> None:
    """Speech and person cut-out need the optional machine learning parts."""
    missing = [name for name in missing_ml() if speech or name != "faster-whisper"]
    if missing:
        raise UserError(f"{why} needs {', '.join(missing)}. Install: {ml_install_command()}. For footage without speech, pass --broll instead.")


def browser_install_command() -> str:
    """The Playwright that belongs to this install; a plain `npx playwright install` can fetch another version."""
    found = station.find_node_path()
    return f"{Path(found) / '.bin' / 'playwright'} install chromium" if found else "bash scripts/install.sh"


def renderer_problem() -> str | None:
    """What is missing for drawing graphics, in one sentence, or None when Node.js, Playwright and Chromium are there."""
    probe = "const {chromium}=require('playwright');require('fs').accessSync(chromium.executablePath());"
    r = media.run(["node", "-e", probe], env=station.node_env(), timeout=30)
    if r.returncode == 0:
        return None
    part = "Playwright" if "Cannot find module" in r.stderr else "Playwright's Chromium browser"
    return f"{part} is not installed. Install: {browser_install_command()}"


def require_renderer() -> None:
    """Drawing graphics needs Node.js, Playwright and its Chromium."""
    media.require("node")
    problem = renderer_problem()
    if problem:
        raise UserError(f"Drawing graphics is not possible yet: {problem}")
