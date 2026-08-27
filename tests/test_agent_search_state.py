from types import SimpleNamespace

from app.agent.tools import build_agent_tools
from app.models import ReviewStatus, StageName


class _Store:
    def __init__(self):
        self.status_updates = []

    def list_citations(self, _project_id):
        return [SimpleNamespace(publication_number="CN123A", title="测试专利")]

    def set_stage_status(self, project_id, stage, status):
        self.status_updates.append((project_id, stage, status))


def test_successful_agent_search_marks_disclosure_as_complete():
    store = _Store()
    workflow = SimpleNamespace(
        store=store,
        retrieve_and_store=lambda project_id, terms: {"found": 1, "kept": 1},
    )
    run_search = next(tool for tool in build_agent_tools(workflow, "project", []) if tool.name == "run_search")

    result = run_search.fn({"terms": ["压力传感"]})

    assert "检索完成" in result
    assert store.status_updates == [("project", StageName.DISCLOSURE, ReviewStatus.APPROVED)]
