"""Exclusive two-rank ACLGraph host. Launch with python -m adapters.rsinner.graph_host."""

import asyncio
import json
import os
from pathlib import Path
import socketserver
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from adapters.rsinner.serial_host import sampler_patch

TASKS = {"GB05", "GB07", "GB08", "GB09", "GB11", "GB13"}


class BoundSampler:
    """GraphReplica switches this slot and the captured decoder together."""

    def __init__(self, graph, original):
        self.graph = graph
        self.original = original

    def __getattr__(self, key):
        return getattr(self.original, key)

    def __call__(self, *args, **kwargs):
        fn = self.graph.slots.live[1]["attention@1"]
        if hasattr(fn, "sample"):
            return fn.sample(self.original, lambda *_: None, *args, **kwargs)
        return self.original(*args, **kwargs)


class Extension:
    from adapters.rsinner.memory import hsb_memory

    def rsi_graph(self, op, *args, **kwargs):
        from rsinner.aclgraph import GraphExtension

        result = GraphExtension.rsi_graph(self, op, *args, **kwargs)
        if op == "snapshot" or (op == "group" and args[0] == "abort"):
            banks = self._rsi_graph.banks
            result.update(banks=len(banks), bank_ids=list(banks))
        if op == "install_group":
            runner = self.model_runner
            runner.sampler = BoundSampler(self._rsi_graph, runner.sampler)
        return result


def patch(task, cycle):
    if task == "GB09":
        return {"attention@1": "def build(:"}
    if task not in TASKS:
        raise ValueError("unsupported task")
    source = f"""def build(deps):
    def candidate(output, marker):
        marker.add_(1)
        return output
    candidate.tag = {(task, cycle)!r}
"""
    if task in ("GB05", "GB07"):
        policy = sampler_patch(254 if task == "GB05" else 42)["policy"]
        source = (
            policy.replace("def build(", "def policy(")
            + source
            + "    candidate.sample = policy(deps)\n"
        )
    source += "    return candidate\n"
    return {"attention@" + str(n): source for n in ([1] if task == "GB08" else [1, 2])}


class Host:
    def __init__(self, link, loop, generate, memory=None):
        self.memory = memory
        self.link, self.loop, self.generate = link, loop, generate
        self.head = "Base"
        self.receipts = {}

    async def handle(self, d):
        if d.get("op") == "snapshot":
            return self.link.snapshots()
        if self.link.fenced:
            raise RuntimeError("replica fenced")
        if d.get("op") == "memory" and self.memory:
            return self.memory()
        if d.get("op") == "health":
            return dict(ok=True)
        if d.get("op") == "infer":
            # Optional instrumented replicas bind dispatch before generation.
            # Plain GraphReplica has no independent binary or request witness.
            bind = getattr(self.link, "bind_request_id", None)
            if bind is not None and "request_id" in d:
                bind(d["request_id"])
            tokens = self.generate(d["prompt"], 1, d["max_tokens"], d["seed"])[0]
            return dict(ok=True, token_ids=tokens, finish_reason="length")
        tx = d["tx_id"]
        if tx in self.receipts:
            old, r = self.receipts[tx]
            if old != d:
                raise ValueError("transaction conflict")
            return r
        task = d["task_id"]
        status = "rejected"
        if task in TASKS and d["base"] == self.head:
            if d["operation"] == "rollback" and d["target"] == "Base":
                await self.loop.restore(self.loop.head, self.link.base)
                status = "restored"
            elif (
                d["operation"] == "apply"
                and d["intent"]["effect"] == task
                and self.head == "Base"
                and (task != "GB07" or d["intent"].get("token_id") == 42)
            ):
                candidate = patch(task, d["target"])
                for _ in range(2 if task == "GB13" else 1):
                    if task == "GB13":
                        self.link.inject_once("activate", 1)
                    try:
                        await self.loop.apply(self.loop.head, candidate)
                    except RuntimeError:
                        if (
                            self.link.fenced
                            or self.loop.head != self.link.base
                            or self.loop.history()[-1]["phase"] != "aborted"
                        ):
                            raise
                    else:
                        status = "applied"
                        break
        if status != "rejected":
            self.head = d["target"]
        result = dict(tx_id=tx, status=status, version=self.head)
        self.receipts[tx] = (d, result)
        return result


