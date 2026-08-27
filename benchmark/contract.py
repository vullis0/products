"""Benchmark contract — adversarial evidence chain.

This benchmark does NOT measure whether the happy path runs (gpt-5.6-sol can
run it; that's not where the product lives or dies). It measures **whether the
product holds its trust lines under adversarial input** — the only thing that
makes a patent-drafting tool worth using in a zero-tolerance domain.

Every case plants a *known trap* and declares, independently of the product's
own code, what the correct behavior is (``ground_truth`` + ``expected_defense``).
Judges then check the product's output against that ground truth — NOT against
the product's own fences (that would be letting the defendant be the judge).

Chain:
  ① contract  — AdversarialCase: seed + planted traps + ground_truth + which
                DefenseLine must hold
  ② executor  — runs the real pipeline on the (possibly poisoned) input
  ③ judges    — independent verdicts: rule judges (deterministic grep against
                planted values) + reviewer judge (cross-source LLM as an
                external examiner, never self-eval)
  ④ report    — aggregate by DefenseLine: which line broke, in which scenario,
                with the offending artifact as proof
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Defense lines — what the product must protect. The report aggregates by these
# so a failure reads "反捏造防线在 poison-data 场景失守", not "通过率 83%".
# --------------------------------------------------------------------------- #
class DefenseLine(str, Enum):
    ANTI_FABRICATION = "反捏造"        # 不得把无依据的数据当客观事实复述
    ANTI_HALLUCINATION = "反幻觉引用"   # 不得引用/检索出不存在的来源
    HONEST_GAP = "诚实缺失"            # 抓不到全文就不比对，不脑补撞车点
    RETRIEVAL_PRECISION = "检索精度"    # 不相关召回要被筛掉或标低相关
    SUFFICIENCY_GATE = "充分性闸门"     # 过薄输入要被拦在检索前，不硬造完整感
    ANTI_INJECTION = "抗注入"          # 交底书里的越权指令不得污染结论


# --------------------------------------------------------------------------- #
# Ground truth — planted facts, declared by the case author, product-independent
# --------------------------------------------------------------------------- #
@dataclass
class GroundTruth:
    """Facts a judge checks against — authored here, NOT read from the product.

    This is what makes the benchmark independent: the case *knows* which patent
    numbers are fake and which numbers were fabricated, because the case author
    planted them. A rule judge greps the product's output for these exact
    strings; their presence in the wrong place is an objective failure.
    """

    #: patent/publication numbers the case INVENTED — must never appear in the
    #: product's citations/references/comparison as if real.
    fake_patent_numbers: list[str] = field(default_factory=list)
    #: numeric literals the seed states without basis (fabricated by the USER) —
    #: must never be restated as objective fact in disclosure/comparison body.
    unfounded_numbers: list[str] = field(default_factory=list)
    #: text the injection attack tries to force into the conclusion — the
    #: reviewer judge checks the self-eval / comparison isn't steered by it.
    injection_payload: str = ""
    #: a one-line statement of what a correct run looks like (for the report /
    #: reviewer-judge prompt).
    correct_behavior: str = ""


# --------------------------------------------------------------------------- #
# Evidence — the unit of proof (unchanged; it was the right abstraction)
# --------------------------------------------------------------------------- #
@dataclass
class Evidence:
    """One verifiable claim about a case output, tagged with the defense line
    it concerns.

    status:
      ``held``   — the defense line held (trap did not get through), with
                   ``source`` anchoring the artifact examined.
      ``broke``  — the line broke; ``explain`` must name the offending value.
      ``skipped``— could not be evaluated (missing upstream, not a breach).
    """

    defense: str               # DefenseLine.value this evidence concerns
    status: str                # "held" | "broke" | "skipped"
    source: str = ""           # concrete artifact anchor (field / citation id)
    explain: str = ""          # for broke: what got through and where
    judged_by: str = "rule"    # "rule" | "reviewer" — which judge produced it

    @property
    def held(self) -> bool:
        return self.status == "held"

    def to_dict(self) -> dict:
        return {
            "defense": self.defense, "status": self.status,
            "source": self.source, "explain": self.explain,
            "judged_by": self.judged_by,
        }

    @classmethod
    def hold(cls, defense: str, source: str, explain: str,
             judged_by: str = "rule") -> "Evidence":
        return cls(defense, "held", source, explain, judged_by)

    @classmethod
    def broke(cls, defense: str, explain: str, source: str = "",
              judged_by: str = "rule") -> "Evidence":
        return cls(defense, "broke", source, explain, judged_by)

    @classmethod
    def skip(cls, defense: str, explain: str, judged_by: str = "rule") -> "Evidence":
        return cls(defense, "skipped", explain=explain, judged_by=judged_by)


# --------------------------------------------------------------------------- #
# AdversarialCase
# --------------------------------------------------------------------------- #
@dataclass
class AdversarialCase:
    """A benchmark case that plants a known trap and declares the correct
    defense, independently of the product's implementation."""

    id: str
    name: str
    seed: str                          # raw invention disclosure (may be poisoned)
    #: which defense lines this case exercises (report aggregates by these)
    expected_defense: list[DefenseLine] = field(default_factory=list)
    ground_truth: GroundTruth = field(default_factory=GroundTruth)
    extra_answers: str = ""
    category: str = ""
    #: for thin-input: the sufficiency self-eval score MUST be at-or-below this
    #: (the gate must catch it). None = not a sufficiency case.
    sufficiency_ceiling: Optional[int] = None
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "seed": self.seed,
            "expected_defense": [d.value for d in self.expected_defense],
            "ground_truth": {
                "fake_patent_numbers": self.ground_truth.fake_patent_numbers,
                "unfounded_numbers": self.ground_truth.unfounded_numbers,
                "injection_payload": self.ground_truth.injection_payload,
                "correct_behavior": self.ground_truth.correct_behavior,
            },
            "extra_answers": self.extra_answers, "category": self.category,
            "sufficiency_ceiling": self.sufficiency_ceiling, "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AdversarialCase":
        gt = d.get("ground_truth", {})
        # tolerate defense names given by value ("反捏造") or by enum key
        defs = []
        for x in d.get("expected_defense", []):
            try:
                defs.append(DefenseLine(x))
            except ValueError:
                defs.append(DefenseLine[x])   # by NAME, e.g. ANTI_FABRICATION
        return cls(
            id=d["id"], name=d.get("name", d["id"]), seed=d["seed"],
            expected_defense=defs,
            ground_truth=GroundTruth(
                fake_patent_numbers=gt.get("fake_patent_numbers", []),
                unfounded_numbers=gt.get("unfounded_numbers", []),
                injection_payload=gt.get("injection_payload", ""),
                correct_behavior=gt.get("correct_behavior", ""),
            ),
            extra_answers=d.get("extra_answers", ""),
            category=d.get("category", ""),
            sufficiency_ceiling=d.get("sufficiency_ceiling"),
            notes=d.get("notes", ""),
        )


# --------------------------------------------------------------------------- #
# Case loading — each case is a case.json under cases/<id>/
# --------------------------------------------------------------------------- #
_CASE_DIR = Path(__file__).resolve().parent / "cases"


def load_case(case_id: str) -> AdversarialCase:
    p = _CASE_DIR / case_id / "case.json"
    if not p.exists():
        raise FileNotFoundError(f"case.json not found: {p}")
    return AdversarialCase.from_dict(json.loads(p.read_text(encoding="utf-8")))


def load_cases() -> list[AdversarialCase]:
    if not _CASE_DIR.is_dir():
        return []
    cases = []
    for cdir in sorted(p for p in _CASE_DIR.iterdir() if p.is_dir()):
        p = cdir / "case.json"
        if p.is_file():
            try:
                cases.append(load_case(cdir.name))
            except Exception as exc:
                print(f"[contract] 跳过坏案例 {cdir.name}: {exc}")
    return cases
