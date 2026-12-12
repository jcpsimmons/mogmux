#!/usr/bin/env bash
# Install (or remove with --uninstall) the panemog CLI, default config, and agent hooks.
# Idempotent: safe to rerun after `git pull`.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${PANEMOG_BIN_DIR:-$HOME/.local/bin}"
BIN="$BIN_DIR/mog"
ALIAS_BIN="$BIN_DIR/panemog"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3)}"

if [ -z "$PYTHON_BIN" ]; then
  echo "python3 (>= 3.11) is required" >&2
  exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
  if [ -x "$BIN" ]; then
    "$BIN" uninstall || true
  elif [ -x "$ALIAS_BIN" ]; then
    "$ALIAS_BIN" uninstall || true
  else
    PYTHONPATH="$REPO/src" "$PYTHON_BIN" -m panemog uninstall || true
  fi
  rm -f "$BIN" "$ALIAS_BIN"
  rm -f /opt/homebrew/share/zsh/site-functions/_mog \
        /usr/local/share/zsh/site-functions/_mog \
        "$HOME/.zsh/completions/_mog" 2>/dev/null || true
  echo "Removed $BIN, $ALIAS_BIN, zsh completions, and panemog hooks."
  exit 0
fi

mkdir -p "$BIN_DIR"
rm -f "$ALIAS_BIN"
cat > "$BIN" <<EOF
#!/usr/bin/env bash
PYTHONPATH="$REPO/src\${PYTHONPATH:+:\$PYTHONPATH}" exec "$PYTHON_BIN" -m panemog "\$@"
EOF
chmod +x "$BIN"
ln -sf "mog" "$ALIAS_BIN"

"$BIN" init
"$BIN" install

ZSH_COMP_INSTALLED=""
for comp_dir in /opt/homebrew/share/zsh/site-functions /usr/local/share/zsh/site-functions; do
  if [ -d "$comp_dir" ] && [ -w "$comp_dir" ]; then
    "$BIN" completion zsh > "$comp_dir/_mog"
    ZSH_COMP_INSTALLED="$comp_dir/_mog"
    break
  fi
done
if [ -z "$ZSH_COMP_INSTALLED" ]; then
  mkdir -p "$HOME/.zsh/completions"
  "$BIN" completion zsh > "$HOME/.zsh/completions/_mog"
  ZSH_COMP_INSTALLED="$HOME/.zsh/completions/_mog"
fi

echo
echo "Installed mog -> $BIN (alias: $ALIAS_BIN)"
echo "Installed zsh completions -> $ZSH_COMP_INSTALLED"
if [ "$ZSH_COMP_INSTALLED" = "$HOME/.zsh/completions/_mog" ]; then
  echo "Ensure fpath=(~/.zsh/completions \$fpath) is in your ~/.zshrc before compinit."
fi
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo "Add $BIN_DIR to your PATH if it isn't already."
fi
echo "Run 'mog' to launch your 6-up Zellij grid."
