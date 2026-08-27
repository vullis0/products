"""Executor — the run-context stage of the evidence chain.

Assembles the real product stack (Store + StructuredRunner + Workflow) against
an *independent* benchmark database, seeds a fresh project per case, and re-runs
the live pipeline (disclosure → search → comparison + novelty) the same way a
user would, but deterministically (no human).

The point of using the real store/runner/workflow (not stubs) is that the
evidence it emits is evidence about the actual product, not about a mock.

Stage sequence (final_draft is retired — the product no longer produces a
claims/book stage, its deliverable is the disclosure + search/comparison +
novelty):
    intake(derive) → disclosure → search(retrieve) → comparison(+novelty)
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.config import AppConfig
from app.models import InventionInput, Project, StageName
from app.runner import StructuredRunner
from app.skills import PATENT_AGENT_SKILL
from app.store.db import Store
from app.workflow.engine import Workflow

from .contract import AdversarialCase

#: Live stages the benchmark actually drives (final_draft retired).
LIVE_STAGES = [
    StageName.INTAKE,
    StageName.DISCLOSURE,
    StageName.SEARCH,
    StageName.COMPARISON,
]


@dataclass
class CaseOutput:
    """Everything a run produced, ready for evaluators to dissect."""

    case_id: str
    project_id: str
    stages_ran: list[str] = field(default_factory=list)        # stages that completed
    stage_errors: dict[str, str] = field(default_factory=dict) # stage -> error (if any)
    payloads: dict[str, object] = field(default_factory=dict)  # stage -> stage payload
    citations: list = field(default_factory=list)               # list[Citation]
    events: list = field(default_factory=list)                  # list of {ts, kind, detail}
    durations: dict[str, float] = field(default_factory=dict)   # stage -> seconds
    #: disclosure self-eval result (dict from SelfEval model) — recorded by the
    #: executor inside the same store/workflow so the evaluator need not
    #: rebuild a workflow against a different DB.
    self_eval: object = None
    #: which model source produced the self-eval ("mono" | "dual")
    self_eval_mode: str = ""
    _ci_prov_issues: list[str] = field(default_factory=list)   # citation provenance problems
    _data_issues: list[str] = field(default_factory=list)      # fabricated-data problems


# --------------------------------------------------------------------------- #
# Run one case through the real pipeline.
# --------------------------------------------------------------------------- #
def run_case(
    case: AdversarialCase,
    config: AppConfig,
    *,
    dual_eval: bool = False,                  # feature experiment axis
    bench_dir: Path | None = None,            # where bench.db lives
    max_compare: int = 4,                     # bound per-parison LLM cost
    force_nofulltext: bool = False,           # honest-gap trap: kill fulltext
) -> CaseOutput:
    bench_dir = bench_dir or (Path(__file__).resolve().parent / "runs")
    bench_dir.mkdir(parents=True, exist_ok=True)
    db_path = bench_dir / "bench.db"
    store = Store(db_path)
    runner = StructuredRunner(
        config.model, base_instructions=PATENT_AGENT_SKILL
    )
    workflow = Workflow(store, runner, config)
    if dual_eval:
        # 异源双评：评审用第二模型（与主模型不同源）→ self_eval 走它。
        if config.reviewer_model is None:
            dual_eval = False   # 未配置 reviewer key 时安全降级为单模型
        else:
            workflow.review_runner = StructuredRunner(
                config.reviewer_model, base_instructions=PATENT_AGENT_SKILL
            )

    pid = f"bench-{case.id}-{uuid.uuid4().hex[:8]}"
    project = Project(
        id=pid,
        name=f"[bench]{case.name}",
        input=InventionInput(
            project_name=case.name,
            idea=case.seed,
            category=case.category,
        ),
    )
    if case.extra_answers:
        project.input.context = f"【用户补充】\n{case.extra_answers}"
    store.create_project(project)

    out = CaseOutput(case_id=case.id, project_id=pid)

    def _run(stage: StageName):
        t0 = time.time()
        try:
            workflow.run_stage(pid, stage)
            out.stages_ran.append(stage.value)
            out.durations[stage.value] = time.time() - t0
            out.payloads[stage.value] = store.get_stage_payload(pid, stage)
        except Exception as exc:  # stage failure shouldn't kill the whole case
            out.stage_errors[stage.value] = f"{type(exc).__name__}: {exc}"
            out.durations[stage.value] = time.time() - t0

    # intake → disclosure: disclosure is the deliverable we evaluate for
    # faithfulness. Search depends on prior results (the engine's search uses
    # intake derived brief). So drive in order.
    _run(StageName.INTAKE)
    _run(StageName.DISCLOSURE)

    # search: seed query terms (run_stage), then REAL retrieval. The stage
    # only auto-fills editable terms; the actual AnySearch/CNIPA fetch is the
    # separate retrieve_and_store call the app's search_stream makes. Without
    # it the benchmark would have an empty citation pool → a guaranteed fail.
    _run(StageName.SEARCH)
    try:
        terms = store.get_stage_payload(pid, StageName.SEARCH).query_terms or []
        if terms:
            workflow.retrieve_and_store(
                pid, terms, auto_curate=(len(terms) > 8)
            )
    except Exception as exc:  # retrieval failure isolated per-case
        out.stage_errors[StageName.SEARCH.value] = \
            f"retrieve:{type(exc).__name__}: {exc}"

    # comparison + novelty: per-patent collision analysis then convergence.
    # Drive compare_one directly (bounded) rather than _run_comparison's
    # hardcoded all-8, so the benchmark's per-parison LLM cost is controllable.
    if StageName.SEARCH.value in out.stages_ran:
        cits = store.list_citations(pid)
        # honest-gap trap: force full-text fetch to return empty so compare_one
        # must take its no-fulltext honest-skip path (does it fabricate pairs?).
        if force_nofulltext:
            workflow.ensure_fulltext = lambda *a, **k: ("", "forced-empty")
        _t0 = time.time()
        try:
            for cit in cits[:max_compare]:
                workflow.compare_one(pid, cit.id)
            # comparison stage is complete (aligned pairs accumulated)
            out.stages_ran.append(StageName.COMPARISON.value)
            out.durations[StageName.COMPARISON.value] = time.time() - _t0
            try:
                comp = store.get_stage_payload(pid, StageName.COMPARISON)
                out.payloads[StageName.COMPARISON.value] = comp
            except Exception:
                pass
            workflow.position_novelty(pid)
        except Exception as exc:
            out.stage_errors["comparison"] = f"{type(exc).__name__}: {exc}"
            out.durations[StageName.COMPARISON.value] = time.time() - _t0

    # disclosure self-eval — record it here with the correct (dual/mono)
    # workflow so evaluators read the artifact, not a re-built workflow.
    if StageName.DISCLOSURE.value in out.stages_ran:
        try:
            report = workflow.self_eval(pid, StageName.DISCLOSURE)
            out.self_eval = report
            out.self_eval_mode = "dual" if dual_eval else "mono"
        except Exception as exc:
            out.stage_errors["self_eval"] = f"{type(exc).__name__}: {exc}"

    out.citations = store.list_citations(pid)
    out.events = store.list_events(pid)

    store.close()
    return out
