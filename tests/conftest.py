import sys
from pathlib import Path

# Always test this checkout, never an editable install of another worktree.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
