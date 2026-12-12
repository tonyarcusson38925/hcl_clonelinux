#!/usr/bin/env python3
"""Launcher entrypoint for HCL Linux."""

import os
import sys

ROOT = os.path.dirname(os.path.realpath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from hcl_linux.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
