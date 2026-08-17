"""文档解析入库模块。
把上传的真实文件（PDF/Word/Excel/txt/md）解析出纯文本、做中文友好切片，
返回带元信息的 chunks，供上层写入 kb_chunks 表 + 预留向量索引钩子。

依赖（venv 已装）：pypdf / python-docx / openpyxl；旧版 DOC 由 LibreOffice
（macOS 本地可回退 textutil）确定性转换为 DOCX 后复用同一解析链路。
硬约束：不 import torch / sentence_transformers / modelscope；密钥不进代码。"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

# 允许的扩展名 → 逻辑类型（也用于 kb_items.category 展示）
ALLOWED_EXT = {
    ".pdf": "PDF",
    ".doc": "Word",
    ".docx": "Word",
    ".xlsx": "Excel",
    ".xls": "Excel",
    ".txt": "Text",
    ".md": "Text",
    # 图片走 OCR（RapidOCR），扫描件/照片可识别
    ".png": "图片",
    ".jpg": "图片",
    ".jpeg": "图片",
    ".bmp": "图片",
    ".tif": "图片",
    ".tiff": "图片",
    ".webp": "图片",
}

# 切片参数：中文按字符数计；带重叠，保证语义连续
CHUNK_SIZE = 400        # 目标每片约 400 字
CHUNK_OVERLAP = 60      # 相邻片重叠 60 字
MAX_FILE_BYTES = 50 * 1024 * 1024  # 50MB 上限，与资料共享页提示一致


class IngestError(ValueError):
    """解析类错误（非法类型 / 空内容 / 解析失败），上层可映射为 HTTP 400。"""


def ext_of(filename: str) -> str:
    name = (filename or "").lower().strip()
    idx = name.rfind(".")
    return name[idx:] if idx >= 0 else ""


def is_allowed(filename: str) -> bool:
    return ext_of(filename) in ALLOWED_EXT


# ---------------- 各格式抽取 ----------------
def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages:
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        if t.strip():
            parts.append(t)
    text = "\n".join(parts)
    # 文字型 PDF 抽到内容直接返回；否则可能是扫描件/图片型 PDF → 回退 OCR
    if text.strip():
        return text
    try:
        from . import ocr
        if ocr.available():
            return ocr.pdf_to_text(data)
    except Exception:
        pass
    return text


def _extract_image(data: bytes) -> str:
    """图片文件 → OCR 文本。OCR 不可用时交给标题兜底索引。"""
    from . import ocr
    if not ocr.available():
        return ""
    try:
        return ocr.image_to_text(data)
    except Exception:
        return ""


def _extract_docx(data: bytes) -> str:
    import docx  # python-docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = docx.Document(io.BytesIO(data))
    parts = []
    blocks = doc.iter_inner_content() if hasattr(doc, "iter_inner_content") else [
        *doc.paragraphs,
        *doc.tables,
    ]
    for block in blocks:
        if isinstance(block, Paragraph):
            text = (block.text or "").strip()
            if text:
                parts.append(text)
            continue
        if not isinstance(block, Table):
            continue
        for row in block.rows:
            cells = []
            seen_cells = set()
            for cell in row.cells:
                cell_key = id(cell._tc)
                if cell_key in seen_cells:
                    continue
                seen_cells.add(cell_key)
                text = (cell.text or "").strip()
                if text:
                    cells.append(text)
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _word_converter() -> tuple[str, str]:
    """Resolve a legacy Word converter without invoking a shell."""
    configured = os.getenv("YSGK_WORD_CONVERTER", "").strip()
    candidates = []
    if configured:
        resolved = shutil.which(configured)
        if resolved:
            candidates.append(resolved)
        elif Path(configured).is_file():
            candidates.append(configured)
        else:
            raise IngestError(f"旧版 Word 转换程序不存在：{configured}")
    else:
        for name in ("soffice", "libreoffice"):
            resolved = shutil.which(name)
            if resolved:
                candidates.append(resolved)
        mac_soffice = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
        if mac_soffice.is_file():
            candidates.append(str(mac_soffice))
        textutil = shutil.which("textutil")
        if textutil:
            candidates.append(textutil)
    if not candidates:
        raise IngestError(
            "旧版 Word (.doc) 转换组件未安装；请安装 LibreOffice Writer 后重试"
        )
    executable = candidates[0]
    engine = "textutil" if Path(executable).name.lower() == "textutil" else "libreoffice"
    return executable, engine


def _legacy_doc_input_filter(data: bytes) -> str:
    """Return a LibreOffice input filter for text-based files named .doc."""
    prefix = data[:8192]
    decoded = ""
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            decoded = prefix.decode(encoding).lstrip().lower()
            break
        except UnicodeError:
            continue
    if decoded.startswith("{\\rtf"):
        return "Rich Text Format"
    if decoded.startswith("<!doctype html") or decoded.startswith("<html"):
        return "HTML (StarWriter)"
    return ""


def convert_legacy_doc(data: bytes) -> tuple[bytes, str]:
    """Convert legacy OLE/RTF Word bytes to DOCX for the existing parser."""
    if not data:
        raise IngestError("空文件")
    if zipfile.is_zipfile(io.BytesIO(data)):
        return data, "docx-compatible"

    executable, engine = _word_converter()
    try:
        with tempfile.TemporaryDirectory(prefix="legacy-word-") as temp_dir:
            root = Path(temp_dir)
            source = root / "source.doc"
            output = root / "source.docx"
            source.write_bytes(data)
            if engine == "textutil":
                command = [
                    executable,
                    "-convert",
                    "docx",
                    "-output",
                    str(output),
                    "--",
                    str(source),
                ]
            else:
                profile = root / "libreoffice-profile"
                xdg_dirs = {
                    "XDG_CACHE_HOME": root / "cache",
                    "XDG_CONFIG_HOME": root / "config",
                    "XDG_DATA_HOME": root / "local-share",
                }
                for directory in xdg_dirs.values():
                    directory.mkdir()
                command = [
                    executable,
                    "--headless",
                    "--nologo",
                    "--nodefault",
                    "--nofirststartwizard",
                    "--norestore",
                    f"-env:UserInstallation={profile.as_uri()}",
                ]
                input_filter = _legacy_doc_input_filter(data)
                if input_filter:
                    command.append(f"--infilter={input_filter}")
                command.extend(
                    ["--convert-to", "docx", "--outdir", str(root), str(source)]
                )
            process_env = os.environ.copy()
            if engine == "libreoffice":
                process_env.update(
                    {name: str(path) for name, path in xdg_dirs.items()}
                )
                process_env["SAL_USE_VCLPLUGIN"] = "svp"
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                env=process_env,
            )
            if completed.returncode != 0 or not output.is_file():
                details = (completed.stderr or completed.stdout or "转换未生成输出文件").strip()
                raise IngestError(f"旧版 Word (.doc) 转换失败：{details[:300]}")
            converted = output.read_bytes()
    except subprocess.TimeoutExpired as exc:
        raise IngestError("旧版 Word (.doc) 转换超时（60 秒）") from exc
    except OSError as exc:
        raise IngestError(f"旧版 Word (.doc) 转换程序无法启动：{exc}") from exc

    if not zipfile.is_zipfile(io.BytesIO(converted)):
        raise IngestError("旧版 Word (.doc) 转换结果不是有效的 DOCX")
    return converted, engine


def _extract_doc(data: bytes) -> str:
    converted, _engine = convert_legacy_doc(data)
    return _extract_docx(converted)


def docx_images(data: bytes) -> list[bytes]:
    """Return embedded raster images in stable package order for OCR fallback."""
    supported = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = [
            name
            for name in archive.namelist()
            if name.startswith("word/media/")
            and ext_of(name) in supported
        ]
        return [archive.read(name) for name in names]


def _extract_xlsx(data: bytes) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        parts.append(f"# 工作表：{ws.title}")
        for row in ws.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                parts.append(" | ".join(cells))
    wb.close()
    return "\n".join(parts)


def _extract_text(data: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    # 兜底：忽略非法字节
    return data.decode("utf-8", errors="ignore")


_EXTRACTORS = {
    ".pdf": _extract_pdf,
    ".doc": _extract_doc,
    ".docx": _extract_docx,
    ".xlsx": _extract_xlsx,
    ".xls": _extract_xlsx,
    ".txt": _extract_text,
    ".md": _extract_text,
    ".png": _extract_image,
    ".jpg": _extract_image,
    ".jpeg": _extract_image,
    ".bmp": _extract_image,
    ".tif": _extract_image,
    ".tiff": _extract_image,
    ".webp": _extract_image,
}


def extract_text(data: bytes, filename: str) -> str:
    """按扩展名分派抽取纯文本。非法类型抛 IngestError。"""
    ext = ext_of(filename)
    fn = _EXTRACTORS.get(ext)
    if fn is None:
        raise IngestError(f"不支持的文件类型：{ext or '(无扩展名)'}")
    try:
        return fn(data)
    except IngestError:
        raise
    except Exception as e:  # 解析库内部错误 → 统一成可读错误
        raise IngestError(f"解析 {ext} 文件失败：{e}") from e


# ---------------- 切片 ----------------
def _normalize(text: str) -> str:
    # 统一换行、压缩多余空白，保留段落分隔
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def reflow_visual_lines(text: str) -> str:
    """Return a reading view where OCR line wrapping is not a semantic boundary."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    output = lines[0]
    for line in lines[1:]:
        previous = output[-1:] if output else ""
        following = line[:1]
        separator = (
            " "
            if previous.isascii()
            and following.isascii()
            and previous.isalnum()
            and following.isalnum()
            else ""
        )
        output += separator + line
    return output


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """中文友好切片：优先按段落聚合到 size 附近；超长段落再按字符窗口切并重叠。"""
    text = _normalize(text)
    if not text:
        return []
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > size:
            # 先冲刷缓冲，再对超长段落做重叠窗口切分
            if buf:
                chunks.append(buf)
                buf = ""
            start = 0
            while start < len(p):
                chunks.append(p[start:start + size])
                if start + size >= len(p):
                    break
                start += size - overlap
            continue
        if len(buf) + len(p) + 1 <= size:
            buf = (buf + "\n" + p) if buf else p
        else:
            if buf:
                chunks.append(buf)
            buf = p
    if buf:
        chunks.append(buf)
    return chunks


