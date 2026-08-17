"""定稿答复函与办结材料包导出。"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Pt, RGBColor
from lxml import etree

from . import storage


class FinalDocumentNotFound(LookupError):
    pass


class InvalidFinalDocument(ValueError):
    pass


class AttachmentResolutionError(ValueError):
    pass


class AttachmentNotFound(LookupError):
    pass


class PackageTooLarge(ValueError):
    pass


class _DocumentTextParser(HTMLParser):
    _BREAK_TAGS = {"br", "div", "p", "li", "tr", "h1", "h2", "h3", "h4"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def _break(self) -> None:
        if self.parts and self.parts[-1] != "\n":
            self.parts.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._BREAK_TAGS:
            self._break()

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._BREAK_TAGS:
            self._break()

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        value = "".join(self.parts).replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.rstrip() for line in value.split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


class _DocxBodyParser(HTMLParser):
    """把可编辑正文解析成安全的段落和行内格式，不执行或复制 HTML。"""

    _BLOCKS = {"p", "div", "li"}
    _CLASS_ALIASES = {
        "letter-number": "letter-number",
        "letter-recipient": "letter-recipient",
        "letter-intro": "letter-intro",
        "letter-item-heading": "letter-item-heading",
        "letter-paragraph": "letter-paragraph",
        "letter-remedy": "letter-remedy",
        "letter-signature": "letter-signature",
        "letter-contact": "letter-contact",
        "letter-attachments-heading": "letter-attachments-heading",
        "letter-attachment-item": "letter-attachment-item",
        "assist-query-number": "letter-number",
        "assist-query-recipient": "letter-recipient",
        "assist-query-paragraph": "letter-paragraph",
        "third-party-number": "letter-number",
        "third-party-recipient": "letter-recipient",
        "third-party-paragraph": "letter-paragraph",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        self.inline_stack: list[tuple[str, str]] = []
        self.skip_depth = 0
        self.signature_depth = 0
        self.signature_paragraph_index = 0

    @staticmethod
    def _attrs(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {str(key).lower(): str(value or "") for key, value in attrs}

    def _start_paragraph(self, class_name: str = "", *, explicit: bool = False) -> None:
        self._finish_paragraph()
        self.current = {"class": class_name, "explicit": explicit, "runs": []}

    def _finish_paragraph(self) -> None:
        if not self.current:
            return
        runs = self.current["runs"]
        if runs and any(run.get("text") or run.get("break") for run in runs):
            self.paragraphs.append(self.current)
        self.current = None

    def _ensure_paragraph(self) -> dict[str, Any]:
        if self.current is None:
            self.current = {"class": "", "explicit": False, "runs": []}
        return self.current

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        source = tag.lower()
        values = self._attrs(attrs)
        if self.skip_depth:
            self.skip_depth += 1
            return
        classes = values.get("class", "").split()
        if source == "h1" and (
            "assist-query-title" in classes or "third-party-title" in classes
        ):
            self._finish_paragraph()
            self.skip_depth = 1
            return
        if source == "div" and (
            "assist-query-signature" in classes
            or "third-party-signature" in classes
        ):
            self._finish_paragraph()
            self.signature_depth += 1
            self.signature_paragraph_index = 0
            return
        if source in self._BLOCKS:
            raw_class = next(
                (value for value in classes if value in self._CLASS_ALIASES), ""
            )
            class_name = self._CLASS_ALIASES.get(raw_class, "")
            if self.signature_depth and source == "p":
                class_name = (
                    "letter-signature"
                    if self.signature_paragraph_index == 0
                    else "letter-signature-date"
                )
                self.signature_paragraph_index += 1
            self._start_paragraph(class_name, explicit=True)
            return
        if source == "br":
            current = self._ensure_paragraph()
            if current["explicit"]:
                current["runs"].append({"break": True})
            else:
                self._finish_paragraph()
            return
        if source in {"strong", "b", "em", "i", "u"}:
            self.inline_stack.append((source, ""))
            return
        if source == "a":
            href = values.get("href", "").strip()
            self.inline_stack.append((source, href if href.startswith(("https://", "http://")) else ""))

    def handle_endtag(self, tag: str) -> None:
        source = tag.lower()
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if source == "div" and self.signature_depth:
            self._finish_paragraph()
            self.signature_depth -= 1
            return
        if source in self._BLOCKS:
            self._finish_paragraph()
            return
        for index in range(len(self.inline_stack) - 1, -1, -1):
            if self.inline_stack[index][0] == source:
                self.inline_stack.pop(index)
                break

    def handle_data(self, data: str) -> None:
        if self.skip_depth or not data or (self.current is None and not data.strip()):
            return
        current = self._ensure_paragraph()
        if not current["runs"]:
            data = data.lstrip("\u3000")
        tags = {tag for tag, _ in self.inline_stack}
        href = next((value for tag, value in reversed(self.inline_stack) if tag == "a"), "")
        current["runs"].append({
            "text": data,
            "bold": bool(tags & {"strong", "b"}),
            "italic": bool(tags & {"em", "i"}),
            "underline": "u" in tags,
            "href": href,
        })

    def blocks(self) -> list[dict[str, Any]]:
        self._finish_paragraph()
        recipient_seen = False
        for paragraph in self.paragraphs:
            if paragraph["class"] == "letter-recipient":
                recipient_seen = True
                continue
            if paragraph["class"]:
                continue
            text = "".join(run.get("text", "") for run in paragraph["runs"]).strip()
            if not recipient_seen and text.endswith(("：", ":")):
                paragraph["class"] = "letter-recipient"
                recipient_seen = True
            else:
                paragraph["class"] = "letter-paragraph"
        return self.paragraphs


def load_final_document(conn, case_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT id,case_id,doc_type,open_type,title,body,attach,adopted,status,editor,created_at
           FROM documents
           WHERE case_id=? AND status='定稿'
           ORDER BY id DESC LIMIT 1""",
        (case_id,),
    ).fetchone()
    if not row or not (row["body"] or "").strip():
        raise FinalDocumentNotFound("该办件暂无定稿答复函")
    return dict(row)


