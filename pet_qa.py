from __future__ import annotations

import sys

from pet_app import main


if __name__ == "__main__":
    sys.argv.extend(["--qa-window", "--demo-fast"])
    raise SystemExit(main())
