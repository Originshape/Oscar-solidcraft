"""``python -m oscar_solidcraft``: the same as the ``oscar-solidcraft`` command."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
