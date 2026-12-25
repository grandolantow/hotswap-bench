"""Exploratory paired diagnostics. Never changes a frozen HSB verdict."""

import hashlib
import json


def encode(obj):
    return json.dumps(
        obj, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


FAULTS = ("prepare", "activate", "timeout", "duplicate", "restore")
TRACKS = ("python", "eager", "graph", "prefix")
