"""Allow `python3 -m panemog` execution."""

import sys

from panemog.entry import main

if __name__ == "__main__":
    sys.exit(main())
