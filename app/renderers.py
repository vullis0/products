"""
Render structured stage payloads into human artifacts (markdown / docx).

Renderers are pure views over the single-source-of-truth models:
  * 技术交底书 (DisclosureDraft) → docx laid out per the CNIPA disclosure
    template (华文楷体, six-section skeleton) — see render_disclosure_docx.
  * 专利申请终稿 (FinalPatentDraft) → the three- or five-book filing set in black
    SimSun: 摘要 / 可选摘要附图 / 权利要求书 / 说明书 / 可选说明书附图. Citation
    markers and publication identifiers are removed from formal prose; review
    metadata is omitted while the internal draft remains traceable.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from app import citations as cite
from app.filing_paragraphs import split_filing_paragraphs
from app.models import Citation, DisclosureDraft, FinalPatentDraft

# --------------------------------------------------------------------------- #
# 技术交底书 docx —— 严格按上传模版《软件通讯类-技术交底书.docx》排版：
#   楷体（西文 Times New Roman）；大标题 15pt bold 居中，章节标题 14pt bold，
#   正文 12pt（小四）；行距 1.5；页边距 上下 2.54cm / 左右 3.17cm。
#   六章骨架固定，空字段保留章节标题 + 正文「（待补充）」占位；不含模版示例/指引。
#   六、附图说明并入流程图 png（doc.add_picture）。
# --------------------------------------------------------------------------- #
def _apply_disclosure_fonts(doc) -> None:
    from docx.shared import Pt, RGBColor
    from docx.oxml.ns import qn

    def set_font(style, name: str, size_pt: float, bold: bool = False,
                 cjk: str = "华文楷体") -> None:
        style.font.name = name
        style.font.size = Pt(size_pt)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.font.bold = bold
        rpr = style.element.get_or_add_rPr()
        rfonts = rpr.get_or_add_rFonts()
        rfonts.set(qn("w:eastAsia"), cjk)               # 中文字体（正文华文楷体）
        for attr in ("w:ascii", "w:hAnsi"):
            rfonts.set(qn(attr), "Times New Roman")     # 西文 TNR

    styles = doc.styles
    set_font(styles["Normal"], "华文楷体", 11)          # 正文：华文楷体 11pt
    styles["Normal"].paragraph_format.line_spacing = 1.5   # 行距 1.5
    # 标题层级保持楷体加粗（与正文华文楷体区分层级，符合专利文书惯例）
    for name, sz, bold in (("Title", 15, True), ("Heading 1", 14, True),
                           ("Heading 2", 13, True), ("Caption", 10.5, False)):
        try:
            set_font(styles[name], "楷体", sz, bold=bold, cjk="楷体")
        except KeyError:
            pass


def _add_meta_table(doc, invention_name: str = "") -> None:
    """在文档顶部加模版的著录信息表：发明名称/拟申请专利类型/申请人/发明人/身份证号/技术联系人+电话。
    我们不录入这些，表体留空让用户下载后自己填；发明名称用已有 title 预填。楷体 12pt、带边框。"""
    from docx.shared import Pt
    from docx.oxml.ns import qn

    rows = [
        ("发明名称（暂定，不超过25个字）：", invention_name or ""),
        ("拟申请专利类型：", "发明专利 □　实用新型专利 □"),
        ("申请人（按顺序，一般是单位）：", ""),
        ("发明人（按顺序，必须是自然人）：", ""),
        ("第一发明人身份证号：", ""),
    ]
    table = doc.add_table(rows=len(rows) + 1, cols=2)
    table.style = "Table Grid"          # 实线边框
    table.autofit = True
    for ri, (label, val) in enumerate(rows):
        table.rows[ri].cells[0].text = label
        table.rows[ri].cells[1].text = val
    # 末行：技术联系人 | （空） | 电话 | （空）——用 2 列表格里第 0 格放前半、第 1 格放后半
    last = table.rows[len(rows)].cells
    last[0].text = "技术联系人："
    last[1].text = "技术联系人电话："
    # 表内字体统一楷体 12pt
    for row in table.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                for r in p.runs:
                    r.font.name = "楷体"; r.font.size = Pt(12)
                    rpr = r._element.get_or_add_rPr(); rf = rpr.get_or_add_rFonts()
                    rf.set(qn("w:eastAsia"), "楷体")
    doc.add_paragraph("")   # 表后空一行


def render_disclosure_docx(
    draft: DisclosureDraft,
    output_path: Path,
    figures: Optional[list] = None,
) -> Path:
    """把技术交底书渲成 docx（按模版排版）+ 嵌流程图。纯视图，不改数据、不补数（留白原样）。"""
    from docx import Document
    from docx.shared import Cm, Inches
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    PLACEHOLDER = "（待补充）"
    import re as _re2
    _PH_RE = _re2.compile(r"［待填写[^］]*］")

    def _para_with_ph(text: str):
        """新建一段，把 ［待填写：…］ 片段做成黄色高亮 run（与网页黄底一致），其余文字正常 run。"""
        from docx.enum.text import WD_COLOR_INDEX
        p = doc.add_paragraph()
        pos = 0
        for m in _PH_RE.finditer(text):
            if m.start() > pos:
                p.add_run(text[pos:m.start()])
            r = p.add_run(m.group(0))
            r.font.highlight_color = WD_COLOR_INDEX.YELLOW   # 黄色高亮，与网页黄底一致
            pos = m.end()
        if pos < len(text):
            p.add_run(text[pos:])
        return p

    def body(text: str) -> None:
        """一段正文；空则占位。多行按换行分段，但【跳过空行】——避免 docx 里出现多余空段。
        含 ［待填写：…］ 的行走黄色高亮。"""
        t = (text or "").strip()
        if not t:
            doc.add_paragraph(PLACEHOLDER)
            return
        for line in t.split("\n"):
            ln = line.strip()
            if ln:                       # 跳过空行，只为有内容的行建段
                if _PH_RE.search(ln):
                    _para_with_ph(ln)
                else:
                    doc.add_paragraph(ln)

    def numbered_list(items: list, style: str = "paren") -> None:
        """list 字段逐项成段。若某项【已自带行首编号/前缀】（如 (1)/（1）/1./1、/S1/步骤N/图N），
        则原样输出，绝不再加一层编号（防 `（1）(1)` 重复）；只有确实没编号的项才补规范编号。
        空列表占位。"""
        import re as _re
        vals = [str(x).strip() for x in (items or []) if str(x).strip()]
        if not vals:
            doc.add_paragraph(PLACEHOLDER)
            return
        # 行首已有编号/序号标记：阿拉伯/中文括号数字、数字+.、数字+、、步骤/图/S+数字、①②…
        NUMBERED = _re.compile(
            r"^\s*("
            r"[(（]\s*\d+\s*[)）]"       # (1) （1）
            r"|\d+\s*[.、,]"             # 1. 1、 1,
            r"|第[一二三四五六七八九十\d]+[步项条]"   # 第一步 第1项
            r"|步骤\s*[SＳ]?\d+"          # 步骤S1 步骤1
            r"|[SＳ]\d+[：:]"            # S1： S1:
            r"|图\s*\d+"                 # 图1
            r"|[①-⑳]"                   # 圈码数字
            r")"
        )
        for i, v in enumerate(vals, 1):
            if NUMBERED.match(v):
                line = v                            # 已自带编号 → 原样
            else:
                prefix = f"（{i}）" if style == "paren" else f"{i}、"
                line = prefix + v
            if _PH_RE.search(line):
                _para_with_ph(line)                 # 含占位 → 黄色高亮
            else:
                doc.add_paragraph(line)

    def heading(text: str) -> None:
        doc.add_heading(text, level=1)

    doc = Document()
    _apply_disclosure_fonts(doc)
    # 页边距
    sec = doc.sections[0]
    sec.top_margin = Cm(2.54); sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(3.17); sec.right_margin = Cm(3.17)

    # 大标题：发明名称（居中）
    title = (draft.title or "").strip() or "技术交底书"
    tp = doc.add_heading(title, level=0)
    tp.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # 著录信息表（按模版：发明名称/申请人/发明人/身份证号/技术联系人+电话）——
    # 我们不录入这些信息，嵌一张空表让用户下载后自己填；发明名称用已有 title 预填。
    _add_meta_table(doc, (draft.title or "").strip())

    # 一、技术领域
    heading("一、技术领域")
    body(draft.technical_field)

    # 二、背景技术
    heading("二、背景技术")
    doc.add_heading("2.1 背景技术介绍", level=2)
    body(draft.background_overview)
    doc.add_heading("2.2 发明人知晓的最接近的现有技术", level=2)
    body(draft.closest_prior_art)
    doc.add_heading("2.3 背景技术中存在的问题和缺点", level=2)
    body(draft.background_problems)

    # 三、本发明的核心发明点和保护点
    heading("三、本发明的核心发明点和保护点")
    numbered_list(draft.core_innovation_points, style="paren")

    # 四、发明内容
    heading("四、发明内容")
    doc.add_heading("4.1 本发明核心方法流程", level=2)
    numbered_list(draft.method_flow, style="paren")
    doc.add_heading("4.2 系统框架", level=2)
    body(draft.system_design)
    doc.add_heading("4.3 有益效果", level=2)
    numbered_list(draft.beneficial_effects, style="dot")

    # 五、具体实施方式
    heading("五、具体实施方式")
    body(draft.implementation_details)
    if (draft.experiment_plan or "").strip():
        doc.add_heading("5.1 实验方案", level=2)
        body(draft.experiment_plan)

    # 六、附图说明（含流程图）
    heading("六、附图说明")
    descs = [str(x).strip() for x in (draft.figure_descriptions or []) if str(x).strip()]
    if descs:
        for d in descs:
            doc.add_paragraph(d)
    figs = [f for f in (figures or []) if f]
    if figs:
        for i, fpath in enumerate(figs, 1):
            try:
                cap = doc.add_paragraph(f"图{i}", style="Caption")
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                pic = doc.add_paragraph()
                pic.alignment = WD_ALIGN_PARAGRAPH.CENTER
                pic.add_run().add_picture(str(fpath), width=Inches(5.5))
            except Exception:
                continue
    elif not descs:
        doc.add_paragraph(PLACEHOLDER)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


# =========================================================================== #
# 专利申请终稿（FinalPatentDraft）→ 正式申报 Markdown / DOCX / ZIP。
# 用户提供的 CNIPA 版式是这里的权威：A4、指定页边距、黑色宋体且不携带内部审阅附录。
# =========================================================================== #
def _citation_map(citations: list[Citation]) -> dict[str, Citation]:
    return {c.id: c for c in citations}


def _filing_text(text: str, known: dict[str, Citation]) -> str:
    """Return filing prose with internal provenance removed.

    ``[[cite:id]]`` is an internal audit link used by the workflow and must
    never leak into a formal application document. The CNIPA-facing format
    also keeps the background objective: publication numbers, source URLs and
    other retrieval metadata are omitted from the applicant's prose.
    """
    import re

    del known
    value = cite.CITE_RE.sub("", text or "")
    # Strip explicit publication identifiers too, in case a model or human
    # edit wrote a number instead of using the internal citation marker.
    value = re.sub(
        r"(?<![A-Za-z0-9])(?:CN|US|EP|WO|JP|KR|DE|GB|FR|RU|IN)\s*\d{3,14}[A-Z](?:\d+)?(?![A-Za-z0-9])",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"(?:现有技术|已知方案|已知文献)\s*如\s*所述", "现有技术中", value)
    value = re.sub(r"如\s*所述", "据现有技术", value)
    value = re.sub(r"(以及|及|和|或)\s*[、,，；;]", r"\1", value)
    value = re.sub(r"\s+([，。！？；：、])", r"\1", value)
    value = re.sub(r"([，。！？；：、])\s*(?=[，。！？；：、])", r"\1", value)
    value = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", value)
    return re.sub(r"https?://[^\s)）]+", "［外链已移除］", value)


FILING_CJK_FONT = "Songti SC"
FILING_CJK_HEADING_FONT = "SimHei"
FILING_LATIN_FONT = "Times New Roman"


def _set_filing_style(
    style,
    *,
    size_pt: float,
    bold: bool = False,
    cjk_font: str = FILING_CJK_FONT,
) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    style.font.name = FILING_LATIN_FONT
    style.font.size = Pt(size_pt)
    style.font.bold = bold
    style.font.color.rgb = RGBColor(0, 0, 0)
    fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), cjk_font)
    fonts.set(qn("w:ascii"), FILING_LATIN_FONT)
    fonts.set(qn("w:hAnsi"), FILING_LATIN_FONT)
    fonts.set(qn("w:cs"), FILING_LATIN_FONT)
    for theme_attribute in (
        "w:asciiTheme",
        "w:eastAsiaTheme",
        "w:hAnsiTheme",
        "w:cstheme",
    ):
        fonts.attrib.pop(qn(theme_attribute), None)

    paragraph_properties = style.element.get_or_add_pPr()
    for border in paragraph_properties.xpath("./w:pBdr"):
        paragraph_properties.remove(border)
    run_properties = style.element.get_or_add_rPr()
    for residue in run_properties.xpath("./w:spacing | ./w:kern"):
        run_properties.remove(residue)
    size_cs = run_properties.find(qn("w:szCs"))
    if size_cs is None:
        from docx.oxml import OxmlElement

        size_cs = OxmlElement("w:szCs")
        run_properties.append(size_cs)
    size_cs.set(qn("w:val"), str(int(size_pt * 2)))


def _add_page_number_field(paragraph) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    run = paragraph.add_run()
    run.font.name = FILING_LATIN_FONT
    run.font.color.rgb = RGBColor(0, 0, 0)
    fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), FILING_CJK_FONT)
    fonts.set(qn("w:ascii"), FILING_LATIN_FONT)
    fonts.set(qn("w:hAnsi"), FILING_LATIN_FONT)
    fonts.set(qn("w:cs"), FILING_LATIN_FONT)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = " PAGE "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    result = OxmlElement("w:t")
    result.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for element in (begin, instruction, separate, result, end):
        run._r.append(element)


def _configure_filing_document(doc) -> None:
    """Apply filing page geometry and explicit black Song-style document fonts."""
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt, Twips

    for section in doc.sections:
        section.page_width = Mm(210)
        section.page_height = Mm(297)
        section.top_margin = Mm(25)
        section.left_margin = Mm(25)
        section.right_margin = Mm(15)
        section.bottom_margin = Mm(15)

    styles = doc.styles
    for style_name in (
        "Body Text",
        "正文",
        "Patent Invention Title",
        "Patent Claim",
        "Patent Abstract",
    ):
        if style_name not in styles:
            styles.add_style(style_name, WD_STYLE_TYPE.PARAGRAPH)

    style_specs = {
        "Normal": (12, False),
        "Body Text": (12, False),
        "正文": (12, False),
        "Title": (16, True),
        "Heading 1": (12, True),
        "Heading 2": (12, True),
        "List Bullet": (12, False),
        "Caption": (10.5, False),
        "Patent Invention Title": (14, True),
        "Patent Claim": (12, False),
        "Patent Abstract": (12, False),
    }
    for style_name, (size, bold) in style_specs.items():
        if style_name in styles:
            cjk_font = (
                FILING_CJK_HEADING_FONT
                if style_name in {
                    "Title",
                    "Heading 1",
                    "Heading 2",
                    "Patent Invention Title",
                }
                else FILING_CJK_FONT
            )
            _set_filing_style(
                styles[style_name],
                size_pt=size,
                bold=bold,
                cjk_font=cjk_font,
            )

    for style_name in ("Normal", "Body Text", "正文"):
        paragraph_format = styles[style_name].paragraph_format
        paragraph_format.space_before = Pt(0)
        paragraph_format.space_after = Pt(0)
        paragraph_format.line_spacing = 1.5
    title_format = styles["Title"].paragraph_format
    title_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_format.space_before = Pt(0)
    title_format.space_after = Pt(6)
    title_format.line_spacing = 1
    title_format.keep_with_next = True
    heading1_format = styles["Heading 1"].paragraph_format
    heading1_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    heading1_format.space_before = Pt(10)
    heading1_format.space_after = Pt(3)
    heading1_format.line_spacing = 1
    heading1_format.keep_with_next = True
    heading2_format = styles["Heading 2"].paragraph_format
    heading2_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    heading2_format.space_before = Pt(6)
    heading2_format.space_after = Pt(3)
    heading2_format.line_spacing = 1
    heading2_format.keep_with_next = True
    caption_format = styles["Caption"].paragraph_format
    caption_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption_format.space_before = Pt(3)
    caption_format.space_after = Pt(0)

    invention_title_format = styles["Patent Invention Title"].paragraph_format
    invention_title_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    invention_title_format.space_before = Pt(6)
    invention_title_format.space_after = Pt(14)
    invention_title_format.line_spacing = 1
    invention_title_format.keep_with_next = True

    for style_name in ("Patent Claim", "Patent Abstract"):
        paragraph_format = styles[style_name].paragraph_format
        paragraph_format.left_indent = Twips(0)
        paragraph_format.first_line_indent = Pt(24)
        paragraph_format.space_before = Pt(0)
        paragraph_format.space_after = Pt(0)
        paragraph_format.line_spacing = 1.5
        paragraph_format.widow_control = True


def _add_filing_field(paragraph, instruction_text: str, result_text: str = "1") -> None:
    """Append an editable Word field using filing fonts."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run = paragraph.add_run()
    run.font.name = FILING_LATIN_FONT
    run.font.size = Pt(10.5)
    run.font.color.rgb = RGBColor(0, 0, 0)
    fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:eastAsia"), FILING_CJK_FONT)
    fonts.set(qn("w:ascii"), FILING_LATIN_FONT)
    fonts.set(qn("w:hAnsi"), FILING_LATIN_FONT)

    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = f" {instruction_text} "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    result = OxmlElement("w:t")
    result.text = result_text
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for element in (begin, instruction, separate, result, end):
        run._r.append(element)


