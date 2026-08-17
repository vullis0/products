"""Generate a filled application-form DOCX for a historical case."""
from __future__ import annotations

import base64
import io
import json
from typing import Literal

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Twips
from pydantic import BaseModel, Field, field_validator


MANUAL_APPLICATION_FILENAME = "手动填写申请函.docx"
MANUAL_APPLICATION_SOURCE = "MANUAL_FORM"
MANUAL_APPLICATION_METADATA_PREFIX = "YSGK_MANUAL_APPLICATION_V1:"

# compact_reference_guide, with a named official-form override:
# A4, 20 mm margins, black/gray palette, Chinese government-form typography.
PAGE_WIDTH_DXA = 11906
PAGE_HEIGHT_DXA = 16838
PAGE_MARGIN_DXA = 1134
CONTENT_WIDTH_DXA = 9638
TABLE_COLUMN_WIDTHS = (1550, 3269, 1550, 3269)
BODY_FONT_EAST_ASIA = "宋体"
LABEL_FONT_EAST_ASIA = "黑体"
LATIN_FONT = "Times New Roman"
BODY_COLOR = "1F2329"
MUTED_COLOR = "6B7280"
LABEL_FILL = "F3F4F6"
BORDER_COLOR = "7A828C"


class ManualApplicationForm(BaseModel):
    applicant_type: Literal["个人", "单位"] = "个人"
    applicant: str = Field(min_length=1, max_length=200)
    work_unit: str = Field(default="", max_length=200)
    id_type: str = Field(default="", max_length=50)
    idcard: str = Field(default="", max_length=100)
    representative: str = Field(default="", max_length=100)
    contact_name: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=50)
    email: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=500)
    postcode: str = Field(default="", max_length=20)
    request_content: str = Field(min_length=1, max_length=12000)
    purpose: str = Field(default="", max_length=4000)
    preferred_formats: list[Literal["纸质", "电子文档"]] = Field(
        default_factory=list, max_length=2
    )
    delivery_methods: list[Literal["邮寄", "电子邮件", "当面领取", "现场查阅"]] = Field(
        default_factory=list, max_length=4
    )
    signature: str = Field(default="", max_length=100)
    apply_date: str = Field(min_length=1, max_length=20)

    @field_validator("*", mode="before")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value


def _set_run_font(
    run,
    *,
    size: float = 10.5,
    east_asia: str = BODY_FONT_EAST_ASIA,
    bold: bool = False,
    color: str = BODY_COLOR,
) -> None:
    run.font.name = LATIN_FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)
    fonts = run._element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:ascii"), LATIN_FONT)
    fonts.set(qn("w:hAnsi"), LATIN_FONT)
    fonts.set(qn("w:eastAsia"), east_asia)


def _set_cell_text(cell, text: str, *, label: bool = False) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER if label else WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = 1.25
    run = paragraph.add_run(text or "")
    _set_run_font(
        run,
        size=10 if label else 10.5,
        east_asia=LABEL_FONT_EAST_ASIA if label else BODY_FONT_EAST_ASIA,
        bold=label,
    )
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    if label:
        shading = cell._tc.get_or_add_tcPr().find(qn("w:shd"))
        if shading is None:
            shading = OxmlElement("w:shd")
            cell._tc.get_or_add_tcPr().append(shading)
        shading.set(qn("w:fill"), LABEL_FILL)


def _set_row_cant_split(row) -> None:
    row_properties = row._tr.get_or_add_trPr()
    if row_properties.find(qn("w:cantSplit")) is None:
        row_properties.append(OxmlElement("w:cantSplit"))


def _set_table_geometry(table) -> None:
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    table.autofit = False
    properties = table._tbl.tblPr

    width = properties.find(qn("w:tblW"))
    if width is None:
        width = OxmlElement("w:tblW")
        properties.append(width)
    width.set(qn("w:type"), "dxa")
    width.set(qn("w:w"), str(CONTENT_WIDTH_DXA))

    indent = properties.find(qn("w:tblInd"))
    if indent is None:
        indent = OxmlElement("w:tblInd")
        properties.append(indent)
    indent.set(qn("w:type"), "dxa")
    indent.set(qn("w:w"), "0")

    layout = properties.find(qn("w:tblLayout"))
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        properties.append(layout)
    layout.set(qn("w:type"), "fixed")

    margins = properties.find(qn("w:tblCellMar"))
    if margins is None:
        margins = OxmlElement("w:tblCellMar")
        properties.append(margins)
    for edge, value in (("top", 80), ("start", 100), ("bottom", 80), ("end", 100)):
        item = margins.find(qn(f"w:{edge}"))
        if item is None:
            item = OxmlElement(f"w:{edge}")
            margins.append(item)
        item.set(qn("w:w"), str(value))
        item.set(qn("w:type"), "dxa")

    borders = properties.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        properties.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = borders.find(qn(f"w:{edge}"))
        if border is None:
            border = OxmlElement(f"w:{edge}")
            borders.append(border)
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "8")
        border.set(qn("w:color"), BORDER_COLOR)

    grid = table._tbl.tblGrid
    for child in list(grid):
        grid.remove(child)
    for column_width in TABLE_COLUMN_WIDTHS:
        column = OxmlElement("w:gridCol")
        column.set(qn("w:w"), str(column_width))
        grid.append(column)

    for row in table._tbl.tr_lst:
        column_index = 0
        for cell in row.tc_lst:
            span_node = cell.tcPr.find(qn("w:gridSpan"))
            span = int(span_node.get(qn("w:val"))) if span_node is not None else 1
            cell_width = sum(TABLE_COLUMN_WIDTHS[column_index:column_index + span])
            width_node = cell.tcPr.find(qn("w:tcW"))
            if width_node is None:
                width_node = OxmlElement("w:tcW")
                cell.tcPr.insert(0, width_node)
            width_node.set(qn("w:type"), "dxa")
            width_node.set(qn("w:w"), str(cell_width))
            column_index += span


