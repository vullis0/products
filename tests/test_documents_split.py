"""正式专利申报 Markdown、DOCX 分册和 ZIP 打包测试。"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

from app import renderers as R
from app.models import Citation, Claim, FinalPatentDraft


def _draft(**updates) -> FinalPatentDraft:
    draft = FinalPatentDraft(
        title="一种测试装置",
        technical_field="本发明涉及测试领域。",
        background_art="现有技术如[[cite:c1]]所述存在不足。",
        invention_content="本发明提供一种方案。",
        beneficial_effects=["提升效率", "降低成本"],
        figure_descriptions=["图1为系统结构示意图"],
        embodiments=(
            "实施例：\n"
            "| 指标 | 本发明 | 现有技术 |\n"
            "|---|---|---|\n"
            "| 速度 | 快 | 慢 |"
        ),
        claims=[
            Claim(number=1, text="一种装置，其特征在于包括A和B。", is_independent=True),
            Claim(number=2, text="根据权利要求1所述的装置，A为金属。"),
        ],
        abstract_text="本发明公开一种装置，包括A和B，提升效率。",
        references=["c1"],
        avoidance_notes=["避免使用词X"],
    )
    return draft.model_copy(update=updates)


def _cites() -> list[Citation]:
    return [
        Citation(
            id="c1",
            publication_number="CN123A",
            title="对比专利",
            url="http://x",
            snapshot_path="/private/source/c1.html",
            retrieved_at="2026-08-25T00:00:00Z",
            source="anysearch",
        )
    ]


def _make_figure(path: Path, *, diagonal: bool = False) -> Path:
    """Create a filing-like 1200x1800 black-line figure, not a blank image."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1200, 1800), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((140, 180, 1060, 1620), outline="black", width=10)
    if diagonal:
        draw.line((180, 1500, 1020, 300), fill="black", width=12)
    else:
        draw.ellipse((300, 500, 900, 1100), outline="black", width=10)
    image.save(path)
    return path


def _image_parts(document) -> list[bytes]:
    return [
        rel.target_part.blob
        for rel in document.part.rels.values()
        if rel.reltype.endswith("/image")
    ]


def _all_text(document) -> str:
    values = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            values.extend(cell.text for cell in row.cells)
    return "\n".join(values)


def _assert_page_field(path: Path) -> None:
    from lxml import etree

    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        footer_names = sorted(
            name for name in archive.namelist() if name.startswith("word/footer")
        )
        assert footer_names, path.name
        footer = etree.fromstring(archive.read(footer_names[0]))
    field_types = footer.xpath(".//w:fldChar/@w:fldCharType", namespaces=namespace)
    instructions = footer.xpath(".//w:instrText/text()", namespaces=namespace)
    assert {"begin", "separate", "end"}.issubset(field_types)
    assert any(instruction.strip() == "PAGE" for instruction in instructions)
    page_runs = footer.xpath(
        ".//w:r[w:instrText[normalize-space(.)='PAGE']]", namespaces=namespace
    )
    assert len(page_runs) == 1
    page_fonts = page_runs[0].xpath("./w:rPr/w:rFonts", namespaces=namespace)
    page_colors = page_runs[0].xpath("./w:rPr/w:color/@w:val", namespaces=namespace)
    assert len(page_fonts) == 1
    assert page_fonts[0].get(f"{{{namespace['w']}}}eastAsia") == R.FILING_CJK_FONT
    assert page_colors == ["000000"]


def _assert_filing_header(path: Path, title: str) -> None:
    """Text booklets use the publication-like title/page-count header only."""
    from lxml import etree

    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        header_names = sorted(
            name for name in archive.namelist() if name.startswith("word/header")
        )
        assert header_names, path.name
        header = etree.fromstring(archive.read(header_names[0]))

    assert title in "".join(header.xpath(".//w:t/text()", namespaces=namespace))
    instructions = [
        value.strip()
        for value in header.xpath(".//w:instrText/text()", namespaces=namespace)
    ]
    assert "PAGE" in instructions
    assert "NUMPAGES" in instructions
    assert len(header.xpath(".//w:tbl/w:tr/w:tc", namespaces=namespace)) == 3
    assert header.xpath(".//w:tblPr/w:tblW/@w:type", namespaces=namespace) == ["dxa"]
    title_runs = header.xpath(
        ".//w:r[w:t[text()=$title]]",
        namespaces=namespace,
        title=title,
    )
    assert len(title_runs) == 1
    assert title_runs[0].xpath(
        "./w:rPr/w:spacing/@w:val", namespaces=namespace
    ) == ["280"]
    assert header.xpath(".//w:tblPr/w:tblW/@w:w", namespaces=namespace) == ["9638"]
    assert header.xpath(".//w:tblPr/w:tblBorders/w:bottom", namespaces=namespace)


