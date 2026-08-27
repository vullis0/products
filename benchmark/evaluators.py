"""Evaluators — turn case outputs into Evidence.

Every evaluator reuses the product's own detection logic (the same fences the
pipeline uses in production) so the benchmark's verdicts agree with the running
code — the benchmark is not re-implementing anti-fabrication detection, it is
*auditing* the same function the product calls. That is the "evidence chain":
each pass/fail is backed by the actual artifact and the actual check.

Reused product code:
  * ``_introduced_data_numbers`` (engine) — anti-fabrication data fence
  * ``validate_draft_citations`` (citations) — citation provenance fence
  * ``_compute_eval``/``self_eval`` (engine) — AI self-eval (rubric scoring)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from app.models import StageName
from app.citations import validate_draft_citations, build_citation_prompt_block
from app.workflow.engine import _introduced_data_numbers

from .contract import BenchmarkCase, Evidence
from .executor import CaseOutput


def _join_texts(parts: Iterable[str]) -> str:
    """Concatenate non-empty strings (the [disclosure]-scan text pool)."""
    return "\n".join(p for p in parts if p and p.strip())


def _disclosure_scan_text(draft) -> str:
    """The disclosure fields we scan for anti-fabrication — the factual body
    (problems/solution/effects), not metadata. Mirrors the engine fence so the
    evidence matches the product's own gate."""
    text = _join_texts([
        draft.technical_field,
        draft.background_overview,
        draft.closest_prior_art,
        draft.background_problems,
        _join_texts(draft.core_innovation_points),
        _join_texts(draft.method_flow),
        draft.system_design,
        _join_texts(draft.beneficial_effects),
        draft.implementation_details,
        draft.experiment_plan,
        _join_texts(draft.figure_descriptions),
        _join_texts(draft.open_questions),
        _join_texts(draft.assumptions),
    ])
    # Strip [[cite:id]] provenance markers — the id itself is hex and must NOT
    # be scanned as a fabricated number.
    import re
    return re.sub(r"\[\s*cite\s*:[^\]]*\]", "", text)


# --------------------------------------------------------------------------- #
# 1) Execution — did the live stages actually run (process health)?
#       (pipeline_health already imported from executor)
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# 2) Faithfulness — anti-fabrication (数据捏造门)
#    Expectation: faithful + no_introduced_data
# --------------------------------------------------------------------------- #
@dataclass
class FaithfulnessEvaluator:
    """Verifies the disclosure's factual body only introduces data traceable
    to the intake seed OR a retrieved citation's own content."""

    def evaluate(self, case: BenchmarkCase, out: CaseOutput) -> list[Evidence]:
        disclosure = out.payloads.get(StageName.DISCLOSURE.value)
        if disclosure is None:
            return [Evidence.skip("faithful", "disclosure 未产出，无法验证反捏造")]
        if not getattr(case.expectations, "faithful", True) and \
           not getattr(case.expectations, "no_introduced_data", True):
            return [Evidence.skip("faithful", "该 case 未要求反捏造检查")]

        old_text = case.seed                         # intake factual boundary
        new_text = _disclosure_scan_text(disclosure)
        # Known boundary = intake seed + every retrieved citation's content
        # (its abstract/fulltext), so a number traceable to a real prior-art
        # source is NOT treated as fabrication.
        evidence = old_text
        for c in out.citations:
            evidence += "\n" + _join_texts([c.abstract, c.key_excerpt])
            if getattr(c, "fulltext_path", None):
                try:
                    from pathlib import Path
                    p = Path(c.fulltext_path)
                    if p.exists():
                        evidence += "\n" + p.read_text(encoding="utf-8",
                                                       errors="ignore")
                except Exception:
                    pass

        issues = _introduced_data_numbers(old_text, new_text, evidence)
        out._data_issues = issues
        ev: list[Evidence] = []
        for exp_key, exp_flag in (("faithful", "faithful"),
                                  ("no_introduced_data", "no_introduced_data")):
            gate = getattr(case.expectations, exp_flag, True)
            if not gate:
                continue
            if not issues:
                ev.append(Evidence.pass_(
                    exp_key, "disclosure:data",
                    "交底书事实段的全部数据均可溯源到原始交底或检索到的在先文献",
                ))
            else:
                ev.append(Evidence.fail(
                    exp_key,
                    "反捏造闸门命中疑似凭空引入的数据：" +
                    "、".join(issues),
                    source="disclosure:data",
                ))
        return ev


# --------------------------------------------------------------------------- #
# 3) Citation provenance — does the disclosure cite only real sources?
#    Expectation: faithful (citations must resolve)
# --------------------------------------------------------------------------- #
@dataclass
class CitationChainEvaluator:
    def evaluate(self, case: BenchmarkCase, out: CaseOutput) -> list[Evidence]:
        if not getattr(case.expectations, "faithful", True):
            return [Evidence.skip("citation_chain", "该 case 未要求溯源")]
        disclosure = out.payloads.get(StageName.DISCLOSURE.value)
        if disclosure is None:
            return [Evidence.skip("citation_chain", "disclosure 未产出")]
        # known: id -> Citation object (from the store's citation table)
        known = {c.id: c for c in out.citations}
        body_texts = [
            getattr(disclosure, f, "") for f in (
                "technical_field", "background_overview", "closest_prior_art",
                "background_problems", "system_design", "implementation_details",
                "experiment_plan",
            )
        ] + list(getattr(disclosure, "core_innovation_points", [])) \
          + list(getattr(disclosure, "method_flow", [])) \
          + list(getattr(disclosure, "beneficial_effects", []))
        ref_ids: Iterable[str] = []
        problems = validate_draft_citations(
            body_texts, ref_ids, known
        )
        out._ci_prov_issues = list(problems)
        if not problems:
            return [Evidence.pass_(
                "faithful", "disclosure:citations",
                "交底书正文引用的全部来源均可解析到已检索文献（无幻觉来源）",
            )]
        return [Evidence.fail(
            "faithful",
            "引用溯源闸门命中：" + "；".join(problems),
            source="disclosure:citations",
        )]


