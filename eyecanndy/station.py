"""What this machine can do (`eyecanndy doctor`), and the saved settings that fit its hardware.

`doctor` starts every program it reports on, the browser included, because a program that is
installed but cannot start is the usual trouble.
"""

from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import NamedTuple

from eyecanndy import __version__, media
from eyecanndy.errors import UserError

SOURCE = Path(__file__).resolve().parents[1]
# Where scripts/install.sh puts the program and its browser parts.
HOME = Path(os.environ.get("EYECANNDY_HOME") or Path.home() / ".eyecanndy")
CONFIG = Path(os.environ.get("EYECANNDY_LOCAL") or HOME / "local.json")
PLAYWRIGHT_VERSION = "1.63.0"  # as in scripts/install.sh
BROWSER_WAIT_S = 20
NO_PLAYWRIGHT = "Playwright is not installed"
NO_BROWSER = "the browser is not downloaded"
NO_LIBRARIES = "system libraries are missing"
DEFAULTS = {
    "whisper": {"model": "small", "device": "cpu", "compute_type": "int8"},
    "matte": {
        "model": "u2net_human_seg",
        "providers": ["CPUExecutionProvider"],
        "size": 512,
    },
    "workers": 1,
    "preview_encoder": "libx264",
    "deliver_encoder": "libx264",
    "resolve": {
        "intermediate": "dnxhr_hq",
        "alpha": "prores_4444",
        "edition": "free",
        "render_prefer": [
            ["mp4", "H264"],
            ["mov", "DNxHR HQ"],
            ["mov", "DNxHR SQ"],
            ["mov", "ProRes 422 HQ"],
        ],
    },
}


def find_node_path(pkg_dir: Path | None = None) -> str | None:
    """Locate a node_modules directory containing playwright if not already resolvable."""
    candidates = [
        os.environ.get("EYECANNDY_NODE_PATH"),
        os.environ.get("NODE_PATH"),
        str((pkg_dir or Path(__file__).resolve().parent) / "node_modules"),
        str(HOME / "node" / "node_modules"),
        str(Path.home() / ".motionkit" / "node" / "node_modules"),
    ]
    for raw in candidates:
        if not raw:
            continue
        for part in str(raw).split(os.pathsep):
            p = Path(part)
            if (p / "playwright").is_dir():
                return str(p)
    return None


def node_env(pkg_dir: Path | None = None) -> dict[str, str]:
    """Subprocess environment for Chromium rendering via Playwright."""
    env = dict(os.environ)
    found = find_node_path(pkg_dir)
    if found:
        existing = env.get("NODE_PATH")
        env["NODE_PATH"] = f"{found}{os.pathsep}{existing}" if existing else found
    return env


def _try(cmd: list[str], timeout: float = 20, env: dict[str, str] | None = None) -> subprocess.CompletedProcess | None:
    """Run a program, or None when it is missing, does not start or gives no answer in time."""
    try:
        return media.run(cmd, timeout=timeout, env=env)
    except (UserError, OSError, subprocess.TimeoutExpired):
        return None


def _run(cmd: list[str]) -> str:
    r = _try(cmd)
    return r.stdout if r else ""


