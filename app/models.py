"""
Data models for the patent drafting system (v2 rewrite).

Design principles baked into these models:

1. Single source of truth. Each stage's product IS one structured model.
   The AI generates it, the human edits the same fields, the downstream
   stage reads the same object. There is no separate ``content_markdown``
   side-channel — markdown/docx are render *views* of these models.

2. Provenance is a data contract. Every cited prior-art patent is a
   ``Citation`` with a stable id, publication number, url, HTML snapshot
   path and retrieval timestamp. Citations flow as structured objects from
   search all the way to the final draft, which references them by id via
   ``[[cite:<id>]]`` markers. The LLM may only reference existing citation
   ids; it never invents sources.

3. Humans are first-class. Every field is editable; AI conclusions carry a
   per-item ``decision`` so a reviewer can accept/reject without a rerun.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #
class StageName(str, Enum):
    """Ordered workflow stages."""

    INTAKE = "intake"
    DISCLOSURE = "disclosure"
    SEARCH = "search"
    COMPARISON = "comparison"
    FINAL_DRAFT = "final_draft"


STAGE_ORDER: list[StageName] = [
    StageName.INTAKE,
    StageName.DISCLOSURE,
    StageName.SEARCH,
    StageName.COMPARISON,
]


class ReviewStatus(str, Enum):
    """Review state for each stage."""

    NOT_STARTED = "not_started"
    READY_FOR_REVIEW = "ready_for_review"
    APPROVED = "approved"


class Decision(str, Enum):
    """Human decision on an AI-produced item (accept/reject without rerun)."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class AttachmentType(str, Enum):
    REPORT = "report"
    REFERENCE = "reference"
    IMAGE = "image"
    OTHER = "other"


# --------------------------------------------------------------------------- #
# Provenance — the Citation is the atomic, traceable source unit
# --------------------------------------------------------------------------- #
class Citation(BaseModel):
    """A single traceable prior-art source.

    Lives in its own table and is referenced everywhere else by ``id``.
    Carries everything needed to trace back to the original: the live url,
    a local HTML snapshot (survives link rot), and when it was retrieved.
    """

    id: str
    publication_number: str = ""
    title: str = ""
    url: str = ""
    pdf_url: str = ""                # official publication PDF (e.g. CN 中文原件)
    snapshot_path: str = ""          # local raw-HTML snapshot (link-rot proof)
    fulltext_path: str = ""          # optional extracted full-text file
    retrieved_at: str = ""           # ISO timestamp of retrieval
    abstract: str = ""
    key_excerpt: str = ""
    source: str = "cnipa"            # provenance channel
    # Human curation of the comparison set:
    added_by: str = "search"         # "search" | "manual"
    rank: int = 0                    # human-controlled ordering
    decision: Decision = Decision.PENDING


class Attachment(BaseModel):
    """User-provided file metadata."""

    name: str
    path: Optional[str] = None
    attachment_type: AttachmentType = AttachmentType.OTHER
    notes: str = ""


# --------------------------------------------------------------------------- #
# Stage 1 — Intake
# --------------------------------------------------------------------------- #
class InventionInput(BaseModel):
    """Raw project input accepted by the workflow."""

    project_name: str
    idea: str
    context: str = ""
    category: str = ""               # 技术分类/主题（供检索方向、对比维度、用词规范用）
    applicants: list[str] = Field(default_factory=list)
    inventors: list[str] = Field(default_factory=list)
    contact_name: str = ""
    contact_phone: str = ""
    attachments: list[Attachment] = Field(default_factory=list)


class ProjectBrief(BaseModel):
    """Normalized invention brief produced by the intake stage.

    This is the single source of truth for the invention. Human edits to
    these fields ARE what downstream stages read.
    """

    title_candidate: str = ""
    technical_field: str = ""
    background: str = ""
    problem_statement: str = ""
    existing_solutions: str = ""
    proposed_solution: str = ""
    innovation_points: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    implementation_notes: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Stage 2 — Disclosure
# --------------------------------------------------------------------------- #
class DisclosureDraft(BaseModel):
    """Template-aligned technical disclosure document."""

    title: str = ""
    applicants: list[str] = Field(default_factory=list)
    inventors: list[str] = Field(default_factory=list)
    contact_name: str = ""
    contact_phone: str = ""
    technical_field: str = ""
    background_overview: str = ""
    closest_prior_art: str = ""
    background_problems: str = ""
    core_innovation_points: list[str] = Field(default_factory=list)
    method_flow: list[str] = Field(default_factory=list)
    system_design: str = ""
    beneficial_effects: list[str] = Field(default_factory=list)
    implementation_details: str = ""
    experiment_plan: str = ""
    figure_descriptions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Stage 3 — Search (produces Citations; the comparison set is Citation ids)
