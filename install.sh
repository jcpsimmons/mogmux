#!/usr/bin/env bash
# Install (or remove with --uninstall) the mogmux CLI, default config, and agent hooks.
# Idempotent: safe to rerun after `git pull`.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${MOGMUX_BIN_DIR:-$HOME/.local/bin}"
BIN="$BIN_DIR/mogmux"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3)}"

if [ -z "$PYTHON_BIN" ]; then
  echo "python3 (>= 3.11) is required" >&2
  exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
  if [ -x "$BIN" ]; then
    "$BIN" uninstall || true
    rm -f "$BIN"
  else
    PYTHONPATH="$REPO/src" "$PYTHON_BIN" -m mogmux uninstall || true
  fi
  echo "Removed $BIN and mogmux hooks."
  exit 0
fi

mkdir -p "$BIN_DIR"
cat > "$BIN" <<EOF
#!/usr/bin/env bash
PYTHONPATH="$REPO/src\${PYTHONPATH:+:\$PYTHONPATH}" exec "$PYTHON_BIN" -m mogmux "\$@"
EOF
chmod +x "$BIN"

"$BIN" init
"$BIN" install

echo
echo "Installed mogmux -> $BIN"
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo "Add $BIN_DIR to your PATH if it isn't already."
fi
echo "Run 'mogmux' to launch your 6-up Zellij grid."
