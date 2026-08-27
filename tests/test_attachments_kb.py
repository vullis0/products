"""Tests for the app-layer features added around the knowledge base, search
curation, and comparison verbatim guard — all in `app/` (the live product),
which the older patent_workflow tests don't cover."""

import io
import tempfile
from pathlib import Path

import pytest

from app.ingest import extract_text, IngestError
from app.store.db import CitationRankConflictError, Store
from app.models import (
    Project, InventionInput, Citation, DisclosureDraft, StageName,
    PatentComparison, AlignedPair,
)
from app.workflow.engine import Workflow


# --------------------------------------------------------------------------- #
# ingest: format coverage
# --------------------------------------------------------------------------- #
def test_extract_md_txt():
    assert "步骤S3" in extract_text("n.md", "# 标题\n步骤S3：计算间隔。".encode())
    assert extract_text("a.txt", ("参数 Base_T=30秒。" * 4).encode())


def test_extract_xlsx():
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "参数"
    ws.append(["参数", "取值"]); ws.append(["Base_T", 30])
    buf = io.BytesIO(); wb.save(buf)
    out = extract_text("p.xlsx", buf.getvalue())
    assert "工作表：参数" in out and "Base_T" in out


def test_extract_rejects_legacy_and_unknown():
    for name in ("old.doc", "old.xls", "weird.png"):
        with pytest.raises(IngestError):
            extract_text(name, b"x" * 300)
    with pytest.raises(IngestError):
        extract_text("empty.md", b"")


# --------------------------------------------------------------------------- #
# store: attachment CRUD + FK cascade
# --------------------------------------------------------------------------- #
def _store() -> Store:
    d = tempfile.mkdtemp()
    return Store(str(Path(d) / "t.db"))


def _project(st: Store, pid="p1") -> str:
    st.create_project(Project(id=pid, name="T", input=InventionInput(project_name="T", idea="x")))
    return pid


def test_attachment_crud_and_cascade():
    st = _store(); pid = _project(st)
    a = st.add_attachment(pid, "note.md", "text/md", "原文 ORIG")
    assert a["char_count"] == len("原文 ORIG")
    assert [x["filename"] for x in st.list_attachments(pid)] == ["note.md"]
    # get + update overwrites text
    assert st.get_attachment(pid, a["id"])["text"] == "原文 ORIG"
    st.update_attachment_text(pid, a["id"], "改后 NEW")
    assert st.get_attachment(pid, a["id"])["text"] == "改后 NEW"
    # delete one
    st.add_attachment(pid, "b.md", "text/md", "二")
    st.delete_attachment(pid, a["id"])
    assert [x["filename"] for x in st.list_attachments(pid)] == ["b.md"]
    # delete project cascades attachments
    st.delete_project(pid)
    assert st.list_attachments(pid) == []


def test_attachment_text_prefix_iterator_reads_unicode_prefix_only():
    st = _store(); pid = _project(st)
    st.add_attachment(pid, "large.py", "text/plain", "甲乙丙丁戊己庚辛壬癸")

    assert list(st.iter_attachment_text_prefixes(pid, max_chars=4)) == [
        ("large.py", "甲乙丙丁")
    ]


def test_stage_save_and_successful_cas_are_audited_but_conflict_is_not():
    st = _store(); pid = _project(st)
    first = DisclosureDraft(title="第一版")
    st.save_stage_payload(pid, StageName.DISCLOSURE, first)
    second = first.model_copy(update={"title": "第二版"})

    assert st.save_stage_payload_if_current(
        pid, StageName.DISCLOSURE, first, second
    ) is True
    assert st.save_stage_payload_if_current(
        pid, StageName.DISCLOSURE, first, first
    ) is False

    saved = [event for event in st.list_events(pid) if event["kind"] == "stage_saved"]
    assert len(saved) == 2


# --------------------------------------------------------------------------- #
# engine: knowledge-base block (budget + stage scoping)
# --------------------------------------------------------------------------- #
def _engine(st: Store) -> Workflow:
    eng = Workflow.__new__(Workflow)
    eng.store = st
    return eng


def test_knowledge_block_budget_and_edit_reflection():
    st = _store(); pid = _project(st); eng = _engine(st)
    assert eng._knowledge_block(pid) == ""          # empty when no materials
    aid = st.add_attachment(pid, "m.md", "text/md", "唯一标识 XZ-9987")["id"]
    assert "XZ-9987" in eng._knowledge_block(pid)
    # editing overwrites and the KB reflects it (hot start uses new text)
    st.update_attachment_text(pid, aid, "改后不含旧标识")
    assert "XZ-9987" not in eng._knowledge_block(pid)
    # budget cap: a huge doc is truncated
    st.add_attachment(pid, "big.txt", "text/plain", "字" * 40000)
    assert len(eng._knowledge_block(pid)) < 13000


def test_knowledge_block_only_intake_disclosure():
    st = _store(); pid = _project(st); eng = _engine(st)
    st.add_attachment(pid, "m.md", "text/md", "资料内容 KBMARK")
    for stg in (StageName.INTAKE, StageName.DISCLOSURE):
        assert "KBMARK" in eng._extra_context(pid, stg)
    # final draft must NOT inject raw upload text (verbatim-copy risk)
    assert "KBMARK" not in eng._extra_context(pid, StageName.FINAL_DRAFT)