# --------------------------------------------------------------------------- #
class RankedPick(BaseModel):
    """One AI-scored citation kept by the 智能筛选 relevance curation."""

    citation_id: str = ""
    score: int = 0                   # 0-100 relevance to the invention
    reason: str = ""                 # one-line why-relevant / collision point


class SearchResult(BaseModel):
    """Search stage product: the human-curated comparison set.

    The actual Citation objects live in the citations table; this holds the
    ordered set of ids the reviewer has kept, plus the terms used.
    """

    query_terms: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    retrieval_notes: list[str] = Field(default_factory=list)
    # AI relevance curation (智能筛选): why each kept citation is relevant.
    ranked: list[RankedPick] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Stage 4 — Comparison
# --------------------------------------------------------------------------- #
class AlignedPair(BaseModel):
    """One side-by-side highlight: my draft passage ↔ the prior-art passage.

    ``draft_quote`` and ``patent_quote`` MUST be verbatim excerpts (the front
    end string-matches them to highlight in place). ``dimension`` names the
    axis of similarity (技术手段/效果/结构/…).
    """

    dimension: str = ""
    draft_quote: str = ""
    patent_quote: str = ""
    similarity: str = "medium"   # high | medium | low
    note: str = ""               # why similar / risk
    accepted: bool = False       # reviewer confirmed THIS collision point (撞车点)


class PatentComparison(BaseModel):
    """Comparison between the draft and one cited patent.

    ``citation_id`` binds this comparison to a real, traceable source.
    ``aligned_pairs`` drives the side-by-side highlight view.
    ``decision`` lets a reviewer accept/reject this row without a rerun.
    """

    citation_id: str = ""
    aligned_pairs: list[AlignedPair] = Field(default_factory=list)
    dynamic_dimensions: list[str] = Field(default_factory=list)
    overlap_points: list[str] = Field(default_factory=list)
    differentiators: list[str] = Field(default_factory=list)
    drafting_adjustments: list[str] = Field(default_factory=list)
    risk_level: str = "medium"
    collision_terms: list[str] = Field(default_factory=list)
    avoidance_guidance: list[str] = Field(default_factory=list)
    decision: Decision = Decision.PENDING


class ComparisonReport(BaseModel):
    """Consolidated comparison artifact."""

    comparisons: list[PatentComparison] = Field(default_factory=list)
    overall_risk_summary: str = ""
    defendable_differentiators: list[str] = Field(default_factory=list)
    recommended_claim_focus: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    wording_risks: list[str] = Field(default_factory=list)
    # Consolidated novelty positioning across all cited prior art (the core
    # attorney artifact; drives the independent claim). Each point anchors to a
    # real distinguishing feature; citation_id (if set) must be a real id.
    novelty_points: list["NoveltyPoint"] = Field(default_factory=list)
    novelty_summary: str = ""


class NoveltyPoint(BaseModel):
    """One positioned novelty point: a distinguishing technical feature over the
    prior art, with its inventive-step argument and claim mapping."""

    feature: str = ""          # 区别技术特征（我方相对在先的具体不同）
    citation_id: str = ""      # 相对哪篇在先文献（须为真实 id；空=相对整体现有技术）
    why_novel: str = ""        # 为何新颖
    why_nonobvious: str = ""   # 为何非显而易见（创造性论证）
    maps_to_claim: str = ""    # 建议写入哪条权项 / 独权特征


class EvalDimension(BaseModel):
    dimension: str = ""
    score: int = 0             # 该维度实际得分（0..max）
    max: int = 0               # 该维度满分（权重）；各维度 max 相加为 100
    note: str = ""
    quote: str = ""            # 与该发现最相关的逐字原文片段，用于在四册中定位高亮
    fixes: list[str] = Field(default_factory=list)


class SelfEval(BaseModel):
    """AI 自评报告——对照既定 rubric 打分并列出具体改进点，供人审。"""

    stage: str = ""
    dimensions: list[EvalDimension] = Field(default_factory=list)
    overall: int = 0           # 各维度得分之和（满分 100）
    verdict: str = ""          # 一句话总评


class NoveltyResult(BaseModel):
    """LLM output for novelty positioning (folded into ComparisonReport)."""

    novelty_points: list[NoveltyPoint] = Field(default_factory=list)
    novelty_summary: str = ""


class EmphasisOption(BaseModel):
    """一种权利要求保护范围侧重（仅书式/强调重心之择，不新增技术事实）。"""

    label: str = ""        # 侧重名，如「偏方法/流程步骤」「偏装置/模块」
    focus: str = ""        # 这一侧重强调本稿里的哪些已有技术方案/保护点
    claim_hint: str = ""   # 若选它，独立权利要求可怎样做书式强化（不新增技术事实）


class ClaimEmphasisResult(BaseModel):
    """权利要求侧重建议（供审阅人选用；来自 §7.6 的建议交互）。"""

    options: list[EmphasisOption] = Field(default_factory=list)
    summary: str = ""      # 若全文仅一条清晰保护主线，忠实概括之