def _json_list(value: Any, label: str) -> list[Any]:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise InvalidFinalDocument(f"定稿文书的{label}记录无效") from exc
    if not isinstance(parsed, list):
        raise InvalidFinalDocument(f"定稿文书的{label}记录必须是数组")
    return parsed


def _plain_text(body: str) -> str:
    parser = _DocumentTextParser()
    parser.feed(body or "")
    parser.close()
    return parser.text()


def _merge_item_response_blocks(
    blocks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep each item heading and its consecutive response blocks in one paragraph."""
    merged: list[dict[str, Any]] = []
    current_item: dict[str, Any] | None = None
    for block in blocks:
        if block["class"] == "letter-item-heading":
            current_item = {**block, "runs": list(block["runs"])}
            merged.append(current_item)
            continue
        if current_item is not None and block["class"] == "letter-paragraph":
            current_item["runs"].extend(block["runs"])
            continue
        current_item = None
        merged.append(block)
    return merged


def build_word_document(document: dict[str, Any]) -> bytes:
    """生成真实 DOCX，并按已发文答复函样本排版已定稿的可编辑正文。"""
    title = str(document.get("title") or "答复函").strip() or "答复函"
    return _build_word_document(
        document,
        title=title,
        subject="政府信息公开答复函",
    )


def build_assist_word_document(document: dict[str, Any]) -> bytes:
    """按答复函的正式 Word 版式导出协助查询函。"""
    if not str(document.get("body") or "").strip():
        raise InvalidFinalDocument("协助查询函正文为空，不能下载")
    return _build_word_document(
        document,
        title="协助查询函",
        subject="政府信息公开协助查询函",
    )


def build_third_party_word_document(document: dict[str, Any]) -> bytes:
    """按答复函的正式 Word 版式导出征求第三方意见函。"""
    if not str(document.get("body") or "").strip():
        raise InvalidFinalDocument("征求第三方意见函正文为空，不能下载")
    return _build_word_document(
        document,
        title="征求第三方意见函",
        subject="政府信息公开征求第三方意见函",
    )


def _build_word_document(
    document: dict[str, Any],
    *,
    title: str,
    subject: str,
) -> bytes:
    parser = _DocxBodyParser()
    parser.feed(str(document.get("body") or ""))
    parser.close()
    blocks = _merge_item_response_blocks(parser.blocks())
    attachments = list(dict.fromkeys(
        str(value or "").strip()
        for value in _json_list(document.get("attach"), "附件")
        if str(value or "").strip()
    ))
    has_attachment_section = any(
        block["class"] == "letter-attachments-heading" for block in blocks
    )
    if attachments and not has_attachment_section:
        attachment_blocks = [{
            "class": "letter-attachments-heading",
            "explicit": True,
            "runs": [{"text": "附件："}],
        }]
        attachment_blocks.extend({
            "class": "letter-attachment-item",
            "explicit": True,
            "runs": [{"text": f"{index}. {name}"}],
        } for index, name in enumerate(attachments, 1))
        signature_index = next(
            (
                index for index, block in enumerate(blocks)
                if block["class"] == "letter-signature"
            ),
            len(blocks),
        )
        blocks[signature_index:signature_index] = attachment_blocks

    word = Document()
    section = word.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.54)
    section.bottom_margin = Cm(2.54)
    section.left_margin = Cm(3.175)
    section.right_margin = Cm(3.175)
    section.header_distance = Cm(0)
    section.footer_distance = Cm(0)
    _set_document_grid(section)
    _set_document_language(word)

    normal = word.styles["Normal"]
    normal.font.name = "仿宋"
    normal.font.size = Pt(16)
    normal_r_pr = normal.element.get_or_add_rPr()
    _set_rfonts(normal_r_pr.get_or_add_rFonts(), "仿宋")
    _set_run_language(normal_r_pr)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = Pt(20)
    normal.paragraph_format.widow_control = False

    title_paragraph = word.add_paragraph()
    title_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_format = title_paragraph.paragraph_format
    title_format.line_spacing = Pt(30)
    title_format.space_before = Pt(0)
    title_format.space_after = Pt(16)
    title_format.keep_with_next = True
    title_format.keep_together = True
    title_run = title_paragraph.add_run(title)
    _format_run(title_run, bold=True, font_name="宋体", font_size=18)

    for block in blocks:
        if block["class"] == "letter-signature":
            for index, runs in enumerate(_split_runs_at_breaks(block["runs"])):
                paragraph = word.add_paragraph()
                _format_paragraph(
                    paragraph,
                    "letter-signature" if index == 0 else "letter-signature-date",
                )
                _append_runs(paragraph, runs, strip_seal=True)
            continue
        paragraph = word.add_paragraph()
        _format_paragraph(paragraph, block["class"])
        _append_runs(paragraph, block["runs"])

    word.core_properties.title = title
    word.core_properties.subject = subject
    output = io.BytesIO()
    word.save(output)
    return _with_cjk_font_table(output.getvalue(), ("宋体", "仿宋"))


def _format_run(
    run,
    *,
    bold: bool = False,
    italic: bool = False,
    underline: bool = False,
    font_name: str = "仿宋",
    font_size: int = 16,
) -> None:
    run.bold = bold
    run.italic = italic
    run.underline = underline
    run.font.name = font_name
    run.font.size = Pt(font_size)
    r_pr = run._element.get_or_add_rPr()
    _set_rfonts(r_pr.get_or_add_rFonts(), font_name)
    _set_run_language(r_pr)
    _set_rpr_value(r_pr, "w:bCs", "1" if bold else "0")
    _set_rpr_value(r_pr, "w:iCs", "1" if italic else "0")
    _set_rpr_value(r_pr, "w:color", "000000")
    _set_rpr_value(r_pr, "w:kern", "0")
    _set_rpr_value(r_pr, "w:spacing", "0")
    _set_rpr_value(r_pr, "w:szCs", str(font_size * 2))


def _set_rfonts(r_fonts, font_name: str) -> None:
    for slot in ("ascii", "hAnsi", "eastAsia", "cs"):
        r_fonts.set(qn(f"w:{slot}"), font_name)
    r_fonts.set(qn("w:hint"), "eastAsia")


def _set_run_language(r_pr) -> None:
    language = r_pr.find(qn("w:lang"))
    if language is None:
        language = OxmlElement("w:lang")
        r_pr.append(language)
    language.set(qn("w:val"), "zh-CN")
    language.set(qn("w:eastAsia"), "zh-CN")
    language.set(qn("w:bidi"), "ar-SA")


def _set_rpr_value(r_pr, tag: str, value: str) -> None:
    element = r_pr.find(qn(tag))
    if element is None:
        element = OxmlElement(tag)
        r_pr.append(element)
    element.set(qn("w:val"), value)


def _with_cjk_font_table(payload: bytes, font_names: tuple[str, ...]) -> bytes:
    source = io.BytesIO(payload)
    target = io.BytesIO()
    with zipfile.ZipFile(source, "r") as incoming, zipfile.ZipFile(
        target, "w", compression=zipfile.ZIP_DEFLATED
    ) as outgoing:
        for info in incoming.infolist():
            data = incoming.read(info.filename)
            if info.filename == "word/fontTable.xml":
                root = etree.fromstring(data)
                existing = {
                    node.get(qn("w:name"))
                    for node in root.findall(qn("w:font"))
                }
                for font_name in font_names:
                    if font_name in existing:
                        continue
                    font = etree.SubElement(root, qn("w:font"))
                    font.set(qn("w:name"), font_name)
                    for tag, value in (
                        ("w:charset", "86"),
                        ("w:family", "auto"),
                        ("w:pitch", "default"),
                    ):
                        child = etree.SubElement(font, qn(tag))
                        child.set(qn("w:val"), value)
                data = etree.tostring(
                    root,
                    xml_declaration=True,
                    encoding="UTF-8",
                    standalone=True,
                )
            outgoing.writestr(info, data)
    return target.getvalue()


def _set_document_grid(section) -> None:
    doc_grid = section._sectPr.find(qn("w:docGrid"))
    if doc_grid is None:
        doc_grid = OxmlElement("w:docGrid")
        section._sectPr.append(doc_grid)
    doc_grid.set(qn("w:type"), "lines")
    doc_grid.set(qn("w:linePitch"), "312")
    doc_grid.set(qn("w:charSpace"), "0")


def _set_document_language(word) -> None:
    settings = word.settings.element
    theme_font_lang = settings.find(qn("w:themeFontLang"))
    if theme_font_lang is None:
        theme_font_lang = OxmlElement("w:themeFontLang")
        settings.append(theme_font_lang)
    theme_font_lang.set(qn("w:val"), "zh-CN")
    theme_font_lang.set(qn("w:eastAsia"), "zh-CN")


def _set_first_line_chars(paragraph, value: int = 200) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    indent = p_pr.find(qn("w:ind"))
    if indent is None:
        indent = OxmlElement("w:ind")
        p_pr.append(indent)
    for attribute in ("firstLine", "hanging", "hangingChars"):
        indent.attrib.pop(qn(f"w:{attribute}"), None)
    indent.set(qn("w:firstLineChars"), str(value))


def _set_east_asian_paragraph_layout(paragraph) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    for tag in ("w:kinsoku", "w:overflowPunct", "w:autoSpaceDE", "w:snapToGrid"):
        element = p_pr.find(qn(tag))
        if element is None:
            element = OxmlElement(tag)
            p_pr.append(element)
        element.set(qn("w:val"), "1")


def _split_runs_at_breaks(runs: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    lines: list[list[dict[str, Any]]] = [[]]
    for item in runs:
        if item.get("break"):
            lines.append([])
        else:
            lines[-1].append(item)
    return [line for line in lines if any(item.get("text") for item in line)]


def _append_runs(
    paragraph,
    runs: list[dict[str, Any]],
    *,
    strip_seal: bool = False,
) -> None:
    for item in runs:
        if item.get("break"):
            paragraph.add_run().add_break()
            continue
        text = str(item.get("text") or "")
        if strip_seal:
            text = text.replace("（盖章）", "").replace("(盖章)", "")
        if not text:
            continue
        run = paragraph.add_run(text)
        _format_run(run)
        if item.get("href"):
            _wrap_hyperlink(paragraph, run, item["href"])


def _format_paragraph(paragraph, class_name: str) -> None:
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(0)
    fmt.space_after = Pt(0)
    fmt.line_spacing = Pt(20)
    fmt.widow_control = False
    fmt.keep_together = False
    fmt.keep_with_next = False
    _set_east_asian_paragraph_layout(paragraph)
    if class_name == "letter-number":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        fmt.keep_together = True
        fmt.keep_with_next = True
    elif class_name == "letter-recipient":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        fmt.keep_together = True
        fmt.keep_with_next = True
    elif class_name == "letter-attachments-heading":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        _set_first_line_chars(paragraph)
        fmt.space_before = Pt(20)
        fmt.keep_together = True
        fmt.keep_with_next = True
    elif class_name == "letter-attachment-item":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        _set_first_line_chars(paragraph)
    elif class_name == "letter-signature":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        fmt.space_before = Pt(20)
        fmt.keep_together = True
        fmt.keep_with_next = True
    elif class_name == "letter-signature-date":
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        fmt.keep_together = True
        fmt.keep_with_next = True
    else:
        _set_first_line_chars(paragraph)
        if class_name == "letter-contact":
            fmt.space_before = Pt(20)

def _wrap_hyperlink(paragraph, run, href: str) -> None:
    relationship_id = paragraph.part.relate_to(
        href,
        RELATIONSHIP_TYPE.HYPERLINK,
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)
    run.font.color.rgb = RGBColor(0x05, 0x63, 0xC1)
    run.underline = True
    paragraph._p.remove(run._r)
    hyperlink.append(run._r)
    paragraph._p.append(hyperlink)


def _safe_archive_name(value: str) -> str:
    cleaned = "".join(ch for ch in value if ch not in '\\/:*?"<>|' and ord(ch) >= 32)
    return cleaned.strip().strip(".")[:80] or "材料"


def assist_letter_word_filename(document: dict[str, Any]) -> str:
    target_name = str(document.get("target_name") or "").strip()
    if not target_name:
        title = str(document.get("title") or "").strip()
        match = re.match(r"^协助查询函（致(.+)）$", title)
        target_name = str(match.group(1) if match else "").strip()
    suffix = f"-{_safe_archive_name(target_name)}" if target_name else ""
    return f"协助查询函{suffix}.docx"


def third_party_letter_word_filename(document: dict[str, Any]) -> str:
    recipient_name = str(document.get("recipient_name") or "").strip()
    suffix = f"-{_safe_archive_name(recipient_name)}" if recipient_name else ""
    return f"征求第三方意见函{suffix}.docx"


def build_assist_word_package(letters: list[dict[str, Any]]) -> bytes:
    if not letters:
        raise InvalidFinalDocument("本件没有可下载的协助查询函")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for index, letter in enumerate(letters, 1):
            target_name = str(letter.get("target_name") or "").strip()
            label = _safe_archive_name(target_name) if target_name else "协助查询单位"
            archive.writestr(
                f"函件{index}-{label}.docx",
                build_assist_word_document(letter),
            )
    return buffer.getvalue()


def build_external_letter_package(
    assist_letters: list[dict[str, Any]],
    third_party_letter: dict[str, Any] | None,
) -> bytes:
    """打包单个受理下的全部外部函件，保留各函件既有 Word 版式。"""
    documents: list[tuple[str, bytes]] = []
    for letter in assist_letters:
        documents.append((
            assist_letter_word_filename(letter),
            build_assist_word_document(letter),
        ))
    if third_party_letter:
        documents.append((
            third_party_letter_word_filename(third_party_letter),
            build_third_party_word_document(third_party_letter),
        ))
    if not documents:
        raise InvalidFinalDocument("本受理没有可下载的外部函件")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for index, (filename, payload) in enumerate(documents, 1):
            archive.writestr(f"{index}-{filename}", payload)
    return buffer.getvalue()


def _safe_attachment_path(data_root: Path, relative_path: str) -> Path:
    if storage.remote_enabled():
        try:
            candidate = storage.materialize(relative_path)
        except (OSError, storage.StorageError) as exc:
            raise AttachmentResolutionError("工作站附件存储暂不可用") from exc
        if not candidate.is_file():
            raise AttachmentResolutionError("附件原文件不存在")
        return candidate
    rel = Path(relative_path)
    if rel.is_absolute():
        raise AttachmentResolutionError("附件路径不是受管的相对路径")
    root = data_root.resolve()
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise AttachmentResolutionError("附件路径超出受管数据目录") from exc
    if not candidate.is_file():
        raise AttachmentResolutionError("附件原文件不存在")
    return candidate


def _valid_link(value: Any) -> str:
    link = str(value or "").strip().replace("\r", "").replace("\n", "")
    return link if link.startswith(("https://", "http://")) else ""


def _attachment_names(document: dict[str, Any], *, unique: bool) -> list[str]:
    raw_names = _json_list(document.get("attach"), "附件")
    names = [str(name).strip() for name in raw_names if str(name).strip()]
    return list(dict.fromkeys(names)) if unique else names


def _adopted_attachments(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    adopted = [
        item
        for item in _json_list(document.get("adopted"), "采纳依据")
        if isinstance(item, dict)
    ]
    return {
        str(item.get("title") or "").strip(): item
        for item in adopted
        if str(item.get("title") or "").strip()
    }


def _resolve_attachment(
    conn,
    name: str,
    adopted_item: dict[str, Any],
    *,
    data_root: Path,
    shared_owner: str | None,
) -> tuple[str, Path | str, str]:
    kb_id = adopted_item.get("kb_id")
    owner_clause = " AND k.uploaded_by=?" if shared_owner is not None else ""
    owner_params = [shared_owner] if shared_owner is not None else []
    if kb_id is not None:
        rows = conn.execute(
            """SELECT k.id,k.kind,k.name,k.url,k.orig_file,p.name AS project_name
               FROM kb_items k
               LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id
               WHERE k.id=? AND k.kind='share'
               AND k.orig_file IS NOT NULL AND trim(k.orig_file)!=''"""
            + owner_clause,
            [kb_id, *owner_params],
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT k.id,k.kind,k.name,k.url,k.orig_file,p.name AS project_name
               FROM kb_items k
               LEFT JOIN shared_material_projects p ON p.id=k.shared_project_id
               WHERE k.name=? AND k.kind='share'
               AND k.orig_file IS NOT NULL AND trim(k.orig_file)!=''
            """ + owner_clause + " ORDER BY k.id",
            [name, *owner_params],
        ).fetchall()
    if len(rows) > 1:
        raise AttachmentResolutionError(f"附件「{name}」匹配到多个原文件，无法安全下载")
    if rows:
        return (
            "file",
            _safe_attachment_path(data_root, rows[0]["orig_file"]),
            (rows[0]["project_name"] or "").strip(),
        )
    link = _valid_link(adopted_item.get("url"))
    if link:
        return "link", link, ""
    raise AttachmentResolutionError(f"附件「{name}」无法唯一定位原文件或公开链接")