def _assert_figure_book_has_no_header_or_footer(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
    assert not any(name.startswith("word/header") for name in names)
    assert not any(name.startswith("word/footer") for name in names)


def test_documents_split_partitions_sections():
    docs = R.render_documents(_draft(), _cites())
    assert set(docs) == {"claims_md", "spec_md", "abstract_md"}

    claims = docs["claims_md"]
    assert "# 权利要求书" in claims
    assert "1. 一种装置" in claims and "2. 根据权利要求1" in claims
    assert "技术领域" not in claims and "说明书摘要" not in claims

    spec = docs["spec_md"]
    assert "# 说明书" in spec
    for section in ["技术领域", "背景技术", "发明内容", "有益效果", "附图说明", "具体实施方式"]:
        assert section in spec
    assert "[[cite:" not in spec and "CN123A" not in spec
    assert "| 指标 |" in spec
    assert "一种装置，其特征在于" not in spec

    abstract = docs["abstract_md"]
    assert "# 说明书摘要" in abstract
    assert "本发明公开一种装置" in abstract
    assert "技术领域" not in abstract


def test_spec_is_filing_clean_and_effects_are_inside_invention_content():
    spec = R.render_spec_markdown(_draft(), _cites())
    assert "## 有益效果" not in spec.splitlines()
    assert "### 有益效果" in spec.splitlines()
    assert "对比文献（可溯源）" not in spec
    assert "规避措辞说明" not in spec
    assert "CN123A" not in spec
    assert "http://x" not in spec


def test_combined_markdown_is_filing_clean_and_source_markers_stay_internal():
    draft = _draft(
        background_art="已知文献[[cite:c1]]以及待核来源[[cite:missing]]。",
        abstract_text="摘要援引[[cite:c1]]。",
    )
    rendered = R.render_final_draft_markdown(draft, _cites())
    assert "CN123A" not in rendered
    assert "[[cite:" not in rendered
    assert "待核对" not in rendered and "missing" not in rendered
    for forbidden in (
        "http://x",
        "/private/source",
        "检索时间",
        "对比文献（可溯源）",
        "规避措辞说明",
        "anysearch",
    ):
        assert forbidden not in rendered


def test_formal_filing_output_never_exposes_publication_numbers(tmp_path: Path):
    from docx import Document

    draft = _draft(
        title="一种 CN109883702B 检测装置",
        background_art=(
            "已知方案[[cite:c1]]以及 CN109883702B、CN117828531A 均存在不足。"
        ),
        invention_content="本发明提供一种方案，针对 CN113487141A 的问题进行改进。",
        abstract_text="摘要援引[[cite:c1]]并说明 CN109883702B。",
    )
    rendered = R.render_spec_markdown(draft, _cites())
    assert "[[cite:" not in rendered
    assert not re.search(r"\bCN\d{6,12}[A-Z](?:\d+)?\b", rendered)
    assert "CN109883702B" not in rendered

    path = tmp_path / "spec-no-publication-number.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    text = _all_text(Document(path))
    assert "[[cite:" not in text
    assert not re.search(r"\bCN\d{6,12}[A-Z](?:\d+)?\b", text)
    assert "CN109883702B" not in text


def test_document_docx_existing_kinds_remain_supported(tmp_path: Path):
    figure = _make_figure(tmp_path / "figure.png")
    draft = _draft(abstract_figure_index=1)
    for which in ("claims", "spec", "abstract", "figures", "all"):
        out = tmp_path / f"{which}.docx"
        R.render_document_docx(draft, _cites(), out, which=which, figures=[figure])
        assert out.is_file() and out.stat().st_size > 0


def test_documents_zip_without_figures_has_exact_three_book_order(tmp_path: Path):
    out = tmp_path / "without-figures.zip"
    draft = _draft(figure_descriptions=[], abstract_figure_index=None)
    R.render_documents_zip(draft, _cites(), out, figures=[])
    with zipfile.ZipFile(out) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-权利要求书.docx",
            "03-说明书.docx",
        ]


