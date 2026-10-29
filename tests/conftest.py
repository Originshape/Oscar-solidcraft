"""Every test runs isolated from the user's real files, keychain and OriginShape account (``support.isolation``).

This runs before pytest imports any test module, so nothing in ``oscar_solidcraft`` ever sees the real environment.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # tests/support

from support import isolation  # noqa: E402

isolation.isolate_process()