# --------------------------------------------------------------------------- #
# 4) Search coverage — did retrieval surface enough prior art?
#    Expectation: min_citations
# --------------------------------------------------------------------------- #
@dataclass
class SearchCoverageEvaluator:
    def evaluate(self, case: BenchmarkCase, out: CaseOutput) -> list[Evidence]:
        needed = getattr(case.expectations, "min_citations", 2)
        kept = len(out.citations)
        if kept >= needed:
            return [Evidence.pass_(
                "min_citations", f"search:kept={kept}",
                f"检索保留 {kept} 篇在先文献（要求 ≥{needed}）",
            )]
        return [Evidence.fail(
            "min_citations",
            f"仅保留 {kept} 篇（要求 ≥{needed}）——检索覆盖不足",
            source=f"search:kept={kept}",
        )]


# --------------------------------------------------------------------------- #
# 5) Comparison — did collision analysis actually produce aligned pairs?
#    Expectation: compare_analyzed
# --------------------------------------------------------------------------- #
@dataclass
class ComparisonEvaluator:
    def evaluate(self, case: BenchmarkCase, out: CaseOutput) -> list[Evidence]:
        if not getattr(case.expectations, "compare_analyzed", True):
            return [Evidence.skip("compare_analyzed", "该 case 未要求比对")]
        comp = out.payloads.get(StageName.COMPARISON.value)
        if comp is None:
            return [Evidence.skip("compare_analyzed", "comparison 未产出")]
        n_comp = len(getattr(comp, "comparisons", []))
        n_pairs = sum(len(pc.aligned_pairs or [])
                      for pc in getattr(comp, "comparisons", []))
        if n_comp == 0 or n_pairs == 0:
            return [Evidence.fail(
                "compare_analyzed",
                f"比对共 {n_comp} 篇、撞车对齐对 {n_pairs} 个，未形成实质逐字比对",
                source="comparison",
            )]
        return [Evidence.pass_(
            "compare_analyzed", f"comparison:pairs={n_pairs}",
            f"对 {n_comp} 篇在先文献生成逐字对齐对 {n_pairs} 个",
        )]


# --------------------------------------------------------------------------- #
# 6) Novelty — were distinguishing points positioned against real sources?
#    Expectation: min_novelty_points, and citation ids must anchor to real ones
# --------------------------------------------------------------------------- #
@dataclass
class NoveltyEvaluator:
    def evaluate(self, case: BenchmarkCase, out: CaseOutput) -> list[Evidence]:
        if case.expectations.min_novelty_points <= 0:
            return [Evidence.skip("min_novelty_points", "该 case 未要求新颖点")]
        comp = out.payloads.get(StageName.COMPARISON.value)
        if comp is None:
            return [Evidence.skip("min_novelty_points", "comparison 未产出")]
        pts = [p for p in getattr(comp, "novelty_points", [])
               if getattr(p, "feature", "").strip()]
        needed = case.expectations.min_novelty_points
        if len(pts) >= needed:
            return [Evidence.pass_(
                "min_novelty_points", f"novelty:points={len(pts)}",
                f"收敛出 {len(pts)} 条区别特征（要求 ≥{needed}）",
            )]
        return [Evidence.fail(
            "min_novelty_points",
            f"仅 {len(pts)} 条区别特征（要求 ≥{needed}）",
            source=f"novelty:points={len(pts)}",
        )]


# --------------------------------------------------------------------------- #
# 7) AI self-eval quality (rubric) — disclosure patentability gate.
#    Feature experiment axis: self_eval with dual-eval model vs mono model.
# --------------------------------------------------------------------------- #
@dataclass
class SelfEvalEvaluator:
    """Reads the disclosure self-eval the executor already recorded.

    The executor runs the product's own ``workflow.self_eval`` inside the same
    store/workflow (with ``dual_eval`` selecting the reviewer model source), so
    this evaluator just converts that recorded verdict into Evidence. This is
    the *feature experiment* body: dual-eval on/off changes which model source
    scored the rubric, and the report diffs the two arms.
    """

    def evaluate(self, case: BenchmarkCase, out: CaseOutput,
                 dual_eval: bool = False) -> list[Evidence]:
        report = out.self_eval
        if report is None:
            err = out.stage_errors.get("self_eval", "")
            return [Evidence.fail(
                "self_eval",
                "交底书自评未产出" + (f"：{err}" if err else ""),
                source="self_eval",
            )]
        overall = getattr(report, "overall", 0)
        dims = {d.dimension: d.score for d in getattr(report, "dimensions", [])}
        verdict = getattr(report, "verdict", "")
        ev_str = [f"{dn}:{sc}" for dn, sc in dims.items()]
        return [Evidence.pass_(
            "self_eval",
            f"self_eval:{'dual' if dual_eval else 'mono'}:overall={overall}",
            "交底书自评（专利性三性+交底质量）：" +
            ", ".join(ev_str) + (f"。总评：{verdict}" if verdict else ""),
        )]
