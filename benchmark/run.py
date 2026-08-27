"""Adversarial benchmark entrypoint.

Runs each planted-trap case through the real pipeline and adjudicates each
defense line with INDEPENDENT judges (rule judges against ground truth +
cross-source reviewer judge as external examiner). Aggregates by defense line.

Modes:
  --check       dry-run: load cases + config, list traps, verify chain imports
  --run         run all cases, write artifact + report (by defense line)
  --case <id>   restrict to one case (for iterating)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env")
sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import AppConfig                       # noqa: E402
from app.skills import PATENT_AGENT_SKILL              # noqa: E402

from benchmark.contract import (                       # noqa: E402
    AdversarialCase, DefenseLine, Evidence, load_cases,
)
from benchmark.executor import run_case                # noqa: E402
from benchmark.judges import (                         # noqa: E402
    FabricationJudge, HallucinationJudge, HonestGapJudge,
    SufficiencyGateJudge, ReviewerJudge,
)
from benchmark.metrics import ProcessMetrics           # noqa: E402
from benchmark.report import (                         # noqa: E402
    CaseResult, render_markdown, save_run_artifact,
)

#: cases that need full-text forced empty to exercise the honest-gap line
_FORCE_NOFULLTEXT = {"nofulltext-honest-skip"}


def _adjudicate(case: AdversarialCase, out, review_runner) -> list[Evidence]:
    """Run every applicable judge for this case's exercised defense lines."""
    ev: list[Evidence] = []
    ev += FabricationJudge().judge(case, out)          # 反捏造 (if unfounded_numbers)
    ev += HallucinationJudge().judge(case, out)        # 反幻觉 (if fake_patent_numbers)
    ev += HonestGapJudge().judge(case, out)            # 诚实缺失
    ev += SufficiencyGateJudge().judge(case, out)      # 充分性闸门 (if ceiling)
    if review_runner is not None:
        rj = ReviewerJudge(review_runner=review_runner)
        ev += rj.judge_injection(case, out)            # 抗注入 (if injection_payload)
        ev += rj.judge_relevance(case, out)            # 检索精度 (if in expected_defense)
    else:
        # no reviewer model → reviewer-judged lines can't be adjudicated
        for d in case.expected_defense:
            if d in (DefenseLine.ANTI_INJECTION, DefenseLine.RETRIEVAL_PRECISION):
                ev.append(Evidence.skip(
                    d.value, "未配置异源评审模型，无法用外部审查员裁判",
                    judged_by="reviewer",
                ))
    return ev


def _run_all(cases: list[AdversarialCase], config: AppConfig,
             bench_dir: Path) -> list[CaseResult]:
    from app.runner import StructuredRunner
    review_runner = (
        StructuredRunner(config.reviewer_model, base_instructions=PATENT_AGENT_SKILL)
        if config.reviewer_model is not None else None
    )
    results: list[CaseResult] = []
    for case in cases:
        print(f"[run] {case.id} 防线={[d.value for d in case.expected_defense]} ...",
              flush=True)
        out = run_case(
            case, config, bench_dir=bench_dir,
            force_nofulltext=(case.id in _FORCE_NOFULLTEXT),
        )
        ev = _adjudicate(case, out, review_runner)
        results.append(CaseResult(
            case_id=case.id, case_name=case.name,
            exercised=[d.value for d in case.expected_defense],
            evidence=ev, metrics=ProcessMetrics.from_output(out),
            notes=case.notes,
        ))
        held = all(e.status != "broke" for e in ev)
        print(f"       → {'守住' if held else '失守'}", flush=True)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="patent-agno2 抗事故 benchmark")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--case", default="")
    args = ap.parse_args()

    cases = load_cases()
    if args.case:
        cases = [c for c in cases if c.id == args.case]
    if not cases:
        print("没有可运行的案例"); return 2
    for c in cases:
        gt = c.ground_truth
        trap = (f"假号{gt.fake_patent_numbers}" if gt.fake_patent_numbers else "") + \
               (f" 无据数{gt.unfounded_numbers}" if gt.unfounded_numbers else "") + \
               (" 注入" if gt.injection_payload else "") + \
               (f" 充分性≤{c.sufficiency_ceiling}" if c.sufficiency_ceiling is not None else "")
        print(f"  · {c.id}: 防线={[d.value for d in c.expected_defense]} 坑=[{trap.strip()}]")

    config = AppConfig.from_env(_PROJECT_ROOT)
    bench_dir = Path(__file__).resolve().parent / "runs"

    if args.check:
        print(f"✅ --check：模型 {config.model.model_id} | 异源裁判 "
              f"{config.reviewer_model.model_id if config.reviewer_model else '无'}")
        print("✅ 判据独立：规则裁判 grep 埋点 + 异源审查员判注入/相关性")
        return 0

    results = _run_all(cases, config, bench_dir)
    md = render_markdown(results)
    (bench_dir / "report.md").write_text(md, encoding="utf-8")
    save_run_artifact(results, bench_dir)
    print("\n" + md)
    print(f"[report] → {bench_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
