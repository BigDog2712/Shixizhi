#!/usr/bin/env python3
"""Compatibility entry point for tools/qbank/build_qbanks.py."""
from tools.qbank.build_qbanks import *
from tools.qbank.build_qbanks import main


if __name__ == "__main__":
    raise SystemExit(main())