def resolve_attachment_file(
    conn,
    document: dict[str, Any],
    attachment_number: int,
    *,
    data_root: Path,
    shared_owner: str | None = None,
) -> tuple[str, bytes]:
    """Resolve one displayed attachment number to its original file bytes."""
    names = _attachment_names(document, unique=False)
    if attachment_number < 1 or attachment_number > len(names):
        raise AttachmentNotFound("随函附件不存在")
    name = names[attachment_number - 1]
    adopted_by_title = _adopted_attachments(document)
    kind, target, _project_name = _resolve_attachment(
        conn,
        name,
        adopted_by_title.get(name) or {},
        data_root=data_root,
        shared_owner=shared_owner,
    )
    if kind != "file" or not isinstance(target, Path):
        raise AttachmentResolutionError(f"附件「{name}」是公开链接，不能作为文件下载")
    safe_name = _safe_archive_name(name)
    suffix = target.suffix.lower()
    filename = safe_name if not suffix or safe_name.lower().endswith(suffix) else safe_name + suffix
    return filename, target.read_bytes()


def build_package(
    conn,
    document: dict[str, Any],
    *,
    data_root: Path,
    max_uncompressed_bytes: int,
    shared_owner: str | None = None,
) -> tuple[bytes, int, int]:
    """生成答复函、唯一定位的本地附件和公开链接清单。"""
    if max_uncompressed_bytes < 1:
        raise ValueError("材料包大小上限必须大于 0")

    names = _attachment_names(document, unique=True)
    adopted = [item for item in _json_list(document.get("adopted"), "采纳依据") if isinstance(item, dict)]
    adopted_by_title = _adopted_attachments(document)

    word = build_word_document(document)
    total = len(word)
    local_files: list[tuple[str, bytes]] = []
    links: list[tuple[str, str]] = []
    linked_titles: set[str] = set()

    for index, name in enumerate(names, 1):
        adopted_item = adopted_by_title.get(name) or {}
        kind, target, project_name = _resolve_attachment(
            conn,
            name,
            adopted_item,
            data_root=data_root,
            shared_owner=shared_owner,
        )
        if kind == "file" and isinstance(target, Path):
            source = target
            payload = source.read_bytes()
            total += len(payload)
            if total > max_uncompressed_bytes:
                raise PackageTooLarge("办结材料包超过允许的未压缩大小")
            suffix = source.suffix.lower()
            display_name = _safe_archive_name(name)
            if suffix and not display_name.lower().endswith(suffix):
                display_name += suffix
            file_name = f"附件{index}-{display_name}"
            archive_name = (
                f"{_safe_archive_name(project_name)}/{file_name}"
                if project_name else file_name
            )
            local_files.append((archive_name, payload))
            continue

        if kind == "link" and isinstance(target, str):
            links.append((name, target))
            linked_titles.add(name)
            continue

    # 主动公开链接是获取途径，不是随函附件；仅编排器明确标记为交付链接时单列导出。
    for item in adopted:
        name = str(item.get("title") or "").strip()
        link = _valid_link(item.get("url"))
        if item.get("delivery") is True and name and link and name not in linked_titles:
            links.append((name, link))
            linked_titles.add(name)

    link_text = ""
    if links:
        link_text = "公开链接清单\n\n" + "\n".join(
            f"{index}. {name}\n   {url}" for index, (name, url) in enumerate(links, 1)
        )
        total += len(link_text.encode("utf-8"))
        if total > max_uncompressed_bytes:
            raise PackageTooLarge("办结材料包超过允许的未压缩大小")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("答复函.docx", word)
        for archive_name, payload in local_files:
            archive.writestr(archive_name, payload)
        if link_text:
            archive.writestr("公开链接清单.txt", link_text.encode("utf-8"))
    return buffer.getvalue(), len(local_files), len(links)