def _encodes(encoder: str) -> bool:
    r = _try(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.2", "-c:v", encoder, "-f", "null", "-"])
    return r is not None and r.returncode == 0


def _version(tool: str) -> str | None:
    """The version a program reports about itself, or None when it does not start."""
    m = re.match(rf"(?:{tool} version |v)(\S+)", _run([tool, "-version" if tool.startswith("ff") else "--version"]))
    return m.group(1) if m else None


_START_BROWSER = """(async () => {
  const seen = {};
  try {
    const { chromium } = require('playwright');
    seen.playwright = require('playwright/package.json').version;
    const browser = await chromium.launch({ timeout: Number(process.argv[1]) });
    seen.chromium = browser.version();
    await browser.close();
  } catch (e) { seen.problem = e.message; }
  console.log(JSON.stringify(seen));
})();"""


def _browser() -> dict[str, str | None]:
    """Start Playwright's Chromium once and close it: Playwright can be installed without its browser."""
    # Playwright stops the browser itself at its own time limit, so the limit out here is the later one.
    r = _try(["node", "-e", _START_BROWSER, str(BROWSER_WAIT_S * 1000)], timeout=BROWSER_WAIT_S + 5, env=node_env())
    try:
        seen = json.loads(r.stdout) if r else {"problem": f"no answer in {BROWSER_WAIT_S} s"}
    except ValueError:
        seen = {"problem": media.first_error(r.stderr) or f"Node.js stopped with code {r.returncode}"}
    text = seen.get("problem") if not seen.get("chromium") else None
    if text and "Cannot find module" in text:
        text = NO_PLAYWRIGHT
    elif text and "Executable doesn't exist" in text:
        text = NO_BROWSER
    elif text and ("missing dependencies" in text or "shared libraries" in text):
        text = NO_LIBRARIES
    elif text:
        text = media.first_error(text.removeprefix("browserType.launch:"), 120)
    return {"playwright": seen.get("playwright"), "chromium": seen.get("chromium"), "problem": text}


def _missing_filters() -> dict[str, list[str]]:
    """Filters this FFmpeg lacks, each with the effects that need it."""
    from eyecanndy import effects

    need = collections.defaultdict(list)
    for fx, names in effects.unavailable_here().items():
        for name in names:
            need[name].append(fx)
    return {name: sorted(need[name]) for name in sorted(need)}


def resolve_paths(system: str | None = None) -> dict[str, str]:
    """DaVinci Resolve scripting module and Fusion utility script directories per OS."""
    system = system or platform.system()
    home = Path.home()
    if system == "Windows":
        prog = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        app = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return {
            "modules": str(prog / "Blackmagic Design/DaVinci Resolve/Support/Developer/Scripting/Modules"),
            "scripts_menu": str(app / "Blackmagic Design/DaVinci Resolve/Support/Fusion/Scripts/Utility"),
            "app": r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe",
        }
    if system == "Darwin":
        return {
            "modules": "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules",
            "scripts_menu": str(home / "Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility"),
            "app": "/Applications/DaVinci Resolve/DaVinci Resolve.app",
        }
    return {
        "modules": "/opt/resolve/Developer/Scripting/Modules",
        "scripts_menu": str(home / ".local/share/DaVinciResolve/Fusion/Scripts/Utility"),
        "app": "/opt/resolve/bin/resolve",
    }


def detect() -> dict:
    """Read-only probe of OS, encoders, ML runtimes, Playwright Chromium, and Resolve."""
    d: dict = {
        "os": platform.system(),
        "machine": platform.machine(),
        "cpus": os.cpu_count() or 1,
    }
    smi = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
    d["nvidia_gpus"] = [ln.strip() for ln in smi.splitlines() if ln.strip()]
    versions = {"eyecanndy": __version__, "python": platform.python_version(), **{t: _version(t) for t in ("ffmpeg", "ffprobe", "node")}}
    d["ffmpeg"], d["ffprobe"] = bool(versions["ffmpeg"]), bool(versions["ffprobe"])
    enc = _run(["ffmpeg", "-hide_banner", "-encoders"]) if d["ffmpeg"] else ""
    listed = [
        e
        for e in (
            "h264_nvenc",
            "hevc_nvenc",
            "h264_videotoolbox",
            "h264_qsv",
            "h264_amf",
            "libx264",
            "prores_ks",
            "dnxhd",
        )
        if f" {e} " in enc
    ]
    d["encoders"] = sorted(
        e for e in listed if e in ("libx264", "prores_ks", "dnxhd") or _encodes(e)
    )
    try:
        import onnxruntime as ort

        d["onnx_providers"] = list(ort.get_available_providers())
    except (ImportError, OSError, RuntimeError):
        d["onnx_providers"] = []
    d["faster_whisper"] = importlib.util.find_spec("faster_whisper") is not None
    try:
        import ctranslate2

        d["whisper_cuda_devices"] = int(ctranslate2.get_cuda_device_count())
    except (ImportError, OSError, RuntimeError):
        d["whisper_cuda_devices"] = 0
    d["rembg"] = importlib.util.find_spec("rembg") is not None
    d["nvidia_pip_libs"] = importlib.util.find_spec("nvidia") is not None and all(
        importlib.util.find_spec(f"nvidia.{p}") is not None for p in ("cublas", "cudnn")
    )
    d["node"] = bool(versions["node"])
    browser = _browser() if d["node"] else {"playwright": None, "chromium": None, "problem": "Node.js is not installed"}
    versions |= {"playwright": browser["playwright"], "chromium": browser["chromium"]}
    d["playwright"], d["chromium"] = bool(browser["playwright"]), bool(browser["chromium"])
    d["chromium_problem"] = browser["problem"]
    d["node_path"] = find_node_path()
    d["tesseract"] = bool(shutil.which("tesseract"))

    from eyecanndy import faces, rea_bridge

    d["face_finder"] = faces.model_state()
    d["rea_video"] = rea_bridge.find_rea_video_bin() is not None
    rp = resolve_paths(d["os"])
    d["resolve"] = {
        **rp,
        "installed": Path(rp["app"]).exists(),
        "modules_found": Path(rp["modules"]).exists(),
    }
    d["missing_filters"] = _missing_filters() if d["ffmpeg"] else {}
    d["hdr_clips"] = bool(d["ffmpeg"]) and not media.missing_filters(media.HDR_FILTERS)
    try:
        load()
        d["settings_problem"] = None
    except UserError as exc:
        d["settings_problem"] = str(exc)
    d["versions"] = versions
    return d


def choose(d: dict) -> dict:
    """Select fastest quality-preserving settings for the detected host."""
    s = json.loads(json.dumps(DEFAULTS))
    if d.get("whisper_cuda_devices", 0) > 0:
        s["whisper"] = {
            "model": "large-v3-turbo",
            "device": "cuda",
            "compute_type": "float16",
        }
    prov = d.get("onnx_providers", [])
    fast = [
        p
        for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider")
        if p in prov
    ]
    s["matte"]["providers"] = fast[:1] + ["CPUExecutionProvider"]
    if fast:
        s["matte"]["size"] = 1024
    s["workers"] = max(1, min(8, int(d.get("cpus", 1)) - 1))
    for e in ("h264_nvenc", "h264_videotoolbox", "h264_qsv", "h264_amf"):
        if e in d.get("encoders", []):
            s["preview_encoder"] = e
            break
    if "h264_nvenc" in d.get("encoders", []):
        s["deliver_encoder"] = "h264_nvenc"
    elif "h264_videotoolbox" in d.get("encoders", []):
        s["deliver_encoder"] = "h264_videotoolbox"
    s["resolve"] = {
        **s["resolve"],
        **{k: d.get("resolve", {}).get(k) for k in ("scripts_menu", "modules")},
    }
    if "prores_ks" not in d.get("encoders", []):
        s["resolve"]["alpha"] = "png_sequence"
    return s


DELIVER_ARGS = {
    "h264_nvenc": [
        "-c:v", "h264_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr",
        "-cq", "18", "-b:v", "0", "-profile:v", "high", "-spatial-aq", "1",
        "-temporal-aq", "1", "-bf", "3",
    ],
    "h264_videotoolbox": ["-c:v", "h264_videotoolbox", "-q:v", "65", "-profile:v", "high"],
    "libx264": ["-c:v", "libx264", "-crf", "16", "-preset", "slow", "-profile:v", "high"],
}


def cuda_preload() -> list[str]:
    """Load pip-installed CUDA libraries into this process when present."""
    import ctypes
    import glob

    loaded = []
    try:
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
            loaded.append("onnxruntime.preload_dlls")
    except (ImportError, OSError, RuntimeError) as e:
        loaded.append(f"onnxruntime: {type(e).__name__}")
    for pkg in ("cublas", "cudnn"):
        try:
            spec = importlib.util.find_spec(f"nvidia.{pkg}")
        except ModuleNotFoundError:
            spec = None
        for base in (spec.submodule_search_locations or []) if spec else []:
            for lib in sorted(glob.glob(os.path.join(base, "lib", "lib*.so*"))):
                try:
                    ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
                    loaded.append(os.path.basename(lib))
                except OSError:
                    loaded.append(f"failed: {os.path.basename(lib)}")
    return loaded


class Part(NamedTuple):
    """Something a service needs. `fix` is one command to type, or an address when there is no command."""

    ok: bool
    name: str
    fix: str


# What each service needs before it can start.
_RENDER = ("ffmpeg", "ffprobe", "x264", "node", "playwright", "chromium", "settings")
SERVICES = {
    "check_video": ("check a video", ("python", "ffmpeg", "ffprobe")),
    "effects": ("effects", ("ffmpeg", "ffprobe", "x264")),
    "property_tours": ("property tours", ("ffmpeg", "ffprobe", "x264")),
    "talking_head": ("talking-head editing", (*_RENDER, "faster_whisper", "rembg", "onnxruntime")),
    "graphics_render": ("graphics render", _RENDER),
    "resolve_export": ("Resolve export", ("ffmpeg", "ffprobe", "resolve_codecs", "settings")),
    "video_analysis": ("video analysis", ("rea_video",)),
}


def _pip(*what: str) -> str:
    """Install into the Python that runs this program. An environment made by uv has no pip."""
    tool = [sys.executable, "-m", "pip", "install"]
    if importlib.util.find_spec("pip") is None:
        tool = ["uv", "pip", "install", "--python", sys.executable]
    return shlex.join([*tool, *what])


def ml_install_command() -> str:
    """The command that adds the speech and cut-out parts, whichever way the program was installed."""
    from eyecanndy import preflight

    script = SOURCE / "scripts" / "install.sh"
    if not script.is_file():
        return _pip(f"eyecanndy-studio[ml] @ {preflight.REPO}")  # not on PyPI
    if importlib.util.find_spec("pip"):
        return _pip("-e", f"{SOURCE}[ml]")
    return _own_home() + shlex.join(["bash", str(script), "--ml"])


def playwright_install_command() -> str:
    """Adds the pinned Playwright and its browser where this program looks for them."""
    folder = shlex.quote(str(HOME / "node"))
    return f"npm --prefix {folder} install playwright@{PLAYWRIGHT_VERSION} && {folder}/node_modules/.bin/playwright install chromium"


def playwright_command(*args: str) -> str:
    """Runs the Playwright of this installation. Another version would fetch another browser."""
    modules = find_node_path()
    if modules is None:
        return playwright_install_command()
    program = Path(modules) / ".bin" / "playwright"
    return shlex.join([*([str(program)] if program.exists() else ["node", str(Path(modules) / "playwright" / "cli.js")]), *args])


def _own_home() -> str:
    """The start of a command that is to use the same folder as this one."""
    chosen = os.environ.get("EYECANNDY_HOME")
    return f"EYECANNDY_HOME={shlex.quote(chosen)} " if chosen else ""


def _own_command(*args: str) -> str:
    return _own_home() + shlex.join([*(["eyecanndy"] if shutil.which("eyecanndy") else [sys.executable, "-m", "eyecanndy"]), *args])


def _fuller_ffmpeg() -> str:
    """Where to get an FFmpeg with every encoder and filter. A Linux package manager often has only its one build."""
    return "https://ffmpeg.org/download.html" if platform.system() == "Linux" else media.install_hint("ffmpeg")


def _parts(d: dict) -> dict[str, Part]:
    """Everything the services need, by the names used in SERVICES."""
    from eyecanndy import rea_bridge

    encoders, versions = {*d["encoders"]}, d["versions"]

    def ff(tool: str) -> Part:
        broken = " (installed, but it does not start)" if not d[tool] and shutil.which(tool) else ""
        return Part(d[tool], tool + broken, media.install_hint("ffmpeg"))

    problem = d["chromium_problem"] if d["node"] else None
    old_node = bool(problem) and int(versions["node"].split(".")[0]) < 20
    no_playwright = problem == NO_PLAYWRIGHT or not (d["node"] or d["node_path"])
    if problem == NO_LIBRARIES:
        chromium = Part(False, "system libraries for Chromium (needs an administrator)", playwright_command("install-deps", "chromium"))
    else:
        name = "Chromium browser of Playwright" if problem == NO_BROWSER else f"a Chromium that starts ({problem})"
        chromium = Part(not problem or no_playwright or old_node, name, playwright_command("install", "chromium"))
    ml = ml_install_command()
    chosen = os.environ.get("EYECANNDY_REA_VIDEO_BIN")
    rea_video = f"rea-video (EYECANNDY_REA_VIDEO_BIN names {chosen}, but nothing is there)" if chosen else "rea-video (optional, a separate program)"
    return {
        "python": Part(sys.version_info >= (3, 11), f"Python 3.11 or newer (this is {versions['python']})", "https://www.python.org/downloads/"),
        "ffmpeg": ff("ffmpeg"),
        "ffprobe": ff("ffprobe"),
        "x264": Part(not d["ffmpeg"] or "libx264" in encoders, "FFmpeg with the encoder libx264", _fuller_ffmpeg()),
        "resolve_codecs": Part(not d["ffmpeg"] or {"dnxhd", "prores_ks"} <= encoders, "FFmpeg with the encoders dnxhd and prores_ks", _fuller_ffmpeg()),
        "faster_whisper": Part(d["faster_whisper"], "faster-whisper", ml),
        "rembg": Part(d["rembg"], "rembg", ml),
        "onnxruntime": Part(bool(d["onnx_providers"]), "onnxruntime", ml),
        "node": Part(d["node"] and not old_node, "Node.js 20 or newer" + (f" (this is {versions['node']})" if old_node else ""), media.install_hint("node")),
        "playwright": Part(not no_playwright, "Playwright with its Chromium browser", playwright_install_command()),
        "chromium": chromium,
        "settings": Part(not d["settings_problem"], f"usable settings ({settings_file()} is broken)", _own_command("doctor", "--write")),
        "rea_video": Part(d["rea_video"], rea_video, rea_bridge.REA_VIDEO_URL),
    }


def services(d: dict) -> dict[str, dict]:
    """Which services work on this machine, and what the others lack."""
    parts = _parts(d)
    out = {}
    for key, (name, needs) in SERVICES.items():
        lacking = [parts[n] for n in needs if not parts[n].ok]
        out[key] = {
            "name": name,
            "ready": not lacking,
            "missing": [p.name for p in lacking],
            "install": list(dict.fromkeys(p.fix for p in lacking)),
            "note": None,
        }
    without = sorted({e for names in d["missing_filters"].values() for e in names})
    if without:
        out["effects"]["note"] = f"all but {', '.join(without)}"
    if d["face_finder"] != "ok":
        out["talking_head"]["note"] = "captions cannot keep off faces without the face finder"
    if not d["resolve"]["installed"]:
        out["resolve_export"]["note"] = "DaVinci Resolve, which opens the export, is not on this machine"
    return out


def _wanted(d: dict) -> dict[str, list[str]]:
    """Each command or address that adds something, with the names of what it adds."""
    todo = [part for part in _parts(d).values() if not part.ok]
    for name, effects in d["missing_filters"].items():
        todo.append(Part(False, f"FFmpeg with the filter {name}, for {', '.join(effects)}", _fuller_ffmpeg()))
    if d["ffmpeg"] and not d["hdr_clips"]:
        todo.append(Part(False, "FFmpeg with the filter zscale, for HDR clips such as recent iPhones record", _fuller_ffmpeg()))
    if d["face_finder"] != "ok":
        todo.append(Part(False, "face finder, so captions keep off faces", _own_command("fetch-faces")))
    if d["nvidia_gpus"] and not d["nvidia_pip_libs"]:
        todo.append(Part(False, "speech recognition on the NVIDIA card", _pip("nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*")))
    if d["nvidia_gpus"] and "CUDAExecutionProvider" not in d["onnx_providers"]:
        todo.append(Part(False, "person cut-out on the NVIDIA card", _pip("onnxruntime-gpu")))
    if not d["resolve"]["installed"]:
        todo.append(Part(False, "DaVinci Resolve, to open an export", "https://www.blackmagicdesign.com/products/davinciresolve"))
    out: dict[str, list[str]] = {}
    for part in todo:
        out.setdefault(part.fix, []).append(part.name)
    return out


def missing(d: dict) -> list[str]:
    return [f"{', '.join(names)}: {fix}" for fix, names in _wanted(d).items()]


def _table(d: dict, offer: dict[str, dict]) -> str:
    v = d["versions"]
    system = "macOS" if d["os"] == "Darwin" else d["os"]
    found = [f"{name} {v[key]}" for name, key in (("Python", "python"), ("FFmpeg", "ffmpeg"), ("Node.js", "node"), ("Chromium", "chromium")) if v[key]]
    columns = shutil.get_terminal_size().columns
    out = textwrap.wrap(f"Eyecanndy Studio {v['eyecanndy']} on {system} {d['machine']} with {', '.join(found)}", columns) + [""]
    for s in offer.values():
        head = f"  {s['name']:<22}{'ready' if s['ready'] else 'not ready':<11}"
        out += textwrap.wrap(", ".join(s["missing"]) or s["note"] or "", max(columns, 60), initial_indent=head, subsequent_indent=" " * len(head)) or [head.rstrip()]
    wanted = _wanted(d)
    if wanted:
        out += ["", "To get the rest:"]
        for fix, names in wanted.items():
            out += [f"  {', '.join(names)}", f"    {fix}"]
    return "\n".join(out)


def after_install() -> int:
    """The last words of scripts/install.sh. 0 when everything works, otherwise 1 after naming what is missing and what to type."""
    found = detect()
    offer = services(found)
    render, lacking = offer["graphics_render"], []
    if found["face_finder"] != "ok":
        lacking.append(("without the face finder, which keeps captions off faces", _own_command("fetch-faces")))
    lost = [offer["effects"]["note"]] if found["missing_filters"] else []
    lost += [] if found["hdr_clips"] or not found["ffmpeg"] else ["no HDR clips such as recent iPhones record"]
    if lost:
        lacking.append((f"with an FFmpeg that cannot do everything ({'; '.join(lost)})", _fuller_ffmpeg()))
    for what, command in lacking:
        print(f"Installed {what}. To add it:\n  {command}")
    if not render["ready"]:
        verdict = "Installed without the graphics renderer" if offer["check_video"]["ready"] else "Installed, but no video can be opened yet"
        print(f"{verdict}. Missing: {', '.join(render['missing'])}. To add it:")
        print(*(f"  {command}" for command in render["install"]), sep="\n")
    return 1 if lacking or not render["ready"] else 0


def _merge(base: dict, saved: dict, at: str = "") -> dict:
    """`saved` over `base`. A value of another kind would stop a long job half way, so it is refused here."""
    out = dict(base)
    for key, value in saved.items():
        usual = base.get(key)
        if usual is not None and not isinstance(value, type(usual)):
            raise TypeError(f'"{at}{key}" must look like {json.dumps(usual)}')
        out[key] = _merge(usual, value, f"{key}.") if isinstance(usual, dict) else value
    return out


def settings_file() -> Path:
    older = Path.home() / ".motionkit" / "local.json"
    return older if older.is_file() and not CONFIG.is_file() else CONFIG


def load() -> dict:
    """Return local station config merged over defaults."""
    defaults = json.loads(json.dumps(DEFAULTS))
    path = settings_file()
    if not path.is_file():
        return defaults
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise TypeError("not a JSON object")
        return _merge(defaults, saved)
    except (OSError, TypeError, ValueError) as exc:
        raise UserError(f"the settings file {path} is not usable: {exc}. Write a new one with `eyecanndy doctor --write`, or delete it.") from exc


def _save(settings: dict) -> None:
    """Write the settings. Different older ones, perhaps edited by hand, stay next to them as local.json.bak."""
    text = json.dumps(settings, indent=1) + "\n"
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        if CONFIG.is_file() and CONFIG.read_bytes() != text.encode():
            shutil.copyfile(CONFIG, CONFIG.with_name(CONFIG.name + ".bak"))
        CONFIG.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise UserError(f"the settings cannot be saved to {CONFIG}: {exc.strerror or exc}") from exc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    doc = sub.add_parser(
        "doctor",
        description="Show which services work on this machine and the command that adds each missing part. "
        "Exit code 0 when videos can be checked, 1 when Python, ffmpeg or ffprobe is not good enough for that.",
    )
    doc.add_argument("--json", action="store_true", help="print every detail as JSON (the default when the output is not a terminal)")
    doc.add_argument("--write", action="store_true", help=f"save the settings that fit this machine to {CONFIG}".replace("%", "%%"))
    a = ap.parse_args(argv)
    d = detect()
    settings = choose(d)
    if a.write:
        _save(settings)
        d["settings_problem"] = None
    offer = services(d)
    if a.json or not sys.stdout.isatty():
        report = {"machine": d, "services": offer, "settings": settings, "missing": missing(d), "config": str(CONFIG), "written": a.write}
        print(json.dumps(report, indent=1))
    else:
        print(_table(d, offer))
        if a.write:
            print(f"\nSettings for this machine saved to {CONFIG}")
    return 0 if offer["check_video"]["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
