"""
Ingest an existing technical disclosure the user already has on hand.

Users often arrive with a finished disclosure (docx/pdf) rather than a one-line
idea. We extract its plain text here so the workflow can assess whether it
already covers the first two stages (intake + disclosure) and, if so, jump the
user straight to search.

Only pdf/docx/md/txt/xlsx are accepted. Scanned pdfs (no text layer) yield
near-empty text, which we surface as a readable error rather than a silent
empty draft.
"""

from __future__ import annotations

import io

MAX_BYTES = 15 * 1024 * 1024          # 15 MB upload cap
_MIN_CHARS = 120                      # below this => unparseable / scanned


class IngestError(ValueError):
    """User-facing parse error (bad type, too big, or unreadable)."""


def _extract_docx(data: bytes) -> str:
    import docx  # python-docx
    doc = docx.Document(io.BytesIO(data))
    parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    # also pull table cells — disclosures often keep the header/fields in a table
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                t = (cell.text or "").strip()
                if t:
                    parts.append(t)
    return "\n".join(parts)


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")
    return "\n".join(pages)


def _extract_xlsx(data: bytes) -> str:
    """Flatten every sheet of an .xlsx into tab/newline text (values only)."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts: list[str] = []
    for ws in wb.worksheets:
        rows: list[str] = []
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v) for v in row]
            if any(c.strip() for c in cells):
                rows.append("\t".join(cells).rstrip("\t"))
        if rows:
            parts.append(f"【工作表：{ws.title}】\n" + "\n".join(rows))
    wb.close()
    return "\n\n".join(parts)


def _extract_plaintext(data: bytes) -> str:
    """Markdown / txt — already plain text; just decode tolerantly."""
    return data.decode("utf-8", "ignore")


def _extract_images_docx(data: bytes) -> list:
    """Return [(image_bytes, ext), ...] embedded in a docx (via package rels)."""
    import docx
    out = []
    doc = docx.Document(io.BytesIO(data))
    for rel in doc.part.rels.values():
        if "image" in (rel.reltype or ""):
            try:
                blob = rel.target_part.blob
                ext = (rel.target_ref.rsplit(".", 1)[-1] or "png").lower()
                if ext not in ("png", "jpg", "jpeg", "gif", "bmp"):
                    ext = "png"
                out.append((blob, ext))
            except Exception:
                continue
    return out


def _extract_images_pdf(data: bytes) -> list:
    from pypdf import PdfReader
    out = []
    reader = PdfReader(io.BytesIO(data))
    for page in reader.pages:
        try:
            for img in page.images:
                name = getattr(img, "name", "") or "img.png"
                ext = name.rsplit(".", 1)[-1].lower() if "." in name else "png"
                out.append((img.data, ext if ext in ("png", "jpg", "jpeg") else "png"))
        except Exception:
            continue
    return out


def extract_images(filename: str, data: bytes) -> list:
    """Extract embedded raster images from an uploaded docx/pdf.

    Returns [(bytes, ext), ...]; empty when none / unsupported. Never raises —
    figure extraction is best-effort and must not block text ingestion.
    """
    name = (filename or "").lower()
    try:
        if name.endswith(".docx"):
            return _extract_images_docx(data)
        if name.endswith(".pdf"):
            return _extract_images_pdf(data)
    except Exception:
        return []
    return []


def extract_text(filename: str, data: bytes) -> str:
    """Extract plain text from an uploaded pdf/docx/md/txt/xlsx. Raises IngestError."""
    if not data:
        raise IngestError("上传的文件为空。")
    if len(data) > MAX_BYTES:
        raise IngestError("文件过大（上限 15MB），请压缩或改传文字版。")
    name = (filename or "").lower()
    # md/txt/xlsx are already text-bearing → a short file is still valid; only
    # pdf/docx get the min-chars gate (near-empty there means a scanned image).
    scanned_gate = True
    if name.endswith(".docx"):
        text = _extract_docx(data)
    elif name.endswith(".pdf"):
        text = _extract_pdf(data)
    elif name.endswith(".xlsx"):
        text = _extract_xlsx(data); scanned_gate = False
    elif name.endswith((".md", ".markdown", ".txt")):
        text = _extract_plaintext(data); scanned_gate = False
    elif name.endswith(".doc"):
        raise IngestError("暂不支持旧版 .doc，请另存为 .docx 后再上传。")
    elif name.endswith(".xls"):
        raise IngestError("暂不支持旧版 .xls，请另存为 .xlsx 后再上传。")
    else:
        raise IngestError("仅支持 pdf / docx / md / txt / xlsx 格式。")
    text = (text or "").strip()
    if not text:
        raise IngestError("无法从该文件解析出任何文字内容。")
    if scanned_gate and len(text) < _MIN_CHARS:
        raise IngestError("无法解析出文字内容（可能是扫描件/图片版），请改传文字版 pdf 或 docx。")
    return text


# --------------------------------------------------------------------------- #
# 内嵌批注抽取（docx 修订批注 / pdf 高亮·便签）→ 导入我们的批注板块
# 只搬运用户/代理师自己写的批注，不生成任何内容 —— 反捏造无关。
# 每条返回 {"quote": 被批注的原文, "note": 批注内容, "author": 作者, "page": 页码(可空)}
# --------------------------------------------------------------------------- #
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _extract_comments_docx(data: bytes) -> list[dict]:
    import zipfile
    from lxml import etree

    out: list[dict] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        if "word/comments.xml" not in names:
            return []
        croot = etree.fromstring(z.read("word/comments.xml"))
        # 批注正文（含作者）按 w:id 索引
        meta: dict[str, dict] = {}
        for c in croot.findall(f"{{{_W}}}comment"):
            cid = c.get(f"{{{_W}}}id")
            author = c.get(f"{{{_W}}}author") or ""
            note = "".join(c.itertext()).strip()
            meta[cid] = {"author": author, "note": note}
        # 锚定原文：在 document.xml 里按文档顺序流式扫描 range 起止，
        # 把 commentRangeStart..End 之间的 w:t 文本累加给对应 id。
        quotes: dict[str, list[str]] = {}
        active: set[str] = set()
        droot = etree.fromstring(z.read("word/document.xml"))
        for el in droot.iter():
            tag = etree.QName(el).localname
            if tag == "commentRangeStart":
                cid = el.get(f"{{{_W}}}id")
                active.add(cid); quotes.setdefault(cid, [])
            elif tag == "commentRangeEnd":
                active.discard(el.get(f"{{{_W}}}id"))
            elif tag == "t" and active:
                for cid in active:
                    quotes.setdefault(cid, []).append(el.text or "")
    for cid, m in meta.items():
        if not m["note"]:
            continue
        out.append({
            "quote": "".join(quotes.get(cid, [])).strip(),
            "note": m["note"], "author": m["author"], "page": None,
        })
    return out


def _text_under_pdf_annot(page, annot) -> str:
    """高亮/下划线/删除线类批注：据 quadpoints 顶点取被标记的原文。"""
    import fitz
    verts = annot.vertices
    if not verts:
        return (page.get_textbox(annot.rect) or "").strip()
    parts: list[str] = []
    for i in range(0, len(verts) - 3, 4):      # 每 4 个顶点 = 一行 quad
        try:
            r = fitz.Quad(verts[i:i + 4]).rect
            parts.append(page.get_textbox(r) or "")
        except Exception:
            continue
    return " ".join(p.strip() for p in parts if p.strip()).strip()


def _extract_comments_pdf(data: bytes) -> list[dict]:
    import fitz

    out: list[dict] = []
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        # 有 quadpoints 的标记类批注（高亮8/下划线9/波浪10/删除线11）取被标记原文；
        # 便签(Text0)/自由文本(FreeText2)等只取批注文字。
        _MARK = {8, 9, 10, 11}
        for pno in range(doc.page_count):
            page = doc[pno]
            annots = page.annots()
            if not annots:
                continue
            for a in annots:
                info = a.info or {}
                note = (info.get("content") or "").strip()
                author = (info.get("title") or "").strip()
                quote = _text_under_pdf_annot(page, a) if a.type[0] in _MARK else ""
                if not note and not quote:
                    continue
                out.append({"quote": quote, "note": note, "author": author, "page": pno + 1})
    finally:
        doc.close()
    return out


def extract_comments(filename: str, data: bytes) -> list[dict]:
    """抽取上传文件里内嵌的批注（docx 修订批注 / pdf 高亮·便签）。
    失败/无批注时返回 []（不影响主流程）。"""
    name = (filename or "").lower()
    try:
        if name.endswith(".docx"):
            return _extract_comments_docx(data)
        if name.endswith(".pdf"):
            return _extract_comments_pdf(data)
    except Exception:
        return []
    return []