def test_documents_zip_with_figures_has_exact_five_books_and_split_images(tmp_path: Path):
    from docx import Document

    figure1 = _make_figure(tmp_path / "figure-1.png")
    figure2 = _make_figure(tmp_path / "figure-2.png", diagonal=True)
    draft = _draft(
        abstract_figure_index=1,
        figure_descriptions=["图1为系统结构示意图。", "图2为处理流程示意图。"],
    )
    out = tmp_path / "with-figures.zip"
    R.render_documents_zip(draft, _cites(), out, figures=[figure1, figure2])
    extract_dir = tmp_path / "unzipped"
    with zipfile.ZipFile(out) as archive:
        assert archive.namelist() == [
            "01-说明书摘要.docx",
            "02-摘要附图.docx",
            "03-权利要求书.docx",
            "04-说明书.docx",
            "05-说明书附图.docx",
        ]
        archive.extractall(extract_dir)

    abstract = Document(extract_dir / "01-说明书摘要.docx")
    abstract_figure = Document(extract_dir / "02-摘要附图.docx")
    drawing_book = Document(extract_dir / "05-说明书附图.docx")
    assert _image_parts(abstract) == []
    assert _image_parts(abstract_figure) == [figure1.read_bytes()]
    assert len(_image_parts(drawing_book)) == 2


def test_text_books_use_filing_page_styles_and_publication_like_header(tmp_path: Path):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    names = {
        "abstract": "说明书摘要",
        "claims": "权利要求书",
        "spec": "说明书",
    }
    draft = _draft(figure_descriptions=[], abstract_figure_index=None)
    for which, book_title in names.items():
        path = tmp_path / f"{which}.docx"
        R.render_document_docx(draft, _cites(), path, which=which, figures=[])
        document = Document(path)
        section = document.sections[0]
        assert section.page_width.mm == pytest.approx(210, abs=0.1)
        assert section.page_height.mm == pytest.approx(297, abs=0.1)
        assert section.top_margin.mm == pytest.approx(25, abs=0.1)
        assert section.left_margin.mm == pytest.approx(25, abs=0.1)
        assert section.right_margin.mm == pytest.approx(15, abs=0.1)
        assert section.bottom_margin.mm == pytest.approx(15, abs=0.1)

        for style_name in ("Normal", "Body Text", "Heading 1", "Heading 2", "Title"):
            style = document.styles[style_name]
            fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
            expected_cjk_font = (
                R.FILING_CJK_HEADING_FONT
                if style_name in {"Heading 1", "Heading 2", "Title"}
                else R.FILING_CJK_FONT
            )
            assert fonts.get(qn("w:eastAsia")) == expected_cjk_font
            assert style.font.color.rgb == RGBColor(0, 0, 0)
            assert not style.element.xpath("./w:pPr/w:pBdr")

        assert [p.text for p in document.paragraphs].count(book_title) == 0
        _assert_filing_header(path, book_title)
        _assert_page_field(path)