def _add_pair_row(table, label_a: str, value_a: str, label_b: str, value_b: str) -> None:
    row = table.add_row()
    _set_cell_text(row.cells[0], label_a, label=True)
    _set_cell_text(row.cells[1], value_a)
    _set_cell_text(row.cells[2], label_b, label=True)
    _set_cell_text(row.cells[3], value_b)
    _set_row_cant_split(row)


def _add_detail_row(table, label: str, value: str, *, allow_split: bool = False) -> None:
    row = table.add_row()
    detail = row.cells[1].merge(row.cells[3])
    _set_cell_text(row.cells[0], label, label=True)
    _set_cell_text(detail, value)
    if not allow_split:
        _set_row_cant_split(row)


def _add_page_number(paragraph, form: ManualApplicationForm) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    prefix = paragraph.add_run("第 ")
    _set_run_font(prefix, size=9, color=MUTED_COLOR)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "1"
    run.append(text)
    field.append(run)
    paragraph._p.append(field)
    suffix = paragraph.add_run(" 页")
    _set_run_font(suffix, size=9, color=MUTED_COLOR)
    encoded = base64.urlsafe_b64encode(
        json.dumps(
            form.model_dump(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).decode("ascii")
    metadata = paragraph.add_run(MANUAL_APPLICATION_METADATA_PREFIX + encoded)
    metadata_properties = metadata._element.get_or_add_rPr()
    metadata_properties.append(OxmlElement("w:vanish"))


def generate_manual_application(form: ManualApplicationForm) -> bytes:
    document = Document()
    document.core_properties.title = "依申请公开政府信息申请表"
    document.core_properties.subject = "历史件手动录入申请函"
    document.core_properties.author = "依申请公开政务信息辅助办理系统"

    section = document.sections[0]
    section.page_width = Twips(PAGE_WIDTH_DXA)
    section.page_height = Twips(PAGE_HEIGHT_DXA)
    section.top_margin = Twips(PAGE_MARGIN_DXA)
    section.right_margin = Twips(PAGE_MARGIN_DXA)
    section.bottom_margin = Twips(PAGE_MARGIN_DXA)
    section.left_margin = Twips(PAGE_MARGIN_DXA)
    section.header_distance = Twips(567)
    section.footer_distance = Twips(567)

    normal = document.styles["Normal"]
    normal.font.name = LATIN_FONT
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:ascii"), LATIN_FONT)
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), LATIN_FONT)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT_EAST_ASIA)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.25

    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(0)
    title.paragraph_format.space_after = Pt(12)
    title.paragraph_format.keep_with_next = True
    title_run = title.add_run("依申请公开政府信息申请表")
    _set_run_font(
        title_run,
        size=18,
        east_asia=LABEL_FONT_EAST_ASIA,
        bold=True,
        color="000000",
    )

    table = document.add_table(rows=0, cols=4)
    _add_detail_row(table, "申请人类型", form.applicant_type)
    if form.applicant_type == "单位":
        _add_detail_row(table, "单位名称", form.applicant)
        _add_pair_row(table, "负责人", form.representative, "联系人", form.contact_name)
    else:
        _add_pair_row(table, "姓名", form.applicant, "工作单位", form.work_unit)
        _add_pair_row(table, "证件名称", form.id_type, "证件号码", form.idcard)
    _add_pair_row(table, "联系电话", form.phone, "电子邮箱", form.email)
    _add_pair_row(table, "通信地址", form.address, "邮政编码", form.postcode)
    _add_detail_row(table, "申请内容", form.request_content, allow_split=True)
    _add_detail_row(table, "用途描述", form.purpose, allow_split=True)
    _add_detail_row(
        table,
        "信息提供格式",
        "、".join(form.preferred_formats) or "未选择",
    )
    _add_detail_row(
        table,
        "获取信息方式",
        "、".join(form.delivery_methods) or "未选择",
    )
    _add_pair_row(table, "签名（盖章）", form.signature, "申请日期", form.apply_date)
    _set_table_geometry(table)

    _add_page_number(section.footer.paragraphs[0], form)
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def read_manual_application(data: bytes) -> ManualApplicationForm | None:
    try:
        document = Document(io.BytesIO(data))
        for section in document.sections:
            for paragraph in section.footer.paragraphs:
                text = paragraph.text or ""
                marker_index = text.find(MANUAL_APPLICATION_METADATA_PREFIX)
                if marker_index < 0:
                    continue
                encoded = text[marker_index + len(MANUAL_APPLICATION_METADATA_PREFIX):]
                payload = json.loads(base64.urlsafe_b64decode(encoded).decode("utf-8"))
                return ManualApplicationForm.model_validate(payload)
    except Exception:
        return None
    return None