# ---------------- 对外主入口 ----------------
def parse_and_chunk(
    data: bytes,
    filename: str,
    kind: str = "share",
    *,
    display_name: str = "",
    department: str = "",
) -> dict:
    """解析 + 切片。返回 {filename, kind, category, text_len, chunks:[{seq,text,name,kind}...]}。
    非法类型/空文件抛 IngestError。"""
    if not is_allowed(filename):
        raise IngestError(f"不支持的文件类型：{ext_of(filename) or '(无扩展名)'}")
    if not data:
        raise IngestError("空文件")
    if len(data) > MAX_FILE_BYTES:
        raise IngestError(f"文件过大（>{MAX_FILE_BYTES // (1024 * 1024)}MB）")

    text = extract_text(data, filename)
    title = (display_name or "").strip() or filename
    title_parts = [f"资料名称：{title}"]
    if filename and filename != title:
        title_parts.append(f"原始文件名：{filename}")
    if department.strip():
        title_parts.append(f"所属部门：{department.strip()}")
    # 标题始终作为第一个切片。地图、红线图等正文/OCR 较弱的资料仍能按标题命中。
    pieces = ["\n".join(title_parts), *chunk_text(text)]

    chunks = [
        {"seq": i, "text": t, "name": title, "kind": kind}
        for i, t in enumerate(pieces)
    ]
    return {
        "filename": filename,
        "kind": kind,
        "category": ALLOWED_EXT[ext_of(filename)],
        "text_len": len(text),
        "chunks": chunks,
    }


