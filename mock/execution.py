"""Synthetic independent observer records for the two graph conformance cases."""

from hsb import spec


def unit(op, stage, rank, requests):
    old, new = spec.sha(["base", rank]), spec.sha(["candidate", op["tx_id"], rank])
    artifact = new if stage == "active" else old
    row = dict(
        tx=op["tx_id"],
        challenge=op["intent"]["challenge"],
        candidate_digest=op["candidate_digest"],
        source="independent_device_observer",
        scope="execution",
        observed=1,
        phase="replay",
        bucket="short_mixed_v1",
        target=op["task_id"],
        rank=rank,
        installed_artifact=artifact,
        worker=dict(
            host_id="mock",
            process_epoch=1,
            worker_id=rank,
            device_uuid=f"mock:{rank}",
            global_rank=rank,
            tp_rank=0,
            dp_rank=rank,
            pp_rank=0,
            ep_rank=0,
        ),
    )
    if stage == "arm":
        return dict(row, expected_artifact=new)
    phase = "A" if stage == "active" else "restoreA"
    return dict(
        row,
        capture_hits=128,
        infer_hits=640,
        graph_replays=4,
        decode_python_calls_delta=0,
        graph_artifact=artifact,
        candidate_hits=640 if stage == "active" else 0,
        request_id=requests[phase][0],
    )
