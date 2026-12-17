"""Plugin entrypoint for OpenROM Core.

Core runs ``python legacypatch.py <command> ...`` from the plugin directory, so
this launcher puts its own folder on ``sys.path`` and hands over to the CLI. It
exists only so the bundle does not depend on how Core sets the working
directory.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from legacypatch.cli import main  # noqa: E402  (path set up above)

if __name__ == "__main__":
    raise SystemExit(main())
