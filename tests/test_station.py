"""`eyecanndy doctor`, the saved machine settings and the face finder download."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shlex
import shutil
import ssl
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import __version__, faces, media, preflight, station
from eyecanndy.errors import UserError

REPO = Path(__file__).resolve().parents[1]
FFMPEG, FFPROBE, NODE = (shutil.which(t) for t in ("ffmpeg", "ffprobe", "node"))
REAL_MODULES = station.find_node_path()
needs_node = pytest.mark.skipif(not NODE, reason="Node.js is not installed")
SERVICES = ["check_video", "effects", "property_tours", "talking_head", "graphics_render", "resolve_export", "video_analysis"]


@pytest.fixture(autouse=True)
def machine(tmp_path: Path, monkeypatch):
    """A machine of its own: an empty home, and only FFmpeg and Node.js on PATH."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(station, "CONFIG", home / ".eyecanndy" / "local.json")
    monkeypatch.setattr(station, "HOME", home / ".eyecanndy")
    monkeypatch.delenv("NODE_PATH", raising=False)
    monkeypatch.delenv("EYECANNDY_HOME", raising=False)
    monkeypatch.delenv("EYECANNDY_REA_VIDEO_BIN", raising=False)
    monkeypatch.setenv("EYECANNDY_NODE_PATH", str(_playwright(tmp_path / "node_modules")))
    _only(tmp_path, monkeypatch, ffmpeg=FFMPEG, ffprobe=FFPROBE, node=NODE)
    yield home
    media.filters.cache_clear()


def _only(tmp_path: Path, monkeypatch, **programs: str | None) -> None:
    """Nothing but these programs can be found on PATH."""
    folder = Path(os.fspath(tmp_path)) / f"path-{'-'.join(programs) or 'empty'}"
    folder.mkdir(exist_ok=True)
    for name, target in programs.items():
        if target:
            (folder / name).unlink(missing_ok=True)
            (folder / name).symlink_to(target)
    monkeypatch.setenv("PATH", str(folder))
    media.filters.cache_clear()


def _script(path: Path, body: str) -> str:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _playwright(folder: Path, launch: str = "({ version: () => '153.0', close: async () => {} })") -> Path:
    """A stand-in for the Playwright package. `launch` is what chromium.launch() does."""
    package = folder / "playwright"
    package.mkdir(parents=True, exist_ok=True)
    (package / "package.json").write_text('{"name": "playwright", "version": "1.63.0", "main": "index.js"}', encoding="utf-8")
    (package / "index.js").write_text(f"module.exports = {{ chromium: {{ launch: async () => {launch} }} }};", encoding="utf-8")
    return folder


def _throws(message: str) -> str:
    return f"{{ throw new Error({json.dumps(message)}); }}"


def _doctor(capsys, *flags: str) -> tuple[int, dict]:
    code = station.main(["doctor", *flags])
    return code, json.loads(capsys.readouterr().out)


# --- doctor -----------------------------------------------------------------


def test_doctor_keeps_its_old_answers_and_adds_the_services(capsys) -> None:
    code, got = _doctor(capsys)
    assert code == 0
    assert {"machine", "settings", "missing", "config"} <= got.keys()
    old = {
        "os", "machine", "cpus", "nvidia_gpus", "ffmpeg", "encoders", "onnx_providers", "faster_whisper", "whisper_cuda_devices",
        "rembg", "nvidia_pip_libs", "node", "playwright", "node_path", "tesseract", "face_finder", "rea_video", "resolve",
    }
    assert old <= got["machine"].keys()
    assert got["machine"]["ffprobe"] is True
    assert got["machine"]["versions"]["eyecanndy"] == __version__
    assert got["machine"]["versions"]["ffmpeg"] == media.ffmpeg_version() == got["machine"]["versions"]["ffprobe"]
    assert list(got["services"]) == SERVICES
    assert all(isinstance(s["ready"], bool) for s in got["services"].values())
    assert got["services"]["check_video"]["ready"] and got["services"]["property_tours"]["ready"]


def test_doctor_without_ffprobe_says_so_and_exits_1(tmp_path: Path, monkeypatch, capsys) -> None:
    _only(tmp_path, monkeypatch, ffmpeg=FFMPEG)
    code, got = _doctor(capsys)
    assert code == 1
    assert (got["machine"]["ffmpeg"], got["machine"]["ffprobe"]) == (True, False)
    assert got["services"]["check_video"] | {"ready": False, "missing": ["ffprobe"]} == got["services"]["check_video"]
    assert any(m.startswith("ffprobe: ") and media.install_hint("ffmpeg") in m for m in got["missing"])


