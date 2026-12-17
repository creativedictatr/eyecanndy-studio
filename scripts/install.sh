#!/usr/bin/env bash
# Non-sudo cross-platform installer for Eyecanndy Studio (Linux & macOS).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOME_DIR="${EYECANNDY_HOME:-$HOME/.eyecanndy}"
VENV_DIR="$HOME_DIR/venv"
NODE_DIR="$HOME_DIR/node"
PLAYWRIGHT_VERSION="${EYECANNDY_PLAYWRIGHT_VERSION:-1.63.0}"
WITH_ML=0
LINK_SKILLS=0

for arg in "$@"; do
  case "$arg" in
    --ml) WITH_ML=1 ;;
    --link-skills) LINK_SKILLS=1 ;;
    -h|--help)
      echo "Usage: bash scripts/install.sh [--ml] [--link-skills]"
      echo "  --ml           Install optional faster-whisper, rembg, and onnxruntime into $VENV_DIR"
      echo "  --link-skills  Symlink all bundled skills into ~/.agents, ~/.claude, ~/.codex, and ~/.gemini"
      exit 0
      ;;
  esac
done

echo "[1/5] Preparing virtualenv at $VENV_DIR"
mkdir -p "$HOME_DIR" "$HOME_DIR/bin"
if command -v uv >/dev/null 2>&1; then
  uv venv "$VENV_DIR" --allow-existing
  uv pip install --python "$VENV_DIR/bin/python" -e "$REPO_ROOT"
  if [[ "$WITH_ML" -eq 1 ]]; then
    uv pip install --python "$VENV_DIR/bin/python" -e "$REPO_ROOT[ml]"
  fi
else
  python3 -m venv "$VENV_DIR"
  "$VENV_DIR/bin/pip" install --upgrade pip
  if [[ "$WITH_ML" -eq 1 ]]; then
    "$VENV_DIR/bin/pip" install -e "$REPO_ROOT[ml]"
  else
    "$VENV_DIR/bin/pip" install -e "$REPO_ROOT"
  fi
fi

cat > "$HOME_DIR/bin/eyecanndy" <<WRAPPER
#!/usr/bin/env bash
exec "$VENV_DIR/bin/python" -m eyecanndy "\$@"
WRAPPER
chmod +x "$HOME_DIR/bin/eyecanndy"

echo "[2/5] Checking Node.js & Playwright Chromium"
if command -v npm >/dev/null 2>&1; then
  mkdir -p "$NODE_DIR"
  if [[ ! -d "$NODE_DIR/node_modules/playwright" ]]; then
    npm --prefix "$NODE_DIR" install --no-save "playwright@${PLAYWRIGHT_VERSION}"
  fi
  "$NODE_DIR/node_modules/.bin/playwright" install chromium || true
else
  echo "Warning: npm not found; install Node.js 20+ and Playwright Chromium for compositing." >&2
fi

echo "[3/5] Fetching pinned CPU YuNet face detector (233 KB, SHA-256 verified)"
"$VENV_DIR/bin/python" -m eyecanndy fetch-faces || echo "Warning: offline or fetch skipped; captions will still build." >&2

if [[ "$LINK_SKILLS" -eq 1 ]]; then
  echo "[4/5] Linking Eyecanndy skill suite into installed AI harnesses"
  for dir in \
    "$HOME/.agents/skills" \
    "$HOME/.claude/skills" \
    "$HOME/.codex/skills" \
    "$HOME/.gemini/antigravity-cli/skills"; do
    mkdir -p "$dir"
    for sk in eyecanndy-studio eyecanndy-effects eyecanndy-realtor; do
      ln -sfn "$REPO_ROOT/skills/$sk" "$dir/$sk"
    done
  done
else
  echo "[4/5] Skipping global skill symlinks (pass --link-skills to install into home dot-dirs)"
fi

echo "[5/5] Writing local station hardware profile"
EYECANNDY_NODE_PATH="$NODE_DIR/node_modules" "$VENV_DIR/bin/python" -m eyecanndy doctor --write

echo ""
echo "Done. Add $HOME_DIR/bin to PATH (if not already present) and run:"
echo "  eyecanndy studio library ./studio_ui"
echo "  eyecanndy atlas search 'crash zoom'"
