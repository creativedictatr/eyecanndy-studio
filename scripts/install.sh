#!/usr/bin/env bash
# Installs Eyecanndy Studio for this account only, on Linux and macOS. It never needs administrator rights.
set -euo pipefail
unset CDPATH

HOME_DIR="${EYECANNDY_HOME:-$HOME/.eyecanndy}"
PLAYWRIGHT_VERSION="${EYECANNDY_PLAYWRIGHT_VERSION:-1.63.0}"
WITH_ML=0
LINK_SKILLS=0

usage() {
  cat <<'USAGE'
Usage: bash scripts/install.sh [--ml] [--link-skills]

  --ml           also add speech recognition and person cut-outs (faster-whisper, rembg, onnxruntime)
  --link-skills  also link the three agent skills into ~/.agents, ~/.claude, ~/.codex and ~/.gemini
  -h, --help     show this text

Everything goes into ~/.eyecanndy, or into the folder that EYECANNDY_HOME names.
Exit code 0: everything works. 1: installed, but a part is missing. 2: not installed.
USAGE
}

stop() {
  echo "install.sh: $1" >&2
  exit 2
}

for arg in "$@"; do
  case "$arg" in
    --ml) WITH_ML=1 ;;
    --link-skills) LINK_SKILLS=1 ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "install.sh: unknown option: $arg" >&2
      usage >&2
      exit 2
      ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-}")/.." && pwd)"
[[ -f "$REPO_ROOT/pyproject.toml" && -d "$REPO_ROOT/eyecanndy" ]] ||
  stop "this script needs the whole project. Type: git clone https://github.com/creativedictatr/eyecanndy-studio && bash eyecanndy-studio/scripts/install.sh"

new_enough() {
  "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1
}

BASE_PYTHON=""
VENV_HINT=""
if ! command -v uv >/dev/null 2>&1; then # uv brings a Python when there is none
  VENV_HINT=" On Debian and Ubuntu it often lacks the package python3-venv (an administrator can add it)."
  for name in python3 python3.14 python3.13 python3.12 python3.11; do
    if new_enough "$name"; then
      BASE_PYTHON="$name"
      break
    fi
  done
  [[ -n "$BASE_PYTHON" ]] ||
    stop "Python 3.11 or newer is needed; found: $(python3 --version 2>/dev/null || echo none). Get it from https://www.python.org/downloads/ and run this script again."
fi

mkdir -p "$HOME_DIR/bin" "$HOME_DIR/node" || stop "the folder $HOME_DIR cannot be made. Name another one with EYECANNDY_HOME."
HOME_DIR="$(cd "$HOME_DIR" && pwd)"
export EYECANNDY_HOME="$HOME_DIR"
PYTHON="$HOME_DIR/venv/bin/python"
COMMAND="$HOME_DIR/bin/eyecanndy"
PLAYWRIGHT="$HOME_DIR/node/node_modules/.bin/playwright"
MISSING=""
cd "$REPO_ROOT" # settings and Python files in the folder of the caller must not take part

new_venv() {
  if [[ -n "$BASE_PYTHON" ]]; then
    "$BASE_PYTHON" -m venv --clear "$HOME_DIR/venv"
  else
    uv venv --python '>=3.11' --clear "$HOME_DIR/venv"
  fi
}

pip_install() {
  if [[ -n "$BASE_PYTHON" ]]; then
    "$PYTHON" -m pip install -e "$1"
  else
    uv pip install --python "$PYTHON" -e "$1"
  fi
}

echo "[1/5] The program, in $HOME_DIR/venv"
if ! new_enough "$PYTHON" || { [[ -n "$BASE_PYTHON" ]] && ! "$PYTHON" -m pip --version >/dev/null 2>&1; }; then
  new_venv || stop "the Python environment could not be made, see above.$VENV_HINT"
fi
pip_install "$REPO_ROOT" || stop "the program could not be installed, see above. Check the network connection and run this script again."
if [[ "$WITH_ML" -eq 1 ]] && ! pip_install "$REPO_ROOT[ml]"; then
  MISSING="speech"
fi

# -P: a file such as json.py in a footage folder must not be run as part of the program.
cat > "$COMMAND" <<WRAPPER
#!/usr/bin/env bash
export EYECANNDY_HOME=$(printf %q "$HOME_DIR")
exec $(printf %q "$PYTHON") -P -m eyecanndy "\$@"
WRAPPER
chmod +x "$COMMAND"

echo "[2/5] The graphics renderer: Playwright $PLAYWRIGHT_VERSION and its Chromium browser"
# A failure here does not stop the rest, because most commands work without the browser. The last lines name it.
if command -v npm >/dev/null 2>&1; then
  installed="$(node -p 'require(process.argv[1]).version' "$HOME_DIR/node/node_modules/playwright/package.json" 2>/dev/null || true)"
  if [[ "$installed" == "$PLAYWRIGHT_VERSION" ]] || npm --prefix "$HOME_DIR/node" install --no-save "playwright@${PLAYWRIGHT_VERSION}"; then
    "$PLAYWRIGHT" install chromium || true
  fi
else
  echo "Left out: npm, a part of Node.js, was not found."
fi

echo "[3/5] The face finder (233 KB), so that captions keep off faces"
"$COMMAND" fetch-faces || true

if [[ "$LINK_SKILLS" -eq 1 ]]; then
  echo "[4/5] The agent skills"
  if answer="$("$COMMAND" skills install --target all)"; then
    echo "Linked into ~/.agents, ~/.claude, ~/.codex and ~/.gemini."
  else
    echo "$answer" >&2
    MISSING="$MISSING skills"
  fi
else
  echo "[4/5] The agent skills: left out, --link-skills adds them"
fi

echo "[5/5] What works on this machine"
"$COMMAND" doctor --write || true

echo
echo "The command is $COMMAND"
if [[ ! "$(command -v eyecanndy || true)" -ef "$COMMAND" ]]; then
  case "$(basename "${SHELL:-sh}") $(uname)" in
    zsh*) profile="~/.zshrc" ;;
    "bash Darwin") profile="~/.bash_profile" ;;
    bash*) profile="~/.bashrc" ;;
    fish*) profile="~/.config/fish/config.fish" ;;
    *) profile="~/.profile" ;;
  esac
  echo "To type just eyecanndy, add this line to $profile and open a new terminal:"
  echo "  export PATH=\"$HOME_DIR/bin:\$PATH\""
fi
echo "Keep the folder $REPO_ROOT, the program runs from it."
echo

if [[ "$MISSING" == *speech* ]]; then
  echo "Installed without speech recognition and person cut-outs. To add them:"
  own=""
  [[ "$HOME_DIR" == "$HOME/.eyecanndy" ]] || own="EYECANNDY_HOME=$(printf %q "$HOME_DIR") "
  echo "  ${own}bash $(printf %q "$REPO_ROOT/scripts/install.sh") --ml"
fi
if [[ "$MISSING" == *skills* ]]; then
  echo "Installed without the agent skills. Move the folders away that the message at [4/5] names, then type:"
  echo "  $(printf %q "$COMMAND") skills install --target all"
fi
"$PYTHON" -c 'from eyecanndy import station; raise SystemExit(station.after_install())' || exit 1
[[ -z "$MISSING" ]] || exit 1
echo "Everything is installed. Try: eyecanndy atlas search 'crash zoom'"
