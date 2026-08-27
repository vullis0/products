from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import sys
import threading
import types

import pytest

from app import mermaid as mermaid_module
from app.figure_compliance import inspect_filing_figures
from app.mermaid import apply_cnipa_style


def test_flowchart_from_steps_preserves_complete_long_labels():
    step = (
        "步骤S1：采集位于安全帽前额、头顶、左颞部和右颞部的压力时间序列，"
        "对每个时间序列依次执行滤波、去基线、滑动窗口相关性计算和阈值判断，"
        "并输出真实佩戴、规范佩戴或佩戴不规范的检测结果。"
    )

    source = mermaid_module.flowchart_from_steps([step])

    assert step in source
    assert "…" not in source


def test_chromium_discovery_falls_back_to_a_system_browser(
    tmp_path: Path, monkeypatch
):
    chrome = tmp_path / "google-chrome"
    chrome.write_text("browser", encoding="utf-8")
    chrome.chmod(0o755)
    monkeypatch.delenv("MERMAID_CHROMIUM", raising=False)
    monkeypatch.delenv("PUPPETEER_EXECUTABLE_PATH", raising=False)
    monkeypatch.setattr(mermaid_module, "_playwright_cache_roots", lambda: [])
    monkeypatch.setattr(mermaid_module, "_SYSTEM_CHROME_PATHS", [])
    monkeypatch.setattr(
        shutil,
        "which",
        lambda command: str(chrome) if command == "google-chrome" else None,
    )
    monkeypatch.setitem(sys.modules, "playwright", None)

    assert mermaid_module._chromium() == str(chrome)


def test_mermaid_rendering_uses_chrome_cli_without_python_playwright(
    tmp_path: Path, monkeypatch
):
    output = tmp_path / "figure.svg"
    calls: list[tuple[str, Path, int]] = []

    def cli_renderer(source: str, out_path: Path, scale: int) -> bool:
        calls.append((source, out_path, scale))
        out_path.write_text("<svg/>", encoding="utf-8")
        return True

    monkeypatch.setattr(mermaid_module, "mmdc_available", lambda: False)
    monkeypatch.setattr(mermaid_module, "_playwright_available", lambda: False)
    monkeypatch.setattr(
        mermaid_module, "_chrome_cli_available", lambda: True, raising=False
    )
    monkeypatch.setattr(
        mermaid_module, "_render_mermaid_chrome_cli", cli_renderer, raising=False
    )

    assert mermaid_module.render_mermaid_svg("flowchart TD\nA-->B", output)
    assert len(calls) == 1
    assert calls[0][1:] == (output, 1)
    assert "flowchart TD\nA-->B" in calls[0][0]


@pytest.mark.skipif(
    not getattr(mermaid_module, "_chrome_cli_available", lambda: False)(),
    reason="No system Chromium-family browser is installed",
)
def test_system_chrome_cli_renders_real_mermaid_svg_and_png(
    tmp_path: Path, monkeypatch
):
    svg = tmp_path / "flow.svg"
    png = tmp_path / "flow.png"
    monkeypatch.setattr(mermaid_module, "mmdc_available", lambda: False)
    monkeypatch.setattr(mermaid_module, "_playwright_available", lambda: False)

    assert mermaid_module.render_mermaid_svg(
        'flowchart TD\nA["开始"] --> B["完成"]', svg
    )
    assert svg.read_text(encoding="utf-8").lstrip().startswith("<svg")
    assert [
        problem
        for problem in inspect_filing_figures([svg])
        if not problem.kind.endswith("_confirmation")
    ] == []
    assert mermaid_module.render_mermaid_png(
        'flowchart TD\nA["开始"] --> B["完成"]', png
    )
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_playwright_availability_detects_an_importable_python_package(
    monkeypatch,
):
    package = types.ModuleType("playwright")
    package.__path__ = []
    sync_api = types.ModuleType("playwright.sync_api")
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)
    monkeypatch.setattr(mermaid_module, "_chromium", lambda: "/browser")

    assert mermaid_module._playwright_available() is True


