"""Custom PyInstaller runtime hook, before third-party hooks."""

import sys

if sys.argv[1:2] == ["--kiln-helper"]:
    try:
        import helper_bootstrap

        helper_bootstrap.prepare()
    except Exception:
        sys.exit(2)
