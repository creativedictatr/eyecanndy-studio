"""Hardware and tool probe for Eyecanndy Studio.

Checks ffmpeg, hardware video encoders, node + playwright, faster-whisper, rembg,
ONNX Runtime providers, YuNet face detector weights, and DaVinci Resolve paths.
Saves machine-local settings under `~/.eyecanndy/local.json` when `--write` is passed.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

CONFIG = Path(
    os.environ.get("EYECANNDY_LOCAL", Path.home() / ".eyecanndy" / "local.json")
)
DEFAULTS = {
    "whisper": {"model": "base.en", "device": "cpu", "compute_type": "int8"},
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
        str(Path.home() / ".eyecanndy" / "node" / "node_modules"),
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


def _run(cmd: list[str], timeout: int = 20, env: dict[str, str] | None = None) -> str:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False, env=env
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _encodes(encoder: str) -> bool:
    try:
        r = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=s=256x256:d=0.2",
                "-c:v",
                encoder,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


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
    smi = (
        _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
        if shutil.which("nvidia-smi")
        else ""
    )
    d["nvidia_gpus"] = [ln.strip() for ln in smi.splitlines() if ln.strip()]
    enc = _run(["ffmpeg", "-hide_banner", "-encoders"]) if shutil.which("ffmpeg") else ""
    d["ffmpeg"] = bool(enc)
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
    d["node"] = bool(shutil.which("node"))
    d["playwright"] = (
        bool(d["node"])
        and _run(
            ["node", "-e", "require('playwright');console.log('ok')"],
            env=node_env(),
        ).strip()
        == "ok"
    )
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
    else:
        s["whisper"] = {
            "model": "small",
            "device": "cpu",
            "compute_type": "int8",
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


def missing(d: dict) -> list[str]:
    need = [
        ("ffmpeg", d.get("ffmpeg")),
        ("node + playwright (Chromium compositor)", d.get("playwright")),
        ("faster-whisper (word-timed ASR)", d.get("faster_whisper")),
        ("rembg + onnxruntime (person matte)", d.get("rembg")),
        ("DaVinci Resolve (optional finishing)", d.get("resolve", {}).get("installed")),
        ("face detector weights: python3 -m eyecanndy.faces fetch", d.get("face_finder") == "ok"),
    ]
    out = [n for n, ok in need if not ok]
    if d.get("nvidia_gpus") and not d.get("nvidia_pip_libs"):
        out.append("CUDA libraries for faster-whisper: pip install nvidia-cublas-cu12 'nvidia-cudnn-cu12==9.*'")
    if d.get("nvidia_gpus") and "CUDAExecutionProvider" not in d.get("onnx_providers", []):
        out.append("GPU matte: pip install onnxruntime-gpu")
    return out


def load() -> dict:
    """Return local station config merged over defaults."""
    s = json.loads(json.dumps(DEFAULTS))
    cfg_path = CONFIG if CONFIG.is_file() else (Path.home() / ".motionkit" / "local.json")
    if cfg_path.is_file():
        saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        for k, v in saved.items():
            s[k] = {**s[k], **v} if isinstance(s.get(k), dict) and isinstance(v, dict) else v
    return s


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    doc = sub.add_parser("doctor")
    doc.add_argument("--write", action="store_true", help=f"save settings to {CONFIG}")
    a = ap.parse_args(argv)
    d = detect()
    s = choose(d)
    print(json.dumps({"machine": d, "settings": s, "missing": missing(d), "config": str(CONFIG)}, indent=1))
    if a.write:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
