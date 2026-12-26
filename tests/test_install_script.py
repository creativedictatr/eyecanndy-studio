"""scripts/install.sh with stand-ins for uv, pip, npm and Playwright. Nothing is downloaded and only tmp_path is written to."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import sysconfig
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from eyecanndy import media, station

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "install.sh"
NODE = shutil.which("node")
SKILLS = ("eyecanndy-studio", "eyecanndy-effects", "eyecanndy-realtor", "eyecanndy-qc")
WITHOUT = "Installed without the graphics renderer"

pytestmark = pytest.mark.skipif(not NODE or os.name == "nt", reason="needs Node.js, and bash on Linux or macOS")

# One program plays all the others. FAKE_FAIL lists what goes wrong: venv, core, ml, npm, browser, libraries, faces.
STAND_IN = f'''
import json, os, sys, venv
from pathlib import Path
name, args, fails = sys.argv[1], sys.argv[2:], os.environ.get("FAKE_FAIL", "").split()
with open(os.environ["FAKE_LOG"], "a") as log:
    print(name, *args, file=log)

FACES = """
import hashlib, io, os, urllib.request
from eyecanndy import faces
def answer(url, timeout):
    if "faces" in os.environ.get("FAKE_FAIL", "").split():
        raise OSError("HTTP Error 403: Forbidden")
    reply = io.BytesIO(b"face finder")
    reply.headers = {{}}
    return reply
faces.MODEL_SHA256 = hashlib.sha256(b"face finder").hexdigest()
urllib.request.urlopen = answer
"""

def make_venv(folder, clear, pip):
    venv.EnvBuilder(symlinks=True, clear=clear).create(folder)
    site = next(Path(folder).glob("lib/python*/site-packages"))
    if pip:
        (site / "pip").mkdir(exist_ok=True)
        (site / "pip" / "__init__.py").touch()
        (site / "pip" / "__main__.py").write_text("import os, sys; os.execv({sys.executable!r}, [{sys.executable!r}, '-I', " + repr(__file__) + ", 'pip', sys.prefix, *sys.argv[1:]])")

def pip_install(prefix, args):
    if "install" in args and not os.path.isfile(args[args.index("-e") + 1].removesuffix("[ml]") + "/pyproject.toml"):
        sys.exit("error: not a Python project")
    if "install" in args and ("ml" if args[-1].endswith("[ml]") else "core") in fails:
        sys.exit("error: could not resolve host: pypi.org")
    if "install" in args:
        site = next(Path(prefix).glob("lib/python*/site-packages"))
        (site / "eyecanndy.pth").write_text("{REPO}\\n{sysconfig.get_path('purelib')}\\n{sysconfig.get_path('platlib')}\\nimport answer_for_faces\\n")
        # The face finder is downloaded by the program itself, so the answer of the network is what is played here.
        (site / "answer_for_faces.py").write_text(FACES)

if name == "uv" and args[0] == "venv":
    folder = next(a for i, a in enumerate(args[1:], 1) if not a.startswith("-") and args[i - 1] != "--python")
    if os.path.lexists(folder) and not {{"--clear", "--allow-existing"}} & set(args):
        sys.exit("error: a virtual environment already exists")
    make_venv(folder, "--clear" in args, pip=False)
elif name == "uv":
    pip_install(Path(args[args.index("--python") + 1]).parents[1], args)
elif name == "pip":
    pip_install(args[0], args[1:])
elif name.startswith("python"):  # python3 -m venv
    make_venv(args[-1], "--clear" in args, pip="venv" not in fails)
    if "venv" in fails:
        sys.exit("ensurepip is not available")
elif name == "npm":
    if "npm" in fails:
        sys.exit("npm error network request failed")
    modules = Path(args[args.index("--prefix") + 1]) / "node_modules"
    (modules / "playwright").mkdir(parents=True, exist_ok=True)
    (modules / ".bin").mkdir(exist_ok=True)
    version = args[-1].partition("@")[2]
    (modules / "playwright" / "package.json").write_text(json.dumps({{"name": "playwright", "version": version, "main": "index.js"}}))
    (modules / "playwright" / "index.js").write_text("""