def test_doctor_without_ffmpeg_names_it_once_with_the_command(tmp_path: Path, monkeypatch, capsys) -> None:
    _only(tmp_path, monkeypatch)
    code, got = _doctor(capsys)
    assert code == 1
    assert [name for name, s in got["services"].items() if s["ready"]] == []
    assert got["services"]["resolve_export"]["missing"] == ["ffmpeg", "ffprobe"]
    assert [m for m in got["missing"] if media.install_hint("ffmpeg") in m] == [f"ffmpeg, ffprobe: {media.install_hint('ffmpeg')}"]


def test_doctor_does_not_count_an_ffmpeg_that_cannot_start(tmp_path: Path, monkeypatch, capsys) -> None:
    broken = _script(tmp_path / "broken", "echo 'dyld: Library not loaded: libx265.dylib' >&2; exit 134")
    _only(tmp_path, monkeypatch, ffmpeg=broken, ffprobe=FFPROBE)
    code, got = _doctor(capsys)
    assert code == 1
    assert got["services"]["check_video"]["missing"] == ["ffmpeg (installed, but it does not start)"]


@needs_node
def test_doctor_starts_the_browser_once(capsys) -> None:
    code, got = _doctor(capsys)
    assert code == 0
    assert got["machine"]["playwright"] is True and got["machine"]["chromium"] is True
    assert (got["machine"]["versions"]["playwright"], got["machine"]["versions"]["chromium"]) == ("1.63.0", "153.0")
    assert got["services"]["graphics_render"]["ready"] is True


@needs_node
@pytest.mark.parametrize(
    ("message", "missing", "command"),
    [
        ("browserType.launch: Executable doesn't exist at /x/chrome\n║ Looks like Playwright was just installed", "Chromium browser", "install chromium"),
        ("browserType.launch: \n╔════╗\n║ Host system is missing dependencies to run browsers. ║", "system libraries for Chromium", "install-deps chromium"),
        ("browserType.launch: Target page has been closed\n[err] chrome: error while loading shared libraries: libnss3.so", "system libraries", "install-deps chromium"),
        ("browserType.launch: spawn EACCES", "spawn EACCES", "install chromium"),
    ],
)
def test_doctor_tells_why_the_browser_does_not_start(tmp_path: Path, capsys, message: str, missing: str, command: str) -> None:
    modules = _playwright(tmp_path / "node_modules", _throws(message))
    code, got = _doctor(capsys)
    graphics = got["services"]["graphics_render"]
    assert code == 0, "checking a video needs no browser"
    assert got["machine"]["playwright"] is True and got["machine"]["chromium"] is False
    assert graphics["ready"] is False and missing in graphics["missing"][0]
    assert graphics["install"] == [f"node {modules / 'playwright' / 'cli.js'} {command}"]
    assert not got["services"]["talking_head"]["ready"]


@needs_node
def test_doctor_uses_the_playwright_command_when_it_is_there(tmp_path: Path, monkeypatch, capsys) -> None:
    modules = _playwright(tmp_path / "node modules", _throws("Executable doesn't exist at /x"))
    (modules / ".bin").mkdir()
    (modules / ".bin" / "playwright").touch()
    monkeypatch.setenv("EYECANNDY_NODE_PATH", str(modules))
    _, got = _doctor(capsys)
    assert shlex.split(got["services"]["graphics_render"]["install"][0]) == [str(modules / ".bin" / "playwright"), "install", "chromium"]


@needs_node
def test_doctor_does_not_wait_for_ever_for_the_browser(tmp_path: Path, monkeypatch, capsys) -> None:
    _playwright(tmp_path / "node_modules", "new Promise(() => setInterval(() => {}, 1000))")
    monkeypatch.setattr(station, "BROWSER_WAIT_S", 1)
    code, got = _doctor(capsys)
    assert code == 0 and got["machine"]["chromium"] is False
    assert "no answer" in got["services"]["graphics_render"]["missing"][0]


@needs_node
@pytest.mark.skipif(bool(NODE and preflight.renderer_problem()), reason="Playwright's Chromium is not installed")
def test_doctor_starts_the_real_chromium(monkeypatch, capsys) -> None:
    monkeypatch.setenv("EYECANNDY_NODE_PATH", str(REAL_MODULES))
    _, got = _doctor(capsys)
    assert got["machine"]["chromium"] is True and got["machine"]["chromium_problem"] is None
    assert got["machine"]["versions"]["chromium"][0].isdigit()