# --------------------------------------------------------------------------- #
# engine: verbatim guard (NFKC-normalized substring, demotes fabrication)
# --------------------------------------------------------------------------- #
class _FakeStore:
    def __init__(self): self.events = []
    def log_event(self, pid, kind, msg): self.events.append((kind, msg))


def test_verbatim_guard_keeps_faithful_demotes_fabricated():
    eng = Workflow.__new__(Workflow); eng.store = _FakeStore()
    draft_src = '{"method_flow":"根据实时网络往返时延RTT与业务活跃度A，按公式动态计算下一周期心跳间隔T。"}'
    patent_src = "在网络空闲时增大发送周期以降低设备功耗。"
    comp = PatentComparison(citation_id="c1")
    comp.aligned_pairs = [
        # faithful but full-width punctuation/letters → kept (NFKC folds)
        AlignedPair(dimension="手段", draft_quote="按公式动态计算下一周期心跳间隔Ｔ",
                    patent_quote="在网络空闲时增大发送周期以降低设备功耗"),
        # ellipsis-stitched → demoted
        AlignedPair(dimension="效果", draft_quote="根据实时网络往返时延RTT……心跳间隔T",
                    patent_quote="在网络空闲时增大发送周期以降低设备功耗"),
    ]
    eng._enforce_verbatim_pairs(comp, draft_src, patent_src, "p1")
    assert len(comp.aligned_pairs) == 1 and comp.aligned_pairs[0].dimension == "手段"
    assert len(comp.overlap_points) == 1  # the ellipsis pair demoted here
    assert eng.store.events and eng.store.events[0][0] == "verbatim_violation"


# --------------------------------------------------------------------------- #
# engine: rerank keeps the non-chosen as backup (rank >= 900), never deletes
# --------------------------------------------------------------------------- #
class _Pick:
    def __init__(self, index, score, reason): self.index, self.score, self.reason = index, score, reason


def test_rerank_keeps_backup():
    st = _store(); pid = _project(st)
    st.save_stage_payload(pid, StageName.DISCLOSURE,
                          DisclosureDraft(title="心跳保活方法", technical_field="物联网"))
    for i in range(12):
        st.upsert_citation(pid, Citation(id=f"c{i}", publication_number=f"CN{1000+i}",
                                         title=f"专利{i}", added_by="search", source="anysearch"))
    picks = [_Pick(i, 90 - j, f"理由{i}") for j, i in enumerate([3, 1, 5, 0, 7, 2, 9, 4])]

    class _Result:  # noqa
        pass
    _Result.picks = picks

    class _Runner:
        def run(self, **k): return _Result()

    eng = _engine(st); eng.runner = _Runner()
    ranked = eng.rerank_citations(pid, st.list_citations(pid))
    assert len(ranked) == 8
    cits = st.list_citations(pid)
    assert len(cits) == 12                        # nothing deleted
    picked = [c for c in cits if c.rank < 900]
    backup = [c for c in cits if c.rank >= 900]
    assert len(picked) == 8 and len(backup) == 4
    assert sorted(c.rank for c in picked) == list(range(8))
    # ordering puts the picked first → comparison's citations[:8] == picked
    assert [c.id for c in cits[:8]] == [c.id for c in picked]


def test_citation_rank_updates_are_atomic_and_check_expected_state():
    st = _store(); pid = _project(st)
    for cid, rank in (("a", 0), ("b", 1), ("c", 900)):
        st.upsert_citation(pid, Citation(id=cid, publication_number=cid, rank=rank))

    st.update_citation_ranks(pid, [
        {"id": "a", "rank": 0, "expected_rank": 0},
        {"id": "b", "rank": 900, "expected_rank": 1},
        {"id": "c", "rank": 1, "expected_rank": 900},
    ])
    assert {c.id: c.rank for c in st.list_citations(pid)} == {
        "a": 0, "b": 900, "c": 1,
    }

    with pytest.raises(CitationRankConflictError):
        st.update_citation_ranks(pid, [
            {"id": "a", "rank": 900, "expected_rank": 0},
            {"id": "c", "rank": 0, "expected_rank": 999},
        ])

    # The valid first update must also roll back when any expected rank is stale.
    assert {c.id: c.rank for c in st.list_citations(pid)} == {
        "a": 0, "b": 900, "c": 1,
    }


# --------------------------------------------------------------------------- #
# self-eval persistence: save / get / upsert / delete + project cascade
# --------------------------------------------------------------------------- #
def test_self_eval_persist_and_cascade():
    d = Path(tempfile.mkdtemp()) / "se.db"
    s = Store(d)
    s.create_project(Project(id="p1", name="x", input=InventionInput(project_name="x", idea="i")))
    assert s.get_self_eval("p1", "final_draft") is None
    s.save_self_eval("p1", "final_draft", '{"overall": 78, "dimensions": []}')
    got = s.get_self_eval("p1", "final_draft")
    assert got and got["overall"] == 78
    # upsert (same project+stage overwrites, not duplicates)
    s.save_self_eval("p1", "final_draft", '{"overall": 80, "dimensions": []}')
    assert s.get_self_eval("p1", "final_draft")["overall"] == 80
    # invalidation
    s.delete_self_eval("p1", "final_draft")
    assert s.get_self_eval("p1", "final_draft") is None
    # cascade: deleting the project clears any self_evals
    s.save_self_eval("p1", "final_draft", '{"overall": 60, "dimensions": []}')
    s.delete_project("p1")
    assert s.get_self_eval("p1", "final_draft") is None