const has = (name) => require('fs').existsSync(__dirname + '/' + name);
module.exports = {{ chromium: {{ launch: async () => {{
  if (!has('browser')) throw new Error("browserType.launch: Executable doesn't exist at " + __dirname);
  if (!has('libraries')) throw new Error('browserType.launch: Host system is missing dependencies to run browsers.');
  return {{ version: () => '153.0', close: async () => {{}} }};
}} }} }};""")
    program = modules / ".bin" / "playwright"
    program.write_text(f"#!/bin/sh\\nexec '{sys.executable}' -I '{{__file__}}' playwright '{{modules}}' \\"$@\\"\\n")
    program.chmod(0o755)
elif name == "playwright":
    if "browser" in fails:
        sys.exit("Error: Failed to download Chrome for Testing 153.0")
    package = Path(args[0]) / "playwright"
    (package / ("libraries" if "install-deps" in args else "browser")).touch()
    if "libraries" not in fails:
        (package / "libraries").touch()
'''


class Machine:
    """A home folder of its own, and a PATH with stand-ins and the few basic tools that a shell script needs."""

    def __init__(self, root: Path, *, without: tuple[str, ...] = (), python: str = "3.12") -> None:
        self.home, self.tools, self.log = root / "home", root / "tools", root / "log.txt"
        self.data = self.home / ".eyecanndy"
        self.home.mkdir()
        self.tools.mkdir()
        self.log.touch()
        (root / "stand_in.py").write_text(STAND_IN, encoding="utf-8")
        for tool in ("bash", "basename", "cat", "chmod", "dirname", "env", "ln", "mkdir", "sh", "uname", "ffprobe", "node"):
            if tool not in without and (path := shutil.which(tool)):
                (self.tools / tool).symlink_to(path)
        if "ffmpeg" not in without:
            self.ffmpeg()
        play = shlex.join([sys.executable, "-I", str(root / "stand_in.py")])
        for tool in {"uv", "npm"} - {*without}:
            self.add(tool, f'exec {play} {tool} "$@"')
        old = f"echo Python {python}; [ \"$1\" = --version ]"
        good = f'case "$1" in -c|--version) exec {shlex.quote(sys.executable)} "$@";; esac\nexec {play} python3 "$@"'
        self.good_python = good
        if "python3" not in without:
            self.add("python3", good if python == "3.12" else old)

    def add(self, name: str, body: str) -> None:
        (self.tools / name).unlink(missing_ok=True)
        (self.tools / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (self.tools / name).chmod(0o755)

    def ffmpeg(self, *lacking: str) -> None:
        """The FFmpeg of this computer, but it lists the filters of a full build without those in `lacking`."""
        real = shutil.which("ffmpeg")
        listed = subprocess.run([real, "-hide_banner", "-filters"], capture_output=True, text=True, check=True).stdout.splitlines()
        listed += [f" ... {name} V->V (stand-in)" for name in ("drawtext", "tonemap", "zscale") if not any(f" {name} " in ln for ln in listed)]
        (self.tools / "filters.txt").write_text("\n".join(ln for ln in listed if not any(f" {name} " in ln for name in lacking)) + "\n", encoding="utf-8")
        listing = shlex.quote(str(self.tools / "filters.txt"))
        self.add("ffmpeg", f'case "$*" in *-filters*) while read -r l; do echo " $l"; done < {listing} ;; *) exec {shlex.quote(real)} "$@" ;; esac')

    def env(self, **extra: str) -> dict[str, str]:
        dead_end = "http://127.0.0.1:9"  # a download without a stand-in fails at once
        base = {"HOME": str(self.home), "PATH": str(self.tools), "SHELL": "/bin/bash", "LANG": "C.UTF-8", "FAKE_LOG": str(self.log)}
        return {**base, "HTTPS_PROXY": dead_end, "https_proxy": dead_end, **extra}

    def run(self, *cmd: object, cwd: Path | None = None, stdin: str = "", **extra: str) -> subprocess.CompletedProcess:
        argv = [str(c) for c in cmd]
        return subprocess.run(argv, env=self.env(**extra), cwd=cwd or self.home, input=stdin, capture_output=True, text=True, check=False, timeout=120)

    def install(self, *flags: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess:
        return self.run(self.tools / "bash", SCRIPT, *flags, cwd=cwd, **extra)

    def calls(self, start: str) -> list[str]:
        return [line for line in self.log.read_text(encoding="utf-8").splitlines() if line.startswith(start)]

    def doctor(self, command: Path | None = None, **extra: str) -> dict:
        r = self.run(command or self.data / "bin" / "eyecanndy", "doctor", "--json", **extra)
        assert r.returncode in (0, 1), r.stderr
        return json.loads(r.stdout)


def _last(r: subprocess.CompletedProcess, lines: int = 2) -> str:
    return "\n".join(r.stdout.rstrip().splitlines()[-lines:])


@pytest.mark.parametrize("flags", [["--bogus-flag"], ["--linkskills"], ["ml"], ["--ml", "--link-skill"]])
def test_an_unknown_option_prints_the_usage_and_installs_nothing(tmp_path: Path, flags: list[str]) -> None:
    machine = Machine(tmp_path)
    r = machine.install(*flags)
    assert r.returncode == 2 and r.stdout == ""
    assert f"unknown option: {flags[-1]}" in r.stderr and "Usage: bash scripts/install.sh [--ml] [--link-skills]" in r.stderr
    assert list(machine.home.iterdir()) == [] and machine.log.read_text() == ""


def test_help_explains_the_options_and_installs_nothing(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.install("--help")
    assert r.returncode == 0 and r.stderr == ""
    assert all(word in r.stdout for word in ("--ml", "--link-skills", "--help", "EYECANNDY_HOME", "Exit code"))
    assert list(machine.home.iterdir()) == []


def test_a_full_install_works_from_any_folder_and_twice(tmp_path: Path) -> None:
    root = tmp_path / "with a space & $HOME"
    root.mkdir()
    machine = Machine(root)
    footage = root / "my footage"
    footage.mkdir()
    (footage / "json.py").write_text("raise SystemExit('ran a file from the footage folder')", encoding="utf-8")
    for _ in range(2):
        r = machine.install(cwd=footage)
        assert r.returncode == 0, r.stdout + r.stderr
        assert WITHOUT not in r.stdout and "Everything is installed" in _last(r, 1)
    assert str(machine.data / "bin" / "eyecanndy") in r.stdout
    assert len(machine.calls("npm")) == 1, "the second run needs no download when the right version is there"
    assert len(machine.calls("uv venv")) == 1, "a working environment is kept"

    r = machine.run(machine.data / "bin" / "eyecanndy", "doctor", "--json", cwd=footage)
    assert r.returncode == 0, r.stdout + r.stderr
    got = json.loads(r.stdout)
    assert got["services"]["graphics_render"]["ready"] is True
    assert Path(got["machine"]["node_path"]) == machine.data / "node" / "node_modules"


def test_a_failed_browser_download_does_not_stop_the_rest(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.install("--link-skills", FAKE_FAIL="browser")
    retry = f"{machine.data}/node/node_modules/.bin/playwright install chromium"
    assert r.returncode == 1
    assert WITHOUT in _last(r) and r.stdout.rstrip().splitlines()[-1].strip() == retry
    assert (machine.home / ".claude/skills/eyecanndy-studio/SKILL.md").is_file()
    assert (machine.data / "local.json").is_file()
    got = machine.doctor()
    assert got["services"]["check_video"]["ready"] and not got["services"]["graphics_render"]["ready"]

    assert machine.run(machine.tools / "sh", "-c", retry).returncode == 0
    assert machine.doctor()["services"]["graphics_render"]["ready"] is True


def test_a_missing_face_finder_is_not_called_a_full_install(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.install(FAKE_FAIL="faces")
    assert r.returncode == 1 and "Everything is installed" not in r.stdout
    assert "Installed without the face finder" in _last(r) and "403" in r.stderr
    retry = r.stdout.rstrip().splitlines()[-1].strip()
    assert machine.run(machine.tools / "sh", "-c", retry).returncode == 0
    assert machine.install().returncode == 0


def test_a_smaller_ffmpeg_is_not_called_a_full_install(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.ffmpeg("drawtext", "zscale")
    r = machine.install()
    assert r.returncode == 1 and "Everything is installed" not in r.stdout
    assert "title-card" in _last(r) and "HDR" in _last(r)
    assert r.stdout.rstrip().splitlines()[-1].strip() == station._fuller_ffmpeg()
    machine.ffmpeg()
    assert machine.install().returncode == 0


def test_every_missing_part_is_named_at_once(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.ffmpeg("drawtext")
    r = machine.install(FAKE_FAIL="browser faces")
    assert r.returncode == 1
    assert all(part in r.stdout for part in ("without the face finder", "title-card", WITHOUT)), r.stdout


def test_a_failed_playwright_download_ends_with_the_command_that_repairs_it(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.install(FAKE_FAIL="npm")
    assert r.returncode == 1 and WITHOUT in _last(r)
    retry = r.stdout.rstrip().splitlines()[-1].strip()
    assert "playwright@1.63.0" in retry
    assert machine.run(machine.tools / "sh", "-c", retry).returncode == 0
    assert machine.doctor()["services"]["graphics_render"]["ready"] is True


def test_missing_system_libraries_are_named(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.install(FAKE_FAIL="libraries")
    assert r.returncode == 1 and WITHOUT in r.stdout and "administrator" in r.stdout
    assert r.stdout.rstrip().splitlines()[-1].strip() == f"{machine.data}/node/node_modules/.bin/playwright install-deps chromium"


def test_without_node_the_rest_is_installed(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("node", "npm"))
    r = machine.install()
    assert r.returncode == 1 and WITHOUT in r.stdout
    assert "Node.js 20 or newer" in r.stdout and media.install_hint("node") in r.stdout
    assert machine.doctor()["services"]["check_video"]["ready"] is True


def test_an_old_node_is_named(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("node",))
    machine.add("node", f'[ "$1" = --version ] && echo v18.19.1 && exit 0\n[ "$1" = -p ] && exec "{NODE}" "$@"\necho "You are running Node.js 18.19.1." >&2; exit 1')
    r = machine.install()
    assert r.returncode == 1 and WITHOUT in _last(r) and "Missing: Node.js 20 or newer (this is 18.19.1). " in _last(r)


def test_without_ffmpeg_it_says_that_no_video_opens_yet(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("ffmpeg", "ffprobe"))
    r = machine.install()
    assert r.returncode == 1 and (machine.data / "local.json").is_file()
    assert "Installed, but" in _last(r, 4) and media.install_hint("ffmpeg") in _last(r, 4)


def test_another_playwright_version_is_replaced(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert machine.install(EYECANNDY_PLAYWRIGHT_VERSION="1.55.0").returncode == 0
    assert machine.install().returncode == 0
    assert machine.doctor()["machine"]["versions"]["playwright"] == "1.63.0"


def test_an_old_python_is_refused(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("uv",), python="3.10.12")
    r = machine.install()
    assert r.returncode == 2 and r.stderr.count("\n") == 1
    assert all(part in r.stderr for part in ("Python 3.11 or newer", "Python 3.10.12", "https://www.python.org/downloads/"))
    assert not machine.data.exists()


def test_a_newer_python_under_another_name_is_used(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("uv",), python="3.9.6")
    machine.add("python3.12", machine.good_python)
    r = machine.install()
    assert r.returncode == 0, r.stdout + r.stderr


def test_no_python_at_all_is_one_line(tmp_path: Path) -> None:
    r = Machine(tmp_path, without=("uv", "python3")).install()
    assert r.returncode == 2 and r.stderr.count("\n") == 1 and "Python 3.11 or newer" in r.stderr


def test_uv_is_asked_for_a_python_that_is_new_enough(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("python3",))
    assert machine.install().returncode == 0
    assert "--python >=3.11" in machine.calls("uv venv")[0]


def test_without_uv_pip_is_used_and_a_failure_is_explained(tmp_path: Path) -> None:
    machine = Machine(tmp_path, without=("uv",))
    r = machine.install(FAKE_FAIL="venv")
    assert r.returncode == 2 and "python3-venv" in r.stderr.splitlines()[-1]
    r = machine.install(FAKE_FAIL="core")
    assert r.returncode == 2 and "run this script again" in r.stderr.splitlines()[-1]
    r = machine.install("--ml", FAKE_FAIL="ml")
    assert r.returncode == 1 and "Installed without speech recognition" in r.stdout
    assert f"bash {SCRIPT} --ml" in r.stdout
    assert machine.doctor()["services"]["graphics_render"]["ready"] is True


@pytest.mark.parametrize("without", [(), ("uv",)])
def test_an_environment_whose_python_is_gone_is_made_again(tmp_path: Path, without: tuple[str, ...]) -> None:
    machine = Machine(tmp_path, without=without)
    assert machine.install().returncode == 0
    for python in (machine.data / "venv" / "bin").glob("python*"):
        python.unlink()
        python.symlink_to("/nowhere/python3.11")
    r = machine.install()
    assert r.returncode == 0, r.stdout + r.stderr
    assert machine.doctor()["services"]["check_video"]["ready"] is True


def test_skill_links_never_go_into_a_real_folder(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    mine = machine.home / ".claude/skills/eyecanndy-studio"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("mine", encoding="utf-8")
    r = machine.install("--link-skills")
    assert r.returncode == 1
    assert [p.name for p in mine.iterdir()] == ["SKILL.md"] and (mine / "SKILL.md").read_text(encoding="utf-8") == "mine"
    assert "~/.claude/skills/eyecanndy-studio" in r.stderr and "skills install --target all" in r.stdout
    assert (machine.data / "local.json").is_file(), "the last step still ran"

    mine.rename(machine.home / "kept")
    assert machine.install("--link-skills").returncode == 0
    for place in (".agents", ".claude", ".codex", ".gemini/antigravity-cli"):
        assert all((machine.home / place / "skills" / skill).is_symlink() for skill in SKILLS)


def test_it_says_where_the_command_is_and_how_to_find_it(tmp_path: Path) -> None:
    cases = [
        ("/bin/zsh", "Darwin", "~/.zshrc"),
        ("/bin/bash", "Darwin", "~/.bash_profile"),
        ("/usr/bin/bash", "Linux", "~/.bashrc"),
        ("/usr/bin/fish", "Linux", "~/.config/fish/config.fish"),
        ("/bin/dash", "Linux", "~/.profile"),
    ]

    def check(k: int) -> None:
        shell, system, profile = cases[k]
        (tmp_path / str(k)).mkdir()
        machine = Machine(tmp_path / str(k), without=("uname",))
        machine.add("uname", f"echo {system}")
        r = machine.install(SHELL=shell)
        line = f'export PATH="{machine.data}/bin:$PATH"'
        assert str(machine.data / "bin" / "eyecanndy") in r.stdout and f"to {profile} " in r.stdout and line in r.stdout
        found = machine.run(machine.tools / "bash", "-c", f"{line}; command -v eyecanndy")
        assert found.stdout.strip() == str(machine.data / "bin" / "eyecanndy")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(check, range(len(cases))))


def test_nothing_is_said_about_path_when_the_command_is_found(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.install(PATH=f"{machine.tools}:{machine.data}/bin/")
    assert r.returncode == 0 and "export PATH" not in r.stdout


def test_a_folder_of_your_own_and_a_search_path_for_cd(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.run(machine.tools / "bash", "scripts/install.sh", cwd=REPO, CDPATH=f".:{tmp_path}", EYECANNDY_HOME=str(tmp_path / "own"))
    assert r.returncode == 0, r.stdout + r.stderr
    (tmp_path / "work").mkdir()
    r = machine.install(cwd=tmp_path / "work", EYECANNDY_HOME="../relative")
    assert r.returncode == 0, r.stdout + r.stderr
    for folder in ("own", "relative"):
        command = tmp_path / folder / "bin" / "eyecanndy"
        assert machine.doctor(command)["services"]["graphics_render"]["ready"] is True, "the command knows its folder without the variable"
        assert Path(machine.doctor(command)["config"]).parent.resolve() == tmp_path / folder
    assert not (machine.home / ".eyecanndy").exists()


def test_a_folder_that_cannot_be_made_is_named(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("", encoding="utf-8")
    r = Machine(tmp_path).install(EYECANNDY_HOME=str(tmp_path / "file" / "eyecanndy"))
    assert r.returncode == 2 and "EYECANNDY_HOME" in r.stderr.splitlines()[-1]


def test_the_script_alone_says_that_it_needs_the_project(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    r = machine.run(machine.tools / "bash", stdin=SCRIPT.read_text(encoding="utf-8"))
    assert r.returncode == 2 and r.stderr.count("\n") == 1
    assert "git clone https://github.com/creativedictatr/eyecanndy-studio" in r.stderr
    assert list(machine.home.iterdir()) == []


def test_the_script_never_asks_for_administrator_rights() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert not any(word in text for word in ("su" + "do", "doas", "pkexec", "/usr/local"))
