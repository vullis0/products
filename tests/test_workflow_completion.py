from types import SimpleNamespace

from app.agent.tools import _comparison_summary
from app.models import Citation, ComparisonReport, PatentComparison
from app.workflow.engine import _complete_curation_selection


class _Store:
    def __init__(self, citations, report):
        self._citations = citations
        self._report = report

    def list_citations(self, _project_id):
        return self._citations

    def get_stage_payload(self, _project_id, _stage):
        return self._report


def _workflow(citations, comparisons):
    return SimpleNamespace(
        store=_Store(citations, ComparisonReport(comparisons=comparisons))
    )


def test_comparison_summary_stays_incomplete_until_every_selected_patent_finishes():
    citations = [
        Citation(id="cit-1", publication_number="CN1A", rank=0),
        Citation(id="cit-2", publication_number="CN2A", rank=1),
    ]
    workflow = _workflow(
        citations,
        [PatentComparison(citation_id="cit-1", overlap_points=["已完成比对"])],
    )

    summary = _comparison_summary(workflow, "project")

    assert summary["complete"] is False
    assert summary["expected_patents"] == 2
    assert summary["completed_patents"] == 1


def test_comparison_summary_rejects_unavailable_fulltext_as_completion():
    citations = [Citation(id="cit-1", publication_number="CN1A", rank=0)]
    workflow = _workflow(
        citations,
        [
            PatentComparison(
                citation_id="cit-1",
                overlap_points=["未能获取该在先专利全文，无法进行可靠比对。"],
            )
        ],
    )

    summary = _comparison_summary(workflow, "project")

    assert summary["complete"] is False
    assert summary["unavailable_patents"] == ["CN1A"]


def test_comparison_summary_completes_only_after_all_selected_patents_finish():
    citations = [
        Citation(id="cit-1", publication_number="CN1A", rank=0),
        Citation(id="cit-2", publication_number="CN2A", rank=1),
    ]
    workflow = _workflow(
        citations,
        [
            PatentComparison(citation_id="cit-1", overlap_points=["技术手段相近"]),
            PatentComparison(citation_id="cit-2", overlap_points=["技术效果相近"]),
        ],
    )

    summary = _comparison_summary(workflow, "project")

    assert summary["complete"] is True
    assert summary["completed_patents"] == 2


def test_curation_keeps_model_order_and_fills_remaining_verified_candidates():
    citations = [
        Citation(id="cit-1", publication_number="CN1A"),
        Citation(id="cit-2", publication_number="CN2A"),
        Citation(id="cit-3", publication_number="CN3A"),
    ]
    chosen = [(citations[1], 88, "模型首选")]

    completed = _complete_curation_selection(chosen, citations)

    assert [row[0].id for row in completed] == ["cit-2", "cit-1", "cit-3"]
    assert completed[0][1:] == (88, "模型首选")
    assert completed[1][2] == "已验证可定位全文，纳入完整对比集"
