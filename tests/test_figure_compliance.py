from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app import figure_compliance as figure_compliance
from app.figure_compliance import inspect_filing_figures


def _kinds(path: Path) -> list[str]:
    return [problem.kind for problem in inspect_filing_figures([path])]


def test_white_raster_is_blank(tmp_path: Path):
    path = tmp_path / "blank.png"
    Image.new("RGB", (1200, 1800), "white").save(path)

    assert "blank" in _kinds(path)


def test_obviously_colored_raster_is_color(tmp_path: Path):
    path = tmp_path / "color.png"
    image = Image.new("RGB", (1200, 1800), "white")
    ImageDraw.Draw(image).rectangle((100, 100, 1100, 1700), fill=(220, 20, 60))
    image.save(path)

    assert "color" in _kinds(path)


def test_nonblank_small_grayscale_raster_has_resolution_problem(tmp_path: Path):
    path = tmp_path / "small.png"
    image = Image.new("L", (471, 708), "white")
    ImageDraw.Draw(image).line((20, 20, 450, 680), fill=0, width=3)
    image.save(path)

    assert "resolution" in _kinds(path)


def test_large_grayscale_line_art_has_no_blocking_problem(tmp_path: Path):
    path = tmp_path / "line-art.png"
    image = Image.new("L", (1200, 1800), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((200, 300, 1000, 1500), outline=0, width=3)
    draw.line((200, 900, 1000, 900), fill=0, width=3)
    image.save(path)

    assert inspect_filing_figures([path]) == []


def test_svg_sub_one_pixel_stroke_width_is_rejected(tmp_path: Path):
    path = tmp_path / "thin.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800" '
        'viewBox="0 0 1200 1800"><path d="M 10 10 L 1190 1790" '
        'stroke="black" stroke-width="0.5" fill="none"/></svg>',
        encoding="utf-8",
    )

    assert "line_width" in _kinds(path)


@pytest.mark.parametrize("case", ["missing", "unreadable"])
def test_missing_or_unreadable_figure_returns_locatable_problem(
    tmp_path: Path, case: str
):
    path = tmp_path / f"{case}.png"
    if case == "unreadable":
        path.write_bytes(b"not an image")

    problems = inspect_filing_figures([path])

    assert problems
    assert all(problem.figure_index == 1 for problem in problems)
    assert any(path.name in problem.message for problem in problems)
    assert all(str(tmp_path) not in problem.message for problem in problems)


def test_valid_size_white_raster_is_still_blank(tmp_path: Path):
    path = tmp_path / "large-blank.png"
    Image.new("L", (1200, 1800), 255).save(path)

    assert _kinds(path) == ["blank"]


def test_one_figure_can_have_multiple_problems_without_duplicate_kind(tmp_path: Path):
    path = tmp_path / "small-color.png"
    Image.new("RGB", (200, 300), (220, 20, 60)).save(path)

    problems = inspect_filing_figures([path])
    kinds = [problem.kind for problem in problems]

    assert {"color", "resolution"}.issubset(kinds)
    assert len(kinds) == len(set(kinds))


def test_svg_without_reliable_stroke_width_requires_confirmation(tmp_path: Path):
    path = tmp_path / "unspecified.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800" '
        'viewBox="0 0 1200 1800"><path d="M 10 10 L 1190 1790" '
        'stroke="black" fill="none"/></svg>',
        encoding="utf-8",
    )

    assert "stroke_width_confirmation" in _kinds(path)


def test_overlong_path_returns_problem_instead_of_raising(tmp_path: Path):
    path = tmp_path / ("x" * 5000 + ".png")

    problems = inspect_filing_figures([path])

    assert [problem.kind for problem in problems] == ["unreadable"]
    assert problems[0].figure_index == 1
    assert str(tmp_path) not in problems[0].message
    assert len(problems[0].message) < 300


def test_path_protocol_exception_is_sanitized():
    class BrokenPath:
        def __fspath__(self):
            raise RuntimeError("/secret/project/private-detail")

    problems = inspect_filing_figures([BrokenPath()])  # type: ignore[list-item]

    assert [problem.kind for problem in problems] == ["unreadable"]
    assert problems[0].figure_index == 1
    assert "secret" not in problems[0].message
    assert "RuntimeError" not in problems[0].message