def test_doctor_without_node_or_playwright_names_both(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("EYECANNDY_NODE_PATH")
    _only(tmp_path, monkeypatch, ffmpeg=FFMPEG, ffprobe=FFPROBE)
    code, got = _doctor(capsys)
    graphics = got["services"]["graphics_render"]
    assert code == 0 and graphics["ready"] is False
    assert [m.split()[0] for m in graphics["missing"]] == ["Node.js", "Playwright"]
    node, playwright = graphics["install"]
    assert node == media.install_hint("node")
    target = station.HOME / "node"
    assert playwright == (
        f"npm --prefix {target} install playwright@{station.PLAYWRIGHT_VERSION} && {target}/node_modules/.bin/playwright install chromium"
    )


def test_doctor_and_the_installer_use_the_same_playwright() -> None:
    script = (REPO / "scripts" / "install.sh").read_text(encoding="utf-8")
    assert f"EYECANNDY_PLAYWRIGHT_VERSION:-{station.PLAYWRIGHT_VERSION}}}" in script


def test_doctor_names_the_effects_a_smaller_ffmpeg_cannot_draw(tmp_path: Path, monkeypatch, capsys) -> None:
    real = subprocess.run([FFMPEG, "-hide_banner", "-filters"], capture_output=True, text=True, check=True).stdout
    listing = tmp_path / "filters.txt"
    listing.write_text("\n".join(ln for ln in real.splitlines() if " drawtext " not in ln and " tiltandshift " not in ln), encoding="utf-8")
    small = _script(tmp_path / "small", f'case "$*" in *-filters*) while read -r l; do echo " $l"; done < "{listing}" ;; *) exec "{FFMPEG}" "$@" ;; esac')
    _only(tmp_path, monkeypatch, ffmpeg=small, ffprobe=FFPROBE)
    code, got = _doctor(capsys)
    assert code == 0
    assert got["machine"]["missing_filters"] == {
        "drawtext": ["label-callout-box", "one-word-captions", "title-card"],
        "tiltandshift": ["slit-scan"],
    }
    effects = got["services"]["effects"]
    assert effects["ready"] is True, "the other 79 effects work"
    assert "title-card" in effects["note"] and "slit-scan" in effects["note"]
    told = "\n".join(got["missing"])
    assert "FFmpeg 7.0 or newer" in told and "title-card" in told


def test_doctor_without_an_h264_encoder_does_not_promise_a_render(tmp_path: Path, monkeypatch, capsys) -> None:
    real = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, check=True).stdout
    listing = tmp_path / "encoders.txt"
    listing.write_text("\n".join(ln for ln in real.splitlines() if " libx264 " not in ln and " prores_ks " not in ln), encoding="utf-8")
    small = _script(tmp_path / "small", f'case "$*" in *-encoders*) while read -r l; do echo " $l"; done < "{listing}" ;; *) exec "{FFMPEG}" "$@" ;; esac')
    _only(tmp_path, monkeypatch, ffmpeg=small, ffprobe=FFPROBE, node=NODE)
    code, got = _doctor(capsys)
    assert code == 0 and got["services"]["check_video"]["ready"]
    assert "libx264" in got["services"]["property_tours"]["missing"][0]
    assert "prores_ks" in got["services"]["resolve_export"]["missing"][0]


