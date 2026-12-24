"""Loaded only by the exclusive eager engine."""

from rsinner.bindings import EagerBindings
from rsinner.probe import ProbeExtension


class SamplerProxy:
    """Keep sampler attributes accessible while routing calls through the slot."""

    def __init__(self, sampler):
        self.original = self.sample = sampler

    def __getattr__(self, name):
        return getattr(self.original, name)

    def __call__(self, *args, **kwargs):
        return self.sample(*args, **kwargs)


class Extension(ProbeExtension):
    from adapters.rsinner.memory import hsb_memory

    def hsb_install(self, initial):
        if initial["host"].get("legacy_select", True):
            site = (self.model_runner.get_model(), "compute_logits")
        else:
            proxy = SamplerProxy(self.model_runner.sampler)
            self.model_runner.sampler = proxy
            site = (proxy, "sample")
        self._rsi_binding = EagerBindings(
            self.rank,
            initial,
            {"policy": site},
            eager=self.vllm_config.model_config.enforce_eager,
        )
        self._rsi_slots = self._rsi_binding.slots
        return self._rsi_binding.snapshot()

    def hsb_select(self, selected):
        self.model_runner.get_model()._hsb_first = selected
        return True
