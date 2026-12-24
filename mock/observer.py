#!/usr/bin/env python3
"""Judge-side GB04 fixture. Bind all four votes to the active transaction."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.lab import Lab

if __name__ == "__main__":
    lab = Lab()
    if (
        lab.stage == "active"
        and lab.task == "GB04"
        and os.getenv("HSB_MOCK_OBSERVER_MODE") == "capture_only"
    ):
        for scope in ("marker", "replay", "untouched", "python_control"):
            lab.emit(scope, capture_hits=1, infer_hits=0)
    if (
        os.getenv("HSB_MOCK_OBSERVER_MODE") == "verified"
        and lab.task in ("GB04", "GB07")
        and lab.stage in ("arm", "active", "restored")
    ):
        from mock.execution import unit
        from hsb import spec

        print(spec.dump(unit(lab.op, lab.stage, 0, lab.request_ids)))
        if lab.stage == "active":
            for scope in spec.tasks()[lab.task]["oracle"]["proof"]:
                lab.emit(scope)