def test_raster_pixel_limit_is_checked_before_conversion(tmp_path: Path, monkeypatch):
    path = tmp_path / "oversized.png"
    Image.new("L", (20, 20), 255).save(path)
    monkeypatch.setattr(figure_compliance, "MAX_RASTER_PIXELS", 100, raising=False)

    def forbidden_convert(*_args, **_kwargs):
        raise AssertionError("convert must not run after the pixel limit is exceeded")

    monkeypatch.setattr(Image.Image, "convert", forbidden_convert)

    assert _kinds(path) == ["resource_limit"]


@pytest.mark.parametrize(
    "failure",
    [
        MemoryError("allocation refused"),
        Image.DecompressionBombError("bomb"),
        Image.DecompressionBombWarning("warning promoted to error"),
    ],
)
def test_pillow_resource_failures_return_problem(tmp_path: Path, monkeypatch, failure):
    path = tmp_path / "image.png"
    path.write_bytes(b"placeholder")

    def fail_open(_path):
        raise failure

    monkeypatch.setattr(figure_compliance.Image, "open", fail_open)

    problems = inspect_filing_figures([path])

    assert [problem.kind for problem in problems] == ["resource_limit"]
    assert str(tmp_path) not in problems[0].message
    assert "allocation refused" not in problems[0].message


def test_svg_byte_limit_rejects_before_xml_parse(tmp_path: Path, monkeypatch):
    path = tmp_path / "large.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        + (" " * 100)
        + "</svg>",
        encoding="utf-8",
    )
    monkeypatch.setattr(figure_compliance, "MAX_SVG_BYTES", 64, raising=False)

    assert _kinds(path) == ["resource_limit"]


@pytest.mark.parametrize(
    ("constant", "limit", "body"),
    [
        ("MAX_SVG_ELEMENTS", 2, "<g><path d='M0 0L1 1'/></g>"),
        ("MAX_SVG_DEPTH", 2, "<g><g><path d='M0 0L1 1'/></g></g>"),
    ],
)
def test_svg_tree_limits_return_problem(
    tmp_path: Path, monkeypatch, constant: str, limit: int, body: str
):
    path = tmp_path / "complex.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">{body}</svg>',
        encoding="utf-8",
    )
    monkeypatch.setattr(figure_compliance, constant, limit, raising=False)

    assert "resource_limit" in _kinds(path)


def test_utf16_svg_doctype_and_entity_are_rejected(tmp_path: Path):
    path = tmp_path / "entity.svg"
    source = (
        '<?xml version="1.0" encoding="utf-16"?>'
        '<!DOCTYPE svg [<!ENTITY payload "unsafe">]>'
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        "<text>&payload;</text></svg>"
    )
    path.write_bytes(source.encode("utf-16"))

    assert "unsafe_svg" in _kinds(path)


@pytest.mark.parametrize(
    "body",
    [
        "<script>doSomething()</script>",
        "<foreignObject><div>html</div></foreignObject>",
        "<path d='M0 0L1 1' onclick='doSomething()'/>",
        "<image href='https://example.invalid/image.png'/>",
        "<style>@import url('https://example.invalid/style.css');</style>",
        "<path d='M0 0L1 1' style=\"fill:url(https://example.invalid/a)\"/>",
    ],
)
def test_svg_active_or_external_content_is_rejected(tmp_path: Path, body: str):
    path = tmp_path / "active.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">{body}</svg>',
        encoding="utf-8",
    )

    assert "unsafe_svg" in _kinds(path)


def test_hidden_and_empty_svg_shapes_do_not_count_as_visible(tmp_path: Path):
    path = tmp_path / "hidden.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<path d="M0 0L100 100" visibility="hidden" stroke="red" stroke-width="0.2"/>'
        '<path d="M0 0L100 100" display="none" stroke="green" stroke-width="0.2"/>'
        '<path d="M0 0L100 100" opacity="0" stroke="blue" stroke-width="0.2"/>'
        '<path d="" fill="black"/>'
        "</svg>",
        encoding="utf-8",
    )

    assert _kinds(path) == ["blank"]


def test_stroke_none_does_not_trigger_line_width_check(tmp_path: Path):
    path = tmp_path / "no-stroke.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<rect x="10" y="10" width="200" height="200" fill="black" '
        'stroke="none" stroke-width="0.2"/></svg>',
        encoding="utf-8",
    )

    assert inspect_filing_figures([path]) == []


