"""Allows `python -m opsmind`, which works where generated .exe launchers are blocked."""

import sys

from opsmind.cli import main

sys.exit(main())
