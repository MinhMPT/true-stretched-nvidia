from __future__ import annotations

import sys

from run import ensure_admin_and_launch


def main() -> None:
    raise SystemExit(ensure_admin_and_launch(sys.argv[1:]))


if __name__ == "__main__":
    main()