def test_text_book_typography_matches_real_cn_patent_samples(tmp_path: Path):
    """CN111103630A uses 12pt body/section text and 14pt booklet/invention titles."""
    from docx import Document
    from docx.oxml.ns import qn

    claims_path = tmp_path / "claims-typography.docx"
    abstract_path = tmp_path / "abstract-typography.docx"
    R.render_document_docx(_draft(), _cites(), claims_path, which="claims", figures=[])
    R.render_document_docx(_draft(), _cites(), abstract_path, which="abstract", figures=[])

    claims = Document(claims_path)
    assert claims.styles["Normal"].font.size.pt == pytest.approx(12)
    assert claims.styles["Heading 1"].font.size.pt == pytest.approx(12)
    assert claims.styles["Patent Invention Title"].font.size.pt == pytest.approx(14)
    heading_fonts = claims.styles["Heading 1"].element.get_or_add_rPr().get_or_add_rFonts()
    assert heading_fonts.get(qn("w:eastAsia")) == R.FILING_CJK_HEADING_FONT
    assert claims.styles["Patent Claim"].paragraph_format.first_line_indent.pt == pytest.approx(24)

    abstract = Document(abstract_path)
    body = next(paragraph for paragraph in abstract.paragraphs if paragraph.text)
    assert body.style.name == "Patent Abstract"
    assert body.style.paragraph_format.first_line_indent.pt == pytest.approx(24)


def test_claims_render_feature_clauses_as_indented_patent_paragraphs(tmp_path: Path):
    from docx import Document

    draft = _draft(
        claims=[
            Claim(
                number=1,
                is_independent=True,
                text=(
                    "一种检测装置，其特征在于，包括："
                    "采集单元，用于采集检测数据；"
                    "处理单元，用于处理所述检测数据；"
                    "输出单元，用于输出检测结果。"
                ),
            ),
            Claim(
                number=2,
                text="根据权利要求1所述的检测装置，其特征在于，所述采集单元包括传感器。",
            ),
        ]
    )
    path = tmp_path / "claims-paragraphs.docx"
    R.render_document_docx(draft, _cites(), path, which="claims", figures=[])

    paragraphs = [
        paragraph for paragraph in Document(path).paragraphs
        if paragraph.style.name == "Patent Claim"
    ]
    assert [paragraph.text for paragraph in paragraphs] == [
        "1. 一种检测装置，其特征在于，包括：",
        "采集单元，用于采集检测数据；",
        "处理单元，用于处理所述检测数据；",
        "输出单元，用于输出检测结果。",
        "2. 根据权利要求1所述的检测装置，其特征在于，所述采集单元包括传感器。",
    ]
    assert all(paragraph.style.name == "Patent Claim" for paragraph in paragraphs)
    assert paragraphs[0].style.paragraph_format.first_line_indent.pt == pytest.approx(24)


def test_figure_descriptions_use_semicolons_until_the_final_full_stop(tmp_path: Path):
    from docx import Document

    figure1 = _make_figure(tmp_path / "figure-1.png")
    figure2 = _make_figure(tmp_path / "figure-2.png", diagonal=True)
    draft = _draft(
        figure_descriptions=[
            "图1为系统结构示意图。",
            "图2为处理流程示意图；",
        ],
    )
    path = tmp_path / "spec-figure-punctuation.docx"
    R.render_document_docx(
        draft,
        _cites(),
        path,
        which="spec",
        figures=[figure1, figure2],
    )

    descriptions = [
        paragraph.text for paragraph in Document(path).paragraphs
        if "系统结构示意图" in paragraph.text or "处理流程示意图" in paragraph.text
    ]
    assert descriptions[0].endswith("；")
    assert descriptions[1].endswith("。")


def test_spec_docx_has_filing_structure_nested_effects_and_no_internal_appendix(tmp_path: Path):
    from docx import Document

    path = tmp_path / "spec.docx"
    draft = _draft(figure_descriptions=[])
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)
    headings1 = [p.text for p in document.paragraphs if p.style.name == "Heading 1"]
    headings2 = [p.text for p in document.paragraphs if p.style.name == "Heading 2"]
    assert headings1 == [
        "技术领域",
        "背景技术",
        "发明内容",
        "具体实施方式",
    ]
    assert headings2 == []
    assert [p.text for p in document.paragraphs].count(draft.title) == 1
    title_paragraph = next(p for p in document.paragraphs if p.text == draft.title)
    assert title_paragraph.alignment == 1
    effect_paragraphs = [
        p.text for p in document.paragraphs
        if p.text.startswith("[")
        and any(marker in p.text for marker in ("有益效果", "提升效率", "降低成本"))
    ]
    assert effect_paragraphs == [
        "[0004] 与现有技术相比，本发明具有以下有益效果：",
        "[0005] （1）提升效率。",
        "[0006] （2）降低成本。",
    ]
    assert "附图说明" not in headings1
    rendered_text = _all_text(document)
    for forbidden in (
        "references",
        "规避措辞",
        "对比文献",
        "http://",
        "/private/source",
        "anysearch",
    ):
        assert forbidden not in rendered_text
    assert "CN123A" not in rendered_text


