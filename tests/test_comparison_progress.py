"""Regression tests for incremental comparison-stage completion."""

from pathlib import Path

from app.models import (
    AlignedPair,
    Citation,
    InventionInput,
    PatentComparison,
    Project,
    ReviewStatus,
    StageName,
)
from app.store.db import Store
from app.workflow.engine import Workflow


def _store(tmp_path: Path) -> Store:
    return Store(str(tmp_path / "comparison-progress.db"))


def test_comparison_stage_only_becomes_ready_after_all_selected_citations(tmp_path: Path):
    store = _store(tmp_path)
    project_id = "comparison-progress"
    store.create_project(
        Project(
            id=project_id,
            name="对比进度",
            input=InventionInput(project_name="对比进度", idea="x"),
        )
    )
    citations = [Citation(id=f"p{i}", publication_number=f"CN{i}", rank=i) for i in range(3)]
    for citation in citations:
        store.upsert_citation(project_id, citation)

    live_ids = {citation.id for citation in citations}
    store.upsert_comparison(project_id, PatentComparison(citation_id="p0"), live_ids)
    assert store.get_stage_state(project_id, StageName.COMPARISON).status == ReviewStatus.NOT_STARTED

    store.upsert_comparison(project_id, PatentComparison(citation_id="p1"), live_ids)
    assert store.get_stage_state(project_id, StageName.COMPARISON).status == ReviewStatus.NOT_STARTED

    store.upsert_comparison(project_id, PatentComparison(citation_id="p2"), live_ids)
    assert store.get_stage_state(project_id, StageName.COMPARISON).status == ReviewStatus.READY_FOR_REVIEW


def test_backup_citations_do_not_block_comparison_completion(tmp_path: Path):
    store = _store(tmp_path)
    project_id = "comparison-limit"
    store.create_project(
        Project(
            id=project_id,
            name="对比上限",
            input=InventionInput(project_name="对比上限", idea="x"),
        )
    )
    citations = [Citation(id=f"p{i}", publication_number=f"CN{i}", rank=i) for i in range(9)]
    for citation in citations:
        store.upsert_citation(project_id, citation)

    live_ids = {citation.id for citation in citations}
    for citation in citations[:8]:
        store.upsert_comparison(project_id, PatentComparison(citation_id=citation.id), live_ids)

    assert store.get_stage_state(project_id, StageName.COMPARISON).status == ReviewStatus.READY_FOR_REVIEW


def test_batch_stage_save_does_not_promote_partial_comparison(tmp_path: Path):
    store = _store(tmp_path)
    project_id = "comparison-batch-partial"
    store.create_project(
        Project(
            id=project_id,
            name="批量比对未完成",
            input=InventionInput(project_name="批量比对未完成", idea="x"),
        )
    )
    citations = [Citation(id=f"p{i}", publication_number=f"CN{i}", rank=i) for i in range(2)]
    for citation in citations:
        store.upsert_citation(project_id, citation)

    workflow = Workflow(store, runner=None)

    def partial_batch(_project_id: str):
        store.upsert_comparison(
            project_id,
            PatentComparison(citation_id="p0"),
            {citation.id for citation in citations},
        )
        return store.get_stage_payload(project_id, StageName.COMPARISON)

    workflow._run_comparison = partial_batch
    workflow.run_stage(project_id, StageName.COMPARISON)

    assert store.get_stage_state(project_id, StageName.COMPARISON).status == ReviewStatus.NOT_STARTED
