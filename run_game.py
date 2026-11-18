"""Run the game from a source checkout, using this script's project directory."""

import os

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from rail_escape.app import main


if __name__ == "__main__":
    raise SystemExit(main())
