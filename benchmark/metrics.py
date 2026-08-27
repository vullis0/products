"""Process metrics — derived from the audit-event trail + stage durations.

These are the "过程指标" the benchmark reports alongside pass rate so the
report answers not just *whether* it passed but *how* the pipeline behaved:
how long each stage took, how many citations were retrieved, and whether any
concrete production stage errored. The event stream is read from the same
SQLite ``events`` table the product itself writes, so these are real engine
observations, not benchmark-side timers (except stage wall-time, which we time
per run_case).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .executor import CaseOutput


@dataclass
class ProcessMetrics:
    """Aggregated process observations for one case run."""

    case_id: str
    # stage -> wall-clock seconds (measured in run_case)
    stage_durations: dict[str, float] = field(default_factory=dict)
    # stage -> count of engine events logged of that kind
    event_counts: dict[str, int] = field(default_factory=dict)
    # total engine events for the case (workflow audit trail)
    n_events: int = 0
    n_citations: int = 0
    n_revisions: int = 0
    n_self_evals: int = 0
    # stage-error map (key = "stage:n" or "novelty")
    stage_errors: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_output(cls, out: CaseOutput) -> "ProcessMetrics":
        events = out.events
        counts: dict[str, int] = {}
        for e in events:
            counts[e["kind"]] = counts.get(e["kind"], 0) + 1
        return cls(
            case_id=out.case_id,
            stage_durations=dict(out.durations),
            event_counts=counts,
            n_events=len(events),
            n_citations=len(out.citations),
            n_revisions=counts.get("revision", 0),
            n_self_evals=counts.get("self_eval", 0),
            stage_errors=dict(out.stage_errors),
        )

    def total_time(self) -> float:
        return sum(self.stage_durations.values())

    def core_complete(self) -> bool:
        """Did all four core live stages finish with no error?"""
        for st in ["intake", "disclosure", "search", "comparison"]:
            if st in self.stage_errors:
                return False
        return (
            "intake" in self.stage_durations
            and "disclosure" in self.stage_durations
            and "search" in self.stage_durations
            and "comparison" in self.stage_durations
        )
