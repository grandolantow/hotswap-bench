#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from adapters.rsinner.adapter import submit
from adapters.rsinner.memory import allocator_maps

if __name__ == "__main__":
    memory = len(sys.argv) == 3  # HSB_MEMORY_OBSERVER receives cycle and stage.
    data = submit(
        os.environ["HSB_ENDPOINT"],
        dict(
            op="memory" if memory else "snapshot", deadline_ms=25000 if memory else 9500
        ),
    )
    print(json.dumps(allocator_maps(data) if memory else data))
