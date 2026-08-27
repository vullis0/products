"""Standalone compliance checks for patent filing figures."""

from __future__ import annotations

import codecs
import math
import re
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Sequence

from PIL import Image, ImageChops, ImageColor


MAX_RASTER_PIXELS = 16_000_000
MAX_SVG_BYTES = 5 * 1024 * 1024
MAX_SVG_ELEMENTS = 100_000
MAX_SVG_DEPTH = 128

_MIN_SHORT_SIDE = 472
_MIN_LONG_SIDE = 709
_MAX_DISPLAY_NAME = 96
_COLOR_CHANNEL_TOLERANCE = 18
_DARK_LUMINANCE = 245
_LINE_WIDTH_EPSILON_PX = 0.001
_GRAPHIC_TAGS = {
    "circle",
    "ellipse",
    "image",
    "line",
    "path",
    "polygon",
    "polyline",
    "rect",
    "text",
    "use",
}
_AREA_TAGS = {"circle", "ellipse", "path", "polygon", "polyline", "rect", "text"}
_UNSAFE_SVG_TAGS = {
    "animate",
    "animatecolor",
    "animatemotion",
    "animatetransform",
    "discard",
    "foreignobject",
    "script",
    "set",
}
_SVG_LENGTH_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$"
)
_XML_ENCODING_RE = re.compile(
    r"<\?xml[^>]*\bencoding\s*=\s*['\"]([^'\"]+)['\"]", re.IGNORECASE
)
_XML_DECLARATION_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_XML_STYLESHEET_RE = re.compile(r"<\?xml-stylesheet\b", re.IGNORECASE)
_XML_NON_EXECUTING_RE = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>", re.DOTALL)
_CSS_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
_URL_FUNCTION_RE = re.compile(r"url\s*\(\s*([^)]*?)\s*\)", re.IGNORECASE)
_LOCAL_FRAGMENT_RE = re.compile(r"#[A-Za-z_][\w:.-]*")
_PATH_ALLOWED_RE = re.compile(r"^[MmZzLlHhVvCcSsQqTtAa0-9eE+.,\-\s]+$")
_PATH_DRAW_RE = re.compile(r"[ZzLlHhVvCcSsQqTtAa]")
_PATH_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_LENGTH_TO_PX = {
    "": 1.0,
    "px": 1.0,
    "pt": 96.0 / 72.0,
    "pc": 16.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "q": 96.0 / 101.6,
}


@dataclass(frozen=True)
class FigureProblem:
    kind: str
    figure_index: int
    message: str


class _SvgResourceLimit(Exception):
    pass


class _Problems:
    def __init__(self, figure_index: int, display_name: str) -> None:
        self.figure_index = figure_index
        self.display_name = display_name
        self.items: list[FigureProblem] = []
        self._kinds: set[str] = set()

    def add(self, kind: str, detail: str) -> None:
        if kind in self._kinds:
            return
        self._kinds.add(kind)
        self.items.append(
            FigureProblem(
                kind=kind,
                figure_index=self.figure_index,
                message=f"附图{self.figure_index}（{self.display_name}）：{detail}",
            )
        )


def inspect_filing_figures(paths: Sequence[Path]) -> list[FigureProblem]:
    """检查非空、近灰度、短边>=472px、长边>=709px，以及 SVG stroke-width>=1px。"""
    problems: list[FigureProblem] = []
    for figure_index, raw_path in enumerate(paths, start=1):
        try:
            path = Path(raw_path)
        except Exception:
            found = _Problems(figure_index, "无效路径")
            found.add("unreadable", "路径无效或无法访问")
            problems.extend(found.items)
            continue

        found = _Problems(figure_index, _display_name(path))
        try:
            is_file = path.is_file()
        except Exception:
            found.add("unreadable", "无法访问文件元数据")
            problems.extend(found.items)
            continue
        if not is_file:
            found.add("unreadable", "文件不存在或不是普通文件")
            problems.extend(found.items)
            continue

        try:
            if path.suffix.lower() == ".svg":
                _inspect_svg(path, found)
            else:
                _inspect_raster(path, found)
        except (MemoryError, RecursionError):
            found.add("resource_limit", "处理图像时超出安全资源上限")
        except Exception:
            found.add("unreadable", "无法安全检查图像")
        problems.extend(found.items)
    return problems