def test_system_chrome_cli_preserves_previous_output_after_failure(
    tmp_path: Path, monkeypatch
):
    output = tmp_path / "partial.svg"
    output.write_bytes(b"previous-success")
    monkeypatch.setattr(mermaid_module, "_chromium", lambda: "/missing/chrome")

    assert not mermaid_module._render_mermaid_chrome_cli(
        "flowchart TD\nA-->B", output, 1
    )
    assert output.read_bytes() == b"previous-success"


def test_system_chrome_cli_rejects_unsafe_svg_and_preserves_previous_output(
    tmp_path: Path, monkeypatch
):
    output = tmp_path / "figure.svg"
    output.write_bytes(b"previous-success")
    unsafe = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        b'<foreignObject width="20" height="20"><div>unsafe</div></foreignObject>'
        b"</svg>"
    )
    monkeypatch.setattr(
        mermaid_module, "_mermaid_svg_via_chrome_cli", lambda _source: unsafe
    )

    assert not mermaid_module._render_mermaid_chrome_cli(
        "flowchart TD\nA-->B", output, 1
    )
    assert output.read_bytes() == b"previous-success"


def test_svg_viewport_uses_the_declared_height_and_bounds_large_figures():
    assert mermaid_module._svg_viewport(
        b'<svg width="1200" height="1800"></svg>'
    ) == (1200, 1800)
    assert mermaid_module._svg_viewport(
        b'<svg viewBox="0 0 2000 3000"></svg>'
    ) == (1334, 2000)


