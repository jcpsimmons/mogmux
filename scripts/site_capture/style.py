"""Apply real panemog pane titles/colors to the staged demo session."""
import sys
from panemog.config import load_config, format_pane_title, format_flash_title
from panemog.attention import apply_attention_visual
from panemog.zellij import rename_pane

S = "panemog-demo"
cfg = load_config(None)
frame = sys.argv[1] if len(sys.argv) > 1 else "rest"
import json, subprocess, re
raw = json.loads(subprocess.run(["zellij","--session",S,"action","list-panes","--json"],capture_output=True,text=True).stdout)
ids = {}
for p in raw:
    m = re.search(r"t/(\d)\.txt", str(p.get("terminal_command") or ""))
    if m and not p["is_plugin"]:
        ids[int(m.group(1))] = "terminal_%d" % p["id"]
panes = [
    (ids[1], "claude", "working", "stripe webhook fix", None),
    (ids[2], "claude", "done", "oauth token cache", "done"),
    (ids[3], "codex", "working", "slow query audit", None),
    (ids[4], "codex", "working", "signup form copy", None),
    (ids[5], "claude", "waiting", "flaky ci test", "waiting"),
    (ids[6], "agy", "working", "docs for v2 api", None),
]
for pid, agent, status, title, mode in panes:
    if mode:
        apply_attention_visual(cfg, S, pid, mode, active=True, agent_name=agent, status=status)
        t = format_flash_title(cfg, agent, mode, title) if frame == "flash" else format_pane_title(cfg, agent, "idle" if mode == "done" else status, title)
    else:
        t = format_pane_title(cfg, agent, status, title)
    rename_pane(S, pid, t)
print("styled", frame)