def _configure_text_book_header(doc, title: str) -> None:
    """Add the booklet title and local PAGE/NUMPAGES count used by patent texts.

    Publication/application numbers are deliberately omitted because they are
    assigned by CNIPA and do not belong in an applicant-generated draft.
    """
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    for section in doc.sections:
        header = section.header
        trailing_paragraph = header.paragraphs[0]
        trailing_paragraph.paragraph_format.space_before = Pt(0)
        trailing_paragraph.paragraph_format.space_after = Pt(0)
        trailing_paragraph.paragraph_format.line_spacing = Pt(1)

        table = header.add_table(rows=1, cols=3, width=Mm(170))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        widths = (Mm(42.5), Mm(85), Mm(42.5))
        for column, width in zip(table.columns, widths):
            column.width = width
        for cell, width in zip(table.rows[0].cells, widths):
            cell.width = width
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell_properties = cell._tc.get_or_add_tcPr()
            cell_width = cell_properties.get_or_add_tcW()
            cell_width.set(qn("w:type"), "dxa")
            cell_width.set(qn("w:w"), str(width.twips))
            margins = OxmlElement("w:tcMar")
            for edge in ("top", "left", "bottom", "right"):
                margin = OxmlElement(f"w:{edge}")
                margin.set(qn("w:w"), "0")
                margin.set(qn("w:type"), "dxa")
                margins.append(margin)
            cell_properties.append(margins)

        # Keep the mandatory empty header paragraph after the table, not above it.
        table._tbl.getparent().remove(table._tbl)
        header._element.insert(0, table._tbl)
        table.cell(0, 0).paragraphs[0].add_run("\u00a0")

        title_paragraph = table.cell(0, 1).paragraphs[0]
        title_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        title_run = title_paragraph.add_run(title)
        title_run.bold = True
        title_run.font.name = FILING_LATIN_FONT
        title_run.font.size = Pt(14)
        title_run.font.color.rgb = RGBColor(0, 0, 0)
        title_fonts = title_run._r.get_or_add_rPr().get_or_add_rFonts()
        title_fonts.set(qn("w:eastAsia"), FILING_CJK_HEADING_FONT)
        title_fonts.set(qn("w:ascii"), FILING_LATIN_FONT)
        title_fonts.set(qn("w:hAnsi"), FILING_LATIN_FONT)
        title_spacing = OxmlElement("w:spacing")
        title_spacing.set(qn("w:val"), "280")
        title_run._r.get_or_add_rPr().append(title_spacing)

        page_paragraph = table.cell(0, 2).paragraphs[0]
        page_paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _add_filing_field(page_paragraph, "PAGE")
        page_paragraph.add_run("/")
        _add_filing_field(page_paragraph, "NUMPAGES")
        page_paragraph.add_run("页")

        table_properties = table._tbl.tblPr
        table_width = table_properties.first_child_found_in("w:tblW")
        if table_width is None:
            table_width = OxmlElement("w:tblW")
            table_properties.insert(0, table_width)
        table_width.set(qn("w:type"), "dxa")
        table_width.set(qn("w:w"), "9638")
        borders = OxmlElement("w:tblBorders")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "8")
        bottom.set(qn("w:space"), "1")
        bottom.set(qn("w:color"), "000000")
        borders.append(bottom)
        for edge in ("top", "left", "right", "insideH", "insideV"):
            border = OxmlElement(f"w:{edge}")
            border.set(qn("w:val"), "nil")
            borders.append(border)
        table_properties.append(borders)