@pytest.mark.skipif(
    not getattr(mermaid_module, "_chrome_cli_available", lambda: False)(),
    reason="No system Chromium-family browser is installed",
)
def test_system_chrome_cli_blocks_page_network_requests():
    requested = threading.Event()

    class ProbeHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            requested.set()
            self.send_response(204)
            self.end_headers()

        def log_message(self, _format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        source = apply_cnipa_style(
            "flowchart TD\n"
            f'A["<img src=\'http://127.0.0.1:{port}/mermaid-probe\'>"] --> B'
        )
        mermaid_module._mermaid_svg_via_chrome_cli(source)
        assert not requested.wait(0.5)
    finally:
        server.shutdown()
        server.server_close()


def test_cnipa_style_replaces_user_color_init():
    source = '%%{init: {"theme":"dark","themeVariables":{"primaryColor":"#f00"}}}%%\nflowchart TD\nA-->B'
    styled = apply_cnipa_style(source)
    assert styled.count("%%{init:") == 1
    assert "#f00" not in styled
    assert '"primaryColor": "#ffffff"' in styled
    assert "stroke-width:1px" in styled


def test_cnipa_style_adds_one_init_when_source_has_none():
    styled = apply_cnipa_style("flowchart TD\nA-->B")

    assert styled.count("%%{init:") == 1
    assert "flowchart TD\nA-->B" in styled


def test_cnipa_style_removes_init_after_bom_and_leading_whitespace():
    source = (
        '\ufeff \n\t%%{init: {"theme":"forest","themeVariables":{"lineColor":"red"}}}%%\n'
        "flowchart LR\nA --> B"
    )

    styled = apply_cnipa_style(source)

    assert styled.count("%%{init:") == 1
    assert "forest" not in styled
    assert "red" not in styled
    assert "flowchart LR\nA --> B" in styled


def test_cnipa_style_preserves_entire_diagram_body():
    body = 'flowchart TD\n    A["采集"] --> B["处理"]\n    B --> C["输出"]'

    styled = apply_cnipa_style(body)

    assert body in styled


def test_cnipa_style_is_idempotent():
    once = apply_cnipa_style("flowchart TD\nA-->B")
    twice = apply_cnipa_style(once)

    assert twice == once
    assert twice.count("%%{init:") == 1
    assert twice.count("classDef default") == 1
    assert twice.count("linkStyle default") == 1


def test_cnipa_style_removes_all_user_style_directives_without_losing_diagram():
    source = (
        'flowchart TD\nA["开始"] --> B["处理"]; '
        "style A fill:#ff0000,stroke:#00ff00,stroke-width:4px; "
        "classDef warning fill:#ffff00,stroke:#ff00ff,stroke-width:3px; "
        "linkStyle 0 stroke:#0000ff,stroke-width:5px; B --> C[\"结束\"]\n"
        "classDef danger fill:red,stroke:blue\n"
        "linkStyle 1 stroke:green,stroke-width:2px"
    )

    styled = apply_cnipa_style(source)

    assert 'A["开始"] --> B["处理"]' in styled
    assert 'B --> C["结束"]' in styled
    for forbidden in (
        "#ff0000",
        "#00ff00",
        "#ffff00",
        "#ff00ff",
        "#0000ff",
        "fill:red",
        "stroke:blue",
        "stroke:green",
        "stroke-width:4px",
        "stroke-width:3px",
        "stroke-width:5px",
        "stroke-width:2px",
    ):
        assert forbidden not in styled
    assert styled.count("classDef") == 1
    assert styled.count("linkStyle") == 1
    assert "style A" not in styled


def test_cnipa_style_remains_idempotent_after_removing_inline_directives():
    source = (
        "flowchart TD\nA-->B; style A fill:#f00; "
        "classDef colored fill:#0f0; linkStyle 0 stroke:#00f; B-->C"
    )

    once = apply_cnipa_style(source)
    twice = apply_cnipa_style(once)

    assert twice == once
    assert "A-->B" in twice and "B-->C" in twice
    assert twice.count("classDef") == 1
    assert twice.count("linkStyle") == 1


def test_cnipa_style_keeps_node_whose_id_is_style():
    body = 'flowchart LR\nstyle["style label"] --> B["结束"]'

    styled = apply_cnipa_style(body)

    assert body in styled


def test_cnipa_style_comment_brackets_do_not_hide_following_style_directive():
    source = (
        "%% note with unmatched [\n"
        "flowchart TD\n"
        "A --> B\n"
        "style A fill:#f00,stroke:#0f0,stroke-width:4px"
    )

    once = apply_cnipa_style(source)
    twice = apply_cnipa_style(once)

    assert "%% note with unmatched [" in twice
    assert "A --> B" in twice
    assert "#f00" not in twice and "#0f0" not in twice
    assert twice == once


def test_cnipa_style_removes_user_init_after_comments_and_inside_body():
    source = (
        "%% leading note\n"
        '%%{init: {"theme":"dark"}}%%\n'
        "flowchart TD\nA --> B\n"
        '%%{init: {"theme":"forest"}}%%\n'
    )

    styled = apply_cnipa_style(source)

    assert styled.count("%%{init:") == 1
    assert "dark" not in styled and "forest" not in styled
    assert "%% leading note" in styled and "A --> B" in styled


def test_render_entrypoints_always_pass_cnipa_styled_source_to_renderer(
    tmp_path: Path, monkeypatch
):
    captured: list[str] = []

    def fake_renderer(source: str, _out_path: Path, _scale: int) -> bool:
        captured.append(source)
        return True

    monkeypatch.setattr(mermaid_module, "mmdc_available", lambda: True)
    monkeypatch.setattr(mermaid_module, "_render_mermaid_mmdc", fake_renderer)
    source = (
        '%%{init: {"theme":"dark"}}%%\nflowchart TD\nA-->B\n'
        "style A fill:#f00,stroke-width:4px"
    )

    assert mermaid_module.render_mermaid_png(source, tmp_path / "figure.png")
    assert mermaid_module.render_mermaid_svg(
        apply_cnipa_style(source), tmp_path / "figure.svg"
    )

    assert len(captured) == 2
    assert captured[0] == captured[1]
    for rendered_source in captured:
        assert rendered_source.count("%%{init:") == 1
        assert rendered_source.count("classDef") == 1
        assert rendered_source.count("linkStyle") == 1
        assert "#f00" not in rendered_source
        assert "stroke-width:4px" not in rendered_source


def test_svg_to_png_converter_accepts_a_safe_svg_and_uses_bounded_renderer(
    tmp_path: Path, monkeypatch
):
    source = tmp_path / "safe.svg"
    source.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800" '
        'viewBox="0 0 1200 1800">'
        '<rect x="100" y="100" width="1000" height="1600" fill="none" '
        'stroke="black" stroke-width="10"/>'
        '</svg>',
        encoding="utf-8",
    )
    output = tmp_path / "safe.png"
    calls: list[tuple[bytes, Path, int]] = []

    def reliable_renderer(svg_data: bytes, output_png: Path, scale: int) -> bool:
        calls.append((svg_data, output_png, scale))
        output_png.write_bytes(b"bounded-png")
        return True

    monkeypatch.setattr(
        mermaid_module, "_render_svg_playwright", reliable_renderer
    )

    assert mermaid_module.render_svg_png(source, output, scale=2) is True
    assert calls == [(source.read_bytes(), output, 2)]
    assert output.read_bytes() == b"bounded-png"


