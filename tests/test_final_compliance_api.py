"""HTTP contract tests for final-draft compliance and formal exports."""

from __future__ import annotations

import io
import json
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import mermaid as MM
from app.api import create_app
from app.config import AppConfig
from app.final_compliance import draft_hash
from app.models import FinalPatentDraft, StageName
from app.runner import ModelConfig, StructuredRunner
from app.store.db import Store
from app.workflow.engine import Workflow


@pytest.fixture
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create an isolated HTTP app whose compliance paths cannot call a model."""

    def no_network_run(self, **kwargs):  # pragma: no cover - a failed guard calls it
        raise AssertionError("API compliance tests must not call an LLM or the network")

    def local_semantic_payload(self, project_id, draft, *args, **kwargs):
        return {"draft_hash": draft_hash(draft), "issues": []}

    def local_semantic_review(self, project_id, draft, *args, **kwargs):
        self.store.save_panel(
            project_id,
            "final_draft",
            "final_compliance_semantic",
            json.dumps(
                {"draft_hash": draft_hash(draft), "issues": []},
                ensure_ascii=False,
            ),
        )

    monkeypatch.setattr(StructuredRunner, "run", no_network_run)
    monkeypatch.setattr(
        Workflow,
        "_ensure_final_glossary",
        lambda self, project_id, disclosure: [],
    )
    monkeypatch.setattr(
        Workflow,
        "_semantic_review_payload",
        local_semantic_payload,
    )
    monkeypatch.setattr(Workflow, "_review_draft_semantics", local_semantic_review)

    config = AppConfig(
        project_root=tmp_path,
        db_path=tmp_path / "patent.db",
        artifacts_root=tmp_path / "artifacts",
        model=ModelConfig(api_key="test"),
        cnipa_enabled=False,
        anysearch_enabled=False,
        agentbrowser_enabled=False,
    )
    with TestClient(create_app(config)) as client:
        yield client, config


def valid_final_payload(**updates):
    payload = {
        "title": "一种隐私合规检测方法",
        "technical_field": "本申请涉及移动应用检测技术领域。",
        "background_art": "现有移动应用存在声明内容与实际行为不一致的问题。",
        "invention_content": "本申请提供一种检测方法，用于解决上述问题。",
        "beneficial_effects": ["提高不一致行为的可检测性。"],
        "figure_descriptions": [],
        "embodiments": "实施例1对检测步骤和输入输出进行说明。",
        "claims": [
            {
                "number": 1,
                "is_independent": True,
                "text": "一种隐私合规检测方法，其特征在于，包括步骤S1和步骤S2。",
            }
        ],
        "abstract_text": (
            "本发明公开一种隐私合规检测方法，涉及移动应用检测领域，"
            "用于识别声明内容与实际行为的不一致。"
        ),
        "references": [],
        "avoidance_notes": [],
        "abstract_figure_index": None,
    }
    payload.update(updates)
    return payload


def seed_project(client: TestClient, payload: dict | None = None) -> str:
    response = client.post(
        "/api/projects",
        json={
            "input": {
                "project_name": "合规测试",
                "idea": "测试隐私声明与实际行为的一致性",
            }
        },
    )
    assert response.status_code == 200, response.text
    project_id = response.json()["project_id"]
    saved = client.put(
        f"/api/projects/{project_id}/stages/final_draft",
        json=payload or valid_final_payload(),
    )
    assert saved.status_code == 200, saved.text
    return project_id


def test_manual_final_draft_saves_create_restorable_final_history(api_env):
    client, _ = api_env
    project_id = seed_project(client)
    changed = valid_final_payload(title="一种更新后的隐私合规检测方法")

    response = client.put(
        f"/api/projects/{project_id}/stages/final_draft",
        json=changed,
    )

    assert response.status_code == 200, response.text
    revisions = client.get(f"/api/projects/{project_id}/revisions").json()["revisions"]
    final_revisions = [revision for revision in revisions if revision["stage"] == "final_draft"]
    assert len(final_revisions) == 2
    assert final_revisions[0]["kind"] == "manual_edit"
    assert final_revisions[0]["has_snapshot"] is True
    preview = client.get(
        f"/api/projects/{project_id}/revisions/{final_revisions[0]['id']}"
    ).json()["preview"]
    assert "一种更新后的隐私合规检测方法" in preview


def test_generated_flow_figure_is_exposed_as_editable(api_env):
    client, config = api_env
    project_id = seed_project(client)
    figures = config.artifacts_root / project_id / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    (figures / "gen_flow.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>',
        encoding="utf-8",
    )
    make_filing_figure(figures / "uploaded.png")

    payload = client.get(f"/api/projects/{project_id}/figures").json()["figures"]

    assert next(figure for figure in payload if figure["name"] == "gen_flow.svg")["editable"] is True
    assert next(figure for figure in payload if figure["name"] == "uploaded.png")["editable"] is False


def make_filing_figure(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("L", (1200, 1800), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle((140, 180, 1060, 1620), outline=0, width=10)
    draw.line((240, 500, 960, 1300), fill=0, width=10)
    image.save(path)
    return path


def add_one_figure(config: AppConfig, project_id: str) -> Path:
    return make_filing_figure(
        config.artifacts_root / project_id / "figures" / "figure-1.png"
    )


def add_one_safe_svg(config: AppConfig, project_id: str) -> Path:
    path = config.artifacts_root / project_id / "figures" / "figure-1.svg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800" '
        'viewBox="0 0 1200 1800">'
        '<rect x="140" y="180" width="920" height="1440" fill="none" '
        'stroke="#000" stroke-width="10"/>'
        '</svg>',
        encoding="utf-8",
    )
    return path


def add_one_raster(
    config: AppConfig, project_id: str, extension: str
) -> Path:
    return make_filing_figure(
        config.artifacts_root
        / project_id
        / "figures"
        / f"figure-1.{extension}"
    )


def assert_report_contract(report: dict) -> None:
    assert {
        "profile_version",
        "draft_hash",
        "generated_at",
        "issues",
        "glossary",
        "blocking_count",
        "suggestion_count",
        "confirmation_count",
    } <= report.keys()
    assert isinstance(report["issues"], list)
    assert isinstance(report["blocking_count"], int)


def find_issue(report: dict, code: str) -> dict:
    return next(issue for issue in report["issues"] if issue["code"] == code)


def artifact_path(config: AppConfig, project_id: str, doc: str) -> Path:
    filenames = {
        "all": "专利申请文件.zip",
        "claims": "权利要求书.docx",
        "spec": "说明书.docx",
        "abstract": "说明书摘要.docx",
        "abstract_figure": "摘要附图.docx",
        "figures": "说明书附图.docx",
    }
    return config.artifacts_root / project_id / filenames[doc]


def artifact_tree_snapshot(root: Path) -> dict[str, bytes | None]:
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): None if path.is_dir() else path.read_bytes()
        for path in sorted(root.rglob("*"))
    }


def test_get_final_compliance_returns_the_report_directly(api_env):
    client, _ = api_env
    project_id = seed_project(client)

    response = client.get(f"/api/projects/{project_id}/final-compliance")

    assert response.status_code == 200
    assert_report_contract(response.json())
    assert "report" not in response.json()


def test_health_reports_svg_figure_rendering_capability(api_env):
    client, _ = api_env
    expected = MM.svg_render_available()

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["figure_render_available"] is expected


@pytest.mark.parametrize(
    "bad_terms",
    [None, 123, "检测模块", {"canonical": "检测模块"}],
)
def test_get_final_compliance_treats_non_list_glossary_terms_as_unavailable(
    api_env, bad_terms
):
    client, config = api_env
    project_id = seed_project(client)
    store = Store(str(config.db_path))
    try:
        store.save_panel(
            project_id,
            "final_draft",
            "final_compliance_glossary",
            json.dumps(
                {"status": "ready", "terms": bad_terms}, ensure_ascii=False
            ),
        )
    finally:
        store.close()

    response = client.get(f"/api/projects/{project_id}/final-compliance")

    assert response.status_code == 200, response.text
    report = response.json()
    assert report["glossary"] == []
    assert find_issue(report, "FD-GLOSSARY-001")["severity"] == "confirmation"


def test_review_final_compliance_invokes_semantic_review_and_returns_report(
    api_env, monkeypatch
):
    client, _ = api_env
    project_id = seed_project(client)
    semantic_review_stub = Workflow._review_draft_semantics
    reviewed_projects: list[str] = []

    def tracked_semantic_review(self, reviewed_project_id, draft, *args, **kwargs):
        reviewed_projects.append(reviewed_project_id)
        return semantic_review_stub(
            self, reviewed_project_id, draft, *args, **kwargs
        )

    monkeypatch.setattr(
        Workflow, "_review_draft_semantics", tracked_semantic_review
    )

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/review"
    )

    assert response.status_code == 200
    assert set(response.json()) == {"report"}
    assert_report_contract(response.json()["report"])
    assert reviewed_projects == [project_id]


def test_repair_final_compliance_changes_and_persists_a_repairable_draft(
    api_env, monkeypatch
):
    client, _ = api_env
    original_payload = valid_final_payload(abstract_text="字" * 301)
    repaired_payload = valid_final_payload(
        abstract_text="本发明公开一种隐私合规检测方法，用于识别声明与行为的不一致。"
    )
    repair_calls: list[dict] = []

    def deterministic_repair(self, **kwargs):
        repair_calls.append(kwargs)
        assert kwargs["response_model"] is FinalPatentDraft
        return FinalPatentDraft.model_validate(repaired_payload)

    monkeypatch.setattr(StructuredRunner, "run", deterministic_repair)
    project_id = seed_project(client, original_payload)
    before_report_response = client.get(
        f"/api/projects/{project_id}/final-compliance"
    )
    assert before_report_response.status_code == 200, before_report_response.text
    before_report = before_report_response.json()
    assert find_issue(before_report, "FD-ABSTRACT-001")["severity"] == "must_fix"

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/repair"
    )

    assert response.status_code == 200
    assert set(response.json()) == {"payload", "report"}
    result = response.json()
    assert len(repair_calls) == 1
    assert result["payload"] != original_payload
    assert result["payload"]["abstract_text"] == repaired_payload["abstract_text"]
    assert_report_contract(result["report"])
    assert all(
        issue["code"] != "FD-ABSTRACT-001"
        for issue in result["report"]["issues"]
    )

    persisted = client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    )
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()["payload"] == result["payload"]


def test_waive_uses_plural_issues_route_and_returns_the_report_directly(api_env):
    client, _ = api_env
    payload = valid_final_payload()
    payload["claims"][0]["text"] = "一种隐私合规检测方法，包括步骤S1和步骤S2。"
    project_id = seed_project(client, payload)
    report = client.get(
        f"/api/projects/{project_id}/final-compliance"
    ).json()
    issue = find_issue(report, "FD-CLAIM-002")
    assert issue["severity"] == "must_fix" and issue["can_waive"] is True

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": True, "reason": "代理师已核对该独立权利要求的写法"},
    )

    assert response.status_code == 200
    result = response.json()
    assert_report_contract(result)
    waived = next(item for item in result["issues"] if item["issue_key"] == issue["issue_key"])
    assert waived["waived"] is True
    assert waived["waiver_reason"] == "代理师已核对该独立权利要求的写法"
    assert "report" not in result


@pytest.mark.parametrize("reason", ["", "   "])
def test_waive_rejects_an_empty_reason_with_422(api_env, reason):
    client, _ = api_env
    payload = valid_final_payload()
    payload["claims"][0]["text"] = "一种隐私合规检测方法，包括步骤S1和步骤S2。"
    project_id = seed_project(client, payload)
    report_response = client.get(
        f"/api/projects/{project_id}/final-compliance"
    )
    assert report_response.status_code == 200, report_response.text
    issue = find_issue(report_response.json(), "FD-CLAIM-002")

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": True, "reason": reason},
    )

    assert response.status_code == 422


def test_waive_rejects_an_omitted_reason_as_a_missing_request_field(api_env):
    client, _ = api_env
    payload = valid_final_payload()
    payload["claims"][0]["text"] = "一种隐私合规检测方法，包括步骤S1和步骤S2。"
    project_id = seed_project(client, payload)
    report_response = client.get(
        f"/api/projects/{project_id}/final-compliance"
    )
    assert report_response.status_code == 200, report_response.text
    issue = find_issue(report_response.json(), "FD-CLAIM-002")

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": True},
    )

    assert response.status_code == 422
    assert any(
        error["type"] == "missing" and error["loc"][-1] == "reason"
        for error in response.json()["detail"]
    )


def test_waived_false_revokes_the_waiver_and_restores_the_blocker(api_env):
    client, _ = api_env
    payload = valid_final_payload()
    payload["claims"][0]["text"] = "一种隐私合规检测方法，包括步骤S1和步骤S2。"
    project_id = seed_project(client, payload)
    initial_report_response = client.get(
        f"/api/projects/{project_id}/final-compliance"
    )
    assert initial_report_response.status_code == 200, initial_report_response.text
    initial_report = initial_report_response.json()
    issue = find_issue(initial_report, "FD-CLAIM-002")
    assert initial_report["blocking_count"] == 1

    waived = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": True, "reason": "代理师确认保留当前写法"},
    )
    assert waived.status_code == 200, waived.text
    assert waived.json()["blocking_count"] == 0

    revoked = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": False, "reason": "撤销时不得保留该理由"},
    )

    assert revoked.status_code == 200, revoked.text
    restored = next(
        item
        for item in revoked.json()["issues"]
        if item["issue_key"] == issue["issue_key"]
    )
    assert restored["waived"] is False
    assert restored["waiver_reason"] == ""
    assert revoked.json()["blocking_count"] == 1

    persisted = client.get(
        f"/api/projects/{project_id}/final-compliance"
    ).json()
    persisted_issue = next(
        item
        for item in persisted["issues"]
        if item["issue_key"] == issue["issue_key"]
    )
    assert persisted_issue["waived"] is False
    assert persisted_issue["waiver_reason"] == ""
    assert persisted["blocking_count"] == 1


def test_waive_rejects_a_missing_issue_with_400(api_env):
    client, _ = api_env
    project_id = seed_project(client)

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/missing-key/waive",
        json={"waived": True, "reason": "人工核对"},
    )

    assert response.status_code == 400


def test_waive_rejects_a_non_waivable_issue_with_400(api_env):
    client, _ = api_env
    project_id = seed_project(
        client,
        valid_final_payload(abstract_text="字" * 301),
    )
    issue = find_issue(
        client.get(f"/api/projects/{project_id}/final-compliance").json(),
        "FD-ABSTRACT-001",
    )
    assert issue["can_waive"] is False

    response = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": True, "reason": "人工接受摘要超长"},
    )

    assert response.status_code == 400


def test_abstract_figure_selection_is_saved_and_can_be_cleared(api_env):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(figure_descriptions=["图1为隐私合规检测流程图。"]),
    )
    add_one_figure(config, project_id)

    selected = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": 1},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["abstract_figure_index"] == 1
    assert_report_contract(selected.json()["report"])
    assert client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]["abstract_figure_index"] == 1

    cleared = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["abstract_figure_index"] is None
    assert_report_contract(cleared.json()["report"])
    assert client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]["abstract_figure_index"] is None


@pytest.mark.parametrize("figure_index", [0, 2])
def test_abstract_figure_rejects_zero_and_out_of_range_indices(api_env, figure_index):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(figure_descriptions=["图1为隐私合规检测流程图。"]),
    )
    add_one_figure(config, project_id)

    response = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": figure_index},
    )

    assert response.status_code == 400
    assert client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]["abstract_figure_index"] is None


def test_abstract_figure_rejects_a_selection_when_the_project_has_no_figure(api_env):
    client, _ = api_env
    project_id = seed_project(client)

    response = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": 1},
    )

    assert response.status_code == 400


def test_abstract_figure_report_is_computed_before_the_candidate_is_saved(
    api_env, monkeypatch
):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(figure_descriptions=["图1为隐私合规检测流程图。"]),
    )
    add_one_figure(config, project_id)
    observations: list[tuple[int | None, int | None]] = []
    original_report_for_draft = Workflow._report_for_draft

    def track_candidate(self, reported_project_id, candidate, **kwargs):
        persisted = self.store.get_stage_payload(
            reported_project_id, StageName.FINAL_DRAFT
        )
        observations.append(
            (candidate.abstract_figure_index, persisted.abstract_figure_index)
        )
        return original_report_for_draft(
            self, reported_project_id, candidate, **kwargs
        )

    from app.models import StageName

    monkeypatch.setattr(Workflow, "_report_for_draft", track_candidate)

    response = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": 1},
    )

    assert response.status_code == 200, response.text
    assert observations == [(1, None)]
    persisted = client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]
    assert persisted["abstract_figure_index"] == 1


def test_abstract_figure_report_failure_leaves_the_stage_unchanged(
    api_env, monkeypatch
):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(figure_descriptions=["图1为隐私合规检测流程图。"]),
    )
    add_one_figure(config, project_id)
    before = client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]

    def report_failure(*args, **kwargs):
        raise RuntimeError("private report failure must not leak")

    monkeypatch.setattr(Workflow, "_report_for_draft", report_failure)

    response = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": 1},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "合规检查未完成，摘要附图未保存"
    assert "private report failure" not in response.text
    after = client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]
    assert after == before


def test_abstract_figure_preserves_an_http_exception_from_candidate_report(
    api_env, monkeypatch
):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(figure_descriptions=["图1为隐私合规检测流程图。"]),
    )
    add_one_figure(config, project_id)

    def rejected_report(*args, **kwargs):
        raise HTTPException(status_code=422, detail="候选终稿不能通过合规检查")

    monkeypatch.setattr(Workflow, "_report_for_draft", rejected_report)

    response = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": 1},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "候选终稿不能通过合规检查"


def test_abstract_figure_cas_conflict_does_not_overwrite_a_concurrent_human_save(
    api_env, monkeypatch
):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            embodiments="设置摘要附图前的实施方式。",
            figure_descriptions=["图1为隐私合规检测流程图。"],
        ),
    )
    add_one_figure(config, project_id)
    original_report = Workflow._report_for_draft

    def report_then_human_save(self, checked_project_id, candidate, *args, **kwargs):
        report = original_report(
            self, checked_project_id, candidate, *args, **kwargs
        )
        human = self.store.get_stage_payload(
            checked_project_id, StageName.FINAL_DRAFT
        ).model_copy(
            deep=True,
            update={"embodiments": "合规检查期间保存的人工实施方式。"},
        )
        self.store.save_stage_payload(
            checked_project_id,
            StageName.FINAL_DRAFT,
            human,
            edited_by="human",
        )
        return report

    monkeypatch.setattr(Workflow, "_report_for_draft", report_then_human_save)

    response = client.put(
        f"/api/projects/{project_id}/abstract-figure",
        json={"figure_index": 1},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "终稿在设置摘要附图期间已更新，请重新操作"
    persisted = client.get(
        f"/api/projects/{project_id}/stages/final_draft"
    ).json()["payload"]
    assert persisted["embodiments"] == "合规检查期间保存的人工实施方式。"
    assert persisted["abstract_figure_index"] is None


@pytest.mark.parametrize(
    "doc",
    ["all", "claims", "spec", "abstract", "abstract_figure", "figures"],
)
def test_every_formal_export_is_guarded_and_creates_no_artifact_when_blocked(
    api_env, doc, monkeypatch
):
    import app.api as api_module

    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(abstract_text="字" * 301),
    )
    project_artifacts = config.artifacts_root / project_id
    project_artifacts.mkdir(parents=True, exist_ok=True)
    target = artifact_path(config, project_id, doc)
    target.write_bytes(b"pre-existing formal artifact")
    scratch = project_artifacts / "temporary" / "keep.tmp"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_bytes(b"pre-existing temporary artifact")
    before = artifact_tree_snapshot(project_artifacts)
    render_calls: list[str] = []
    temporary_calls: list[str] = []
    original_zip_renderer = api_module.render_documents_zip
    original_book_renderer = api_module.render_document_docx

    def tracked_zip_renderer(*args, **kwargs):
        render_calls.append("render_documents_zip")
        return original_zip_renderer(*args, **kwargs)

    def tracked_book_renderer(*args, **kwargs):
        render_calls.append("render_document_docx")
        return original_book_renderer(*args, **kwargs)

    def forbidden_temporary_directory(*args, **kwargs):
        temporary_calls.append("temporary")
        raise AssertionError("blocked export must not allocate a temporary directory")

    monkeypatch.setattr(api_module, "render_documents_zip", tracked_zip_renderer)
    monkeypatch.setattr(api_module, "render_document_docx", tracked_book_renderer)
    monkeypatch.setattr(api_module.tempfile, "mkdtemp", forbidden_temporary_directory)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc={doc}"
    )

    assert render_calls == []
    assert temporary_calls == []
    assert artifact_tree_snapshot(project_artifacts) == before
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["message"] == "终稿仍有必改项，不能导出正式申请文件"
    assert detail["report"]["blocking_count"] >= 1
    assert find_issue(detail["report"], "FD-ABSTRACT-001")


def test_unknown_formal_document_kind_returns_400(api_env, monkeypatch):
    import app.api as api_module

    client, _ = api_env
    project_id = seed_project(client)
    temporary_calls: list[str] = []

    def forbidden_temporary_directory(*args, **kwargs):
        temporary_calls.append("temporary")
        raise AssertionError("unknown export must not allocate a temporary directory")

    monkeypatch.setattr(api_module.tempfile, "mkdtemp", forbidden_temporary_directory)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=not-a-document"
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "未知的文档类型"
    assert temporary_calls == []


def test_export_fails_closed_when_compliance_check_raises_unexpectedly(
    api_env, monkeypatch
):
    import app.api as api_module

    client, config = api_env
    project_id = seed_project(client)
    before = artifact_tree_snapshot(config.artifacts_root / project_id)
    render_calls: list[str] = []

    def compliance_failure(*args, **kwargs):
        raise RuntimeError("private compliance failure must not leak")

    def tracked_renderer(*args, **kwargs):
        render_calls.append("renderer")
        raise AssertionError("renderer must not run")

    monkeypatch.setattr(Workflow, "get_final_compliance", compliance_failure)
    monkeypatch.setattr(api_module, "render_documents_zip", tracked_renderer)
    monkeypatch.setattr(api_module, "render_document_docx", tracked_renderer)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "合规检查未完成，不能导出正式申请文件"
    assert "private compliance failure" not in response.text
    assert render_calls == []
    assert artifact_tree_snapshot(config.artifacts_root / project_id) == before


@pytest.mark.parametrize(
    ("doc", "expected_detail"),
    [
        ("abstract_figure", "没有真实附图，不能导出摘要附图"),
        ("figures", "没有真实附图，不能导出说明书附图"),
    ],
)
def test_figure_book_exports_fail_cleanly_when_there_are_no_figures(
    api_env, doc, expected_detail
):
    client, config = api_env
    project_id = seed_project(client)
    target = artifact_path(config, project_id, doc)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc={doc}"
    )

    assert response.status_code == 400
    assert response.json()["detail"] == expected_detail
    assert not target.exists()


def test_a_hard_figure_inspection_problem_blocks_formal_export(
    api_env, monkeypatch
):
    from app.figure_compliance import FigureProblem

    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_figure(config, project_id)
    monkeypatch.setattr(
        "app.workflow.engine.inspect_filing_figures",
        lambda paths: [FigureProblem("color", 1, "附图1包含彩色像素")],
    )

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 409
    report = response.json()["detail"]["report"]
    issue = find_issue(report, "FD-FIG-006")
    assert issue["severity"] == "must_fix"
    assert issue["can_waive"] is False
    assert not artifact_path(config, project_id, "all").exists()


def test_a_figure_confirmation_does_not_block_formal_export(
    api_env, monkeypatch
):
    from app.figure_compliance import FigureProblem

    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_figure(config, project_id)
    monkeypatch.setattr(
        "app.workflow.engine.inspect_filing_figures",
        lambda paths: [
            FigureProblem("style_confirmation", 1, "附图1样式需人工确认")
        ],
    )

    report = client.get(
        f"/api/projects/{project_id}/final-compliance"
    ).json()
    issue = find_issue(report, "FD-FIG-008")
    assert report["blocking_count"] == 0
    assert issue["severity"] == "confirmation"

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=claims"
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )


def test_a_waived_must_fix_no_longer_blocks_formal_export(api_env):
    client, _ = api_env
    payload = valid_final_payload()
    payload["claims"][0]["text"] = "一种隐私合规检测方法，包括步骤S1和步骤S2。"
    project_id = seed_project(client, payload)
    report = client.get(
        f"/api/projects/{project_id}/final-compliance"
    ).json()
    issue = find_issue(report, "FD-CLAIM-002")
    assert report["blocking_count"] == 1

    waived = client.post(
        f"/api/projects/{project_id}/final-compliance/issues/"
        f"{issue['issue_key']}/waive",
        json={"waived": True, "reason": "代理师确认保留当前撰写方式"},
    )
    assert waived.status_code == 200, waived.text
    assert waived.json()["blocking_count"] == 0

    exported = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/zip")


def test_concurrent_same_project_exports_are_isolated_and_cleaned_after_send(
    api_env, monkeypatch
):
    import app.api as api_module

    client, _ = api_env
    project_id = seed_project(client)
    first_written = threading.Event()
    second_written = threading.Event()
    call_lock = threading.Lock()
    rendered_paths: list[Path] = []
    call_count = 0

    def controlled_renderer(draft, citations, output, **kwargs):
        nonlocal call_count
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with call_lock:
            call_index = call_count
            call_count += 1
            rendered_paths.append(output)
        if call_index == 0:
            output.write_bytes(b"first-request-document")
            first_written.set()
            assert second_written.wait(timeout=5)
        else:
            assert first_written.wait(timeout=5)
            output.write_bytes(b"second-request-document")
            second_written.set()

    monkeypatch.setattr(api_module, "render_document_docx", controlled_renderer)

    def download():
        return client.get(
            f"/api/projects/{project_id}/export/final?doc=claims"
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: download(), range(2)))

    assert all(response.status_code == 200 for response in responses)
    assert {response.content for response in responses} == {
        b"first-request-document",
        b"second-request-document",
    }
    assert all(
        "filename*=" in response.headers["content-disposition"].lower()
        for response in responses
    )
    assert len(rendered_paths) == 2
    assert rendered_paths[0] != rendered_paths[1]
    assert all(not path.parent.exists() for path in rendered_paths)


def test_formal_zip_without_figures_downloads_the_exact_three_books(api_env):
    client, _ = api_env
    project_id = seed_project(client)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-权利要求书.docx",
            "03-说明书.docx",
        ]


def test_unsupported_figure_directory_files_do_not_create_a_logical_figure(
    api_env
):
    client, config = api_env
    project_id = seed_project(client)
    ignored = config.artifacts_root / project_id / "figures" / "notes.txt"
    ignored.parent.mkdir(parents=True, exist_ok=True)
    ignored.write_text("not a filing figure", encoding="utf-8")

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-权利要求书.docx",
            "03-说明书.docx",
        ]


def test_formal_zip_defaults_to_figure_one_when_selection_is_none(api_env):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=None,
        ),
    )
    figure_one = add_one_figure(config, project_id)

    report_response = client.get(
        f"/api/projects/{project_id}/final-compliance"
    )
    assert report_response.status_code == 200, report_response.text
    report = report_response.json()
    default_issue = find_issue(report, "FD-FIG-005")
    assert default_issue["severity"] == "confirmation"
    assert "默认图1" in default_issue["message"]
    assert report["blocking_count"] == 0

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-摘要附图.docx",
            "03-权利要求书.docx",
            "04-说明书.docx",
            "05-说明书附图.docx",
        ]
        abstract_figure_docx = archive.read("02-摘要附图.docx")

    with zipfile.ZipFile(io.BytesIO(abstract_figure_docx)) as document:
        media = [
            name for name in document.namelist() if name.startswith("word/media/")
        ]
        assert len(media) == 1
        assert document.read(media[0]) == figure_one.read_bytes()


def test_formal_zip_with_figures_downloads_the_exact_five_books(api_env):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_figure(config, project_id)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-摘要附图.docx",
            "03-权利要求书.docx",
            "04-说明书.docx",
            "05-说明书附图.docx",
        ]


@pytest.mark.parametrize("extension", ["bmp", "webp"])
def test_each_supported_raster_extension_keeps_the_five_book_package(
    api_env, extension
):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_raster(config, project_id, extension)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-摘要附图.docx",
            "03-权利要求书.docx",
            "04-说明书.docx",
            "05-说明书附图.docx",
        ]


def test_svg_only_figure_is_converted_after_guard_and_exports_five_books(
    api_env, monkeypatch
):
    import app.api as api_module
    from app import mermaid as mermaid_module

    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    svg = add_one_safe_svg(config, project_id)
    events: list[str] = []
    converted_bytes: list[bytes] = []
    converted_paths: list[Path] = []
    rendered_paths: list[Path] = []
    original_compliance = Workflow.get_final_compliance
    original_renderer = api_module.render_documents_zip

    def tracked_compliance(self, checked_project_id):
        events.append("guard")
        return original_compliance(self, checked_project_id)

    def reliable_converter(source_svg, output_png, **kwargs):
        events.append("convert")
        assert Path(source_svg) == svg
        assert Path(output_png).parent != svg.parent
        make_filing_figure(Path(output_png))
        converted_paths.append(Path(output_png))
        converted_bytes.append(Path(output_png).read_bytes())
        return True

    def tracked_renderer(draft, citations, output, **kwargs):
        rendered_paths.append(Path(output))
        assert converted_paths[0].parent.parent == Path(output).parent
        return original_renderer(draft, citations, output, **kwargs)

    monkeypatch.setattr(Workflow, "get_final_compliance", tracked_compliance)
    monkeypatch.setattr(mermaid_module, "render_svg_png", reliable_converter)
    monkeypatch.setattr(api_module, "render_documents_zip", tracked_renderer)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 200, response.text
    assert events == ["guard", "convert"]
    assert [path.name for path in svg.parent.iterdir()] == ["figure-1.svg"]
    assert len(converted_paths) == len(rendered_paths) == 1
    assert not converted_paths[0].parent.exists()
    assert not rendered_paths[0].parent.exists()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-摘要附图.docx",
            "03-权利要求书.docx",
            "04-说明书.docx",
            "05-说明书附图.docx",
        ]
        abstract_figure_docx = archive.read("02-摘要附图.docx")
        figures_docx = archive.read("05-说明书附图.docx")
    for docx_bytes in (abstract_figure_docx, figures_docx):
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as document:
            media = [
                name
                for name in document.namelist()
                if name.startswith("word/media/")
            ]
            assert len(media) == 1
            assert document.read(media[0]) == converted_bytes[0]


def test_blocking_guard_runs_before_svg_conversion_or_artifact_writes(
    api_env, monkeypatch
):
    from app import mermaid as mermaid_module

    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            abstract_text="字" * 301,
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_safe_svg(config, project_id)
    project_artifacts = config.artifacts_root / project_id
    before = artifact_tree_snapshot(project_artifacts)
    conversion_calls: list[str] = []

    def forbidden_converter(*args, **kwargs):
        conversion_calls.append("convert")
        return True

    monkeypatch.setattr(mermaid_module, "render_svg_png", forbidden_converter)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 409
    assert conversion_calls == []
    assert artifact_tree_snapshot(project_artifacts) == before


def test_svg_conversion_failure_returns_clear_400_without_rendering(
    api_env, monkeypatch
):
    import app.api as api_module
    from app import mermaid as mermaid_module

    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_safe_svg(config, project_id)
    render_calls: list[str] = []

    monkeypatch.setattr(mermaid_module, "render_svg_png", lambda *args, **kwargs: False)
    monkeypatch.setattr(
        api_module,
        "render_documents_zip",
        lambda *args, **kwargs: render_calls.append("render"),
    )

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc=all"
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "SVG附图转换失败，不能导出正式申请文件"
    assert render_calls == []
    assert not artifact_path(config, project_id, "all").exists()


@pytest.mark.parametrize(
    "doc",
    ["claims", "spec", "abstract", "abstract_figure", "figures"],
)
def test_each_supported_single_book_is_downloadable_when_compliant(api_env, doc):
    client, config = api_env
    project_id = seed_project(
        client,
        valid_final_payload(
            figure_descriptions=["图1为隐私合规检测流程图。"],
            abstract_figure_index=1,
        ),
    )
    add_one_figure(config, project_id)

    response = client.get(
        f"/api/projects/{project_id}/export/final?doc={doc}"
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert response.content.startswith(b"PK")
