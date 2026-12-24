#!/usr/bin/env python3
"""Trusted lab process. The BB starter makes no independent device claims."""

import json
import sys


def observe(request):
    # Read engine evidence here. Never infer a device hit from an apply receipt.
    # Emit one JSON line per independently witnessed scope. See adapters/lab.py.
    if request["stage"] not in {"arm", "post_apply", "active", "restored"}:
        raise ValueError("unknown observer stage")


if __name__ == "__main__":
    observe(json.load(sys.stdin))
