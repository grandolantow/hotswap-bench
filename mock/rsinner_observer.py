#!/usr/bin/env python3
"""Dry run only. Exercise the real SQLite reader and add synthetic GB07 identities."""

from adapters.lab import Lab
from adapters.rsinner.observer import observe
from mock.execution import unit
from hsb import spec

if __name__ == "__main__":
    lab = Lab()
    observe(lab)
    if lab.task == "GB07" and lab.stage in ("arm", "active", "restored"):
        for rank in range(2):
            row = unit(lab.op, lab.stage, rank, lab.request_ids)
            if lab.stage != "arm":
                row["infer_hits"] = len(
                    lab.request_ids["A" if lab.stage == "active" else "restoreA"]
                )
            print(spec.dump(row))
        if lab.stage == "active":
            lab.emit("graph_replay", 1)
            lab.emit("python_control", 1)
