"""上传原文件保存 + 查看全文渲染。
- 上传时把原文件字节存到 data/uploads/，kb_items.orig_file 记相对路径；
- 查看全文时渲染原文件本身（doc/docx→HTML / pdf→前端内嵌 / txt·md→文本），
  不再用切片(向量)数据拼接，保证与原件一致。
依赖：mammoth(docx→html)、python-docx(兜底)、旧版 DOC 转换器。"""
from __future__ import annotations
import html
import io
from pathlib import Path

from . import storage

UPLOAD_DIR = storage.data_root() / "uploads"

# 可页面内渲染/内嵌的类型
_WORD = {".doc", ".docx"}
_PDF = {".pdf"}
_TEXTY = {".txt", ".md"}
_IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def _ext(name: str) -> str:
    i = (name or "").lower().rfind(".")
    return (name or "").lower()[i:] if i >= 0 else ""


def save_original(kb_id: int, data: bytes, filename: str) -> str:
    """保存上传原文件到 uploads/{kb_id}{ext}，返回相对 data 目录的路径（存 kb_items.orig_file）。"""
    ext = _ext(filename) or ".bin"
    fname = f"{kb_id}{ext}"
    ref = f"uploads/{fname}"
    if storage.remote_enabled():
        storage.write_bytes(ref, data)
    else:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        (UPLOAD_DIR / fname).write_bytes(data)
    return ref


def abs_path(orig_file: str) -> Path:
    """kb_items.orig_file(相对 data/) → 绝对路径。"""
    value = (orig_file or "").strip()
    if not storage.remote_enabled() and value.startswith("uploads/"):
        return UPLOAD_DIR / Path(value).name
    return storage.materialize(orig_file)


def delete_original(orig_file: str) -> None:
    if storage.remote_enabled():
        storage.delete(orig_file)
        return
    abs_path(orig_file).unlink(missing_ok=True)


def docx_bytes_to_html(data: bytes) -> str:
    """docx → 语义 HTML（优先 mammoth，失败回退 python-docx 段落）。"""
    try:
        import mammoth
        return mammoth.convert_to_html(io.BytesIO(data)).value or ""
    except Exception:
        pass
    # 兜底：python-docx 按段落/表格构造简单 HTML
    import docx
    d = docx.Document(io.BytesIO(data))
    parts = []
    for p in d.paragraphs:
        t = (p.text or "").strip()
        if not t:
            continue
        style = (p.style.name or "").lower() if p.style else ""
        if "heading" in style:
            parts.append(f"<h3>{html.escape(t)}</h3>")
        else:
            parts.append(f"<p>{html.escape(t)}</p>")
    for tb in d.tables:
        rows = []
        for r in tb.rows:
            cells = "".join(f"<td>{html.escape(c.text.strip())}</td>" for c in r.cells)
            rows.append(f"<tr>{cells}</tr>")
        if rows:
            parts.append("<table border=1 cellspacing=0 cellpadding=4>" + "".join(rows) + "</table>")
    return "\n".join(parts)


def _word_to_html(path: Path) -> str:
    data = path.read_bytes()
    if _ext(path.name) == ".doc":
        from . import ingest

        data, _engine = ingest.convert_legacy_doc(data)
    return docx_bytes_to_html(data)


def html_document(fragment: str, title: str = "文档预览") -> str:
    """Wrap converted Word HTML in an isolated, self-contained preview page."""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    html {{ background: #eef1f5; }}
    body {{ box-sizing: border-box; max-width: 860px; min-height: calc(100vh - 32px); margin: 16px auto; padding: 48px 54px; background: #fff; color: #1f2733; font-family: "SimSun", "Songti SC", serif; font-size: 16px; line-height: 1.8; box-shadow: 0 1px 8px rgba(20, 40, 80, .12); overflow-wrap: anywhere; }}
    p {{ margin: 0 0 1em; white-space: pre-wrap; }}
    h1, h2, h3, h4 {{ margin: 1.2em 0 .7em; line-height: 1.45; }}
    table {{ width: 100%; margin: 1em 0; border-collapse: collapse; table-layout: fixed; }}
    td, th {{ border: 1px solid #8f99a8; padding: 7px 9px; vertical-align: top; white-space: pre-wrap; }}
    img {{ max-width: 100%; height: auto; }}
    @media (max-width: 640px) {{ body {{ min-height: 100vh; margin: 0; padding: 24px 20px; box-shadow: none; }} }}
  </style>
</head>
<body>{fragment}</body>
</html>"""


def render_path(path: Path, name: str) -> dict:
    """Render an already resolved original path for inline viewing."""
    if not path.exists():
        return {"format": "missing"}
    ext = _ext(path.name or name)
    if ext in _WORD:
        try:
            return {"format": "html", "html": _word_to_html(path)}
        except Exception as exc:
            return {"format": "unsupported", "message": str(exc)}
    if ext in _PDF:
        return {"format": "pdf"}
    if ext in _IMAGES:
        return {"format": "image"}
    if ext in _TEXTY:
        for enc in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
            try:
                return {"format": "text", "text": path.read_text(encoding=enc)}
            except (UnicodeDecodeError, ValueError):
                continue
        return {"format": "text", "text": path.read_bytes().decode("utf-8", "ignore")}
    return {"format": "unsupported"}


def render(orig_file: str, name: str) -> dict:
    """把原文件渲染成查看全文用的结构：
    {format:'html'|'pdf'|'text'|'unsupported', html?, file_url?}。
    format='pdf' 时前端用 file_url 内嵌 <iframe>；html/text 直接展示。"""
    return render_path(abs_path(orig_file), name)
