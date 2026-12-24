"""Worker-side RPC for the independent allocator checkpoint client."""

import os


def hsb_memory(self):
    import torch

    torch.npu.synchronize()
    index = torch.npu.current_device()
    visible = os.getenv("ASCEND_RT_VISIBLE_DEVICES")
    device = visible.split(",")[index].strip() if visible else str(index)
    return dict(
        device=device,
        allocated_mb=torch.npu.memory_allocated() / 2**20,
        reserved_mb=torch.npu.memory_reserved() / 2**20,
    )


def allocator_maps(rows):
    result = {key: {} for key in ("allocated_mb", "reserved_mb")}
    for row in rows:
        for k, table in result.items():
            if row["device"] in table:
                raise ValueError("duplicate device ownership")
            table[row["device"]] = row[k]
    return result
