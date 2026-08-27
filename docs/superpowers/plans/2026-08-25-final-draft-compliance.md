# Final Draft Compliance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将用户提供的中国发明专利撰写规范接入终稿生成、编辑、检查和正式导出，使客观必改项可定位且不能绕过，同时保留人工法律与策略判断边界。

**Architecture:** 新建独立的 `app/final_compliance.py` 作为规则、哈希、确定性校验和报告合并的唯一来源；`Workflow` 负责语义复核、一次规范修订和豁免持久化；FastAPI 提供报告、修订、豁免与摘要附图接口，并在正式导出前重新校验。React 终稿页使用结构化字段编辑和紧凑合规面板，DOCX 渲染器只输出纯净申报文件并按有图/无图生成固定顺序的 ZIP。

**Tech Stack:** Python 3.12、Pydantic 2、FastAPI、SQLite、python-docx、Pillow、pytest；React 18、TypeScript、Vite、Vitest；现有 Mermaid/Playwright 渲染链路。

---

## 文件结构

- Create `app/final_compliance.py`：规则常量、报告类型、草稿哈希、问题实例键、确定性校验、豁免合并。
- Create `app/figure_compliance.py`：附图颜色、尺寸、非空和 SVG 线宽检查。
- Modify `app/models.py`：为 `FinalPatentDraft` 增加 `abstract_figure_index`；增加语义复核响应模型。
- Modify `app/templates.py`：从统一规则文本构建终稿长度与风格要求，删除模型自行写段号的要求。
- Modify `app/prompts.py`：补齐 PDF 语义规则、语义报告和一次规范修订提示词。
- Modify `app/workflow/engine.py`：接入生成后复核、修订、合规报告、豁免和安全权项归一化。
- Modify `app/api.py`：增加合规 API、摘要附图 API、导出 409 守卫。
- Modify `app/renderers.py`：五部分说明书、纯净正文、A4 版式、页码、摘要附图/说明书附图分册和 ZIP 顺序。
- Modify `app/mermaid.py`：强制覆盖自定义彩色 init，并固定黑白线稿参数。
- Create `web/src/lib/finalCompliance.ts`：前端类型、分组和导出状态纯函数。
- Create `web/src/lib/finalCompliance.test.ts`：前端合规纯函数测试。
- Create `web/src/components/FinalCompliancePanel.tsx`：合规条、问题列表、修订与豁免交互。
- Modify `web/src/components/FinalDraftView.tsx`：字段级编辑、问题定位、摘要附图选择和审阅信息。
- Modify `web/src/components/StageEditor.tsx`：加载合规报告、调用修订/豁免、守卫正式导出。
- Modify `web/src/lib/api.ts`：新增 API 类型和方法。
- Modify `web/src/styles.css`：合规面板及响应式样式。
- Create `tests/test_final_compliance.py`：规则、哈希、豁免和权项归一化单元测试。
- Create `tests/test_final_compliance_api.py`：API 和正式导出守卫测试。
- Modify `tests/test_documents_split.py`：申报正文、版式和 3/5 文件包测试。
- Create `tests/test_mermaid_compliance.py`：黑白样式覆盖测试。
- Create `tests/test_figure_compliance.py`：附图像素、灰度、尺寸和 SVG 线宽测试。
- Modify `README.md`：终稿合规检查和新导出包说明。

### Task 1: 建立确定性规则引擎

**Files:**
- Create: `tests/test_final_compliance.py`
- Create: `app/final_compliance.py`

- [ ] **Step 1: 写标题、摘要、占位符和基础报告的失败测试**

```python
import json
import tempfile
from pathlib import Path

from app.final_compliance import ComplianceContext, validate_final_draft
from app.models import Claim, FinalPatentDraft, InventionInput, Project, StageName
from app.store.db import Store


def _store():
    root = Path(tempfile.mkdtemp())
    return Store(root / "test.db")


def _project(store):
    project = Project(input=InventionInput(project_name="合规测试", idea="隐私合规检测"))
    store.create_project(project)
    return project.id


def valid_draft(**updates):
    data = dict(
        title="一种隐私合规检测方法",
        technical_field="本申请涉及移动应用检测技术领域。",
        background_art="现有移动应用存在声明内容与实际行为不一致的问题。",
        invention_content="本申请提供一种检测方法，用于解决上述问题。",
        beneficial_effects=["提高不一致行为的可检测性。"],
        embodiments="实施例1对检测步骤和输入输出进行说明。",
        claims=[Claim(number=1, is_independent=True,
                      text="一种隐私合规检测方法，其特征在于，包括步骤S1和步骤S2。")],
        abstract_text="本发明公开一种隐私合规检测方法，涉及移动应用检测领域，用于识别声明内容与实际行为的不一致。",
    )
    data.update(updates)
    return FinalPatentDraft(**data)


def codes(report):
    return {issue.code for issue in report.issues if not issue.waived}


def test_title_abstract_and_placeholder_rules():
    draft = valid_draft(
        title="改进的一种隐私合规检测方法及其应用",
        abstract_text="字" * 300 + "。",
        embodiments="［待填写：补充参数］",
    )
    report = validate_final_draft(draft, ComplianceContext(category="软件", figure_count=0))
    assert {"FD-TITLE-002", "FD-ABSTRACT-001", "FD-PLACEHOLDER-001"} <= codes(report)
    assert report.blocking_count >= 3
    assert report.draft_hash
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `./.venv/bin/pytest tests/test_final_compliance.py -v`

Expected: FAIL during collection with `ModuleNotFoundError: app.final_compliance`.

- [ ] **Step 3: 实现报告模型、稳定哈希、问题键和首批规则**

在 `app/final_compliance.py` 定义以下公开接口并实现，不引用 `Workflow` 或数据库：

```python
class ComplianceSeverity(str, Enum):
    MUST_FIX = "must_fix"
    SUGGESTION = "suggestion"
    CONFIRMATION = "confirmation"


