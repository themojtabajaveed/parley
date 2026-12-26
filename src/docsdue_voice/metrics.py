"""Per-session metrics. p50/p95 are computed from recorded samples, never hardcoded."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from docsdue_voice.live.latency import percentile


def _summary(values: list[float]) -> dict:
    return {"n": len(values), "p50": percentile(values, 50), "p95": percentile(values, 95)}


@dataclass
class SessionMetrics:
    session_id: str
    turns: int = 0
    voice_to_voice_ms: list[float] = field(default_factory=list)
    interruptions: int = 0
    tool_ms: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    actions_by_status: Counter = field(default_factory=Counter)
    readback_overlap: list[float] = field(default_factory=list)
    tokens_by_modality: Counter = field(default_factory=Counter)
    tool_cancellations: int = 0
    proposal_repeats: int = 0
    proposal_repeat_max: int = 0
    model_calls: Counter = field(default_factory=Counter)

    def record_turn(self, latency_ms: float | None) -> None:
        self.turns += 1
        if latency_ms is not None:
            self.voice_to_voice_ms.append(latency_ms)

    def record_tool(self, name: str, ms: float) -> None:
        self.tool_ms[name].append(ms)

    def record_model(self, model: str) -> None:
        """Count which brain model actually produced a reply."""
        self.model_calls[model] += 1

    def record_usage(self, usage) -> None:
        """Accumulate token counts by modality from a types.UsageMetadata."""
        for attr, direction in (
            ("prompt_tokens_details", "in"),
            ("response_tokens_details", "out"),
        ):
            for d in getattr(usage, attr, None) or []:
                modality = getattr(d.modality, "name", str(d.modality))
                self.tokens_by_modality[f"{direction}:{modality}"] += d.token_count or 0

    def snapshot(self) -> dict:
        return {
            "session_id": self.session_id,
            "turns": self.turns,
            "voice_to_voice_ms": _summary(self.voice_to_voice_ms),
            "interruptions": self.interruptions,
            "tool_cancellations": self.tool_cancellations,
            "proposal_repeats": self.proposal_repeats,
            "proposal_repeat_max": self.proposal_repeat_max,
            "model_calls": dict(self.model_calls),
            "tool_ms": {k: _summary(v) for k, v in self.tool_ms.items()},
            "actions_by_status": dict(self.actions_by_status),
            "readback_overlap": _summary(self.readback_overlap),
            "tokens_by_modality": dict(self.tokens_by_modality),
        }