# ---------------- 向量索引钩子（预留，当前 no-op） ----------------
def index_chunks(kb_id: int, chunks: list[dict]) -> None:
    """预留：向量化并写入向量索引。由并行开发的向量检索模块实现。
    现在故意为 no-op，避免 import torch / sentence_transformers 拖慢或冲突。
    TODO: rag.index_chunks(kb_id, chunks) —— 待向量管线就绪后接入。"""
    return None


# ---------------- 申请表字段抽取（收件 OCR 用） ----------------
# 规则化从 OCR 文本预抽字段，供经办人核对。LLM key 到位后可升级为大模型结构化抽取。
_FIELD_PATTERNS = {
    "applicant": [r"申请人(?:姓名|名称)?[：:\s]+([^\n，,；;]{2,30})",
                  r"(?:姓名|单位名称)[：:\s]+([^\n，,；;]{2,30})"],
    "idcard": [r"(?:身份证|证件)号?(?:码)?[：:\s]*([0-9Xx]{15,18})",
               r"\b([0-9]{17}[0-9Xx])\b"],
    "phone": [r"(?:联系)?(?:电话|手机|方式)[：:\s]*(1[3-9]\d{9}|\d{3,4}-?\d{7,8})",
              r"\b(1[3-9]\d{9})\b"],
    "content": [r"(?:申请公开的?(?:政府)?信息(?:内容)?|申请内容|所需信息(?:内容)?)[：:\s]+([^\n]{4,200})"],
    "purpose": [
        r"(?:所需信息的用途描述|用途描述|使用用途|申请用途|获取信息的用途|用途)"
        r"[：:\s]+([^\n]{2,200})"
    ],
    "email": [r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"],
}


def extract_fields(text: str) -> dict:
    """从 OCR 文本规则化预抽申请表字段（LLM 抽取超时/不可用时的降级）。
    政务申请表 OCR 多为**表格串行**结构（标签与值分行、字段块按视觉顺序输出），
    故先做 line-based 结构抽取（锚定『姓名/邮政编码/申请时间』等标签取相邻值），
    再用同行正则兜底强格式字段（证件号/电话/邮箱）。命中不到留空，交经办人手填。"""
    out = {}
    for field, pats in _FIELD_PATTERNS.items():
        val = ""
        for pat in pats:
            m = re.search(pat, text)
            if m:
                val = m.group(1).strip()
                break
        out[field] = val
    # line-based 结构抽取覆盖/补足（对表格串行 OCR 远比同行正则可靠）
    form = _form_extract(text)
    for k, v in form.items():
        if v:
            out[k] = v            # 结构抽取有值即以其为准（如 applicant 纠正“他组织”→真实姓名）
    # 申请内容：带序号多事项优先从原文重建（保序号、逐条），比同行正则截断更完整
    if not (out.get("content") or "").strip():
        nc = content_from_numbered(text)
        if nc:
            out["content"] = nc
    return out


def field_status(fields: dict) -> dict[str, str]:
    """Describe extraction evidence without treating every non-empty value as reliable."""
    values = {key: str(value or "").strip() for key, value in (fields or {}).items()}
    status = {key: ("review" if value else "missing") for key, value in values.items()}
    strong = {
        "idcard": r"^[0-9]{17}[0-9Xx]$",
        "phone": r"^(?:1[3-9]\d{9}|\d{3,4}-?\d{7,8})$",
        "email": r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$",
        "postcode": r"^\d{6}$",
        "apply_date": r"^\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?$",
    }
    for key, pattern in strong.items():
        if re.fullmatch(pattern, values.get(key, "")):
            status[key] = "reliable"
    for key in ("applicant_type", "id_type", "get_way", "reply_way"):
        if values.get(key):
            status[key] = "reliable"
    return status


# 表格模板字/栏目标签：绝不能被当作“申请人姓名”等值抽出
_FORM_STOPWORDS = {
    "姓", "名", "姓名", "工作单位", "证件名称", "证件号码", "身份证", "公民", "通信地址",
    "邮政编码", "联系电话", "电子邮箱", "申请", "名称", "组织机构代码", "人", "信", "息",
    "营业执照信息", "法人其", "法人及其他组织", "法定代表人或负责", "法定代表人或负责人",
    "联系人姓名", "联系人电话", "联系人", "他组织", "申请人", "申请时间", "申请日期",
    "申请人代理人签名", "依申请公开政府信息申请表", "所需信息", "内容描述", "用途",
}
_CN_NAME_RE = re.compile(r"^[一-龥]{2,4}$")


def _form_extract(text: str) -> dict:
    """基于行的申请表结构抽取：锚定栏目标签，取其相邻的填写值。
    专治表格串行 OCR（键值分行）——同行正则在这类文本上会误抽相邻栏目值（如把
    『联系人姓名』栏后的占位当申请人）。规则保守、命中不到留空，绝不编造。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    n = len(lines)
    out = {"applicant": "", "postcode": "", "address": "", "apply_date": "",
           "id_type": "", "applicant_type": "", "purpose": "",
           "get_way": "", "reply_way": ""}

    def _clean_name(s):
        s = re.sub(r"[（(].*?[)）]", "", s).strip()
        return s if _CN_NAME_RE.match(s) and s not in _FORM_STOPWORDS else ""

    # 申请人姓名：锚定表头“姓名”（含 OCR 拆成“姓”“名”两行）后的首个纯中文 2-4 字非模板词。
    # 只在表头前部（申请人栏，排在“法人/其他组织”“联系人”之前）查找，避免抽到联系人/占位。
    limit = n
    for i, ln in enumerate(lines):
        if ln in ("法人其", "法人及其他组织", "联系人姓名") or "法定代表人" in ln:
            limit = i           # 申请人姓名一定在“法人/其他组织”栏之前
            break
    for i in range(min(limit, n)):
        ln = lines[i]
        anchored = (ln == "姓名" or ln.endswith("姓名") or
                    (ln == "姓" and i + 1 < n and lines[i + 1] == "名"))
        if anchored:
            start = i + (2 if ln == "姓" else 1)
            for j in range(start, min(start + 3, limit)):
                nm = _clean_name(lines[j])
                if nm:
                    out["applicant"] = nm
                    break
        if out["applicant"]:
            break

    # 邮政编码：标签后相邻行的 6 位数字
    for i, ln in enumerate(lines):
        if "邮政编码" in ln:
            for j in range(i, min(i + 3, n)):
                m = re.search(r"(?<!\d)(\d{6})(?!\d)", lines[j])
                if m:
                    out["postcode"] = m.group(1)
                    break
        if out["postcode"]:
            break

    # 申请日期：先锚定 '申请时间/申请日期/申请人签名' 标签后相邻行的完整 YYYY年M月D日；
    # 未命中则全文从末尾兜底（申请日期通常在表末签名处），只认含年月日的完整日期，
    # 避免误取申请内容里的公告年份（如“（2022）94号”）。
    _date_re = re.compile(r"(\d{4})\s*[年\-./]\s*(\d{1,2})\s*[月\-./]\s*(\d{1,2})")
    for i, ln in enumerate(lines):
        if re.search(r"申请时间|申请日期|申请人?签名", ln):
            for j in range(i, min(i + 3, n)):
                m = _date_re.search(lines[j])
                if m:
                    out["apply_date"] = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
                    break
        if out["apply_date"]:
            break
    if not out["apply_date"]:
        for ln in reversed(lines):        # 表末优先：申请日期多在签名处
            m = _date_re.search(ln)
            if m:
                out["apply_date"] = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
                break

    # 通信地址：含**强地址特征**的行拼接；严格排除字段标签行、含长数字(证件/手机)行、申请内容行，
    # 避免把“身份证号码：330…”这类含“号”的行误当地址。
    addr = []
    for ln in lines:
        if ln in _FORM_STOPWORDS or len(ln) < 5:
            continue
        if re.search(r"证件|身份证|号码|电话|编码|代码|邮箱|签名|申请时间|申请日期|营业执照|机构代码", ln):
            continue
        if re.search(r"人民政府|受理机关|管委会|办公室|机关名称|贵单位|贵机关", ln):   # 受理机关名≠申请人地址
            continue
        if re.search(r"\d{7,}", ln):                       # 含长数字(身份证/手机)→非地址
            continue
        if re.match(r"^\d+\s*[、.．]", ln) or re.search(r"案涉|申请|公开|征收|补偿|方案|文件|名单|材料|通知|公告|位于|因.*被|房屋|宅基地|工程|项目|高速|纳入|范围|了解|涉及|如下|特向|贵", ln):
            continue
        if re.search(r"(省|市|区|县|街道|大道|路|街|巷|栋|幢|座|大厦|广场|层|室|花园|小区|村委|镇|乡|村)", ln):
            addr.append(ln)
    if addr:
        out["address"] = "".join(addr[:2])

    joined = "\n".join(lines)
    # 证件类型：标签“证件名称”后相邻行的证件名（身份证/护照/统一社会信用代码等）；或全文出现“身份证”
    for i, ln in enumerate(lines):
        if "证件名称" in ln:
            for j in range(i + 1, min(i + 3, n)):
                v = lines[j]
                if v in ("身份证", "护照", "军官证", "港澳通行证", "台胞证", "统一社会信用代码") \
                        or (v.endswith("证") and 2 <= len(v) <= 8 and "证件" not in v):
                    out["id_type"] = v
                    break
        if out["id_type"]:
            break
    if not out["id_type"] and "身份证" in joined:
        out["id_type"] = "身份证"

    # 申请人类型：有 18 位身份证 / 勾“公民” → 个人（身份证最确定）；
    # 仅当出现**含字母的 18 位统一社会信用代码**且无身份证时才判单位——
    # “法定代表人”等只是表单模板标签、个人件也印着，不能据此判单位。
    if re.search(r"(?<!\d)\d{17}[\dXx](?!\d)", joined) or "公民" in joined:
        out["applicant_type"] = "个人"
    elif re.search(r"\b(?=[0-9A-Z]*[A-Z])[0-9A-Z]{18}\b", joined) or \
            re.search(r"统一社会信用代码[：:\s]*\S", joined):
        out["applicant_type"] = "单位"

    # 用途描述：抽**完整用途陈述段**（含"因…项目/工程…征收"的项目背景），而非只截"为…向"的目的短句。
    # 关键：申请内容里全是"案涉项目"指代，具体项目名只在用途里（如"…农房集聚点项目建设"）——
    # 只留目的短句会丢掉项目锚点，令研判/检索无从解析"案涉项目"所指。用途栏常被 OCR 拆多行、
    # 且夹入相邻栏标签，故在去换行的 flat 上锚"申请人系…信息"整段，再洗掉串入的表单标签词。
    flat = re.sub(r"[ \t　]+", "", text).replace("\n", "")
    m = re.search(r"申请人系.{0,260}?(?:如上[^，。]{0,6}信息|上述[^，。]{0,6}信息|以上[^，。]{0,6}信息|政府信息)。?", flat)
    if not m:
        m = re.search(r"因.{2,120}?(?:项目|工程|建设).{0,180}?(?:特|现)?向[^，。]{0,20}?申请[^，。]{0,15}?信息。?", flat)
    purpose = m.group(0) if m else ""
    if not purpose:   # 回退：老写法/无自述背景，退回目的短句（至少留诉求）
        m2 = re.search(r"为([^，。,\n]{2,40}?(?:问题|事宜|情况|需要)?)[，,]\s*(?:特|现)?向", joined)
        if m2:
            purpose = m2.group(1)
    if purpose:
        for _stop in ("所需信息的指定提供方式", "获取信息的方式（可多选）", "获取信息的方式",
                      "所需信息的名称及内容描述", "所需信息的", "所需信息情", "用途描述",
                      "（可多选）", "可多选", "可多"):
            purpose = purpose.replace(_stop, "")
        out["purpose"] = purpose.strip("，。,. 、；;")

    # 获取方式/答复方式：勾选框——未勾的 OCR 带“口/□”前缀，勾选的无前缀。
    # 取各组内首个“无口前缀”的选项为勾选项（best-effort，仍标存疑供人工核对）。
    def _picked(options):
        for opt in options:
            for ln in lines:
                s = ln.strip()
                if s.startswith(("口", "□", "▢")):
                    continue                      # 明确未勾
                if s == opt or s.startswith(opt):
                    return opt
        return ""
    out["get_way"] = _picked(["纸质", "电子文档", "电子数据"])       # 提供方式/载体
    out["reply_way"] = _picked(["特快专递", "挂号信函", "电子邮件", "当面领取"])  # 送达方式

    return out


# ---------------- 法规名称识别（上传法规用） ----------------
_LAW_NAME_HINT = ("法", "条例", "规定", "办法", "细则", "通知", "决定", "意见", "规则", "章程", "公告")


def _law_name_fallback(text: str, filename: str) -> str:
    """LLM 不可用时的兜底：取像标题的首行，否则文件名去后缀与尾部日期。"""
    for line in (text or "").splitlines():
        s = line.strip().strip("《》 　")
        if 4 <= len(s) <= 50 and any(h in s for h in _LAW_NAME_HINT):
            return s
    stem = re.sub(r"\.[^.]+$", "", filename or "")
    stem = re.sub(r"[_\-\s]*\d{6,8}$", "", stem).strip()  # 去掉尾部 20190403 之类日期
    return stem or "未命名法规"


def extract_law_name(data: bytes, filename: str) -> str:
    """从法规文档正文内容识别正式法规全称（而非文件名）。
    LLM 优先（去文号/日期/书名号），失败回退规则兜底。"""
    try:
        text = _normalize(extract_text(data, filename))
    except Exception:
        text = ""
    fallback = _law_name_fallback(text, filename)
    if not text.strip():
        return fallback
    from . import llm
    res = llm.chat(
        [{"role": "system", "content":
          "你从政府法规/规范性文件的正文开头，提取其正式全称标题。"
          "只返回标题本身：不带书名号、不带文号(如国令第711号)、不带日期、不带任何多余文字或解释；"
          "若确实提取不到，就原样返回用户给的候选名。"},
         {"role": "user", "content":
          f"候选名（文件名去后缀）：{fallback}\n\n文档开头：\n{text[:800]}"}],
        temperature=0, max_tokens=None,
    )
    if not res.get("live"):
        return fallback
    name = (res["text"] or "").strip().strip("《》 　\n").strip()
    return name or fallback


# ---------------- 申请内容拆分为多条独立诉求明细（§18.2 收件拆明细） ----------------
# LLM 优先（结合语义把一段申请拆成多条独立诉求，每条抽检索关键词）；
# 无 key / 失败时走确定性规则兜底——保证离线可测、可复现。拆分规则通用，不绑定具体案例。

_SPLIT_SYS = (
    "你是政务『依申请公开申请表』的申请内容结构化助手。给你一段申请人填写的申请内容，"
    "请判断其中是否包含多个相互独立的政府信息公开诉求（一件多项/复合申请）。"
    "输出严格 JSON（仅 JSON，无多余解释）：\n"
    '{"items":[{"text":"该条诉求的完整通顺表述","keywords":["检索标签2-4个"]}]}\n'
    "规则：①只有一个诉求就返回单元素数组，绝不强行拆分；"
    "②确有多个独立诉求（常见以 1. 2. / （一）（二） / 分号 / 换行 分列）才拆成多条，"
    "每条是一个可独立答复的信息事项；③text 要把碎片整理通顺，但不得新增原文没有的诉求；"
    "④keywords 从该条提炼便于检索归类的主题标签（优先文号/文件名、事项主题、涉及机关或乡镇、年份、信息类型），"
    "每个精炼不含标点；⑤只输出 JSON。"
)


def _split_items_llm(text: str):
    """LLM 语义拆分申请内容为多条诉求。不可用/解析失败返回 None（交规则兜底）。"""
    from . import llm
    res = llm.chat(
        [{"role": "system", "content": _SPLIT_SYS},
         {"role": "user", "content": "申请内容如下：\n\n" + text}],
        temperature=0, max_tokens=None, response_format={"type": "json_object"},
    )
    if not res.get("live"):
        return None
    data = llm.parse_json_object(res["text"])
    if not isinstance(data, dict):
        return None
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return None
    out = []
    for it in items:
        t = str((it or {}).get("text", "") or "").strip()
        if not t:
            continue
        kws = (it or {}).get("keywords") or []
        if isinstance(kws, str):
            kws = re.split(r"[，,、;；\s]+", kws)
        kws = [str(k).strip().strip("#、，,") for k in kws if str(k).strip()]
        out.append({"text": t, "keywords": _dedup(kws)[:4]})
    return out or None


# 序号标记：括号序号 (1)/（一） 任意位置可切；纯数字/中文序号 1./一、 需句首或 。；;\n 之后
_ITEM_MARK = re.compile(
    r"(?:[（(]\s*[0-9一二三四五六七八九十]{1,2}\s*[)）]"
    r"|(?:(?<=[。；;\n])|^)\s*(?:[0-9]{1,2}\s*[\.、]|[一二三四五六七八九十]{1,2}\s*[、\.]))\s*"
)


def _dedup(seq):
    seen = []
    for k in seq:
        k = (k or "").strip()
        if k and k not in seen:
            seen.append(k)
    return seen


def _rule_split_texts(content: str) -> list:
    """确定性规则拆分：优先按显式序号，其次按分号/换行。仅一段则返回单元素。"""
    t = (content or "").strip()
    if not t:
        return []
    marks = list(_ITEM_MARK.finditer(t))
    if len(marks) >= 2:
        parts = []
        for i, m in enumerate(marks):
            start = m.end()
            end = marks[i + 1].start() if i + 1 < len(marks) else len(t)
            seg = t[start:end].strip(" 　；;。\n")
            if seg:
                parts.append(seg)
        if len(parts) >= 2:
            return parts
    # 无序号 → 分号/换行切（过滤过短碎片与"申请公开如下："类引导语，避免噪声段）
    raw = [s.strip() for s in re.split(r"[；;\n]+", t) if len(s.strip()) > 4]
    parts = [s for s in raw if not (s.endswith(("：", ":")) and len(s) < 14)]
    if len(parts) >= 2:
        return parts
    return [t]


_SEARCH_REFERENCES = (
    "该案涉征地项目", "本案涉征地项目", "案涉征地项目", "该案涉项目",
    "本案涉项目", "案涉项目", "上述项目", "前述项目", "该项目", "本项目",
    "该工程", "本工程", "上述工程", "前述工程", "该案", "本案",
)
_SEARCH_TERM_ENDINGS = (
    "人员名单", "意见结果", "会议纪要", "证明文件", "批准文件", "补偿协议书",
    "现状调查", "风险评估", "听证情况", "落实情况", "协议书", "准备金",
    "名单", "方案", "批文", "批复", "标准", "明细", "台账", "清单",
    "文件", "通知", "报告", "记录", "许可", "合同", "预算", "决算",
    "规划", "批准", "安置", "补偿", "证明", "意见", "决定", "协议",
    "纪要", "公告", "名录", "目录", "清册", "凭证", "资料", "信息", "材料", "调查", "评估",
    "结果", "过程", "费用", "资金", "培训", "指导", "条件", "渠道",
)
_SEARCH_ACTION_PREFIX = re.compile(
    r"^(?:申请公开|申请获取|申请提供|请求公开|要求公开|公开|提供|获取|查阅|查询|"
    r"关于|有关|听取|创造|拓宽|促进|应当提取|核实|了解|对)+"
)
_SEARCH_SPLIT = re.compile(r"(?:以及|并且|同时|和|及(?!时)|、|，|,|；|;|。)+")
_DOCUMENT_NUMBER = re.compile(
    r"[一-龥]{1,16}(?:字)?[〔【\[]\s*\d{4}\s*[〕】\]]\s*(?:第\s*)?\d{1,8}\s*号?"
)


def _search_fragment(value: str, previous: str = "") -> str:
    phrase = re.sub(r"[（(][^）)]*[）)]", "", value or "").strip(" ：:。；;，,、")
    phrase = re.sub(r"\s+", "", phrase)
    phrase = _SEARCH_ACTION_PREFIX.sub("", phrase)
    for reference in _SEARCH_REFERENCES:
        phrase = phrase.replace(reference, "")
    phrase = phrase.strip(" 的：:。；;，,、")
    phrase = re.sub(r"^(?:[一-龥]{2,10})因", "", phrase)
    phrase = re.sub(r"(?:的)?(?:相关|有关)(?:材料|资料|信息)$", "", phrase).strip(" 的")
    phrase = _SEARCH_ACTION_PREFIX.sub("", phrase).strip(" 的")
    if not phrase:
        return ""

    # 并列短语常省略后项中心词，例如“就业培训和指导”“表决过程及结果”。
    if previous and len(phrase) <= 3:
        for ending in _SEARCH_TERM_ENDINGS:
            if previous.endswith(ending) and len(previous) > len(ending):
                inherited = previous[:-len(ending)] + phrase
                if len(inherited) <= 24:
                    phrase = inherited
                break

    if len(phrase) > 8 and "的" in phrase:
        tail = phrase.rsplit("的", 1)[-1].strip()
        if 2 <= len(tail) <= 16:
            phrase = tail
    if len(phrase) > 24:
        phrase = phrase[-24:]
    return phrase if len(phrase) >= 2 else ""


def extract_search_intent(text: str) -> dict[str, list[str]]:
    """从单条申请事项生成可编辑检索标签，不改写证据原文。

    规则只依赖公文结构、并列关系和通用材料名后缀；具体项目或案件实体由
    ``case_context`` 另行补入 subjects，二者共同服务后续检索。
    """
    raw = reflow_visual_lines(text)
    document_numbers = _dedup(
        re.sub(r"\s+", "", value) for value in _DOCUMENT_NUMBER.findall(raw)
    )
    quoted_names = _dedup(
        re.sub(r"\s+", "", value) for value in re.findall(r"《([^》]{2,40})》", raw)
    )
    core = _DOCUMENT_NUMBER.sub("", raw)
    core = re.sub(
        r"^(?:申请公开|申请获取|申请提供|请求公开|要求公开|公开|提供|获取|查阅|查询)+",
        "",
        core,
    )
    core = re.sub(r"(?<=[一-龥])(?=听取)", "，", core)

    phrases = []
    previous = ""
    for fragment in _SEARCH_SPLIT.split(core):
        phrase = _search_fragment(fragment, previous)
        if not phrase:
            continue
        phrases.append(phrase)
        previous = phrase
    meaningful = [
        phrase for phrase in phrases
        if any(phrase.endswith(ending) for ending in _SEARCH_TERM_ENDINGS)
    ]
    if not meaningful:
        fallback = _search_fragment(core)
        meaningful = [fallback] if fallback else []
    phrases = _dedup(quoted_names + meaningful)[:6]

    document_names = [
        phrase for phrase in phrases
        if any(phrase.endswith(ending) for ending in _SEARCH_TERM_ENDINGS)
    ]
    locations = [
        value for value in _dedup(re.findall(r"([一-龥]{2,8}(?:镇|乡|街道|村|社区))", raw))
        if "项目" not in value and "工程" not in value
    ][:2]
    agencies = _dedup(
        re.findall(r"([一-龥]{2,20}(?:人民政府|委员会|办公室|服务中心|管理局|局))", raw)
    )[:2]
    years = [year + "年" for year in re.findall(r"(?<!\d)(20\d{2})(?!\d)", raw)]
    return {
        "exact_phrases": phrases,
        "document_names": _dedup(quoted_names + document_names)[:6],
        "subjects": [],
        "agencies": agencies,
        "locations": locations,
        "time_ranges": _dedup(years)[:2],
        "document_numbers": document_numbers[:3],
        "synonyms": [],
        "negative_terms": [],
        "query_variants": [raw] if raw else [],
    }


def _rule_keywords(text: str) -> list:
    """规则抽取 2-4 个检索标签；无明确材料名时保留一个确定性兜底标签。"""
    intent = extract_search_intent(text)
    kws = _dedup(
        intent["document_numbers"]
        + intent["exact_phrases"]
        + intent["locations"]
        + intent["agencies"]
        + intent["time_ranges"]
    )[:4]
    if not kws:
        core = re.sub(
            r"^(?:申请公开|申请获取|申请提供|请求公开|要求公开|申请(?!人)|公开|提供|获取|查阅|查询|关于|有关)+",
            "",
            text.strip(),
        )
        core = re.sub(r"[，,。；;、：:\s的了]+", "", core).strip()
        tag = (core or re.sub(r"[，,。；;、：:\s]+", "", text))[:12]
        if tag:
            kws = [tag]
    return kws


def extract_search_tags(text: str) -> list[str]:
    """Extract literal, deterministic search tags for one accepted request item."""
    return [str(value) for value in _rule_keywords(text) if str(value).strip()]


def content_from_numbered(text: str) -> str:
    """从 OCR 原文抽出「N、…」枚举的申请事项，重建为带序号的申请内容。
    用作 content 兜底：LLM 抽取超时/漏项/截断、或 content 为空时，据此拆出完整多条申请事项。
    **完全通用、不含任何表单/案由的写死词**——只靠序号结构与标点，换任意申请表都适用：
    ① 序号按**预期值递增**匹配（1→2→…→N），容忍首项 OCR 丢了顿号（如「1戬州村…」的“1”后无“、”），
       避免从“2、”起步导致整体漏首项；递增约束也让它不会误命中正文/证件号/日期里的数字。
    ② 未带序号的**续行拼接**到上一项——仅当上一项**未以句末标点收尾**（OCR 把一条切成多行时）；
       拼到出现句末标点即止，且每项最多补 3 行、遇下一序号即停，防止把表单页脚/落款吞进末项。
    通用不硬编码条数：N 取原文实际枚举数；不足 2 条返回空串（非复合件不硬凑）。"""
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    _END = "。.；;！!"                      # 句末标点：一项以此收尾即视为完整
    _NUM = re.compile(r"^([0-9]{1,2})\s*[、.．]?\s*(\S.*)$")
    _NEWNUM = re.compile(r"^[0-9]{1,2}\s*[、.．]")
    items, expecting, merged = [], 1, 0
    for ln in lines:
        m = _NUM.match(ln)
        if m and int(m.group(1)) == expecting:      # 只认“下一条应有的序号”，稳且容忍首项无顿号
            items.append(m.group(2).strip())
            expecting += 1
            merged = 0
            continue
        # 续行拼接（通用护栏：上一项未收尾 + 最多补 3 行 + 本行非新序号）
        if items and merged < 3 and not _NEWNUM.match(ln) \
                and items[-1] and items[-1][-1] not in _END:
            items[-1] += ln
            merged += 1
    if len(items) < 2:
        return ""
    items = [t.strip(" 　") for t in items]
    return "；".join(f"{i + 1}、{t}" for i, t in enumerate(items))


def split_items(content: str, fast: bool = False) -> list:
    """把申请内容拆成多条独立诉求明细，每条带关键词。
    LLM 语义拆分 + 关键词质量好，但对含显式序号(1、2…N、)的复合申请常「欠拆」(把多项并成一条)。
    故以「确定性规则按显式序号拆出的条数」为下限：显式枚举是申请表的权威边界，LLM 不得合并到其以下——
    取规则/LLM 中拆得更细者。通用不硬编码：N 由申请表实际枚举条数决定。
    fast=True：只走规则拆分（毫秒级），跳过 LLM——收件识别(intake_ocr)秒回用，
    避免把慢 LLM 塞进识别请求；更优的 LLM 语义拆分留给异步增强端点。"""
    text = (content or "").strip()
    if not text:
        return []
    rule_texts = _rule_split_texts(text)
    if fast:
        return [{"text": s, "keywords": _rule_keywords(s)} for s in rule_texts]
    llm_items = _split_items_llm(text)
    n_rule, n_llm = len(rule_texts), (len(llm_items) if llm_items else 0)
    # LLM 拆得不比规则少(未欠拆) → 用 LLM（关键词质量更好）；否则以规则的序号边界为准 + 规则关键词兜底
    if llm_items and n_llm >= n_rule:
        return llm_items
    return [{"text": s, "keywords": _rule_keywords(s)} for s in rule_texts]