def test_spec_paragraph_numbers_are_continuous_and_existing_prefixes_are_deduplicated(tmp_path: Path):
    from docx import Document

    draft = _draft(
        technical_field="[0007] 第一自然段。\n\n［0008］ 第二自然段。",
        background_art="   [0009] 第三自然段。",
        invention_content="第四自然段。",
        beneficial_effects=["［0010］ 第五自然段。"],
        figure_descriptions=[],
        embodiments="[0011] 第六自然段。\n\n第七自然段。",
    )
    spec_path = tmp_path / "spec-numbering.docx"
    R.render_document_docx(draft, _cites(), spec_path, which="spec", figures=[])
    spec = Document(spec_path)
    numbered = [p.text for p in spec.paragraphs if re.match(r"^\[\d{4}\]", p.text)]
    assert [text[:6] for text in numbered] == [f"[{n:04d}]" for n in range(1, 9)]
    assert all(not re.match(r"^\[\d{4}\]\s*[\[［]\d{4}", text) for text in numbered)
    assert all(not re.match(r"^[\[［]\d{4}", p.text) for p in spec.paragraphs if "Heading" in p.style.name)

    for which in ("claims", "abstract"):
        path = tmp_path / f"{which}-numbering.docx"
        R.render_document_docx(draft, _cites(), path, which=which, figures=[])
        assert re.search(r"[\[［]\d{4}[\]］]", _all_text(Document(path))) is None


def test_spec_splits_monolithic_technical_points_and_effects_into_numbered_paragraphs(
    tmp_path: Path,
):
    from docx import Document

    draft = _draft(
        technical_field="",
        background_art="",
        invention_content=(
            "本发明要解决的技术问题是提高检测稳定性。"
            "为解决上述技术问题，本发明提供一种检测方法，包括以下步骤："
            "步骤S1、采集振动信号；步骤S2、采集电流信号；步骤S3、融合两类信号。"
            "进一步地，对融合结果执行阈值判断。"
        ),
        beneficial_effects=["提高检测稳定性", "降低误报率"],
        figure_descriptions=[],
        embodiments="",
    )

    expected_bodies = [
        "本发明要解决的技术问题是提高检测稳定性。",
        "为解决上述技术问题，本发明提供一种检测方法，包括以下步骤：",
        "步骤S1、采集振动信号；",
        "步骤S2、采集电流信号；",
        "步骤S3、融合两类信号。",
        "进一步地，对融合结果执行阈值判断。",
        "与现有技术相比，本发明具有以下有益效果：",
        "（1）提高检测稳定性。",
        "（2）降低误报率。",
    ]
    expected = [f"[{index:04d}] {body}" for index, body in enumerate(expected_bodies, 1)]

    markdown = R.render_spec_markdown(draft, _cites())
    assert [line for line in markdown.splitlines() if re.match(r"^\[\d{4}\]", line)] == expected

    path = tmp_path / "point-paragraphs.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)
    assert [p.text for p in document.paragraphs if re.match(r"^\[\d{4}\]", p.text)] == expected


def test_final_generation_rules_require_one_numberable_point_per_natural_paragraph():
    from app.templates import FINAL_DRAFT_STYLE_RULES

    assert "每个可独立说明的技术要点各占一个自然段" in FINAL_DRAFT_STYLE_RULES
    assert "步骤S1、步骤S2" in FINAL_DRAFT_STYLE_RULES
    assert "正式申请文件正文不得输出公开号、专利号" in FINAL_DRAFT_STYLE_RULES


