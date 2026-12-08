"""Allow `python3 -m mogmux` execution."""

import sys

from mogmux.cli import main

if __name__ == "__main__":
    sys.exit(main())
