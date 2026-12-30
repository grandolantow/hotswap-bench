"""Exclusive owner thread. No threaded request handler or concurrent generate."""

import argparse
import asyncio
import json
import os
import socketserver
import time


def patch(token):
    if type(token) is not int or not 1 <= token <= 255:
        raise ValueError("token")
    return {
        "policy": f"""def build(deps):
    def invoke(original, record, *args, **kwargs):
        logits = original(*args, **kwargs)
        model = original.__self__
        if logits is not None and getattr(model, '_hsb_first', False):
            model._hsb_first = False
            logits = logits.clone()
            logits[..., {token}] = 10000.0
            record({token})
        return logits
    return invoke
"""
    }


def sampler_patch(token):
    """Select inside the worker from V1 sampling metadata or MRv2 input positions."""
    if type(token) is not int or not 1 <= token <= 255:
        raise ValueError("token")
    return {
        "policy": f"""def build(deps):
    def invoke(original, record, *args, **kwargs):
        logits = kwargs["logits"] if "logits" in kwargs else args[0]
        batch = kwargs.get("input_batch", kwargs.get("sampling_metadata"))
        if batch is None:
            batch = args[1]
        if hasattr(batch, "logits_indices"):
            positions = batch.positions[batch.logits_indices].tolist()
            tokens = batch.input_ids[batch.logits_indices].tolist()
            lengths = original.req_states.prefill_len.np
            selected = [i for i, idx in enumerate(batch.idx_mapping_np)
                        if tokens[i] == 71 and positions[i]+1 == lengths[int(idx)]]
        else:
            selected = []
            for i, row in enumerate(batch.prompt_token_ids.tolist()):
                prompt = [x for x in row if 0 <= x < logits.shape[-1]]
                if prompt and prompt[-1] == 71 and not batch.output_token_ids[i]:
                    selected.append(i)
        if selected:
            logits = logits.clone()
            for i in selected:
                logits[i, {token}] = 10000.0
            record({token})
            if "logits" in kwargs:
                kwargs["logits"] = logits
            else:
                args = (logits, *args[1:])
        return original(*args, **kwargs)
    return invoke
"""
    }


class Owner:
    def __init__(
        self, loop, generate, candidate=patch, memory=None, reset_prefix_cache=None
    ):
        self.reset_prefix_cache = reset_prefix_cache
        self.memory = memory
        self.candidate = candidate
        self.loop = loop
        self.versions = {"Base": loop.head}
        self.head = "Base"
        self.generate = generate
        self.receipts = {}
        self.fenced = False

    async def handle(self, d):
        if self.fenced:
            raise RuntimeError("fenced")
        if d.get("op") == "memory" and self.memory:
            return self.memory()
        if d.get("op") == "health":
            return dict(ok=True)
        if d.get("op") == "infer":
            result = self.generate(d)
            data = result if isinstance(result, dict) else dict(token_ids=result)
            return dict(ok=True, finish_reason="length", **data)
        if d.get("op") == "cache_flush":
            if not callable(self.reset_prefix_cache):
                return dict(status="unsupported")
            try:
                ok = self.reset_prefix_cache()
            except (NotImplementedError, AttributeError):
                return dict(status="unsupported")
            return dict(status="error" if ok is False else "ok")
        tx = d["tx_id"]
        if tx in self.receipts:
            old, r = self.receipts[tx]
            if old != d:
                raise ValueError("conflicting transaction")
            return r
        token = d["intent"].get("token_id")
        rb = d["operation"] == "rollback"
        if (
            d["base"] != self.head
            or not rb
            and (type(token) is not int or not 1 <= token <= 255)
        ):
            status = "rejected"
        else:
            self.fenced = True
            if rb:
                await self.loop.restore(self.loop.head, self.versions[d["target"]])
            else:
                await self.loop.apply(self.loop.head, self.candidate(token))
            self.head = d["target"]
            self.versions[self.head] = self.loop.head
            self.fenced = False
            status = "restored" if rb else "applied"
        r = dict(tx_id=tx, status=status, version=self.head)
        self.receipts[tx] = (d, r)
        return r


def engine(model, max_model_len=8192, enable_prefix_caching=False, legacy_select=False):
    from rsinner.bindings import NATIVE
    from rsinner.control import Loop
    from rsinner.probe import Offline
    from vllm import LLM, SamplingParams

    llm = LLM(
        model=model,
        enforce_eager=True,
        tensor_parallel_size=1,
        max_model_len=max_model_len,
        max_num_seqs=1,
        gpu_memory_utilization=0.35,
        enable_prefix_caching=enable_prefix_caching,
        language_model_only=True,
        worker_extension_cls="adapters.rsinner.extension.Extension",
    )

    def rpc(name, args):
        return llm.collective_rpc(name, args=args, timeout=60)

    initial = dict(
        host=dict(device="npu", legacy_select=legacy_select),
        slots=dict(policy=dict(deps=[], source=NATIVE)),
    )
    rpc("hsb_install", (initial,))
    loop = Loop(
        os.getenv("HSB_RSINNER_DB", f"hsb-{time.time_ns()}.sqlite"),
        Offline(rpc),
        initial,
    )

    def generate(d):
        if legacy_select:
            rpc("hsb_select", (d["prompt"][-1] == 71,))
        params = SamplingParams(
            temperature=0,
            repetition_penalty=1.00001,
            max_tokens=d["max_tokens"],
            ignore_eos=True,
            seed=d["seed"],
        )
        result = llm.generate(
            [dict(prompt_token_ids=d["prompt"])], params, use_tqdm=False
        )[0]
        count = getattr(result, "num_cached_tokens", None)
        return dict(
            token_ids=list(result.outputs[0].token_ids),
            cached_tokens=count if type(count) is int and count >= 0 else None,
        )

    return Owner(
        loop,
        generate,
        patch if legacy_select else sampler_patch,
        lambda: rpc("hsb_memory", ()),
        getattr(llm, "reset_prefix_cache", None),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="/model")
    p.add_argument("--max-model-len", type=int, default=8192)
    p.add_argument("--enable-prefix-caching", action="store_true")
    p.add_argument("--legacy-select", action="store_true")
    p.add_argument("--socket", default="/tmp/hsb-rsinner.sock")
    args = p.parse_args()
    os.umask(0o077)
    owner = engine(
        args.model, args.max_model_len, args.enable_prefix_caching, args.legacy_select
    )
    if len(owner.generate(dict(prompt=[101, 203, 72], max_tokens=1, seed=42))) != 1:
        raise RuntimeError("incomplete warmup")
    with asyncio.Runner() as runtime:

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                d = json.loads(self.rfile.readline())
                r = runtime.run(owner.handle(d))
                self.wfile.write(json.dumps(r).encode() + b"\n")

        with socketserver.UnixStreamServer(args.socket, Handler) as server:
            print("READY", os.getpid(), flush=True)
            try:
                server.serve_forever()
            finally:
                os.unlink(args.socket)


if __name__ == "__main__":
    main()