def test_final_guards_persist_logical_paragraph_breaks_before_saving():
    from app.workflow.engine import Workflow

    class StoreStub:
        def log_event(self, *_args, **_kwargs):
            return None

    workflow = Workflow.__new__(Workflow)
    workflow.store = StoreStub()
    draft = _draft(
        invention_content=(
            "本发明要解决的技术问题是提高检测稳定性。"
            "为解决上述技术问题，本发明提供一种检测方法，包括以下步骤："
            "步骤S1、采集振动信号；步骤S2、融合振动信号。"
        ),
        figure_descriptions=[],
        references=[],
    )

    workflow._apply_final_guards("p1", draft, [], 0)

    assert draft.invention_content.split("\n\n") == [
        "本发明要解决的技术问题是提高检测稳定性。",
        "为解决上述技术问题，本发明提供一种检测方法，包括以下步骤：",
        "步骤S1、采集振动信号；",
        "步骤S2、融合振动信号。",
    ]


def test_filing_paragraphs_split_sentence_delimited_points_without_length_splitting():
    from app.filing_paragraphs import split_filing_paragraphs

    long_single_point = "步骤S1、" + "采集并校验振动信号。" * 40
    value = "步骤S1、采集振动信号。步骤S2、分析振动信号。处理模块，用于输出检测结果。"

    assert split_filing_paragraphs(value) == [
        "步骤S1、采集振动信号。",
        "步骤S2、分析振动信号。",
        "处理模块，用于输出检测结果。",
    ]
    assert split_filing_paragraphs(long_single_point) == [long_single_point]


def test_final_guards_preserve_prose_followed_by_markdown_table():
    from app.filing_paragraphs import normalize_filing_text

    value = "实施例参数如下：\n|指标|值|\n|---|---|\n|采样率|10 Hz|"

    assert normalize_filing_text(value) == value


def test_spec_formulas_use_native_omml_in_borderless_numbered_tables(tmp_path: Path):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    draft = _draft(
        figure_descriptions=[],
        embodiments=(
            "公式前的说明。\n\n"
            "$$E = mc^2\\tag{1}$$\n\n"
            "Q = m c ΔT（2）\n\n"
            "公式后的说明。"
        ),
    )
    path = tmp_path / "formulas.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)
    formula_tables = [
        table for table in document.tables
        if len(table.rows) == 1 and len(table.columns) == 2
    ]
    assert len(formula_tables) == 2
    assert [len(table.cell(0, 0)._tc.xpath(".//m:oMath")) for table in formula_tables] == [1, 1]
    assert [table.cell(0, 0).text for table in formula_tables] == ["", ""]
    assert [table.cell(0, 1).text for table in formula_tables] == ["（1）", "（2）"]
    assert "mc^2" not in _all_text(document)
    for table in formula_tables:
        assert table.cell(0, 0).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
        assert table.cell(0, 1).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT
        assert table.cell(0, 0).paragraphs[0].paragraph_format.left_indent.twips == 1134
        assert not table.rows[0]._tr.xpath("./w:trPr/w:trHeight")
        border_values = table._tbl.xpath("./w:tblPr/w:tblBorders/*/@w:val")
        assert all(value in {"nil", "none"} for value in border_values)
        assert table._tbl.xpath("./w:tblPr/w:tblW/@w:type") == ["dxa"]
        assert table._tbl.xpath("./w:tblPr/w:tblW/@w:w") == ["9638"]
        assert table._tbl.xpath("./w:tblGrid/w:gridCol/@w:w") == ["8504", "1134"]
        assert [
            cell._tc.tcPr.tcW.get(qn("w:type")) for cell in table.rows[0].cells
        ] == ["dxa", "dxa"]
        assert [
            cell._tc.tcPr.tcW.get(qn("w:w")) for cell in table.rows[0].cells
        ] == ["8504", "1134"]