# --------------------------------------------------------------------------- #
# Stage 5 — Final draft (carries structured references + [[cite:id]] markers)
# --------------------------------------------------------------------------- #
class Claim(BaseModel):
    """A single claim — editable and refinable per-item."""

    number: int = 0
    text: str = ""
    is_independent: bool = False


class ClaimsRewrite(BaseModel):
    """按选定侧重书式强化后的权利要求书（仅重排/强调，不新增技术事实）。"""

    claims: list[Claim] = Field(default_factory=list)


class FinalPatentDraft(BaseModel):
    """Near-complete patent draft package.

    ``references`` is the structured list of Citation ids this draft relies
    on. Body prose uses ``[[cite:<id>]]`` markers; the renderer expands them
    into clickable publication-number links back to the source/snapshot.
    """

    title: str = ""
    technical_field: str = ""
    background_art: str = ""          # may contain [[cite:id]] markers
    invention_content: str = ""
    beneficial_effects: list[str] = Field(default_factory=list)
    figure_descriptions: list[str] = Field(default_factory=list)
    abstract_figure_index: int | None = None
    embodiments: str = ""
    claims: list[Claim] = Field(default_factory=list)
    abstract_text: str = ""
    references: list[str] = Field(default_factory=list)   # Citation ids
    avoidance_notes: list[str] = Field(default_factory=list)


class SemanticComplianceFinding(BaseModel):
    """One model-produced semantic finding, validated before local conversion."""

    code: str
    severity: Literal["must_fix", "suggestion", "confirmation"]
    field: str = ""
    list_index: int | None = None
    claim_number: int | None = None
    message: str
    evidence: str = ""
    fix_hint: str = ""


class SemanticComplianceResult(BaseModel):
    """Typed response envelope for the semantic final-draft review."""

    issues: list[SemanticComplianceFinding] = Field(default_factory=list)


class FigureItem(BaseModel):
    """One structure/flow diagram grounded in the claims, as mermaid source
    (rendered to editable SVG)."""

    title: str = ""       # 图题，如「系统结构示意图」「核心方法流程图」
    kind: str = ""        # structure | flow | module（仅作提示）
    mermaid: str = ""     # mermaid 源码：flowchart/graph，节点取自权利要求书部件


class FigureSpec(BaseModel):
    figures: list[FigureItem] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Stage envelope + project
# --------------------------------------------------------------------------- #
# Maps each stage to its payload model, for typed load/save in the store.
STAGE_PAYLOAD_MODEL: dict[StageName, type[BaseModel]] = {
    StageName.INTAKE: ProjectBrief,
    StageName.DISCLOSURE: DisclosureDraft,
    StageName.SEARCH: SearchResult,
    StageName.COMPARISON: ComparisonReport,
    StageName.FINAL_DRAFT: FinalPatentDraft,
}


class Annotation(BaseModel):
    """Lightweight reviewer annotation on a stage's document.

    Anchoring is deliberately lightweight (the quoted text + the field it came
    from), not character offsets — so it survives edits. On submit, all open
    annotations for a stage are compiled into one feedback block and applied
    via targeted refine.
    """

    id: str
    stage: StageName
    field: str = ""                  # which field the quote came from
    quote: str = ""                  # the selected text
    note: str = ""                   # reviewer's comment
    status: str = "open"             # "open" | "resolved"
    created_at: str = ""


class IngestAssessment(BaseModel):
    """Verdict on an uploaded disclosure: does it already cover stages 1-2?

    Produced by the ingest assessment LLM call. When ``ready`` is true the
    material is complete enough to skip straight to search; otherwise
    ``questions`` are the gaps to ask the user about (chat-style).
    """

    ready: bool = False
    project_name: str = ""
    questions: list[str] = Field(default_factory=list)


class ClarifyingQuestion(BaseModel):
    """A question the agent raises (on demand) to sharpen a stage's output.

    The user answers or dismisses each. Answered questions feed the next
    generation/refine of that stage, improving accuracy without the user
    having to specify everything up front.
    """

    id: str
    stage: StageName
    question: str = ""
    answer: str = ""
    dismissed: bool = False
    created_at: str = ""


class StageState(BaseModel):
    """One stage's status + human/AI edit bookkeeping.

    The payload itself is stored as a JSON blob keyed by stage; this holds
    the review status and provenance of the last edit (ai vs human).
    """

    stage: StageName
    status: ReviewStatus = ReviewStatus.NOT_STARTED
    updated_at: str = ""
    last_edited_by: str = "ai"       # "ai" | "human"
    feedback: str = ""               # reviewer feedback for targeted refine


class Project(BaseModel):
    """Top-level project record (listable/queryable via SQLite)."""

    id: str
    name: str
    created_at: str = ""
    updated_at: str = ""
    input: InventionInput