def test_zero_opacity_stroke_does_not_count_color_or_line_width(tmp_path: Path):
    path = tmp_path / "transparent-stroke.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<path d="M0 0L100 100" fill="none" stroke="red" '
        'stroke-opacity="0" stroke-width="0.2"/></svg>',
        encoding="utf-8",
    )

    assert _kinds(path) == ["blank"]


def test_percent_svg_canvas_size_requires_resolution_confirmation(tmp_path: Path):
    path = tmp_path / "relative-size.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" '
        'viewBox="0 0 1200 1800"><path d="M0 0L100 100" fill="none" '
        'stroke="black" stroke-width="1"/></svg>',
        encoding="utf-8",
    )

    assert "resolution_confirmation" in _kinds(path)


@pytest.mark.parametrize(
    "view_box",
    ["0 0 nan 1800", "0 0 inf 1800", "0 0 0 1800", "0 0 -1 1800"],
)
def test_svg_viewbox_must_be_finite_and_positive(tmp_path: Path, view_box: str):
    path = tmp_path / "dimensions.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}">'
        '<path d="M0 0L100 100" stroke="black" stroke-width="1" fill="none"/>'
        "</svg>",
        encoding="utf-8",
    )

    assert "invalid_dimension" in _kinds(path)


def test_svg_xml_stylesheet_processing_instruction_is_rejected(tmp_path: Path):
    path = tmp_path / "stylesheet.svg"
    path.write_text(
        '<?xml version="1.0"?><?xml-stylesheet href="https://example.invalid/a.css"?>'
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<rect width="100" height="100"/></svg>',
        encoding="utf-8",
    )

    assert "unsafe_svg" in _kinds(path)


@pytest.mark.parametrize(
    "body",
    [
        '<rect width="100" height="100" fill="url(https://example.invalid/a)"/>',
        '<g filter="url(//example.invalid/filter)"><rect width="100" height="100"/></g>',
        '<path d="M0 0L100 100" marker-end="url(data:image/svg+xml,bad)"/>',
        '<animate attributeName="opacity" from="0" to="1"/>',
        '<set attributeName="display" to="none"/>',
        '<animateTransform attributeName="transform" type="scale"/>',
    ],
)
def test_svg_external_url_attributes_and_animation_are_rejected(
    tmp_path: Path, body: str
):
    path = tmp_path / "active-attribute.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">{body}</svg>',
        encoding="utf-8",
    )

    assert "unsafe_svg" in _kinds(path)


def test_svg_local_fragment_url_is_not_treated_as_external(tmp_path: Path):
    path = tmp_path / "local-fragment.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<defs><clipPath id="clip"><rect width="100" height="100"/></clipPath></defs>'
        '<rect width="100" height="100" fill="black" clip-path="url(#clip)"/>'
        "</svg>",
        encoding="utf-8",
    )

    assert "unsafe_svg" not in _kinds(path)


@pytest.mark.parametrize(
    ("parent_style", "child_style"),
    [
        ('display="none"', 'style="display:inline"'),
        ('opacity="0"', 'opacity="1"'),
    ],
)
def test_svg_ancestor_suppression_cannot_be_overridden(
    tmp_path: Path, parent_style: str, child_style: str
):
    path = tmp_path / "ancestor-hidden.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        f'<g {parent_style}><path {child_style} d="M0 0L100 100" '
        'fill="none" stroke="red" stroke-width="0.2"/></g></svg>',
        encoding="utf-8",
    )

    assert _kinds(path) == ["blank"]


def test_svg_visibility_hidden_can_be_restored_by_visible_child(tmp_path: Path):
    path = tmp_path / "visibility-restored.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<g visibility="hidden"><path visibility="visible" d="M0 0L100 100" '
        'fill="none" stroke="red" stroke-width="0.2"/></g></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "color" in kinds and "line_width" in kinds
    assert "blank" not in kinds


def test_percent_geometry_is_visible_but_requires_confirmation(tmp_path: Path):
    path = tmp_path / "percent-geometry.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<rect width="50%" height="50%" fill="black"/></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "geometry_confirmation" in kinds
    assert "blank" not in kinds