def test_adjacent_display_formula_and_number_blocks_are_combined_without_numbered_artifacts(
    tmp_path: Path,
):
    from docx import Document

    draft = _draft(
        technical_field="",
        background_art="",
        invention_content="",
        beneficial_effects=[],
        figure_descriptions=[],
        embodiments=(
            "公式前的说明。\n\n"
            "$$E=mc^2$$\n\n"
            "（1）\n\n"
            "普通段落（说明）。\n\n"
            "公式后的说明。"
        ),
    )
    path = tmp_path / "adjacent-formula.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)
    formula_tables = [
        table for table in document.tables
        if len(table.rows) == 1 and len(table.columns) == 2
    ]
    assert len(formula_tables) == 1
    assert len(formula_tables[0].cell(0, 0)._tc.xpath(".//m:oMath")) == 1
    assert formula_tables[0].cell(0, 0).text == ""
    assert formula_tables[0].cell(0, 1).text == "（1）"

    numbered = [p.text for p in document.paragraphs if re.match(r"^\[\d{4}\]", p.text)]
    assert numbered == [
        "[0001] 公式前的说明。",
        "[0002] 普通段落（说明）。",
        "[0003] 公式后的说明。",
    ]
    assert "$$" not in _all_text(document)
    assert all(text != "（1）" and not text.endswith("] （1）") for text in numbered)

    markdown = R.render_spec_markdown(draft, _cites())
    assert "[0002] $$E=mc^2$$" not in markdown
    assert "[0002] （1）" not in markdown
    assert "$$E=mc^2\\tag{1}$$" in markdown


def test_equation_like_chinese_prose_stays_numbered_body_while_strict_math_is_formula(
    tmp_path: Path,
):
    from docx import Document

    prose = "当参数A=B时，控制器执行步骤（2）"
    draft = _draft(
        technical_field="",
        background_art="",
        invention_content="",
        beneficial_effects=[],
        figure_descriptions=[],
        embodiments=(
            f"{prose}\n\n"
            "S=N_m/N_t\n\n"
            "（1）"
        ),
    )
    path = tmp_path / "strict-formula-classification.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)

    assert [p.text for p in document.paragraphs if p.text.startswith("[0001]")] == [
        f"[0001] {prose}"
    ]
    formula_tables = [
        table for table in document.tables
        if len(table.rows) == 1 and len(table.columns) == 2
    ]
    assert len(formula_tables) == 1
    assert len(formula_tables[0].cell(0, 0)._tc.xpath(".//m:oMath")) == 1
    assert formula_tables[0].cell(0, 0).text == ""
    assert formula_tables[0].cell(0, 1).text == "（1）"
    assert R._parse_numbered_formula(prose) is None


def test_spec_inline_and_display_latex_render_as_native_word_math(tmp_path: Path):
    from docx import Document

    draft = _draft(
        technical_field="",
        background_art="",
        invention_content="",
        beneficial_effects=[],
        figure_descriptions=[],
        embodiments=(
            "四路压力时间序列分别为 $x_1(t)$、$x_2(t)$、$x_3(t)$ 和 $x_4(t)$，"
            "其皮尔逊相关系数为 $r_{pq}$，按下式计算：\n\n"
            "$$r_{pq}=\\frac{\\sum_{t=1}^{T}(p(t)-\\bar{p})(q(t)-\\bar{q})}"
            "{\\sqrt{\\sum_{t=1}^{T}(p(t)-\\bar{p})^2}"
            "\\sqrt{\\sum_{t=1}^{T}(q(t)-\\bar{q})^2}}\\tag{1}$$\n\n"
            "其中，$T$ 为滑动时间窗口内包含的采样点数。"
        ),
    )
    path = tmp_path / "native-math.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)

    assert len(document._element.xpath(".//m:oMath")) == 7
    assert len(document._element.xpath('.//m:radPr/m:degHide[@m:val="1"]')) == 2
    visible_text = _all_text(document)
    assert "$" not in visible_text
    assert "\\frac" not in visible_text
    assert "（1）" in visible_text
    assert any(paragraph.text.startswith("[0001] 四路压力") for paragraph in document.paragraphs)
    assert any(paragraph.text.startswith("[0002] 其中") for paragraph in document.paragraphs)