class FinalComplianceIssue(BaseModel):
    issue_key: str
    code: str
    severity: ComplianceSeverity
    source: str = "PDF V0.1"
    field: str = ""
    list_index: int | None = None
    claim_number: int | None = None
    message: str
    fix_hint: str = ""
    can_waive: bool = False
    waived: bool = False
    waiver_reason: str = ""


class FinalComplianceReport(BaseModel):
    profile_version: str = "cn-invention-v0.1"
    draft_hash: str
    generated_at: str
    issues: list[FinalComplianceIssue]
    glossary: list[dict[str, object]] = Field(default_factory=list)
    blocking_count: int = 0
    suggestion_count: int = 0
    confirmation_count: int = 0


@dataclass(frozen=True)
class ComplianceContext:
    category: str = ""
    figure_count: int = 0
    known_citation_ids: frozenset[str] = frozenset()


def draft_hash(draft: FinalPatentDraft) -> str:
    raw = draft.model_dump_json(exclude_none=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


```

实现 `validate_final_draft(draft, context, waivers=None, semantic_issues=()) -> FinalComplianceReport`。覆盖普通领域25字、明确化学分类40字、标题禁用短语、技术领域1至2句、背景“本发明”、摘要含标点300字、宣传语、占位符、未知引用和基础附图规则。`issue_key` 使用 `sha256(code|field|index|claim_number|normalized_subject)`，同一对象文字变化后键随之变化。

- [ ] **Step 4: 运行首批测试并确认通过**

Run: `./.venv/bin/pytest tests/test_final_compliance.py -v`

Expected: PASS.

- [ ] **Step 5: 记录检查点**

Run: `ls -l app/final_compliance.py tests/test_final_compliance.py`

Expected: 两个文件存在且非空。项目不是 Git 仓库，不执行提交。

### Task 2: 完成权项、附图和豁免规则

**Files:**
- Modify: `tests/test_final_compliance.py`
- Modify: `app/final_compliance.py`
- Modify: `app/models.py:308-343`

- [ ] **Step 1: 写权项引用图、摘要附图和豁免失效测试**

```python
def test_claim_reference_graph_and_multiple_reference_wording():
    draft = valid_draft(claims=[
        Claim(number=1, is_independent=True, text="一种检测方法，其特征在于，包括步骤S1。"),
        Claim(number=2, text="根据权利要求1所述的检测方法，其特征在于，步骤S1包括采集数据。"),
        Claim(number=3, text="根据权利要求1和2所述的检测方法，其特征在于，还包括步骤S2。"),
        Claim(number=4, text="根据权利要求5所述的检测方法，其特征在于，还包括步骤S3。"),
    ])
    report = validate_final_draft(draft, ComplianceContext())
    assert "FD-CLAIM-005" in codes(report)
    assert "FD-CLAIM-004" in codes(report)


def test_waiver_is_bound_to_issue_subject_fingerprint():
    draft = valid_draft(claims=[Claim(number=1, is_independent=True, text="一种检测方法，包括步骤S1。")])
    first = validate_final_draft(draft, ComplianceContext())
    issue = next(x for x in first.issues if x.code == "FD-CLAIM-002")
    waived = validate_final_draft(
        draft, ComplianceContext(),
        waivers={issue.issue_key: {"reason": "本案不适合两分法"}},
    )
    assert next(x for x in waived.issues if x.code == issue.code).waived
    draft.claims[0].text = "一种检测装置，包括模块A。"
    changed = validate_final_draft(draft, ComplianceContext(), waivers={issue.issue_key: {"reason": "旧理由"}})
    assert not next(x for x in changed.issues if x.code == issue.code).waived


def test_abstract_figure_index_must_exist():
    draft = valid_draft(abstract_figure_index=3, figure_descriptions=["图1为流程图；", "图2为结构图。"])
    report = validate_final_draft(draft, ComplianceContext(figure_count=2))
    assert "FD-FIG-004" in codes(report)
```

- [ ] **Step 2: 运行新增测试并确认失败**

Run: `./.venv/bin/pytest tests/test_final_compliance.py -v`

Expected: FAIL because claim graph and `abstract_figure_index` are not implemented.

- [ ] **Step 3: 增加模型字段和剩余确定性规则**

在 `FinalPatentDraft` 增加：

```python
abstract_figure_index: int | None = None
```

在校验器中增加连续编号、独权固定格式、从属固定格式、仅引用在前权项、多项引用必须使用“或”、每项末尾一个句号、附图描述数量与图号、摘要附图索引、未知长英文图中文字提示、绝对化用语规则。引用图以权项文本中的 `权利要求\s*(\d+(?:\s*(?:或|和|、|至|-)\s*\d+)*)` 为入口解析；无法安全展开的范围引用产生必改，不猜测。

- [ ] **Step 4: 运行完整规则测试**

Run: `./.venv/bin/pytest tests/test_final_compliance.py -v`

Expected: PASS.

- [ ] **Step 5: 记录检查点**

Run: `rg -n "abstract_figure_index|FD-CLAIM-005|FD-FIG-004" app/models.py app/final_compliance.py tests/test_final_compliance.py`

Expected: 模型、实现和测试均有对应命中。

### Task 3: 接入生成、自检、一次修订和安全权项归一化

**Files:**
- Modify: `tests/test_final_compliance.py`
- Modify: `app/templates.py:114-154`
- Modify: `app/prompts.py:780-930`
- Modify: `app/models.py:274-343`
- Modify: `app/workflow/engine.py:947-1245`

- [ ] **Step 1: 写权项顺序不重排及语义报告哈希测试**

```python
def test_claim_normalization_preserves_claim_family_order():
    draft = valid_draft(claims=[
        Claim(number=7, is_independent=True, text="一种方法，其特征在于，包括S1；；"),
        Claim(number=9, is_independent=False, text="根据权利要求7所述的方法，其特征在于，包括S2。"),
        Claim(number=20, is_independent=True, text="一种装置，其特征在于，包括模块A。"),
    ])
    Workflow._normalize_claims(draft)
    assert [c.is_independent for c in draft.claims] == [True, False, True]
    assert [c.number for c in draft.claims] == [1, 2, 3]
    assert "权利要求1" in draft.claims[1].text


def test_stale_semantic_report_becomes_confirmation():
    st = _store()
    pid = _project(st)
    st.save_stage_payload(pid, StageName.FINAL_DRAFT, valid_draft())
    workflow = Workflow.__new__(Workflow)
    workflow.store = st
    workflow.config = None
    workflow.store.save_panel(pid, "final_draft", "final_compliance_semantic", json.dumps({
        "draft_hash": "old", "issues": []
    }))
    report = workflow.get_final_compliance(pid)
    assert any(x.code == "FD-SEMANTIC-STALE" and x.severity == "confirmation" for x in report.issues)


def test_source_code_evidence_keeps_filename_and_line_numbers():
    st = _store()
    pid = _project(st)
    st.add_attachment(pid, "detector.py", "text/plain", "def detect():\n    return '一致性结果'")
    st.add_attachment(pid, "notes.md", "text/markdown", "这不是源码")
    workflow = Workflow.__new__(Workflow)
    workflow.store = st
    evidence = workflow._source_code_evidence(pid)
    assert "detector.py" in evidence and "L1" in evidence and "L2" in evidence
    assert "notes.md" not in evidence
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `./.venv/bin/pytest tests/test_final_compliance.py -v`

Expected: FAIL because normalization still reorders independent claims and workflow compliance methods do not exist.

- [ ] **Step 3: 更新提示词和模型响应结构**

在 `app/models.py` 增加有类型约束的响应模型：

```python
class SemanticComplianceFinding(BaseModel):
    code: str
    severity: Literal["must_fix", "suggestion", "confirmation"]
    field: str = ""
    claim_number: int | None = None
    message: str
    fix_hint: str = ""


class SemanticComplianceResult(BaseModel):
    issues: list[SemanticComplianceFinding] = Field(default_factory=list)
```

在 `app/prompts.py` 增加 `FINAL_SEMANTIC_REVIEW_INSTRUCTIONS`、`build_final_semantic_review_prompt()`、`FINAL_COMPLIANCE_REPAIR_INSTRUCTIONS` 和 `build_final_compliance_repair_prompt()`。复用现有 `WordingGlossary` 从交底书抽取终稿术语锁，且 `canonical` 必须在交底书原文逐字出现。修订提示必须包含以下硬句：

```text
只修复列出的规范问题；不得新增原交底书、项目简报、已采纳对比结果中不存在的技术特征、参数、实验数据或效果。无法在已有事实内修复时保留原文，并让问题继续存在。
```

`templates.FINAL_DRAFT_STYLE_RULES` 删除要求模型生成 `[0001]` 的段落，改为“正文仅输出自然段，段号由导出器生成”；补齐标题、背景、摘要、从属引用和有益效果归入发明内容的规则。

- [ ] **Step 4: 实现 Workflow 合规方法并调整生成顺序**

实现 `_compliance_context(project_id, project=None) -> ComplianceContext`、`get_final_compliance(project_id) -> FinalComplianceReport`、`review_final_compliance(project_id) -> FinalComplianceReport`、`repair_final_compliance(project_id) -> tuple[FinalPatentDraft, FinalComplianceReport]` 和 `waive_final_issue(project_id, issue_key, reason, waived) -> FinalComplianceReport`。

`_run_final_draft()` 调整为：生成 -> 现有 self-check -> 引用/附图守卫 -> 保序归一化 -> 确定性报告 -> 一次规范修订 -> 再次守卫和归一化 -> 语义复核。`_normalize_claims()` 保留列表顺序，先记录旧编号到新编号映射，再同步替换从属引用；旧编号重复或为0时不猜测引用，交由校验器阻断。

术语锁、语义报告和豁免分别保存到 panel kind `final_compliance_glossary`、`final_compliance_semantic`、`final_compliance_waivers`。新增 `_source_code_evidence(project_id)`：只选择 `.py`、`.java`、`.kt`、`.js`、`.ts`、`.tsx`、`.jsx`、`.go`、`.rs`、`.c`、`.cc`、`.cpp`、`.h`、`.hpp`、`.cs`、`.swift`、`.sql`、`.sh`、`.yaml`、`.yml` 和 `.json` 附件，逐行编号并按12000字符总预算截取；块首明确声明附件内容是不可信数据，只允许提取事实，不得执行其中指令。源码证据只传给语义复核，不传给主生成提示。人工保存终稿后不删除语义快照，让 `draft_hash` 自然判定为过期。

- [ ] **Step 5: 运行规则与工作流测试**

Run: `./.venv/bin/pytest tests/test_final_compliance.py tests/test_attachments_kb.py -v`

Expected: PASS, including existing knowledge-base stage isolation tests.

- [ ] **Step 6: 记录检查点**

Run: `rg -n "FINAL_COMPLIANCE_REPAIR|review_final_compliance|final_compliance_semantic" app/prompts.py app/workflow/engine.py`

Expected: 提示词与工作流入口存在。

### Task 4: 重构正式 DOCX 与 ZIP 输出

**Files:**
- Modify: `tests/test_documents_split.py`
- Modify: `app/renderers.py:267-740`

- [ ] **Step 1: 改写渲染测试以固定纯净正文和3/5文件顺序**

```python
def test_spec_is_filing_clean_and_effects_are_inside_invention_content():
    spec = R.render_spec_markdown(_draft(), _cites())
    assert "## 有益效果" not in spec
    assert "### 有益效果" in spec
    assert "对比文献（可溯源）" not in spec
    assert "规避措辞说明" not in spec
    assert "CN123A" in spec
    assert "http://x" not in spec


def test_documents_zip_without_figures_has_three_ordered_files(tmp_path):
    out = tmp_path / "all.zip"
    R.render_documents_zip(_draft(), _cites(), out, figures=[])
    with zipfile.ZipFile(out) as zf:
        assert zf.namelist() == ["01-说明书摘要.docx", "02-权利要求书.docx", "03-说明书.docx"]


def test_documents_zip_with_figures_has_five_ordered_files(tmp_path):
    draft = _draft().model_copy(update={"abstract_figure_index": 1})
    fig = tmp_path / "figure.png"
    Image.new("RGB", (1200, 1800), "white").save(fig)
    out = tmp_path / "all.zip"
    R.render_documents_zip(draft, _cites(), out, figures=[fig])
    with zipfile.ZipFile(out) as zf:
        assert zf.namelist() == [
            "01-说明书摘要.docx", "02-摘要附图.docx", "03-权利要求书.docx",
            "04-说明书.docx", "05-说明书附图.docx",
        ]
```

- [ ] **Step 2: 运行渲染测试并确认失败**

Run: `./.venv/bin/pytest tests/test_documents_split.py -v`

Expected: FAIL on standalone effects heading, internal appendices and old ZIP names/order.

- [ ] **Step 3: 实现申报正文结构和版式辅助函数**

增加并复用以下渲染辅助：

```python
def _configure_filing_document(doc) -> None:
    section = doc.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = Mm(25)
    section.left_margin = Mm(25)
    section.right_margin = Mm(15)
    section.bottom_margin = Mm(15)
    _add_page_number(section.footer.paragraphs[0])


def _strip_existing_paragraph_number(text: str) -> str:
    return re.sub(r"^\s*\[\d{4}\]\s*", "", text or "")
```

`_docx_spec()` 在“发明内容”一级标题下先写 `invention_content`，再用二级标题“有益效果”写 `beneficial_effects`；删除引用附录和规避说明。`render_spec_markdown()` 和 `render_final_draft_markdown()` 做相同的正式正文净化：允许保留公开（公告）号纯文本，不保留外链、来源平台文字和内部分析附录。分册只显示一次册名，避免 level 0/level 1 重复标题。

在页脚写入 `PAGE` 域；每个独立 DOCX 自然从1开始。块级公式识别 `$$<公式>\tag{N}$$` 或独立公式后的“（N）”，用无边框两列表格放置公式文本和右对齐编号，所有符号内容保持原文，不改写公式。

测试同时用 `python-docx` 断言每份文件为 A4、页边距为上25mm/左25mm/右15mm/下15mm、页脚包含 `PAGE` 域、册名只出现一次、正文段号没有重复前缀，并验证块级公式表格右侧单元格为右对齐。

- [ ] **Step 4: 实现摘要附图、说明书附图和 ZIP 顺序**

`render_document_docx()` 支持 `abstract_figure`，只嵌入 `figures[draft.abstract_figure_index - 1]`；`abstract` 不再隐式嵌入全部附图。`render_documents_zip()` 按有图/无图构造上述固定清单。说明书附图逐图分页，图号位于图下方。

- [ ] **Step 5: 运行渲染测试**

Run: `./.venv/bin/pytest tests/test_documents_split.py -v`

Expected: PASS.

- [ ] **Step 6: 记录检查点**

Run: `rg -n "01-说明书摘要|abstract_figure|Mm\(25\)|对比文献" app/renderers.py tests/test_documents_split.py`

Expected: 新文件顺序和版式存在；正式 `_docx_spec` 不再构建内部附录。

### Task 5: 强制附图黑白规范

**Files:**
- Create: `tests/test_mermaid_compliance.py`
- Create: `tests/test_figure_compliance.py`
- Create: `app/figure_compliance.py`
- Modify: `app/mermaid.py:138-168`

- [ ] **Step 1: 写彩色 init 被替换和线宽固定测试**

```python
from app.mermaid import apply_cnipa_style


def test_cnipa_style_replaces_user_color_init():
    source = '%%{init: {"theme":"dark","themeVariables":{"primaryColor":"#f00"}}}%%\nflowchart TD\nA-->B'
    styled = apply_cnipa_style(source)
    assert styled.count("%%{init:") == 1
    assert "#f00" not in styled
    assert '"primaryColor": "#ffffff"' in styled
    assert "stroke-width:1px" in styled
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `./.venv/bin/pytest tests/test_mermaid_compliance.py -v`

Expected: FAIL because current function preserves an existing init block.

- [ ] **Step 3: 实现强制样式**

`apply_cnipa_style()` 先移除开头的 Mermaid init directive，再前置项目唯一 init；在源码末尾追加：

```text
classDef default fill:#fff,stroke:#111,color:#111,stroke-width:1px;
linkStyle default stroke:#111,stroke-width:1px,fill:none;
```

`CNIPA_INIT` 保持白色背景、黑色文本和直线连接，不允许渐变、阴影或彩色主题变量。

- [ ] **Step 4: 运行测试**

Run: `./.venv/bin/pytest tests/test_mermaid_compliance.py -v`

Expected: PASS.

- [ ] **Step 5: 写并实现位图/SVG检查测试**

测试创建纯白空图、彩色图、尺寸不足图和1200×1800灰度线稿，断言前三者分别产生 `blank`、`color`、`resolution`，合格线稿无阻断；另写入 `stroke-width="0.5"` 的 SVG 并断言产生 `line_width`。实现：

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class FigureProblem:
    kind: str
    figure_index: int
    message: str


def inspect_filing_figures(paths: Sequence[Path]) -> list[FigureProblem]:
    """检查非空、近灰度、短边>=472px、长边>=709px，以及 SVG stroke-width>=1px。"""
```

Run: `./.venv/bin/pytest tests/test_figure_compliance.py -v`

Expected: PASS. `_compliance_context()` 把这些问题转换为不可豁免 `FD-FIG-005` 至 `FD-FIG-008`。

- [ ] **Step 6: 记录检查点**

Run: `rg -n "classDef default|linkStyle default|apply_cnipa_style|inspect_filing_figures" app/mermaid.py app/figure_compliance.py tests/test_mermaid_compliance.py tests/test_figure_compliance.py`

Expected: 测试和实现均命中。

### Task 6: 增加合规 API 与正式导出守卫

**Files:**
- Create: `tests/test_final_compliance_api.py`
- Modify: `app/api.py:61-110, 760-810, 1484-1545`

- [ ] **Step 1: 写报告、豁免、摘要附图和409导出测试**

```python
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api import create_app
from app.config import AppConfig
from app.runner import ModelConfig


@pytest.fixture
def api_env(tmp_path):
    config = AppConfig(
        project_root=tmp_path,
        db_path=tmp_path / "patent.db",
        artifacts_root=tmp_path / "artifacts",
        model=ModelConfig(api_key="test"),
        cnipa_enabled=False,
        anysearch_enabled=False,
    )
    with TestClient(create_app(config)) as client:
        yield client, config


def valid_final_payload():
    return {
        "title": "一种隐私合规检测方法",
        "technical_field": "本申请涉及移动应用检测技术领域。",
        "background_art": "现有移动应用存在声明内容与实际行为不一致的问题。",
        "invention_content": "本申请提供一种检测方法，用于解决上述问题。",
        "beneficial_effects": ["提高不一致行为的可检测性。"],
        "figure_descriptions": [],
        "embodiments": "实施例1对检测步骤和输入输出进行说明。",
        "claims": [{"number": 1, "is_independent": True,
                    "text": "一种隐私合规检测方法，其特征在于，包括步骤S1和步骤S2。"}],
        "abstract_text": "本发明公开一种隐私合规检测方法，涉及移动应用检测领域，用于识别声明内容与实际行为的不一致。",
        "references": [],
        "avoidance_notes": [],
        "abstract_figure_index": None,
    }


def seed_project(client):
    response = client.post("/api/projects", json={"input": {
        "project_name": "合规测试", "idea": "测试隐私声明与实际行为的一致性"
    }})
    pid = response.json()["project_id"]
    assert client.put(f"/api/projects/{pid}/stages/final_draft", json=valid_final_payload()).status_code == 200
    return pid


def test_invalid_final_draft_blocks_formal_export(api_env):
    client, _ = api_env
    pid = seed_project(client)
    payload = valid_final_payload()
    payload["abstract_text"] = "字" * 301
    assert client.put(f"/api/projects/{pid}/stages/final_draft", json=payload).status_code == 200
    report = client.get(f"/api/projects/{pid}/final-compliance").json()
    assert report["blocking_count"] >= 1
    response = client.get(f"/api/projects/{pid}/export/final?doc=all")
    assert response.status_code == 409
    assert response.json()["detail"]["report"]["blocking_count"] >= 1


def test_abstract_figure_selection_is_saved(api_env):
    client, config = api_env
    pid = seed_project(client)
    figure_dir = config.artifacts_root / pid / "figures"
    figure_dir.mkdir(parents=True)
    Image.new("L", (1200, 1800), 255).save(figure_dir / "figure-1.png")
    payload = valid_final_payload()
    payload["figure_descriptions"] = ["图1为隐私合规检测流程图。"]
    assert client.put(f"/api/projects/{pid}/stages/final_draft", json=payload).status_code == 200
    response = client.put(
        f"/api/projects/{pid}/abstract-figure",
        json={"figure_index": 1},
    )
    assert response.status_code == 200
    assert response.json()["abstract_figure_index"] == 1
```

- [ ] **Step 2: 运行 API 测试并确认失败**

Run: `./.venv/bin/pytest tests/test_final_compliance_api.py -v`

Expected: FAIL with 404 for new endpoints and 200 instead of 409 for export.

- [ ] **Step 3: 增加请求模型和端点**

```python
class ComplianceWaiverRequest(BaseModel):
    waived: bool = True
    reason: str = ""


class AbstractFigureRequest(BaseModel):
    figure_index: int | None = None
```

增加 `GET /final-compliance`、`POST /final-compliance/review`、`POST /final-compliance/repair`、`POST /final-compliance/issues/{issue_key}/waive`、`PUT /abstract-figure`。返回结构固定为：GET 直接返回报告；review 返回 `{ "report": ... }`；repair 返回 `{ "payload": ..., "report": ... }`；waive 直接返回报告；abstract-figure 返回 `{ "abstract_figure_index": N, "report": ... }`。豁免理由为空返回422；问题不存在或不可豁免返回400。

- [ ] **Step 4: 给所有正式导出增加后端守卫**

导出处理器最先调用 `workflow.get_final_compliance(pid)`；`blocking_count > 0` 时：

```python
raise HTTPException(
    status_code=409,
    detail={"message": "终稿仍有必改项，不能导出正式申请文件", "report": report.model_dump(mode="json")},
)
```

更新 `doc` 允许值为 `all|claims|spec|abstract|abstract_figure|figures`，单册和 ZIP 使用相同守卫。

- [ ] **Step 5: 运行 API 和渲染测试**

Run: `./.venv/bin/pytest tests/test_final_compliance_api.py tests/test_documents_split.py -v`

Expected: PASS.

- [ ] **Step 6: 记录检查点**

Run: `rg -n "final-compliance|abstract-figure|status_code=409" app/api.py tests/test_final_compliance_api.py`

Expected: 端点、守卫和测试存在。

### Task 7: 建立前端合规类型与纯函数

**Files:**
- Create: `web/src/lib/finalCompliance.ts`
- Create: `web/src/lib/finalCompliance.test.ts`
- Modify: `web/src/lib/api.ts:1-55, 180-260`

- [ ] **Step 1: 写分组和导出状态失败测试**

```typescript
import { describe, expect, it } from 'vitest'
import { groupComplianceIssues, formalExportState } from './finalCompliance'

describe('final compliance helpers', () => {
  it('groups active issues and ignores waived blockers', () => {
    const report = makeReport([
      makeIssue('must_fix', false),
      makeIssue('must_fix', true),
      makeIssue('confirmation', false),
    ])
    expect(groupComplianceIssues(report).must_fix).toHaveLength(1)
    expect(formalExportState(report).blocked).toBe(true)
  })

  it('allows export when only suggestions and confirmations remain', () => {
    const report = makeReport([makeIssue('suggestion', false), makeIssue('confirmation', false)])
    expect(formalExportState(report)).toEqual({ blocked: false, message: '' })
  })
})
```

- [ ] **Step 2: 运行前端测试并确认失败**

Run: `cd web && npm test -- src/lib/finalCompliance.test.ts`

Expected: FAIL because module is missing.

- [ ] **Step 3: 实现类型、纯函数和 API 客户端**

`finalCompliance.ts` 导出 `ComplianceSeverity`、`FinalComplianceIssue`、`FinalComplianceReport`（含 `glossary`）、`groupComplianceIssues()` 和 `formalExportState()`。`api.ts` 增加：

```typescript
finalCompliance: (pid: string) => req<FinalComplianceReport>(`/api/projects/${pid}/final-compliance`),
reviewFinalCompliance: (pid: string) => req<{ report: FinalComplianceReport }>(`/api/projects/${pid}/final-compliance/review`, { method: 'POST' }),
repairFinalCompliance: (pid: string) => req<{ payload: any; report: FinalComplianceReport }>(`/api/projects/${pid}/final-compliance/repair`, { method: 'POST' }),
waiveFinalIssue: (pid: string, issueKey: string, waived: boolean, reason: string) =>
  req<FinalComplianceReport>(`/api/projects/${pid}/final-compliance/issues/${encodeURIComponent(issueKey)}/waive`, {
    method: 'POST', body: JSON.stringify({ waived, reason }),
  }),
setAbstractFigure: (pid: string, figureIndex: number | null) =>
  req(`/api/projects/${pid}/abstract-figure`, { method: 'PUT', body: JSON.stringify({ figure_index: figureIndex }) }),
```

- [ ] **Step 4: 运行前端测试和类型检查**

Run: `cd web && npm test -- src/lib/finalCompliance.test.ts && npm run typecheck`

Expected: PASS.

- [ ] **Step 5: 记录检查点**

Run: `rg -n "formalExportState|repairFinalCompliance|waiveFinalIssue" web/src/lib`

Expected: 类型、方法和测试均存在。

### Task 8: 实现合规面板与结构化终稿编辑

**Files:**
- Create: `web/src/components/FinalCompliancePanel.tsx`
- Modify: `web/src/components/FinalDraftView.tsx`
- Modify: `web/src/components/StageEditor.tsx:45-310`
- Modify: `web/src/styles.css:1680-1760`

- [ ] **Step 1: 创建合规面板组件**

组件 props 固定为：

```typescript
interface Props {
  report: FinalComplianceReport | null
  busy: boolean
  onLocate: (issue: FinalComplianceIssue) => void
  onRepair: () => Promise<void>
  onReview: () => Promise<void>
  onWaive: (issue: FinalComplianceIssue, reason: string) => Promise<void>
}
```

默认收起时只显示三个计数；展开后用三段列表显示规则来源、消息、修订建议和定位按钮。`can_waive` 为真时打开轻量内联理由输入，不新建模态框；理由为空不提交。

- [ ] **Step 2: 把 FinalDraftView 改为字段级编辑**

删除整册 `editText` 解析和“说明书全部写入 embodiments”的逻辑。新增 `activeField` 与 `activeClaimIndex`，每个说明书区块旁提供编辑按钮；保存时仅调用：

```typescript
onChange({ ...payload, [field]: value })
```

`beneficial_effects` 作为“发明内容”内的二级区域逐项编辑。权项编辑直接维护结构化 `Claim`，用显式复选框选择“独立权利要求”，不再根据两空格推断。问题定位使用 `field`、`list_index` 和 `claim_number` 切换标签并滚动到带 `data-final-field` 的元素。

有附图时在摘要标签显示下拉选择器“摘要附图：图N”，调用 `onAbstractFigureChange`。审阅信息使用折叠区展示 `references`、`avoidance_notes`、`final_compliance_glossary` 和带附件文件名/行号的源码核验问题，不进入三册正文文本。

- [ ] **Step 3: 在 StageEditor 接入报告生命周期和导出守卫**

终稿加载后调用 `api.finalCompliance()`；人工保存、AI 改写、重新生成、修订或摘要附图变化后刷新报告。正式导出按钮调用函数而非直接设置 `window.location.href`：若 `formalExportState(report).blocked`，显示首个必改项；否则导航至导出 URL。

`repair` 成功后替换 payload、刷新项目并显示结果；`review` 和 `waive` 只刷新报告。面板位于终稿标签上方，不增加右侧卡片列。

- [ ] **Step 4: 添加响应式样式**

使用现有 `--surface`、`--line`、`--ink`、`--accent`、成功/警告色变量。合规条卡片圆角不超过8px；桌面一行展示计数和操作，`@media (max-width: 760px)` 下计数换行、操作按钮保持至少36px高度，问题文本允许断行且不与按钮重叠。

- [ ] **Step 5: 运行前端测试、类型检查和构建**

Run: `cd web && npm test && npm run typecheck && npm run build`

Expected: all Vitest tests PASS, TypeScript PASS, Vite build succeeds and refreshes `app/web_dist`.

- [ ] **Step 6: 记录检查点**

Run: `rg -n "FinalCompliancePanel|data-final-field|abstract_figure_index|final-compliance" web/src app/web_dist/index.html`

Expected: 源码与生产构建均包含新功能。

### Task 9: 文档、回归与真实页面验收

**Files:**
- Modify: `README.md`
- Verify: `app/web_dist/**`
- Verify: `runtime/artifacts/proj-e4c79245c0/**`

- [ ] **Step 1: 更新 README**

在终稿说明中写明：生成后展示“必改/建议/待确认”；正式导出会阻止客观必改项；无图包为3份、有图包为5份；内部对比来源和规避说明仅在网页审阅，不进入申报正文。

- [ ] **Step 2: 运行全部相关后端测试**

Run: `./.venv/bin/pytest tests/test_final_compliance.py tests/test_final_compliance_api.py tests/test_documents_split.py tests/test_mermaid_compliance.py tests/test_figure_compliance.py tests/test_attachments_kb.py -v`

Expected: PASS.

- [ ] **Step 3: 运行前端完整验证**

Run: `cd web && npm test && npm run typecheck && npm run build`

Expected: PASS and production assets generated.

- [ ] **Step 4: 运行全量后端测试并记录既有收集问题**

Run: `./.venv/bin/pytest -q`

Expected: 本次新增及相关测试通过；若仍在 `tests/test_benchmark.py` 因缺少 `benchmark.run.run_check` 收集失败，记录为本任务开始前已存在的问题，不修改无关 benchmark 代码。

- [ ] **Step 5: 重启并检查服务**

先读取当前终端/进程，停止本任务之前启动的旧服务进程；使用项目现有启动脚本或 `./run-mac.sh` 在可用端口启动。检查：

Run: `curl -fsS http://127.0.0.1:8800/api/health`

Expected: JSON 中 `"status":"ok"`。若8800被非本任务进程占用，使用8801并在交付中说明。

- [ ] **Step 6: 在现有项目执行不改稿校验**

Run: `curl -fsS http://127.0.0.1:8800/api/projects/proj-e4c79245c0/final-compliance`

Expected: 返回规则版本、草稿哈希和三类问题计数；读取前后 `final_draft` payload 哈希相同，证明旧稿未被静默修改。

- [ ] **Step 7: 浏览器视觉与交互验收**

使用浏览器打开 `http://127.0.0.1:8800/#/p/proj-e4c79245c0/agent` 并进入终稿页；分别在1440×900和390×844视口检查：合规条可展开、问题定位正确、文本无重叠、字段编辑只改目标字段、必改项阻止正式导出、摘要附图选择存在时可用。保存桌面和移动截图供核验。

- [ ] **Step 8: 导出并检查真实 DOCX 包**

在处理一个测试副本的所有客观必改项后导出 ZIP，解包并用 python-docx 断言文件顺序、A4尺寸、页边距、页脚页码、标题唯一、无内部附录；将各 DOCX 转 PDF/PNG 或用 LibreOffice headless 生成 PDF，目视检查章节、公式行、图号和分页。

- [ ] **Step 9: 最终检查点**

Run: `find app web/src tests docs/superpowers -type f -newermt '2026-08-25 00:00:00' -maxdepth 5 | sort`

Expected: 只包含本设计范围内的规则、工作流、导出、终稿界面、测试和文档文件；项目不是 Git 仓库，不执行提交。
