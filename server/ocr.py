"""OCR 引擎封装：图片/扫描件 → 文本。

设计要点（对齐 embedding.py 的思路）：
- **lazy load**：import 本模块不加载引擎，首次识别时才初始化，避免拖慢启动。
- **优雅降级**：引擎装不上/初始化失败时 available() 返回 False，
  调用方（ingest.py / intake OCR 端点）据此给出可读提示，不崩后端。
- 引擎：RapidOCR（onnxruntime，内置中英文模型，私有化、无外部 key、不依赖 torch/paddle）。
- 依赖走国内镜像安装：pip install -i https://mirrors.aliyun.com/pypi/simple/ rapidocr-onnxruntime
"""
from __future__ import annotations

import io
import os
import threading
from copy import deepcopy

_ENGINE = None
_TRIED = False
_LOCK = threading.Lock()

# 支持 OCR 的图片扩展名
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}

# onnxruntime 线程数：本机 44 核，若放任默认（=核数）会线程过度订阅、互相抢占，
# 一张小图识别要 ~19s；限到 4 线程后降到 ~1s（快 ~19 倍）。可用 OCR_THREADS 覆盖。
_OCR_THREADS = int(os.getenv("OCR_THREADS", "4"))


def _load():
    """初始化 RapidOCR 引擎；失败返回 None。只尝试一次，结果缓存。"""
    global _ENGINE, _TRIED
    if _TRIED:
        return _ENGINE
    with _LOCK:
        if _TRIED:
            return _ENGINE
        _TRIED = True
        try:
            from rapidocr_onnxruntime import RapidOCR
            # 关键：限制 onnxruntime intra-op 线程数，避免高核机线程抢占拖慢推理。
            # det/cls/rec 三个模型统一按此线程数跑。
            try:
                _ENGINE = RapidOCR(intra_op_num_threads=_OCR_THREADS)
            except TypeError:
                # 老版本不认该参数 → 退回默认构造（仍可用，只是慢）
                _ENGINE = RapidOCR()
            print(f"[ocr] RapidOCR 引擎就绪（intra_op_num_threads={_OCR_THREADS}）")
        except Exception as e:
            print(f"[ocr] 引擎加载失败，OCR 不可用: {e}")
            _ENGINE = None
        return _ENGINE


def available() -> bool:
    """OCR 能力是否可用。"""
    return _load() is not None


def _json_box(value):
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        return [_json_box(item) for item in value]
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _layout(page_results: list[list]) -> dict:
    text_parts: list[str] = []
    pages: list[dict] = []
    cursor = 0
    for page_index, result in enumerate(page_results, 1):
        if text_parts:
            cursor += 1
        page_start = cursor
        line_texts: list[str] = []
        lines: list[dict] = []
        for item in result or []:
            if len(item) < 2 or not item[1]:
                continue
            text = str(item[1])
            if line_texts:
                cursor += 1
            start = cursor
            cursor += len(text)
            line = {
                "text": text,
                "box": _json_box(item[0]),
                "start": start,
                "end": cursor,
            }
            if len(item) >= 3:
                try:
                    line["score"] = float(item[2])
                except (TypeError, ValueError):
                    pass
            lines.append(line)
            line_texts.append(text)
        page_text = "\n".join(line_texts)
        text_parts.append(page_text)
        pages.append(
            {
                "page_no": page_index,
                "text": page_text,
                "start": page_start,
                "end": cursor,
                "lines": lines,
            }
        )
    return {"text": "\n".join(text_parts), "pages": pages}


def text_pages_to_layout(page_texts: list[str]) -> dict:
    """Build a grounded layout for pages containing machine-readable text."""
    text_parts: list[str] = []
    pages: list[dict] = []
    cursor = 0
    for page_index, page_text in enumerate(page_texts, 1):
        if text_parts:
            cursor += 1
        page_start = cursor
        lines = []
        line_cursor = 0
        for value in page_text.splitlines(keepends=True):
            line_text = value.rstrip("\r\n")
            start = page_start + line_cursor
            line_cursor += len(value)
            if line_text:
                lines.append(
                    {
                        "text": line_text,
                        "box": [],
                        "start": start,
                        "end": start + len(line_text),
                        "score": 1.0,
                    }
                )
        cursor = page_start + len(page_text)
        text_parts.append(page_text)
        pages.append(
            {
                "page_no": page_index,
                "text": page_text,
                "start": page_start,
                "end": cursor,
                "lines": lines,
            }
        )
    return {"text": "\n".join(text_parts), "pages": pages}