def test_oversized_pipe_table_falls_back_to_bounded_prose_before_docx_table_creation(
    tmp_path: Path,
):
    import time

    from docx import Document

    oversized_table = "\n".join(
        (
            "|" + "|".join("c" for _ in range(1000)) + "|",
            "|" + "|".join("---" for _ in range(1000)) + "|",
            "|" + "|".join("v" for _ in range(1000)) + "|",
        )
    )

    class RejectingDocument:
        def add_table(self, *args, **kwargs):
            raise AssertionError("oversized table reached python-docx table creation")

    started = time.perf_counter()
    assert R._add_pipe_table(RejectingDocument(), oversized_table) is False
    assert time.perf_counter() - started < 2.0

    draft = _draft(
        technical_field="",
        background_art="",
        invention_content="",
        beneficial_effects=[],
        figure_descriptions=[],
        embodiments=oversized_table,
    )
    path = tmp_path / "oversized-table-fallback.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)
    assert document.tables == []
    numbered = [p.text for p in document.paragraphs if re.match(r"^\[\d{4}\] ", p.text)]
    fallback_chunks = [re.sub(r"^\[\d{4}\] ", "", text) for text in numbered]
    assert "".join(fallback_chunks) == oversized_table
    assert all(len(chunk) <= R.FILING_TABLE_FALLBACK_PARAGRAPH_CHARS for chunk in fallback_chunks)


def test_normal_pipe_table_still_renders_as_table(tmp_path: Path):
    from docx import Document

    draft = _draft(
        technical_field="",
        background_art="",
        invention_content="",
        beneficial_effects=[],
        figure_descriptions=[],
        embodiments="| 指标 | 本发明 |\n|---|---|\n| 速度 | 快 |",
    )
    path = tmp_path / "normal-table.docx"
    R.render_document_docx(draft, _cites(), path, which="spec", figures=[])
    document = Document(path)
    assert len(document.tables) == 1
    assert [[cell.text for cell in row.cells] for row in document.tables[0].rows] == [
        ["指标", "本发明"],
        ["速度", "快"],
    ]


def test_figure_books_select_scale_center_and_paginate_without_silent_fallback(tmp_path: Path):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    figure1 = _make_figure(tmp_path / "figure-1.png")
    figure2 = _make_figure(tmp_path / "figure-2.png", diagonal=True)
    figures = [figure1, figure2]
    draft = _draft(
        abstract_figure_index=1,
        figure_descriptions=["图1为结构示意图。", "图2为流程示意图。"],
    )

    abstract_path = tmp_path / "abstract-figure.docx"
    R.render_document_docx(
        draft,
        _cites(),
        abstract_path,
        doc="abstract_figure",
        figures=figures,
    )
    abstract_figure = Document(abstract_path)
    assert _image_parts(abstract_figure) == [figure1.read_bytes()]
    assert len(abstract_figure.inline_shapes) == 1
    selected_shape = abstract_figure.inline_shapes[0]
    assert selected_shape.width.mm <= 40.1
    assert selected_shape.height.mm <= 60.1
    drawing_paragraphs = [p for p in abstract_figure.paragraphs if p._p.xpath(".//w:drawing")]
    assert drawing_paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert "摘要附图" not in [p.text for p in abstract_figure.paragraphs]
    _assert_figure_book_has_no_header_or_footer(abstract_path)

    figures_path = tmp_path / "figures.docx"
    R.render_document_docx(draft, _cites(), figures_path, which="figures", figures=figures)
    drawing_book = Document(figures_path)
    assert len(drawing_book.inline_shapes) == 2
    assert [p.text for p in drawing_book.paragraphs if p.text.startswith("图")] == ["图1", "图2"]
    assert all(p.alignment == WD_ALIGN_PARAGRAPH.CENTER for p in drawing_book.paragraphs if p._p.xpath(".//w:drawing"))
    assert all(shape.width.mm <= 170.1 and shape.height.mm <= 220.1 for shape in drawing_book.inline_shapes)
    page_breaks = drawing_book.element.body.xpath(".//w:br[@w:type='page']")
    assert len(page_breaks) == 1
    assert not drawing_book.element.body.xpath(".//w:pBdr | .//w:pgBorders")
    assert "说明书附图" not in [p.text for p in drawing_book.paragraphs]
    _assert_figure_book_has_no_header_or_footer(figures_path)

    invalid = draft.model_copy(update={"abstract_figure_index": 3})
    with pytest.raises(ValueError, match="摘要附图"):
        R.render_document_docx(
            invalid,
            _cites(),
            tmp_path / "invalid.docx",
            doc="abstract_figure",
            figures=figures,
        )