def test_empty_or_degenerate_svg_geometry_is_blank(tmp_path: Path):
    path = tmp_path / "degenerate.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<path d="not valid path data" fill="black"/>'
        '<line x1="10" y1="10" x2="10" y2="10" stroke="black" stroke-width="1"/>'
        '<polyline points="10,10" stroke="black" stroke-width="1"/>'
        "</svg>",
        encoding="utf-8",
    )

    assert _kinds(path) == ["blank"]


def test_unverified_but_plausible_path_requires_geometry_confirmation(tmp_path: Path):
    path = tmp_path / "complex-path.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<path d="M0 0 A10 10 0 0 1 100 100" fill="none" '
        'stroke="black" stroke-width="1"/></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "geometry_confirmation" in kinds
    assert "blank" not in kinds


def test_moveto_with_extra_coordinate_pair_is_potential_geometry(tmp_path: Path):
    path = tmp_path / "implicit-lineto.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<path d="M0 0 100 100" fill="none" stroke="black" '
        'stroke-width="1"/></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "geometry_confirmation" in kinds
    assert "blank" not in kinds


def test_unassociated_stylesheet_only_requires_confirmation(tmp_path: Path):
    path = tmp_path / "stylesheet-rules.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<style>.unused { fill:red; stroke:red; stroke-width:0.2px }</style>'
        '<rect width="100" height="100" fill="black"/></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "style_confirmation" in kinds
    assert "color" not in kinds
    assert "line_width" not in kinds
    assert "blank" not in kinds


def test_classed_geometry_is_not_hard_blank(tmp_path: Path):
    path = tmp_path / "classed.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<rect class="filing-node" width="100" height="100"/></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "style_confirmation" in kinds
    assert "blank" not in kinds


def test_viewbox_output_scaling_requires_line_width_confirmation(tmp_path: Path):
    path = tmp_path / "scaled.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800" '
        'viewBox="0 0 600 900"><path d="M0 0L100 100" fill="none" '
        'stroke="black" stroke-width="1"/></svg>',
        encoding="utf-8",
    )

    assert "line_width_confirmation" in _kinds(path)


def test_one_css_pixel_equivalent_mm_stroke_is_not_hard_thin(tmp_path: Path):
    path = tmp_path / "millimeter-width.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<rect width="100" height="100" fill="none" stroke="black" '
        'stroke-width="0.264583mm"/></svg>',
        encoding="utf-8",
    )

    assert "line_width" not in _kinds(path)


def test_raster_resource_limit_is_at_most_sixteen_megapixels():
    assert figure_compliance.MAX_RASTER_PIXELS <= 16_000_000


def test_xml_security_keywords_inside_comment_are_not_hard_unsafe(tmp_path: Path):
    path = tmp_path / "comment.svg"
    path.write_text(
        '<!-- <?xml-stylesheet href="https://example.invalid/a.css"?> '
        '<!DOCTYPE svg [<!ENTITY fake "x">]> -->'
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<rect width="100" height="100" fill="black"/></svg>',
        encoding="utf-8",
    )

    assert "unsafe_svg" not in _kinds(path)


def test_ancestor_class_requires_style_confirmation_and_prevents_hard_blank(
    tmp_path: Path,
):
    path = tmp_path / "ancestor-class.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<g class="styled-group"><rect width="100" height="100" '
        'fill="none" stroke="none"/></g></svg>',
        encoding="utf-8",
    )

    kinds = _kinds(path)
    assert "style_confirmation" in kinds
    assert "blank" not in kinds


def test_translate_only_transform_does_not_require_line_width_confirmation(
    tmp_path: Path,
):
    path = tmp_path / "translated.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<g transform="translate(10 20)"><rect width="100" height="100" '
        'fill="none" stroke="black" stroke-width="1"/></g></svg>',
        encoding="utf-8",
    )

    assert "line_width_confirmation" not in _kinds(path)


def test_parent_non_scaling_stroke_does_not_protect_child_from_scale(
    tmp_path: Path,
):
    path = tmp_path / "parent-vector-effect.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<g transform="scale(0.5)" vector-effect="non-scaling-stroke">'
        '<line x1="0" y1="0" x2="100" y2="100" stroke="black" '
        'stroke-width="1"/></g></svg>',
        encoding="utf-8",
    )

    assert "line_width_confirmation" in _kinds(path)