def text_to_layout(text: str) -> dict:
    """Build a grounded one-page layout for a machine-readable document."""
    return text_pages_to_layout([text]) if text else {"text": "", "pages": []}


def combine_layouts(layouts: list[dict]) -> dict:
    """Combine page layouts while rebasing page numbers and character spans."""
    full_text = ""
    pages = []
    next_page = 1
    for layout in layouts:
        layout_text = str(layout.get("text") or "")
        if full_text:
            full_text += "\n"
        offset = len(full_text)
        for source_page in layout.get("pages") or []:
            page = deepcopy(source_page)
            page["page_no"] = next_page
            page["start"] = offset + int(source_page.get("start", 0))
            page["end"] = offset + int(source_page.get("end", len(layout_text)))
            page["lines"] = [
                {
                    **line,
                    "start": offset + int(line.get("start", 0)),
                    "end": offset + int(line.get("end", 0)),
                }
                for line in source_page.get("lines") or []
            ]
            pages.append(page)
            next_page += 1
        full_text += layout_text
    return {"text": full_text, "pages": pages}


def _pdfium_text_page_result(text_page) -> list[list]:
    """Convert one PDFium text layer into ordered lines with real coordinates."""
    raw_text = text_page.get_text_range()
    result = []
    cursor = 0
    for value in raw_text.splitlines(keepends=True):
        line_text = value.rstrip("\r\n").strip()
        line_start = cursor
        cursor += len(value)
        if not line_text:
            continue
        boxes = []
        for index, char in enumerate(value.rstrip("\r\n"), line_start):
            if char.isspace():
                continue
            try:
                boxes.append(text_page.get_charbox(index))
            except Exception:
                continue
        if boxes:
            left = min(box[0] for box in boxes)
            bottom = min(box[1] for box in boxes)
            right = max(box[2] for box in boxes)
            top = max(box[3] for box in boxes)
            line_box = [
                [left, bottom],
                [right, bottom],
                [right, top],
                [left, top],
            ]
        else:
            line_box = []
        result.append([line_box, line_text, 1.0])
    return result


def pdf_text_to_layout(data: bytes, max_pages: int = 20) -> dict:
    """Extract machine-readable PDF lines and boxes without loading OCR."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    page_results = []
    try:
        for page_index in range(min(len(pdf), max_pages)):
            page = pdf[page_index]
            text_page = page.get_textpage()
            try:
                page_results.append(_pdfium_text_page_result(text_page))
            finally:
                text_page.close()
                page.close()
    finally:
        pdf.close()
    return _layout(page_results)


def image_to_layout(data: bytes) -> dict:
    """图片字节 → 文本、单页行框和全局字符跨度。"""
    engine = _load()
    if engine is None:
        return {"text": "", "pages": []}
    try:
        from PIL import Image, ImageOps
        import numpy as np

        # Browsers honor camera EXIF orientation automatically. Normalize the
        # encoded pixels so OCR sees the same upright page as the upload preview.
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        result, _ = engine(np.array(image))
        return _layout([result or []])
    except Exception as e:
        print(f"[ocr] 识别失败: {e}")
        return {"text": "", "pages": []}


def image_to_text(data: bytes) -> str:
    """兼容接口：图片字节 → 按行拼接的识别文本。"""
    return image_to_layout(data)["text"]


def pdf_to_layout(data: bytes, max_pages: int = 20) -> dict:
    """图片型 PDF → 文本、逐页行框和全局字符跨度。"""
    engine = _load()
    if engine is None:
        return {"text": "", "pages": []}
    pdf = None
    try:
        import pypdfium2 as pdfium
        import numpy as np

        pdf = pdfium.PdfDocument(data)
        page_results = []
        n = min(len(pdf), max_pages)
        for i in range(n):
            page = pdf[i]
            bitmap = page.render(scale=2)  # 2x 提升识别率
            pil = bitmap.to_pil().convert("RGB")
            result, _ = engine(np.array(pil))
            page_results.append(result or [])
        return _layout(page_results)
    except Exception as e:
        print(f"[ocr] PDF 栅格化 OCR 失败: {e}")
        return {"text": "", "pages": []}
    finally:
        if pdf is not None:
            pdf.close()


def pdf_to_text(data: bytes, max_pages: int = 20) -> str:
    """兼容接口：图片型 PDF → 逐页 OCR 文本。"""
    return pdf_to_layout(data, max_pages=max_pages)["text"]