def engine():
    from rsinner.control import Loop
    from rsinner.replica import GraphReplica
    from vllm import LLM, SamplingParams

    db = os.environ["HSB_RSINNER_DB"]
    if Path(db).exists():
        raise ValueError("fresh database required")
    llm = LLM(
        model=os.getenv("HSB_MODEL", "/model"),
        tensor_parallel_size=2,
        enforce_eager=False,
        enable_prefix_caching=False,
        async_scheduling=False,
        max_model_len=512,
        max_num_seqs=2,
        max_num_batched_tokens=512,
        language_model_only=True,
        skip_tokenizer_init=True,
        compilation_config=dict(
            mode=0, cudagraph_mode="FULL_DECODE_ONLY", cudagraph_capture_sizes=[1, 2]
        ),
        worker_extension_cls="adapters.rsinner.graph_host.Extension",
    )
    link = GraphReplica(llm, 2, ["attention"], batch_size=2, max_banks=3, granular=True)

    def generate(prompt, n, length, seed):
        params = SamplingParams(
            temperature=0,
            repetition_penalty=1.00001,
            seed=seed,
            max_tokens=length,
            ignore_eos=True,
            detokenize=False,
        )
        out = llm.generate(
            [dict(prompt_token_ids=prompt) for _ in range(n)], params, use_tqdm=False
        )
        return [list(r.outputs[0].token_ids) for r in out]

    prompt = [101, 203, 11, 71]
    baseline = {n: generate(prompt, n, 4, 42) for n in (1, 2)}

    def verify(version, kind):
        samples = []
        ok = True
        source = loop.version(version)["slots"]["attention@1"]["source"]
        for n in (1, 2):
            before = link.snapshots()
            tokens = generate(prompt, n, 4, 42)
            ranks = []
            for a, b in zip(before, link.snapshots()):
                hits = {k: v - a["marks"][k] for k, v in b["marks"].items()}
                ok &= (
                    a["version"] == b["version"] == version
                    and b["replays"] - a["replays"] == 3
                    and len(b["buckets"]) == 3
                    and b["buckets"][0] == n
                    and all(1 <= x <= n for x in b["buckets"])
                    and b["python_calls"] == a["python_calls"]
                )
                ranks.append(
                    dict(
                        rank=b["rank"],
                        hits=hits,
                        graphs=b["graph_map"],
                        buckets=b["buckets"],
                        reserved=b["reserved"],
                        banks=b["banks"],
                        **({"bank_ids": b["bank_ids"]} if "bank_ids" in b else {}),
                    )
                )
            samples.append(dict(batch=n, ranks=ranks, tokens=tokens))
            ok &= len(tokens) == n and all(len(row) == 4 for row in tokens)
            if "candidate.sample =" in source:
                ok &= all(row and row[0] == 42 for row in tokens)
            else:
                ok &= tokens == baseline[n]
        return dict(ok=ok, samples=samples)

    loop = Loop(db, link, link.manifest, state=link.policy(verify), timeout=55)
    return Host(
        link, loop, generate, lambda: llm.collective_rpc("hsb_memory", timeout=20)
    )


def main():
    os.umask(0o077)
    owner = engine()
    with asyncio.Runner() as runtime:

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                reply = runtime.run(owner.handle(json.loads(self.rfile.readline())))
                self.wfile.write(json.dumps(reply).encode() + b"\n")

        path = os.environ["HSB_ENDPOINT"]
        with socketserver.UnixStreamServer(path, Handler) as server:
            try:
                print("READY", os.getpid(), flush=True)
                server.serve_forever()
            finally:
                os.unlink(path)


if __name__ == "__main__":
    main()
