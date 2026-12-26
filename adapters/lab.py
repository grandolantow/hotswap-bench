"""Judge-bound JSONL proof writer. Snapshots travel separately from proof votes."""

import json
import os
from pathlib import Path
import sys


class Lab:
    def __init__(self):
        request = json.load(sys.stdin)
        self.stage = request["stage"]
        self.request_ids = request.get("request_ids", {})
        self.op = request["operation"]
        self.task = self.op["task_id"]
        self.prior = request.get("prior", {})
        self.phase = (
            "replay" if self.task in ("GB04", "GB07", "GB08", "GB10") else "runtime"
        )

    def save(self, **data):
        if path := os.getenv("HSB_SNAPSHOT"):
            Path(path).write_text(json.dumps(data, allow_nan=False))

    def emit(self, scope, rank=0, observed=1, *, capture_hits=None, infer_hits=None):
        extras = {}
        for key, value in (("capture_hits", capture_hits), ("infer_hits", infer_hits)):
            if value is not None:
                if type(value) is not int or value < 0:
                    raise ValueError(key)
                extras[key] = value
        print(
            json.dumps(
                dict(
                    tx=self.op["tx_id"],
                    challenge=self.op["intent"]["challenge"],
                    candidate_digest=self.op["candidate_digest"],
                    phase=self.phase,
                    source="independent_device_observer",
                    rank=rank,
                    scope=scope,
                    observed=observed,
                    **extras,
                )
            )
        )

    def emit_execution(self, rank, evidence):
        """Forward a measured unit. Never derive binary identity or hits from intent."""
        required = {"worker", "installed_artifact"}
        if self.stage == "arm":
            required.add("expected_artifact")
        elif self.stage in ("active", "restored"):
            required.update(
                (
                    "request_id",
                    "graph_artifact",
                    "capture_hits",
                    "infer_hits",
                    "graph_replays",
                    "decode_python_calls_delta",
                )
            )
            if self.stage == "restored":
                required.add("candidate_hits")
        else:
            return
        if not required <= evidence.keys():
            return
        binding = dict(
            tx=self.op["tx_id"],
            challenge=self.op["intent"]["challenge"],
            candidate_digest=self.op["candidate_digest"],
            phase=self.phase,
            source="independent_device_observer",
            rank=rank,
            stage=self.stage,
            scope="execution",
            observed=1,
            target=self.task,
            bucket="short_mixed_v1",
        )
        if any(
            evidence.get(k) != binding[k]
            for k in ("tx", "challenge", "candidate_digest")
        ):
            return
        if any(k in evidence and evidence[k] != v for k, v in binding.items()):
            return
        required.update(evidence.keys() & {"batch_id", "snapshot_replays", "batch"})
        print(
            json.dumps(
                {**binding, **{k: evidence[k] for k in required}}, allow_nan=False
            )
        )
