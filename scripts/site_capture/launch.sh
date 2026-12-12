#!/bin/bash
# Stage the site's hero capture: six scripted agent transcripts in a real Zellij
# grid, styled with panemog's own title/attention code. Then run:
#   PANEMOG_STATE_DIR=/tmp/panemog-capture PYTHONPATH=src python3 scripts/site_capture/style.py rest|flash
# and capture the window (screencapture -x -o -l <window id>) for each state.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
layout="$(mktemp -t panemog-capture).kdl"
{
  echo 'layout {'
  echo '  default_tab_template {'
  echo '    children'
  echo '    pane size=1 borderless=true {'
  echo '      plugin location="compact-bar"'
  echo '    }'
  echo '  }'
  echo '  pane split_direction="horizontal" {'
  for row in "1 2 3" "4 5 6"; do
    echo '    pane split_direction="vertical" {'
    for n in $row; do echo "      pane command=\"$here/fake.sh\" { args \"$here/t/$n.txt\"; }"; done
    echo '    }'
  done
  echo '  }'
  echo '}'
} > "$layout"
exec /Applications/WezTerm.app/Contents/MacOS/wezterm \
  --config font_size=13.0 \
  --config initial_cols="${1:-168}" --config initial_rows="${2:-40}" --config enable_tab_bar=false \
  start --always-new-process -- zellij --new-session-with-layout "$layout" --session panemog-demo \
  options --show-release-notes false --show-startup-tips false --mouse-hover-tips false