def _display_name(path: Path) -> str:
    try:
        name = path.name or "未命名文件"
    except Exception:
        return "无效路径"
    if len(name) <= _MAX_DISPLAY_NAME:
        return name
    side = (_MAX_DISPLAY_NAME - 3) // 2
    return f"{name[:side]}...{name[-side:]}"


def _inspect_raster(path: Path, problems: _Problems) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as opened:
                opened.seek(0)
                width, height = opened.size
                if width <= 0 or height <= 0:
                    problems.add("invalid_dimension", "位图尺寸必须为有限正数")
                    return
                if width * height > MAX_RASTER_PIXELS:
                    problems.add(
                        "resource_limit",
                        f"位图像素数超过 {MAX_RASTER_PIXELS:,} 的安全上限",
                    )
                    return
                _check_resolution(width, height, problems)
                rgba = opened.convert("RGBA")
                rgba.load()

            try:
                with Image.new("RGBA", rgba.size, (255, 255, 255, 255)) as white:
                    with Image.alpha_composite(white, rgba) as composited:
                        rgb = composited.convert("RGB")
                try:
                    if _raster_is_blank(rgb):
                        problems.add("blank", "图像缺少足够的明暗对比或有效深色线条")
                    if _raster_has_color(rgb):
                        problems.add("color", "图像包含明显的非灰度彩色像素")
                finally:
                    rgb.close()
            finally:
                rgba.close()
    except (MemoryError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        problems.add("resource_limit", "位图解码超过安全资源上限")
    except Exception:
        problems.add("unreadable", "无法读取或解码图像")


def _raster_is_blank(image: Image.Image) -> bool:
    gray = image.convert("L")
    try:
        low, high = gray.getextrema()
        if high - low < 8:
            return True
        histogram = gray.histogram()
        dark_pixels = sum(histogram[:_DARK_LUMINANCE])
        required = max(8, image.width * image.height // 100_000)
        return dark_pixels < required
    finally:
        gray.close()


def _raster_has_color(image: Image.Image) -> bool:
    channels = list(image.split())
    intermediates: list[Image.Image] = []
    try:
        red, green, blue = channels
        for first, second in ((red, green), (red, blue), (green, blue)):
            intermediates.append(ImageChops.difference(first, second))
        intermediates.append(ImageChops.lighter(intermediates[1], intermediates[2]))
        intermediates.append(ImageChops.lighter(intermediates[0], intermediates[3]))
        histogram = intermediates[-1].histogram()
        colored_pixels = sum(histogram[_COLOR_CHANNEL_TOLERANCE + 1 :])
        required = max(8, image.width * image.height // 100_000)
        return colored_pixels >= required
    finally:
        for layer in intermediates + channels:
            layer.close()


def _inspect_svg(path: Path, problems: _Problems) -> None:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_SVG_BYTES + 1)
    except MemoryError:
        problems.add("resource_limit", "读取 SVG 时超出安全资源上限")
        return
    except Exception:
        problems.add("unreadable", "无法读取 SVG")
        return
    if len(data) > MAX_SVG_BYTES:
        problems.add("resource_limit", f"SVG 文件超过 {MAX_SVG_BYTES:,} 字节的安全上限")
        return

    try:
        xml_text = _decode_xml_for_security(data)
    except (UnicodeError, ValueError):
        problems.add("unreadable", "SVG 文本编码无效或不受支持")
        return
    security_text = _XML_NON_EXECUTING_RE.sub("", xml_text)
    if _XML_DECLARATION_RE.search(security_text):
        problems.add("unsafe_svg", "SVG 含被禁止的 DTD 或实体声明")
        return
    if _XML_STYLESHEET_RE.search(security_text):
        problems.add("unsafe_svg", "SVG 含被禁止的外部样式表处理指令")
        return

    try:
        root = ET.fromstring(data)
    except (MemoryError, RecursionError):
        problems.add("resource_limit", "解析 SVG 时超出安全资源上限")
        return
    except Exception:
        problems.add("unreadable", "无法安全解析 SVG")
        return
    if _local_name(root.tag) != "svg":
        problems.add("unreadable", "XML 根元素不是 svg")
        return

    try:
        for element, _depth in _iter_svg_elements(root):
            if _element_is_unsafe(element):
                problems.add("unsafe_svg", "SVG 含脚本、事件处理器或外部引用")
                return
    except (_SvgResourceLimit, MemoryError, RecursionError):
        problems.add("resource_limit", "SVG 结构超过元素数或深度安全上限")
        return

    dimension_status, dimensions = _svg_dimensions(root)
    if dimension_status == "invalid":
        problems.add("invalid_dimension", "SVG 尺寸或 viewBox 必须为有限正数")
    elif dimension_status == "confirmation":
        problems.add("resolution_confirmation", "无法可靠确定 SVG 像素尺寸，需人工确认")
    elif dimensions is not None:
        _check_resolution(*dimensions, problems)

    try:
        _inspect_svg_content(root, problems)
    except (_SvgResourceLimit, MemoryError, RecursionError):
        problems.add("resource_limit", "检查 SVG 内容时超出安全资源上限")
    except Exception:
        problems.add("unreadable", "无法安全检查 SVG 内容")


def _decode_xml_for_security(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValueError("unsupported XML encoding")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig")
    if data.startswith(b"<\x00"):
        return data.decode("utf-16-le")
    if data.startswith(b"\x00<"):
        return data.decode("utf-16-be")

    ascii_head = data[:512].decode("ascii", errors="ignore")
    match = _XML_ENCODING_RE.search(ascii_head)
    encoding = match.group(1).lower().replace("_", "-") if match else "utf-8"
    if encoding not in {"utf-8", "utf8", "utf-16", "utf-16le", "utf-16be"}:
        raise ValueError("unsupported XML encoding")
    return data.decode(encoding)


def _iter_svg_elements(root: ET.Element) -> Iterator[tuple[ET.Element, int]]:
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    count = 0
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > MAX_SVG_ELEMENTS or depth > MAX_SVG_DEPTH:
            raise _SvgResourceLimit
        yield element, depth
        for index in range(len(element) - 1, -1, -1):
            stack.append((element[index], depth + 1))


def _element_is_unsafe(element: ET.Element) -> bool:
    tag = _local_name(element.tag)
    if tag in _UNSAFE_SVG_TAGS:
        return True
    if tag == "style":
        css = element.text or ""
        if _CSS_IMPORT_RE.search(css) or _has_unsafe_url(css):
            return True
    for key, value in element.attrib.items():
        local = _local_name(key)
        if local.startswith("on"):
            return True
        if local == "href" and value.strip() and not value.strip().startswith("#"):
            return True
        if _CSS_IMPORT_RE.search(value) or _has_unsafe_url(value):
            return True
    return False


def _has_unsafe_url(value: str) -> bool:
    matches = list(_URL_FUNCTION_RE.finditer(value))
    if re.search(r"url\s*\(", value, flags=re.IGNORECASE) and not matches:
        return True
    return any(not _LOCAL_FRAGMENT_RE.fullmatch(match.group(1).strip()) for match in matches)


def _inspect_svg_content(root: ET.Element, problems: _Problems) -> None:
    has_mark = False
    has_stroke = False
    missing_or_unknown_width = False
    uncertain_paint = False
    root_scale_uncertain = _root_stroke_scale_uncertain(root)
    has_stylesheet = False
    has_potential_geometry = False

    for element, properties, suppressed, transform_active, style_uncertain in _walk_svg_iterative(root):
        tag = _local_name(element.tag)
        if element.attrib.get("class", "").strip():
            problems.add("style_confirmation", "SVG class 样式无法可靠应用，需人工确认")
        if tag == "style":
            has_stylesheet = True
            problems.add("style_confirmation", "SVG 样式表无法可靠关联到具体可见元素")
            continue

        if tag not in _GRAPHIC_TAGS or suppressed:
            continue
        geometry, geometry_uncertain = _element_geometry(tag, element)
        if geometry == "empty":
            continue
        has_potential_geometry = True
        element_has_mark = False

        if style_uncertain:
            element_has_mark = True

        if tag in {"image", "use"}:
            element_has_mark = True
            problems.add("svg_content_confirmation", "SVG 含需人工确认的片段引用内容")

        fill = properties.get("fill")
        if fill is None and tag in _AREA_TAGS:
            fill = "black"
        if fill is not None and not _opacity_is_zero(properties.get("fill-opacity")):
            info = _paint_info(fill)
            if info is None:
                uncertain_paint = True
                element_has_mark = True
            else:
                is_color, is_dark = info
                if is_color:
                    problems.add("color", "SVG 包含明显的非灰度填充颜色")
                element_has_mark = element_has_mark or is_color or is_dark

        stroke = properties.get("stroke", "none")
        visible_stroke = False
        if not _opacity_is_zero(properties.get("stroke-opacity")):
            stroke_info = _paint_info(stroke)
            if stroke_info is None:
                uncertain_paint = True
                visible_stroke = stroke.strip().lower() not in {"none", "transparent"}
            else:
                is_color, is_dark = stroke_info
                if is_color:
                    problems.add("color", "SVG 包含明显的非灰度描边颜色")
                visible_stroke = is_color or is_dark
        if visible_stroke:
            has_stroke = True
            element_has_mark = True
            width_value = properties.get("stroke-width")
            if width_value is None:
                missing_or_unknown_width = True
            else:
                width = _length_px(width_value)
                if width is None:
                    missing_or_unknown_width = True
                elif width < 1 - _LINE_WIDTH_EPSILON_PX:
                    problems.add("line_width", "SVG 含小于 1px 的显式线宽")
            if (
                transform_active or root_scale_uncertain
            ) and properties.get("vector-effect", "").strip().lower() != "non-scaling-stroke":
                problems.add("line_width_confirmation", "SVG 描边受无法可靠合成的缩放影响")
        if element_has_mark and (geometry_uncertain or geometry == "unknown"):
            problems.add("geometry_confirmation", "无法完整验证 SVG 图形几何，需人工确认")
        has_mark = has_mark or element_has_mark

    if has_stylesheet and has_potential_geometry:
        has_mark = True
    if not has_mark:
        problems.add("blank", "SVG 未发现有效的深色图形内容")
    if has_stroke and missing_or_unknown_width:
        problems.add("stroke_width_confirmation", "无法可靠确认所有 SVG 描边均不小于 1px")
    if uncertain_paint:
        problems.add("color_confirmation", "SVG 使用无法可靠解析的颜色表达式，需人工确认")


def _walk_svg_iterative(
    root: ET.Element,
) -> Iterator[tuple[ET.Element, dict[str, str], bool, bool, bool]]:
    stack: list[
        tuple[ET.Element, dict[str, str], int, bool, float, bool, bool]
    ] = [(root, {}, 1, False, 1.0, False, False)]
    count = 0
    while stack:
        (
            element,
            inherited,
            depth,
            ancestor_suppressed,
            ancestor_opacity,
            ancestor_transform,
            ancestor_style_uncertain,
        ) = stack.pop()
        count += 1
        if count > MAX_SVG_ELEMENTS or depth > MAX_SVG_DEPTH:
            raise _SvgResourceLimit
        local = _presentation_properties(element)
        current = dict(inherited)
        current.update(local)
        parent_vector_effect = inherited.get("vector-effect")
        local_vector_effect = local.get("vector-effect")
        if local_vector_effect is None:
            current.pop("vector-effect", None)
        elif local_vector_effect.strip().lower() == "inherit":
            if parent_vector_effect is None:
                current.pop("vector-effect", None)
            else:
                current["vector-effect"] = parent_vector_effect
        local_opacity = _opacity_value(local.get("opacity"))
        cumulative_opacity = ancestor_opacity * (local_opacity if local_opacity is not None else 1.0)
        irreversibly_suppressed = (
            ancestor_suppressed
            or local.get("display", "").strip().lower() == "none"
            or cumulative_opacity <= 0
        )
        visibility_suppressed = current.get("visibility", "").strip().lower() in {
            "hidden",
            "collapse",
        }
        suppressed = irreversibly_suppressed or visibility_suppressed
        transform_active = ancestor_transform or _has_transform(local.get("transform"))
        style_uncertain = ancestor_style_uncertain or bool(
            element.attrib.get("class", "").strip()
        )
        yield element, current, suppressed, transform_active, style_uncertain
        for index in range(len(element) - 1, -1, -1):
            stack.append(
                (
                    element[index],
                    current,
                    depth + 1,
                    irreversibly_suppressed,
                    cumulative_opacity,
                    transform_active,
                    style_uncertain,
                )
            )


def _presentation_properties(element: ET.Element) -> dict[str, str]:
    properties: dict[str, str] = {}
    for key, value in element.attrib.items():
        local = _local_name(key)
        if local in {
            "color",
            "display",
            "fill",
            "fill-opacity",
            "opacity",
            "stroke",
            "stroke-opacity",
            "stroke-width",
            "transform",
            "vector-effect",
            "visibility",
        }:
            properties[local] = value.strip()
    style = element.attrib.get("style", "")
    for declaration in style.split(";"):
        if ":" not in declaration:
            continue
        key, value = declaration.split(":", 1)
        properties[key.strip().lower()] = value.strip()
    return properties


def _element_geometry(tag: str, element: ET.Element) -> tuple[str, bool]:
    if tag == "path":
        data = element.attrib.get("d", "").strip()
        has_explicit_draw = bool(_PATH_DRAW_RE.search(data[1:])) if data else False
        has_implicit_lineto = len(_PATH_NUMBER_RE.findall(data[1:])) >= 4 if data else False
        if (
            not data
            or data[0] not in {"M", "m"}
            or not _PATH_ALLOWED_RE.fullmatch(data)
            or not (has_explicit_draw or has_implicit_lineto)
        ):
            return "empty", False
        return "unknown", True
    if tag == "rect":
        return _combined_geometry_lengths(
            element.attrib.get("width"), element.attrib.get("height")
        )
    if tag == "circle":
        return _geometry_length(element.attrib.get("r"))
    if tag == "ellipse":
        return _combined_geometry_lengths(
            element.attrib.get("rx"), element.attrib.get("ry")
        )
    if tag in {"polygon", "polyline"}:
        points = _parse_points(element.attrib.get("points", ""))
        if points is None:
            return "unknown", True
        minimum = 3 if tag == "polygon" else 2
        return ("visible", False) if len(points) >= minimum else ("empty", False)
    if tag == "line":
        coordinates = [_coordinate(element.attrib.get(key)) for key in ("x1", "y1", "x2", "y2")]
        if any(value is None for value in coordinates):
            return "unknown", True
        x1, y1, x2, y2 = coordinates
        return ("visible", False) if (x1, y1) != (x2, y2) else ("empty", False)
    if tag == "text":
        return ("visible", False) if "".join(element.itertext()).strip() else ("empty", False)
    if tag in {"image", "use"}:
        return "unknown", True
    return "empty", False


def _combined_geometry_lengths(*values: str | None) -> tuple[str, bool]:
    parsed = [_geometry_length(value) for value in values]
    if any(state == "empty" for state, _uncertain in parsed):
        return "empty", False
    if any(state == "unknown" for state, _uncertain in parsed):
        return "unknown", True
    return "visible", any(uncertain for _state, uncertain in parsed)


def _geometry_length(value: str | None) -> tuple[str, bool]:
    if value is None:
        return "empty", False
    match = _SVG_LENGTH_RE.fullmatch(value.strip().lower())
    if not match:
        return "unknown", True
    number = float(match.group(1))
    if not math.isfinite(number) or number <= 0:
        return "empty", False
    unit = match.group(2)
    return "visible", unit == "%" or unit not in _LENGTH_TO_PX


def _parse_points(value: str) -> list[tuple[float, float]] | None:
    tokens = [token for token in re.split(r"[\s,]+", value.strip()) if token]
    if len(tokens) % 2:
        return None
    try:
        numbers = [float(token) for token in tokens]
    except ValueError:
        return None
    if not all(math.isfinite(number) for number in numbers):
        return None
    return list(zip(numbers[::2], numbers[1::2]))


def _coordinate(value: str | None) -> float | None:
    if value is None or not value.strip():
        return 0.0
    match = _SVG_LENGTH_RE.fullmatch(value.strip().lower())
    if not match or match.group(2) not in _LENGTH_TO_PX:
        return None
    number = float(match.group(1)) * _LENGTH_TO_PX[match.group(2)]
    return number if math.isfinite(number) else None


def _has_transform(value: str | None) -> bool:
    return bool(
        value
        and re.search(r"(?:matrix|scale|skewx|skewy)\s*\(", value, flags=re.IGNORECASE)
    )


def _root_stroke_scale_uncertain(root: ET.Element) -> bool:
    view_box = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if not view_box:
        return False
    try:
        values = [float(value) for value in re.split(r"[\s,]+", view_box.strip())]
    except ValueError:
        return False
    if len(values) != 4 or not _valid_dimensions(values[2], values[3]):
        return False
    width = _length_px(root.attrib.get("width"))
    height = _length_px(root.attrib.get("height"))
    if width is None or height is None:
        return True
    return not (
        math.isclose(width / values[2], 1.0, abs_tol=1e-9)
        and math.isclose(height / values[3], 1.0, abs_tol=1e-9)
    )


def _svg_dimensions(root: ET.Element) -> tuple[str, tuple[float, float] | None]:
    width_value = root.attrib.get("width")
    height_value = root.attrib.get("height")
    width = _length_px(width_value)
    height = _length_px(height_value)
    if width is not None and height is not None:
        if _valid_dimensions(width, height):
            return "ok", (width, height)
        return "invalid", None
    if _invalid_svg_length(width_value) or _invalid_svg_length(height_value):
        return "invalid", None
    if width_value is not None or height_value is not None:
        return "confirmation", None

    view_box = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if not view_box:
        return "confirmation", None
    try:
        values = [float(value) for value in re.split(r"[\s,]+", view_box.strip())]
    except ValueError:
        return "invalid", None
    if (
        len(values) != 4
        or not all(math.isfinite(value) for value in values)
        or values[2] <= 0
        or values[3] <= 0
    ):
        return "invalid", None
    return "ok", (values[2], values[3])


def _check_resolution(width: float, height: float, problems: _Problems) -> None:
    if not _valid_dimensions(width, height):
        problems.add("invalid_dimension", "图像尺寸必须为有限正数")
        return
    short_side, long_side = sorted((width, height))
    if short_side < _MIN_SHORT_SIDE or long_side < _MIN_LONG_SIDE:
        problems.add(
            "resolution",
            f"分辨率 {width:g}x{height:g}px 低于短边 {_MIN_SHORT_SIDE}px、长边 {_MIN_LONG_SIDE}px 的要求",
        )


def _valid_dimensions(width: float, height: float) -> bool:
    return math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0


def _invalid_svg_length(value: str | None) -> bool:
    if value is None:
        return False
    normalized = value.strip().lower()
    if normalized in {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity"}:
        return True
    match = _SVG_LENGTH_RE.fullmatch(normalized)
    if not match:
        return False
    number = float(match.group(1))
    return not math.isfinite(number) or number <= 0


def _length_px(value: str | None) -> float | None:
    if value is None:
        return None
    match = _SVG_LENGTH_RE.fullmatch(value.strip().lower().replace("!important", ""))
    if not match:
        return None
    factor = _LENGTH_TO_PX.get(match.group(2))
    if factor is None:
        return None
    number = float(match.group(1))
    if not math.isfinite(number) or number < 0:
        return None
    return number * factor


def _paint_info(value: str) -> tuple[bool, bool] | None:
    normalized = value.strip().lower().replace("!important", "").strip()
    if normalized in {"none", "transparent"}:
        return False, False
    if normalized in {"inherit", "currentcolor", "context-fill", "context-stroke"}:
        return None
    if normalized.startswith("url(") or normalized.startswith("var("):
        return None
    try:
        channels = ImageColor.getrgb(normalized)
    except ValueError:
        return None
    if len(channels) == 4 and channels[3] == 0:
        return False, False
    red, green, blue = channels[:3]
    is_color = max(red, green, blue) - min(red, green, blue) > _COLOR_CHANNEL_TOLERANCE
    luminance = (299 * red + 587 * green + 114 * blue) / 1000
    return is_color, luminance < _DARK_LUMINANCE


def _opacity_is_zero(value: str | None) -> bool:
    opacity = _opacity_value(value)
    return opacity is not None and opacity <= 0


def _opacity_value(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        opacity = float(value.strip())
    except ValueError:
        return None
    return opacity if math.isfinite(opacity) else None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()