def test_doctor_shows_a_table_on_a_terminal(tmp_path: Path, monkeypatch, capsys) -> None:
    _only(tmp_path, monkeypatch, ffmpeg=FFMPEG)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setenv("COLUMNS", "80")
    assert station.main(["doctor"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert __version__ in lines[0]
    rows = {name: next(ln for ln in lines if ln.strip().startswith(name)) for name in (
        "check a video", "effects", "property tours", "talking-head editing", "graphics render", "Resolve export", "video analysis",
    )}
    assert "not ready" in rows["check a video"] and "ffprobe" in rows["check a video"]
    assert all(len(ln) <= 80 for ln in lines[: lines.index("To get the rest:")])
    assert f"    {media.install_hint('ffmpeg')}" in lines, "the command stands alone on its line, ready to copy"
    assert lines.count(f"    {media.install_hint('ffmpeg')}") == 1


def test_doctor_json_flag_wins_over_the_terminal(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    assert json.loads(capsys.readouterr().out or "null") is None
    assert _doctor(capsys, "--json")[1]["services"]["check_video"]["ready"] is True


def test_doctor_help_names_the_command_as_it_is_typed(capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["doctor", "--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: eyecanndy doctor ") and "--json" in out and "--write" in out


# --- commands that are really typed -------------------------------------------


def _pip(monkeypatch, there: bool) -> None:
    real = station.importlib.util.find_spec
    monkeypatch.setattr(station.importlib.util, "find_spec", lambda name, *a: (object() if there else None) if name == "pip" else real(name, *a))


@pytest.mark.parametrize("pip", [True, False])
@pytest.mark.parametrize("clone", [True, False])
def test_the_ml_command_fits_how_the_program_was_installed(tmp_path: Path, monkeypatch, pip: bool, clone: bool) -> None:
    _pip(monkeypatch, pip)
    source = tmp_path / "my copy"
    (source / "scripts").mkdir(parents=True)
    if clone:
        (source / "scripts" / "install.sh").touch()
    monkeypatch.setattr(station, "SOURCE", source)
    words = shlex.split(station.ml_install_command())
    package = ["-e", f"{source}[ml]"] if clone else [f"eyecanndy-studio[ml] @ {preflight.REPO}"]
    if pip:
        assert words == [sys.executable, "-m", "pip", "install", *package]
    elif clone:
        assert words == ["bash", str(source / "scripts" / "install.sh"), "--ml"]
    else:
        assert words == ["uv", "pip", "install", "--python", sys.executable, *package]


def test_the_installer_command_keeps_a_chosen_folder(tmp_path: Path, monkeypatch) -> None:
    _pip(monkeypatch, False)
    monkeypatch.setenv("EYECANNDY_HOME", "/disk/my tools")
    assert shlex.split(station.ml_install_command())[0] == "EYECANNDY_HOME=/disk/my tools"


def test_doctor_gives_commands_that_work_from_any_folder(tmp_path: Path, monkeypatch, capsys) -> None:
    _only(tmp_path, monkeypatch, ffmpeg=FFMPEG, ffprobe=FFPROBE, node=NODE)
    told = _doctor(capsys)[1]["missing"]
    faces_line = next(m for m in told if "face finder" in m)
    assert faces_line.endswith(f"{sys.executable} -m eyecanndy fetch-faces"), "`eyecanndy` is not on PATH here"
    _only(tmp_path, monkeypatch, ffmpeg=FFMPEG, ffprobe=FFPROBE, eyecanndy="/bin/true")
    assert any(m.endswith(": eyecanndy fetch-faces") for m in _doctor(capsys)[1]["missing"])
    assert not any("eyecanndy.faces" in m or "'eyecanndy-studio[ml]'" in m for m in told)


# --- saved settings -----------------------------------------------------------


def _saved(text: str) -> Path:
    station.CONFIG.parent.mkdir(parents=True, exist_ok=True)
    station.CONFIG.write_text(text, encoding="utf-8")
    return station.CONFIG


def test_speech_is_not_english_only_without_saved_settings() -> None:
    assert station.load()["whisper"]["model"] == "small"


def test_saved_settings_are_merged_over_the_defaults() -> None:
    _saved('{"workers": 3, "whisper": {"model": "medium"}, "resolve": {"scripts_menu": "/x"}}')
    got = station.load()
    assert got["workers"] == 3 and got["preview_encoder"] == "libx264"
    assert got["whisper"] == {"model": "medium", "device": "cpu", "compute_type": "int8"}
    assert got["resolve"]["scripts_menu"] == "/x" and got["resolve"]["render_prefer"]


@pytest.mark.parametrize(
    ("text", "why"),
    [("{broken", "line 1"), ("[1, 2]", "not a JSON object"), ('{"whisper": "small"}', "whisper"), ('{"matte": {"size": "big"}}', "matte.size"), ('{"workers": "four"}', "workers")],
)
def test_an_unusable_settings_file_is_named_with_the_way_out(capsys, text: str, why: str) -> None:
    path = _saved(text)
    with pytest.raises(UserError) as exc:
        station.load()
    assert str(path) in str(exc.value) and why in str(exc.value) and "eyecanndy doctor --write" in str(exc.value)

    code, got = _doctor(capsys)
    assert code == 0 and not got["services"]["graphics_render"]["ready"]
    assert any(str(path) in m and m.endswith("doctor --write") for m in got["missing"])

    code, got = _doctor(capsys, "--write")
    assert code == 0 and got["written"] is True
    assert station.load()["whisper"]["model"] == "small"
    assert path.with_name("local.json.bak").read_text(encoding="utf-8") == text, "the old file is kept"


def test_saving_the_same_settings_again_leaves_the_kept_copy_alone(capsys) -> None:
    path = _saved('{"workers": 2}')
    _doctor(capsys, "--write")
    first = path.read_text(encoding="utf-8")
    _doctor(capsys, "--write")
    assert path.read_text(encoding="utf-8") == first
    assert path.with_name("local.json.bak").read_text(encoding="utf-8") == '{"workers": 2}'


def test_doctor_says_where_the_settings_went_or_why_not(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    assert station.main(["doctor", "--write"]) == 0
    assert f"saved to {station.CONFIG}" in capsys.readouterr().out
    blocked = station.CONFIG.parent.parent / "a-file"
    blocked.write_text("x", encoding="utf-8")
    monkeypatch.setattr(station, "CONFIG", blocked / "local.json")
    assert cli.main(["doctor", "--write"]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and str(blocked / "local.json") in err and "Traceback" not in err


# --- face finder download -------------------------------------------------------


class _Answer:
    def __init__(self, data: bytes = b"", length: int | None = None, error: BaseException | None = None) -> None:
        self.data, self.error = data, error
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def __enter__(self):
        return self

    def __exit__(self, *_) -> None:
        return None

    def read(self, _n: int = -1) -> bytes:
        if self.error:
            raise self.error
        return self.data


@pytest.mark.parametrize(
    "error",
    [
        http.client.IncompleteRead(b"abc", 10),
        http.client.BadStatusLine("\x00 nonsense\r\n"),
        TimeoutError("timed out"),
        ConnectionResetError("reset by peer"),
        ssl.SSLError("certificate verify failed"),
        urllib.error.URLError("no address"),
        ValueError("unknown url type: proxy"),
    ],
    ids=lambda e: type(e).__name__,
)
@pytest.mark.parametrize("when", ["connecting", "reading"])
def test_every_network_error_is_one_line_and_exit_2(monkeypatch, capsys, error: Exception, when: str) -> None:
    def urlopen(*_a, **_k):
        if when == "connecting":
            raise error
        return _Answer(error=error)

    monkeypatch.setattr(faces.urllib.request, "urlopen", urlopen)
    assert cli.main(["fetch-faces"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.count("\n") == 1 and err.startswith("eyecanndy fetch-faces: ")
    assert "Traceback" not in err and "again" in err
    assert not (station.CONFIG.parent / "models" / faces.MODEL).exists()


def _good(monkeypatch, data: bytes = b"weights" * 100) -> bytes:
    monkeypatch.setattr(faces, "MODEL_SHA256", hashlib.sha256(data).hexdigest())
    return data


def test_a_download_that_stops_early_says_so_and_writes_nothing(monkeypatch) -> None:
    data = _good(monkeypatch)
    with pytest.raises(UserError, match="stopped after 10 of 700 bytes"):
        faces.fetch(lambda *_a, **_k: _Answer(data[:10], length=len(data)))
    assert list(station.CONFIG.parent.glob("models/*")) == []


def test_another_file_is_refused_and_a_present_one_stays(monkeypatch) -> None:
    data = _good(monkeypatch)
    target = faces.model_path()
    target.parent.mkdir(parents=True)
    target.write_bytes(b"older file")
    with pytest.raises(UserError, match="not the expected file"):
        faces.fetch(lambda *_a, **_k: _Answer(b"<html>sign in to the hotel network</html>"))
    assert target.read_bytes() == b"older file"
    assert faces.fetch(lambda *_a, **_k: _Answer(data))["fetched"] is True
    assert target.read_bytes() == data
    assert faces.fetch(lambda *_a, **_k: pytest.fail("a good file needs no download"))["fetched"] is False


def test_a_full_disk_leaves_no_half_file(monkeypatch) -> None:
    data = _good(monkeypatch)

    def full(self: Path, *_a, **_k):
        self.touch()
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(UserError, match="No space left on device"):
        faces.fetch(lambda *_a, **_k: _Answer(data))
    assert list(station.CONFIG.parent.glob("models/*")) == []


def test_fetch_faces_help_names_the_command_as_it_is_typed(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["fetch-faces", "--help"])
    assert capsys.readouterr().out.startswith("usage: eyecanndy fetch-faces")
