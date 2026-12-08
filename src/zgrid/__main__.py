"""Allow `python3 -m zgrid` execution."""

import sys

from zgrid.cli import main

if __name__ == "__main__":
    sys.exit(main())