def test_svg_to_png_converter_never_invokes_browser_for_unsafe_svg(
    tmp_path: Path, monkeypatch
):
    source = tmp_path / "unsafe.svg"
    source.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800">'
        '<script>alert("must not execute")</script>'
        '<rect width="1000" height="1600" stroke="black" stroke-width="10"/>'
        '</svg>',
        encoding="utf-8",
    )
    output = tmp_path / "unsafe.png"
    calls: list[str] = []

    monkeypatch.setattr(
        mermaid_module,
        "_render_svg_playwright",
        lambda *args, **kwargs: calls.append("browser") or True,
    )

    assert mermaid_module.render_svg_png(source, output) is False
    assert calls == []
    assert not output.exists()


@pytest.mark.skipif(
    not getattr(mermaid_module, "svg_render_available", lambda: False)(),
    reason="Playwright Chromium is unavailable in this environment",
)
def test_svg_to_png_converter_runs_with_the_real_browser_when_available(tmp_path: Path):
    source = tmp_path / "integration.svg"
    source.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1800" '
        'viewBox="0 0 1200 1800">'
        '<rect x="140" y="180" width="920" height="1440" fill="none" '
        'stroke="#000" stroke-width="10"/>'
        '</svg>',
        encoding="utf-8",
    )
    output = tmp_path / "integration.png"

    assert mermaid_module.render_svg_png(source, output, scale=1) is True
    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_cnipa_style_preserves_init_text_inside_node_label():
    body = (
        'flowchart TD\nA["literal %%{init: {\\"theme\\":\\"dark\\"}}%% text"] --> B\n'
        "C[`literal %%{init: fake}%% in backticks`] --> D"
    )

    styled = apply_cnipa_style(body)

    assert body in styled
    assert styled.count("%%{init:") == 3
    assert apply_cnipa_style(styled) == styled


def test_cnipa_style_preserves_directive_text_inside_multiline_label():
    body = (
        'flowchart TD\nA["`multiline label\n'
        '%%{init: {"theme":"dark"}}%%\n'
        "style A fill:#f00,stroke-width:4px\n"
        '`"] --> B\n'
        "%% comment with unmatched [ and `\n"
        "style B fill:#0f0,stroke-width:3px"
    )

    styled = apply_cnipa_style(body)

    assert '%%{init: {"theme":"dark"}}%%' in styled
    assert "style A fill:#f00,stroke-width:4px" in styled
    assert "%% comment with unmatched [ and `" in styled
    assert "style B fill:#0f0,stroke-width:3px" not in styled
    assert styled.count("classDef") == 1
    assert styled.count("linkStyle") == 1
    assert apply_cnipa_style(styled) == styled


def test_cnipa_style_removes_multiline_init_and_initialize_directives():
    source = (
        "%%{\n"
        "  init: {\n"
        '    "theme": "dark"\n'
        "  }\n"
        "}%%\n"
        "flowchart TD\nA --> B\n"
        '%%{initialize: {"theme":"forest"}}%%'
    )

    styled = apply_cnipa_style(source)

    assert styled.count("%%{init:") == 1
    assert "initialize:" not in styled
    assert "dark" not in styled and "forest" not in styled
    assert "flowchart TD\nA --> B" in styled
    assert apply_cnipa_style(styled) == styled


def test_cnipa_style_preserves_multiline_directive_literals_inside_label():
    body = (
        'flowchart TD\nA["`literal directive\n'
        "%%{\n"
        "  init: {\n"
        '    "theme": "dark"\n'
        "  }\n"
        "}%%\n"
        '%%{initialize: {"theme":"forest"}}%%\n'
        '`"] --> B'
    )

    styled = apply_cnipa_style(body)

    assert body in styled
    assert '"theme": "dark"' in styled
    assert '%%{initialize: {"theme":"forest"}}%%' in styled
    assert apply_cnipa_style(styled) == styled