def _configure_text_book_footer(doc) -> None:
    """Number each independently downloaded text booklet from page 1."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    for section in doc.sections:
        paragraph = section.footer.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _add_filing_field(paragraph, "PAGE")


def _apply_doc_fonts(doc, body_font: str = "宋体", head_font: str = "宋体") -> None:
    """Backward-compatible style helper retained for existing callers."""
    del body_font, head_font
    _configure_filing_document(doc)


def _strip_existing_paragraph_number(text: str) -> str:
    """Remove one or more existing half/full-width four-digit paragraph prefixes."""
    import re

    prefix = r"(?:\[\s*\d{4}\s*\]|［\s*\d{4}\s*］)"
    return re.sub(rf"^\s*(?:{prefix}\s*)+", "", text or "").strip()


class _ParaNo:
    def __init__(self) -> None:
        self.n = 0

    def next(self) -> str:
        self.n += 1
        return f"[{self.n:04d}] "


def _is_table_separator(line: str) -> bool:
    import re

    return bool(
        "-" in line
        and re.fullmatch(r"\s*\|?[\s:|-]+\|[\s:|-]*", line or "")
    )


def _iter_body_blocks(text: str):
    """Yield Markdown-like paragraph and pipe-table blocks in source order."""
    lines = (text or "").splitlines()
    paragraph_lines: list[str] = []

    def flush_paragraph():
        nonlocal paragraph_lines
        if any(line.strip() for line in paragraph_lines):
            yield "paragraph", "\n".join(paragraph_lines).strip()
        paragraph_lines = []

    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            yield from flush_paragraph()
            index += 1
            continue
        if (
            "|" in line
            and index + 1 < len(lines)
            and _is_table_separator(lines[index + 1])
        ):
            yield from flush_paragraph()
            table_lines = [line, lines[index + 1]]
            index += 2
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                table_lines.append(lines[index])
                index += 1
            yield "table", "\n".join(table_lines)
            continue
        paragraph_lines.append(line)
        index += 1
    yield from flush_paragraph()


def _spec_paragraphs(text: str) -> list[str]:
    return [
        paragraph
        for kind, value in _iter_body_blocks(text)
        if kind == "paragraph"
        for paragraph in split_filing_paragraphs(value)
    ]


def _is_table_block(text: str) -> bool:
    return any(kind == "table" for kind, _ in _iter_body_blocks(text))


FILING_PLAIN_FORMULA_MAX_CHARS = 256
FILING_LATEX_FORMULA_MAX_CHARS = 8192


def _is_strict_plain_formula(text: str) -> bool:
    import re

    value = (text or "").strip()
    if not value or len(value) > FILING_PLAIN_FORMULA_MAX_CHARS or "\n" in value:
        return False
    if value.endswith((".", ",", ";", ":", "。", "，", "；", "：", "！", "？")):
        return False
    if re.search(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff]", value):
        return False
    if not re.fullmatch(
        r"[A-Za-z0-9\u0370-\u03ff\u1d00-\u1d7f\s=<>≤≥≠≈±×÷∑∫√+*/^_\\().,{}\[\]|-]+",
        value,
    ):
        return False
    return bool(re.search(r"[=<>≤≥≠≈]", value) and re.search(r"[A-Za-z0-9\u0370-\u03ff]", value))


def _parse_numbered_formula(text: str) -> tuple[str, str] | None:
    import re

    value = (text or "").strip()
    tagged = re.fullmatch(
        r"\$\$(?P<formula>.*?)\\tag\s*\{\s*(?P<number>\d+)\s*\}\s*\$\$",
        value,
        flags=re.DOTALL,
    )
    if tagged:
        return tagged.group("formula").strip(), tagged.group("number")

    numbered = re.fullmatch(
        r"(?P<formula>.+?)\s*[（(]\s*(?P<number>\d+)\s*[）)]",
        value,
        flags=re.DOTALL,
    )
    if not numbered:
        return None
    formula = numbered.group("formula").strip()
    if formula.startswith("$$") and formula.endswith("$$"):
        formula = formula[2:-2].strip()
    elif not _is_strict_plain_formula(formula):
        return None
    return formula, numbered.group("number")


def _parse_display_formula(text: str) -> str | None:
    import re

    matched = re.fullmatch(
        r"\$\$(?P<formula>.*?)\$\$", (text or "").strip(), flags=re.DOTALL
    )
    if not matched:
        return None
    formula = matched.group("formula").strip()
    return formula or None


def _parse_formula_number(text: str) -> str | None:
    import re

    matched = re.fullmatch(r"[（(]\s*(?P<number>\d+)\s*[）)]", (text or "").strip())
    return matched.group("number") if matched else None


def _latex_to_word_math(formula: str):
    """Convert bounded LaTeX into a native Word OMML equation node."""
    from docx_equation import mathml_to_omml
    from latex2mathml.converter import convert
    from lxml import etree

    value = (formula or "").strip()
    if not value or len(value) > FILING_LATEX_FORMULA_MAX_CHARS or "\x00" in value:
        raise ValueError("公式为空或长度超出导出限制")
    try:
        root = etree.fromstring(convert(value).encode("utf-8"))
        mathml_ns = "http://www.w3.org/1998/Math/MathML"
        namespaces = {"mml": mathml_ns}
        # docx-equation 0.3.0 recursively re-enters <msqrt>. Expressing the
        # same radical as an <mroot> with an empty degree avoids that defect.
        for square_root in list(root.xpath(".//mml:msqrt", namespaces=namespaces)):
            children = list(square_root)
            radicand = etree.Element(f"{{{mathml_ns}}}mrow")
            for child in children:
                square_root.remove(child)
                radicand.append(child)
            square_root.tag = f"{{{mathml_ns}}}mroot"
            square_root.append(radicand)
            square_root.append(etree.Element(f"{{{mathml_ns}}}mtext"))
        word_math = mathml_to_omml(etree.tostring(root), display=False)
        omml_ns = "http://schemas.openxmlformats.org/officeDocument/2006/math"
        omml_namespaces = {"m": omml_ns}
        for radical in word_math.xpath(".//m:rad", namespaces=omml_namespaces):
            degree = radical.find(f"{{{omml_ns}}}deg")
            properties = radical.find(f"{{{omml_ns}}}radPr")
            if degree is None or properties is None or "".join(degree.itertext()).strip():
                continue
            degree_hidden = etree.Element(f"{{{omml_ns}}}degHide")
            degree_hidden.set(f"{{{omml_ns}}}val", "1")
            properties.insert(0, degree_hidden)
        return word_math
    except (RecursionError, ValueError, TypeError, etree.XMLSyntaxError) as exc:
        preview = value if len(value) <= 80 else value[:77] + "..."
        raise ValueError(f"公式无法转换为 Word 原生格式：{preview}") from exc


def _add_text_with_inline_math(paragraph, text: str) -> None:
    import re

    cursor = 0
    inline_formula = re.compile(r"(?<!\\)\$(?!\$)(.+?)(?<!\\)\$", flags=re.DOTALL)
    for matched in inline_formula.finditer(text or ""):
        if matched.start() > cursor:
            paragraph.add_run(text[cursor:matched.start()])
        paragraph._p.append(_latex_to_word_math(matched.group(1)))
        cursor = matched.end()
    if cursor < len(text or ""):
        paragraph.add_run((text or "")[cursor:])


def _iter_filing_content_blocks(text: str):
    """Combine adjacent display-formula and number blocks without consuming prose."""
    blocks = list(_iter_body_blocks(text))
    index = 0
    while index < len(blocks):
        kind, value = blocks[index]
        if kind == "paragraph":
            formula = _parse_numbered_formula(value)
            if formula:
                yield "formula", formula
                index += 1
                continue
            standalone_formula = _parse_display_formula(value)
            if standalone_formula is None and _is_strict_plain_formula(value):
                standalone_formula = value.strip()
            if standalone_formula and index + 1 < len(blocks):
                next_kind, next_value = blocks[index + 1]
                number = _parse_formula_number(next_value) if next_kind == "paragraph" else None
                if number:
                    yield "formula", (standalone_formula, number)
                    index += 2
                    continue
        if kind == "paragraph":
            for paragraph in split_filing_paragraphs(value):
                yield "paragraph", paragraph
        else:
            yield kind, value
        index += 1


def _markdown_numbered_content(text: str, counter: _ParaNo) -> list[str]:
    output: list[str] = []
    for kind, value in _iter_filing_content_blocks(text):
        if kind == "paragraph":
            output.append(counter.next() + _strip_existing_paragraph_number(value))
        elif kind == "formula":
            formula, number = value
            output.append(f"$${formula}\\tag{{{number}}}$$")
        else:
            output.append(value)
        output.append("")
    return output


# --------------------------------------------------------------------------- #
# Filing-clean Markdown views.
# --------------------------------------------------------------------------- #
def render_final_draft_markdown(
    draft: FinalPatentDraft, citations: list[Citation]
) -> str:
    known = _citation_map(citations)
    clean = lambda value: _filing_text(value, known)  # noqa: E731
    lines: list[str] = [f"# {_filing_text(draft.title, known)}", ""]
    lines += ["## 技术领域", clean(draft.technical_field), ""]
    lines += ["## 背景技术", clean(draft.background_art), ""]
    lines += ["## 发明内容", clean(draft.invention_content), ""]
    if draft.beneficial_effects:
        lines += ["### 有益效果", ""]
        lines += [f"- {clean(item)}" for item in draft.beneficial_effects] + [""]
    if draft.figure_descriptions:
        lines += ["## 附图说明", ""]
        lines += [f"- {clean(item)}" for item in draft.figure_descriptions] + [""]
    lines += ["## 具体实施方式", clean(draft.embodiments), ""]
    lines += ["## 权利要求书", ""]
    for claim in draft.claims:
        tag = "（独立权利要求）" if claim.is_independent else ""
        lines.append(f"{claim.number}. {clean(claim.text)} {tag}".rstrip())
    lines += ["", "## 摘要", clean(draft.abstract_text), ""]
    return "\n".join(lines)


def render_claims_markdown(draft: FinalPatentDraft, citations: list[Citation]) -> str:
    known = _citation_map(citations)
    lines: list[str] = ["# 权利要求书", ""]
    for claim in draft.claims:
        tag = "（独立权利要求）" if claim.is_independent else ""
        text = _filing_text(claim.text, known)
        lines += [f"{claim.number}. {text} {tag}".rstrip(), ""]
    return "\n".join(lines).rstrip() + "\n"


def render_spec_markdown(draft: FinalPatentDraft, citations: list[Citation]) -> str:
    known = _citation_map(citations)
    clean = lambda value: _filing_text(value, known)  # noqa: E731
    counter = _ParaNo()
    lines: list[str] = [
        "# 说明书",
        "",
        f"**发明名称：{_filing_text(draft.title, known)}**",
        "",
    ]
    lines += ["## 技术领域"] + _markdown_numbered_content(clean(draft.technical_field), counter)
    lines += ["## 背景技术"] + _markdown_numbered_content(clean(draft.background_art), counter)
    lines += ["## 发明内容"] + _markdown_numbered_content(clean(draft.invention_content), counter)
    if draft.beneficial_effects:
        lines += ["### 有益效果", ""]
        effects = [
            _strip_existing_paragraph_number(clean(item)).rstrip("。；; ")
            for item in draft.beneficial_effects
            if _strip_existing_paragraph_number(clean(item)).rstrip("。；; ")
        ]
        if effects:
            lines += [counter.next() + "与现有技术相比，本发明具有以下有益效果：", ""]
        for index, item in enumerate(effects, 1):
            body = _strip_existing_paragraph_number(clean(item))
            lines += [counter.next() + f"（{index}）{body.rstrip('。；; ')}。", ""]
    if draft.figure_descriptions:
        lines += ["## 附图说明", ""]
        for item in draft.figure_descriptions:
            body = _strip_existing_paragraph_number(clean(item))
            lines += [counter.next() + body, ""]
    lines += ["## 具体实施方式"] + _markdown_numbered_content(clean(draft.embodiments), counter)
    return "\n".join(lines)


def render_abstract_markdown(draft: FinalPatentDraft, citations: list[Citation]) -> str:
    known = _citation_map(citations)
    return "\n".join(["# 说明书摘要", "", _filing_text(draft.abstract_text, known), ""])


def render_documents(draft: FinalPatentDraft, citations: list[Citation]) -> dict:
    return {
        "claims_md": render_claims_markdown(draft, citations),
        "spec_md": render_spec_markdown(draft, citations),
        "abstract_md": render_abstract_markdown(draft, citations),
    }


def render_final_draft_pandoc(
    draft: FinalPatentDraft,
    citations: list[Citation],
    output_path: Path,
    figures: list = None,
) -> bool:
    """Export the clean combined Markdown through pandoc when available."""
    import shutil
    import subprocess

    pandoc = shutil.which("pandoc")
    if not pandoc:
        return False
    markdown = render_final_draft_markdown(draft, citations)
    for index, figure_path in enumerate(figures or [], 1):
        markdown += f"\n\n![图{index}]({Path(figure_path).as_posix()})\n"
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path = output_path.with_suffix(".md")
    try:
        markdown_path.write_text(markdown, encoding="utf-8")
        subprocess.run(
            [
                pandoc,
                str(markdown_path),
                "-f",
                "markdown+tex_math_dollars",
                "-o",
                str(output_path),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return output_path.is_file()
    except Exception:
        return False
    finally:
        try:
            markdown_path.unlink()
        except OSError:
            pass


def _table_cells(line: str) -> list[str]:
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    return [cell.strip() for cell in value.split("|")]


FILING_TABLE_MAX_COLUMNS = 32
FILING_TABLE_MAX_ROWS = 100
FILING_TABLE_MAX_CELLS = 1000
FILING_TABLE_MAX_CELL_CHARS = 2000
FILING_TABLE_MAX_TOTAL_TEXT_CHARS = 64000
FILING_TABLE_FALLBACK_PARAGRAPH_CHARS = 2000


def _pipe_column_count(line: str) -> int:
    value = (line or "").strip()
    if not value:
        return 0
    count = value.count("|") + 1
    if value.startswith("|"):
        count -= 1
    if len(value) > 1 and value.endswith("|"):
        count -= 1
    return count


def _bounded_pipe_table_data(markdown: str):
    if len(markdown) > FILING_TABLE_MAX_TOTAL_TEXT_CHARS:
        return None
    lines = markdown.splitlines()
    if len(lines) < 2:
        return None
    content_lines = [lines[0], *(line for line in lines[2:] if line.strip())]
    if not content_lines or len(content_lines) > FILING_TABLE_MAX_ROWS:
        return None
    column_count = max(_pipe_column_count(line) for line in content_lines)
    if not 0 < column_count <= FILING_TABLE_MAX_COLUMNS:
        return None
    if len(content_lines) * column_count > FILING_TABLE_MAX_CELLS:
        return None

    header = _table_cells(content_lines[0])
    rows = [_table_cells(line) for line in content_lines[1:]]
    cells = [*header, *(cell for row in rows for cell in row)]
    if any(len(cell) > FILING_TABLE_MAX_CELL_CHARS for cell in cells):
        return None
    if sum(len(cell) for cell in cells) > FILING_TABLE_MAX_TOTAL_TEXT_CHARS:
        return None
    return header, rows, column_count


def _add_pipe_table(doc, markdown: str) -> bool:
    from docx.shared import Mm

    table_data = _bounded_pipe_table_data(markdown)
    if table_data is None:
        return False
    header, rows, column_count = table_data
    table = doc.add_table(rows=1, cols=column_count)
    table.style = "Table Grid"
    table.autofit = False
    column_width = Mm(170 / column_count)
    for column in table.columns:
        column.width = column_width
    for index in range(column_count):
        table.cell(0, index).text = header[index] if index < len(header) else ""
    for values in rows:
        cells = table.add_row().cells
        for index in range(column_count):
            cells[index].text = values[index] if index < len(values) else ""
    return True


def _add_bounded_numbered_text(doc, text: str, counter: _ParaNo) -> None:
    for offset in range(0, len(text), FILING_TABLE_FALLBACK_PARAGRAPH_CHARS):
        chunk = text[offset:offset + FILING_TABLE_FALLBACK_PARAGRAPH_CHARS]
        doc.add_paragraph(counter.next() + chunk)


def _add_formula_table(doc, formula: str, number: str) -> None:
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Twips

    table = doc.add_table(rows=1, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    table.autofit = False
    table_properties = table._tbl.tblPr
    table_width = table_properties.first_child_found_in("w:tblW")
    if table_width is None:
        table_width = OxmlElement("w:tblW")
        table_properties.insert(0, table_width)
    table_width.set(qn("w:type"), "dxa")
    table_width.set(qn("w:w"), "9638")

    table_layout = table_properties.first_child_found_in("w:tblLayout")
    if table_layout is None:
        table_layout = OxmlElement("w:tblLayout")
        table_properties.append(table_layout)
    table_layout.set(qn("w:type"), "fixed")

    table_indent = table_properties.first_child_found_in("w:tblInd")
    if table_indent is None:
        table_indent = OxmlElement("w:tblInd")
        table_properties.append(table_indent)
    table_indent.set(qn("w:type"), "dxa")
    table_indent.set(qn("w:w"), "0")

    column_widths = ("8504", "1134")
    for grid_column, width in zip(table._tbl.tblGrid.gridCol_lst, column_widths):
        grid_column.set(qn("w:w"), width)
    for cell, width in zip(table.rows[0].cells, column_widths):
        cell_width = cell._tc.get_or_add_tcPr().get_or_add_tcW()
        cell_width.set(qn("w:type"), "dxa")
        cell_width.set(qn("w:w"), width)

        cell_margins = OxmlElement("w:tcMar")
        for edge in ("top", "left", "bottom", "right"):
            margin = OxmlElement(f"w:{edge}")
            margin.set(qn("w:w"), "0")
            margin.set(qn("w:type"), "dxa")
            cell_margins.append(margin)
        cell._tc.tcPr.append(cell_margins)

    table.cell(0, 0).text = ""
    table.cell(0, 1).text = f"（{number}）"
    formula_paragraph = table.cell(0, 0).paragraphs[0]
    formula_paragraph._p.append(_latex_to_word_math(formula))
    formula_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    formula_paragraph.paragraph_format.left_indent = Twips(1134)
    table.cell(0, 1).paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{edge}")
        border.set(qn("w:val"), "nil")
        borders.append(border)
    table._tbl.tblPr.append(borders)


def _add_numbered_content(doc, text: str, counter: _ParaNo) -> None:
    for kind, value in _iter_filing_content_blocks(text):
        if kind == "table":
            if not _add_pipe_table(doc, value):
                _add_bounded_numbered_text(doc, value, counter)
            continue
        if kind == "formula":
            _add_formula_table(doc, *value)
            continue
        body = _strip_existing_paragraph_number(value)
        if body:
            paragraph = doc.add_paragraph()
            _add_text_with_inline_math(paragraph, counter.next() + body)


def _docx_spec(doc, draft, strip, known, figures) -> None:
    del known
    counter = _ParaNo()

    if draft.title:
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        title_paragraph = doc.add_paragraph(
            strip(draft.title), style="Patent Invention Title"
        )
        title_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def add_section(title: str, text: str) -> None:
        doc.add_heading(title, level=1)
        _add_numbered_content(doc, text, counter)

    add_section("技术领域", strip(draft.technical_field))
    add_section("背景技术", strip(draft.background_art))
    add_section("发明内容", strip(draft.invention_content))
    if draft.beneficial_effects:
        effects = []
        for item in draft.beneficial_effects:
            body = _strip_existing_paragraph_number(strip(item)).rstrip("。；; ")
            if body:
                effects.append(body)
        if effects:
            doc.add_paragraph(counter.next() + "与现有技术相比，本发明具有以下有益效果：")
            for index, body in enumerate(effects, 1):
                doc.add_paragraph(counter.next() + f"（{index}）{body}。")
    if figures and draft.figure_descriptions:
        doc.add_heading("附图说明", level=1)
        nonempty_descriptions = [
            _strip_existing_paragraph_number(strip(item))
            for item in draft.figure_descriptions
            if _strip_existing_paragraph_number(strip(item))
        ]
        for index, item in enumerate(nonempty_descriptions):
            body = item
            if body:
                body = body.rstrip("。；; ")
                terminator = "。" if index == len(nonempty_descriptions) - 1 else "；"
                doc.add_paragraph(counter.next() + body + terminator)
    add_section("具体实施方式", strip(draft.embodiments))


def _docx_claims(doc, draft, strip) -> None:
    import re

    def claim_paragraphs(text: str) -> list[str]:
        """Lay out one legal sentence like the CN publication samples.

        The claim remains one sentence in the model. Rendering starts a new
        paragraph after an ``包括：`` lead-in and after each semicolon so long
        feature lists stay readable and every feature receives the standard
        two-character first-line indent.
        """
        output: list[str] = []
        for source_line in re.split(r"[\r\n]+", text or ""):
            line = source_line.strip()
            if not line:
                continue
            lead = re.search(r"(?:包括|包含)(?:以下)?[：:]", line)
            if lead is not None and lead.end() < len(line):
                output.append(line[:lead.end()].strip())
                line = line[lead.end():].strip()
            output.extend(
                part.strip()
                for part in re.split(r"(?<=[；;])\s*", line)
                if part.strip()
            )
        return output

    for claim in draft.claims:
        paragraphs = claim_paragraphs(strip(claim.text))
        for index, paragraph in enumerate(paragraphs):
            prefix = f"{claim.number}. " if index == 0 else ""
            doc.add_paragraph(prefix + paragraph, style="Patent Claim")


def _docx_abstract(doc, draft, strip, figures=None) -> None:
    del figures
    doc.add_paragraph(strip(draft.abstract_text), style="Patent Abstract")


def _scaled_image_dimensions(path: Path, max_width_mm: float, max_height_mm: float):
    from PIL import Image
    from docx.shared import Mm

    with Image.open(path) as image:
        width_px, height_px = image.size
    if width_px <= 0 or height_px <= 0:
        raise ValueError(f"附图尺寸无效：{path}")
    scale = min(max_width_mm / width_px, max_height_mm / height_px)
    return Mm(width_px * scale), Mm(height_px * scale)


def _add_centered_picture(doc, figure_path: Path, *, max_width_mm: float, max_height_mm: float):
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    width, height = _scaled_image_dimensions(figure_path, max_width_mm, max_height_mm)
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    return paragraph.add_run().add_picture(str(figure_path), width=width, height=height)


def _docx_abstract_figure(doc, draft, figures) -> None:
    figure_paths = [Path(path) for path in (figures or []) if path]
    index = draft.abstract_figure_index
    if index is None or index < 1 or index > len(figure_paths):
        raise ValueError(
            f"摘要附图索引无效：{index!r}；应在 1..{len(figure_paths)} 范围内"
        )
    _add_centered_picture(
        doc,
        figure_paths[index - 1],
        max_width_mm=40,
        max_height_mm=60,
    )


def _docx_figures(doc, figures) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    figure_paths = [Path(path) for path in (figures or []) if path]
    for index, figure_path in enumerate(figure_paths, 1):
        if index > 1:
            doc.add_page_break()
        _add_centered_picture(
            doc,
            figure_path,
            max_width_mm=170,
            max_height_mm=220,
        )
        caption = doc.add_paragraph(f"图{index}", style="Caption")
        caption.alignment = WD_ALIGN_PARAGRAPH.CENTER


def _add_book_title(doc, title: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    paragraph = doc.add_paragraph(title, style="Title")
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER


def render_final_draft_docx(
    draft: FinalPatentDraft,
    citations: list[Citation],
    output_path: Path,
    figures: list = None,
) -> Path:
    return render_document_docx(draft, citations, output_path, "all", figures)


def render_document_docx(
    draft: FinalPatentDraft,
    citations: list[Citation],
    output_path: Path,
    which: str = "all",
    figures: list = None,
    *,
    doc: str | None = None,
) -> Path:
    """Export one filing book while preserving the existing ``which`` API."""
    from docx import Document

    if doc is not None and which != "all" and doc != which:
        raise ValueError(f"文档类型参数冲突：which={which!r}, doc={doc!r}")
    selector = doc or which
    supported = {"claims", "spec", "abstract", "abstract_figure", "figures", "all"}
    if selector not in supported:
        raise ValueError(f"未知文档类型：{selector!r}")

    known = _citation_map(citations)
    strip = lambda value: _filing_text(value, known)  # noqa: E731
    titles = {
        "claims": "权利要求书",
        "spec": "说明书",
        "abstract": "说明书摘要",
        "abstract_figure": "摘要附图",
        "figures": "说明书附图",
        "all": "专利申请文件",
    }
    word_doc = Document()
    _configure_filing_document(word_doc)
    if selector in {"claims", "spec", "abstract"}:
        _configure_text_book_header(word_doc, titles[selector])
        _configure_text_book_footer(word_doc)
    elif selector == "all":
        _add_book_title(word_doc, titles[selector])

    if selector == "claims":
        _docx_claims(word_doc, draft, strip)
    elif selector == "spec":
        _docx_spec(word_doc, draft, strip, known, figures)
    elif selector == "abstract":
        _docx_abstract(word_doc, draft, strip)
    elif selector == "abstract_figure":
        _docx_abstract_figure(word_doc, draft, figures)
    elif selector == "figures":
        _docx_figures(word_doc, figures)
    else:
        word_doc.add_heading("权利要求书", level=1)
        _docx_claims(word_doc, draft, strip)
        word_doc.add_page_break()
        word_doc.add_heading("说明书", level=1)
        _docx_spec(word_doc, draft, strip, known, figures)
        word_doc.add_page_break()
        word_doc.add_heading("说明书摘要", level=1)
        _docx_abstract(word_doc, draft, strip)
        if figures:
            word_doc.add_page_break()
            word_doc.add_heading("说明书附图", level=1)
            _docx_figures(word_doc, figures)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    word_doc.save(str(output_path))
    return output_path


def render_documents_zip(
    draft: FinalPatentDraft,
    citations: list[Citation],
    output_zip: Path,
    figures: list = None,
) -> Path:
    """Package the exact three- or five-book filing set in filing order."""
    import tempfile
    import zipfile

    figure_paths = [Path(path) for path in (figures or []) if path]
    if figure_paths:
        parts = [
            ("01-说明书摘要.docx", "abstract"),
            ("02-摘要附图.docx", "abstract_figure"),
            ("03-权利要求书.docx", "claims"),
            ("04-说明书.docx", "spec"),
            ("05-说明书附图.docx", "figures"),
        ]
    else:
        parts = [
            ("01-说明书摘要.docx", "abstract"),
            ("02-权利要求书.docx", "claims"),
            ("03-说明书.docx", "spec"),
        ]

    output_zip = Path(output_zip)
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary_directory:
        made: list[tuple[str, Path]] = []
        for filename, selector in parts:
            path = Path(temporary_directory) / filename
            render_document_docx(
                draft,
                citations,
                path,
                which=selector,
                figures=figure_paths,
            )
            made.append((filename, path))
        with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as archive:
            for filename, path in made:
                archive.write(path, arcname=filename)
    return output_zip
