"""tests/support/fake_browser.py - plays the user's browser for the end-to-end sign-in.

    BROWSER="python fake_browser.py" ... ; the agent runs:  python fake_browser.py <authorize URL>

It GETs the authorize URL on the fake OriginShape server (which approves at once and redirects to the agent's
loopback callback), follows that one redirect, and appends what happened to ``$FAKE_BROWSER_LOG`` (one JSON line:
the callback's status and where it sent the browser next).
"""

import json
import os
import sys

import requests


def main() -> int:
    url = sys.argv[1]
    record: dict = {"authorize": url.split("?")[0]}
    try:
        first = requests.get(url, allow_redirects=False, timeout=10)
        record["authorize_status"] = first.status_code
        location = first.headers.get("Location", "")
        if location:
            callback = requests.get(location, allow_redirects=False, timeout=30)
            record["callback_status"] = callback.status_code
            record["result_page"] = callback.headers.get("Location", "")
    except requests.RequestException as e:
        record["error"] = type(e).__name__
    path = os.environ.get("FAKE_BROWSER_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
