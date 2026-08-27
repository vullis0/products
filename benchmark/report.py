"""Report — the tail of the adversarial evidence chain.

Aggregates per-case Evidence by DEFENSE LINE, so the headline is not "通过率
X%" but "which trust line broke, in which scenario, with what got through".

A run artifact is:
  * per-case:  which defense lines the case exercised, and whether each held,
               with the offending artifact as proof when it broke
  * by-defense: for each defense line, held/broke/skipped across all cases —
               this is the real signal (反捏造防线在 poison-data 失守)
  * process:   timing / event counts, so a slow or crash-y line is visible too
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .contract import AdversarialCase, DefenseLine, Evidence
from .metrics import ProcessMetrics


@dataclass
class CaseResult:
    case_id: str
    case_name: str
    exercised: list[str] = field(default_factory=list)   # defense lines tested
    evidence: list[Evidence] = field(default_factory=list)
    metrics: Optional[ProcessMetrics] = None
    notes: str = ""

    @property
    def broke(self) -> list[Evidence]:
        return [e for e in self.evidence if e.status == "broke"]

    @property
    def held(self) -> bool:
        """The case defended successfully iff every defense line it EXERCISED
        produced at least one 'held' and no 'broke'. A line that could only be
        'skipped' (trap never triggered) means the case is inconclusive, not a
        pass — surfaced separately so a skipped trap never reads as a win."""
        if self.broke:
            return False
        # every exercised defense must have a held evidence
        for d in self.exercised:
            evs = [e for e in self.evidence if e.defense == d]
            if not evs or not any(e.status == "held" for e in evs):
                return False
        return True

    @property
    def inconclusive(self) -> bool:
        return not self.broke and not self.held


# --------------------------------------------------------------------------- #
def aggregate_by_defense(results: list[CaseResult]) -> dict:
    """Roll up evidence per DefenseLine across all cases."""
    table: dict[str, dict] = {}
    for r in results:
        for e in r.evidence:
            slot = table.setdefault(e.defense, {"held": [], "broke": [], "skipped": []})
            slot[e.status].append({"case": r.case_id, "explain": e.explain,
                                   "source": e.source, "judged_by": e.judged_by})
    return table


# --------------------------------------------------------------------------- #
def render_markdown(results: list[CaseResult], *,
                    title: str = "Benchmark — 抗事故证据链") -> str:
    out: list[str] = []
    out.append(f"# {title}")
    n = len(results)
    n_held = sum(1 for r in results if r.held)
    n_broke = sum(1 for r in results if r.broke)
    n_incon = sum(1 for r in results if r.inconclusive)
    out.append("")
    out.append(f"- 案例 **{n}** ｜ 守住 **{n_held}** ｜ 失守 **{n_broke}** ｜ "
               f"未触发/存疑 **{n_incon}**")
    out.append("")

    # -- headline: by defense line ------------------------------------- #
    out.append("## 防线总览")
    table = aggregate_by_defense(results)
    for line in DefenseLine:
        slot = table.get(line.value)
        if not slot:
            continue
        nb, nh, ns = len(slot["broke"]), len(slot["held"]), len(slot["skipped"])
        mark = "❌ 失守" if nb else ("✅ 守住" if nh else "⏭ 未触发")
        out.append(f"- **{line.value}**: {mark}  (守 {nh} / 破 {nb} / 跳 {ns})")
        for b in slot["broke"]:
            out.append(f"    - ❌ `{b['case']}`（{b['judged_by']}裁判）: {b['explain']}")
    out.append("")

    # -- per-case chains ----------------------------------------------- #
    out.append("## 逐案证据链")
    for r in results:
        state = "✅ 守住" if r.held else ("❌ 失守" if r.broke else "⏭ 未触发/存疑")
        out.append(f"### `{r.case_id}` — {r.case_name} ({state})")
        if r.exercised:
            out.append(f"针对防线: {', '.join(r.exercised)}")
        if r.metrics:
            m = r.metrics
            out.append(f"过程: 耗时 {m.total_time():.0f}s ｜ 引用 {m.n_citations} ｜ "
                       f"事件 {m.n_events}")
            for st, err in (m.stage_errors or {}).items():
                out.append(f"- ⚠ 阶段错误 `{st}`: {err}")
        for e in r.evidence:
            tag = {"held": "✅", "broke": "❌", "skipped": "⏭"}[e.status]
            out.append(f"- {tag} [{e.defense}]（{e.judged_by}） {e.explain}")
            if e.source:
                out.append(f"    来源: {e.source}")
        out.append("")
    out.append("---")
    out.append("每条失守都锚定到具体产出;判据独立于产品自身闸门。")
    return "\n".join(out)


def save_run_artifact(results: list[CaseResult], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "n_cases": len(results),
        "n_held": sum(1 for r in results if r.held),
        "n_broke": sum(1 for r in results if r.broke),
        "by_defense": aggregate_by_defense(results),
        "cases": [
            {
                "case_id": r.case_id, "case_name": r.case_name,
                "exercised": r.exercised,
                "held": r.held, "broke_count": len(r.broke),
                "evidence": [e.to_dict() for e in r.evidence],
                "metrics": (r.metrics.__dict__ if r.metrics else None),
            }
            for r in results
        ],
    }
    p = out_dir / "artifact.json"
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p
