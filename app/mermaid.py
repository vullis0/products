"""Server-side mermaid → PNG rendering for disclosure figures.

Generated flowcharts are a *faithful* render of the disclosure's real structured
data (method_flow steps / system_design modules) — not invented images — so they
satisfy the figure-grounding contract. PNGs land in the project's ``figures/``
dir, where the existing figure count/serve/embed paths pick them up as 图N.

Rendering prefers the locally-installed ``mmdc`` (@mermaid-js/mermaid-cli), then
Python Playwright. If neither is installed, it reuses a system Chrome-family
browser through its headless CLI. All browser discovery is cross-platform and
best-effort: any failure returns [] and never breaks generation.
"""

from __future__ import annotations

import base64
import json
import math
import queue
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

# Chromium for mmdc. In the asteam sandbox it's pre-provided under
# /opt/ms-playwright; on a local Mac / Windows / Linux box it's whatever
# ``python -m playwright install chromium`` dropped into the per-user Playwright
# cache. We probe ALL of them, cross-platform, so figures render locally too.
_MMDC = Path(__file__).resolve().parent.parent / "tools" / "node_modules" / ".bin" / "mmdc"
# Vendored mermaid.js — lets us render figures through a Playwright Chromium with
# NO Node.js / mmdc at all (mmdc is just mermaid.js run in Chromium). This is the
# local-machine fallback: run-mac.sh installs a Chromium by default, so figures
# work out of the box even without Node.
_MERMAID_JS = Path(__file__).resolve().parent / "vendor" / "mermaid.min.js"

# executable glob patterns under a Playwright cache root, per OS (full chromium
# preferred over headless-shell, which mmdc/puppeteer can't always drive).
_CHROME_GLOBS = [
    "chromium-*/chrome-linux*/chrome",                                  # Linux
    "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",      # macOS
    "chromium-*/chrome-win*/chrome.exe",                                # Windows
]

_SYSTEM_CHROME_PATHS = [
    # macOS
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    # Windows
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    # Common Linux absolute paths
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/microsoft-edge",
]
_SYSTEM_CHROME_COMMANDS = [
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
    "brave-browser",
]


def _system_chromium() -> str:
    """Return an installed Chromium-family browser outside Playwright caches."""
    for candidate in _SYSTEM_CHROME_PATHS:
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    for command in _SYSTEM_CHROME_COMMANDS:
        candidate = shutil.which(command)
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return ""


def _playwright_cache_roots() -> list[Path]:
    """Standard Playwright browser-cache locations across OSes (+ overrides)."""
    roots: list[Path] = []
    envp = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if envp:
        roots.append(Path(envp))
    roots.append(Path("/opt/ms-playwright"))                # asteam sandbox / Linux system
    home = Path.home()
    roots.append(home / "Library" / "Caches" / "ms-playwright")   # macOS
    roots.append(home / ".cache" / "ms-playwright")               # Linux user
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        roots.append(Path(local_appdata) / "ms-playwright")        # Windows
    return roots


def _chromium() -> str:
    # 1) explicit override wins (lets a user point at any chromium build)
    exe = os.environ.get("MERMAID_CHROMIUM") or os.environ.get("PUPPETEER_EXECUTABLE_PATH")
    if exe and Path(exe).exists():
        return exe
    # 2) scan the per-OS Playwright caches
    for root in _playwright_cache_roots():
        if not root.is_dir():
            continue
        for pat in _CHROME_GLOBS:
            hits = sorted(root.glob(pat))
            if hits:
                return str(hits[-1])   # any working chromium; take the last (highest rev)
    # 3) reuse a browser already installed on the host machine
    system_chrome = _system_chromium()
    if system_chrome:
        return system_chrome
    # 4) last resort: ask Playwright's own Python API where its chromium lives
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ep = p.chromium.executable_path
            if ep and Path(ep).exists():
                return ep
    except Exception:
        pass
    return ""


def mmdc_available() -> bool:
    """The Node-based mmdc path (fast; used in the sandbox where it's installed)."""
    return _MMDC.exists() and bool(_chromium())


def _playwright_available() -> bool:
    """The Node-free path: a Chromium + vendored mermaid.js + playwright python."""
    if not (_MERMAID_JS.exists() and bool(_chromium())):
        return False
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:
        return False


def _chrome_cli_available() -> bool:
    """Whether a Chromium-family executable can provide headless CLI rendering."""
    return bool(_chromium())


def svg_render_available() -> bool:
    """Whether a local browser can render an inert SVG to PNG."""
    return _chrome_cli_available()


def figures_available() -> bool:
    """Can we render figures through mmdc, Playwright, or a system browser."""
    return mmdc_available() or _playwright_available() or _chrome_cli_available()


def _esc(label: str) -> str:
    """Sanitize a node label for a mermaid `["..."]` string."""
    s = re.sub(r"\s+", " ", (label or "").strip())
    s = s.replace('"', "'").replace("[", "(").replace("]", ")")
    return s


def flowchart_from_steps(steps: list[str]) -> str:
    """Vertical flowchart from method_flow steps (S1→S2→…). Deterministic."""
    nodes = [s for s in (steps or []) if (s or "").strip()]
    if not nodes:
        return ""
    lines = ["flowchart TD"]
    ids = []
    for i, s in enumerate(nodes):
        nid = f"S{i}"
        ids.append(nid)
        lines.append(f'    {nid}["{_esc(s)}"]')
    for a, b in zip(ids, ids[1:]):
        lines.append(f"    {a} --> {b}")
    return "\n".join(lines)


def flow_fingerprint(steps: list[str]) -> str:
    """Stable fingerprint of method_flow steps — used to detect when the
    auto-generated flowchart is out of date vs the current disclosure."""
    import hashlib
    joined = "".join((s or "").strip() for s in (steps or []) if (s or "").strip())
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]


# --- CNIPA 白底黑框标准样式 + 横竖模版（供在线编辑：预览与官方渲染共用同一 init） ---
CNIPA_INIT = {
    "theme": "base",
    "htmlLabels": False,
    "themeVariables": {
        "background": "#ffffff",
        "primaryColor": "#ffffff", "primaryBorderColor": "#111111",
        "primaryTextColor": "#111111", "lineColor": "#111111",
        "secondaryColor": "#ffffff", "tertiaryColor": "#ffffff",
        "clusterBkg": "#ffffff", "clusterBorder": "#111111",
        "edgeLabelBackground": "#ffffff",
        "fontFamily": "SimSun, 宋体, serif", "fontSize": "14px",
    },
    "flowchart": {"curve": "linear", "htmlLabels": False},
}
_CNIPA_CLASS_DEF = "classDef default fill:#fff,stroke:#111,color:#111,stroke-width:1px;"
_CNIPA_LINK_STYLE = "linkStyle default stroke:#111,stroke-width:1px,fill:none;"
_MERMAID_INIT_KEY_RE = re.compile(
    r"(?:initialize|init)\s*:",
    flags=re.IGNORECASE,
)
_MERMAID_STYLE_STATEMENT_RE = re.compile(
    r"^\s*(?:"
    r"style\s+\S+\s+.+|"
    r"classDef\s+\S+\s+.+|"
    r"linkStyle\s+(?:default|\d+(?:\s*,\s*\d+)*)\s+.+"
    r")\s*$",
    flags=re.IGNORECASE | re.DOTALL,
)
TEMPLATE_TD = ('flowchart TD\n    A["开始"] --> B["步骤一"]\n'
               '    B --> C["步骤二"]\n    C --> D["结束"]')
TEMPLATE_LR = ('flowchart LR\n    A["开始"] --> B["步骤一"]\n'
               '    B --> C["步骤二"]\n    C --> D["结束"]')


def cnipa_directive() -> str:
    """The `%%{init:…}%%` line that applies the CNIPA white-bg/black-border style."""
    return "%%{init: " + json.dumps(CNIPA_INIT, ensure_ascii=False) + "}%%"


def apply_cnipa_style(source: str) -> str:
    """Replace source styling with one deterministic CNIPA filing style."""
    s = _remove_mermaid_init_directives((source or "").lstrip("\ufeff"))

    body = _remove_mermaid_style_statements(s).strip()
    if not body:
        return ""
    return "\n".join(
        (cnipa_directive(), body, _CNIPA_CLASS_DEF, _CNIPA_LINK_STYLE)
    )


def _remove_mermaid_init_directives(source: str) -> str:
    state = _MermaidLexState()
    output: list[str] = []
    position = 0

    while position < len(source):
        if state.at_top_level and source.startswith("%%", position):
            directive_end = _match_mermaid_init_directive(source, position)
            if directive_end is not None:
                position = directive_end
                continue

            # Mermaid comments run to the end of the physical line. Their text
            # must not mutate bracket/quote state used for subsequent lines.
            line_end = source.find("\n", position)
            if line_end < 0:
                output.append(source[position:])
                break
            output.append(source[position:line_end + 1])
            position = line_end + 1
            continue

        char = source[position]
        output.append(char)
        state.consume(char)
        position += 1
    return "".join(output)


class _MermaidLexState:
    _closing = {"[": "]", "(": ")", "{": "}"}

    def __init__(self) -> None:
        self.quote = ""
        self.escaped = False
        self.brackets: list[str] = []

    @property
    def at_top_level(self) -> bool:
        return not self.quote and not self.brackets

    def consume(self, char: str) -> None:
        if self.quote:
            if self.escaped:
                self.escaped = False
            elif char == "\\":
                self.escaped = True
            elif char == self.quote:
                self.quote = ""
            return
        if char in {'"', "'", "`"}:
            self.quote = char
        elif char in self._closing:
            self.brackets.append(char)
        elif char in self._closing.values():
            if self.brackets and self._closing[self.brackets[-1]] == char:
                self.brackets.pop()


def _is_whole_line_comment(line: str, state: _MermaidLexState) -> bool:
    return state.at_top_level and line.lstrip().startswith("%%")


def _match_mermaid_init_directive(source: str, position: int) -> int | None:
    """Return the end of a complete top-level init directive, if present."""
    if not source.startswith("%%{", position):
        return None

    content_start = position + 3
    while content_start < len(source) and source[content_start].isspace():
        content_start += 1
    if _MERMAID_INIT_KEY_RE.match(source, content_start) is None:
        return None

    depth = 1
    quote = ""
    escaped = False
    cursor = position + 3
    while cursor < len(source):
        char = source[cursor]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in {'"', "'", "`"}:
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            if depth == 1:
                return cursor + 3 if source.startswith("}%%", cursor) else None
            depth -= 1
        cursor += 1
    return None


def _remove_mermaid_style_statements(source: str) -> str:
    """Remove style statements while leaving diagram statements untouched."""
    state = _MermaidLexState()
    output: list[str] = []
    for line in source.splitlines(True):
        if _is_whole_line_comment(line, state):
            output.append(line)
        else:
            output.append(_remove_style_statements_from_line(line, state))
    return "".join(output)


def _remove_style_statements_from_line(line: str, state: _MermaidLexState) -> str:
    if line.endswith("\r\n"):
        content, ending = line[:-2], "\r\n"
    elif line.endswith(("\r", "\n")):
        content, ending = line[:-1], line[-1]
    else:
        content, ending = line, ""

    output: list[str] = []
    start = 0
    statement_started_at_top_level = state.at_top_level

    def append_statement(end: int, separator: str = "") -> None:
        statement = content[start:end]
        if (
            statement_started_at_top_level
            and state.at_top_level
            and _MERMAID_STYLE_STATEMENT_RE.match(statement)
        ):
            return
        output.append(statement + separator)

    for position, char in enumerate(content):
        if state.at_top_level and char == ";":
            append_statement(position, char)
            start = position + 1
            statement_started_at_top_level = True
            continue
        state.consume(char)

    append_statement(len(content))
    return "".join(output) + ending



def render_mermaid_png(mermaid: str, out_png: Path, scale: int = 2) -> bool:
    """Render one mermaid diagram to PNG via an available local browser backend.
    Returns True on success. Never raises."""
    return _render_mermaid(mermaid, out_png, scale=scale)


def render_mermaid_svg(mermaid: str, out_svg: Path) -> bool:
    """Render one diagram to compliant, vector and text-editable SVG."""
    return _render_mermaid(mermaid, out_svg, scale=1)


def render_svg_png(source_svg: Path, out_png: Path, scale: int = 2) -> bool:
    """Render one already-stored, compliant SVG to a bounded PNG.

    Filing-figure inspection is repeated immediately before Chromium receives
    the SVG. Any hard problem fails closed; confirmation-only findings remain
    exportable. The browser path disables JavaScript and network access.
    """
    from app.figure_compliance import MAX_SVG_BYTES, inspect_filing_figures

    source_svg = Path(source_svg)
    out_png = Path(out_png)
    if source_svg.suffix.lower() != ".svg" or out_png.suffix.lower() != ".png":
        return False
    try:
        with source_svg.open("rb") as source:
            svg_data = source.read(MAX_SVG_BYTES + 1)
        if not svg_data or len(svg_data) > MAX_SVG_BYTES:
            return False
        with tempfile.TemporaryDirectory(prefix="patent-svg-validate-") as temporary:
            stable_source = Path(temporary) / "source.svg"
            stable_source.write_bytes(svg_data)
            problems = inspect_filing_figures([stable_source])
            if any(
                not str(problem.kind).endswith("_confirmation")
                for problem in problems
            ):
                return False
        bounded_scale = max(1, min(2, int(scale)))
        if _render_svg_playwright(svg_data, out_png, bounded_scale):
            return True
        if _chrome_cli_available():
            return _render_svg_chrome_cli(svg_data, out_png, bounded_scale)
        return False
    except Exception:
        return False


def _render_svg_playwright(
    svg_data: bytes,
    out_png: Path,
    scale: int,
) -> bool:
    """Render a validated SVG as an inert image with fixed resource bounds."""
    chrome = _chromium()
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    success = False
    try:
        encoded = base64.b64encode(svg_data).decode("ascii")
        if not encoded:
            return False
        out_png.parent.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=chrome or None,
                args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
            )
            try:
                context = browser.new_context(
                    device_scale_factor=scale,
                    java_script_enabled=False,
                    viewport={"width": 1500, "height": 2100},
                )
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_default_timeout(15_000)
                page.set_content(
                    "<!DOCTYPE html><html><body style='margin:0;background:#fff'>"
                    "<img id='svg' alt='' style='display:block;max-width:1400px;"
                    "max-height:2000px;width:auto;height:auto' "
                    f"src='data:image/svg+xml;base64,{encoded}'></body></html>",
                    wait_until="load",
                    timeout=15_000,
                )
                image = page.locator("#svg")
                image.wait_for(state="visible", timeout=15_000)
                dimensions = image.bounding_box(timeout=15_000)
                if (
                    not isinstance(dimensions, dict)
                    or any(
                        not isinstance(dimensions.get(axis), (int, float))
                        or dimensions[axis] <= 0
                        for axis in ("width", "height")
                    )
                ):
                    return False
                image.screenshot(
                    path=str(out_png),
                    animations="disabled",
                    timeout=15_000,
                )
                success = out_png.is_file() and out_png.stat().st_size > 0
                return success
            finally:
                browser.close()
    except Exception:
        return False
    finally:
        if not success:
            try:
                out_png.unlink(missing_ok=True)
            except Exception:
                pass


def _render_mermaid(mermaid: str, out_path: Path, scale: int = 2) -> bool:
    """Render one mermaid diagram to png/svg (by out_path suffix). Prefers the
    fast Node-based mmdc, then Python Playwright, then the isolated headless CLI.
    Never raises."""
    mermaid = apply_cnipa_style(mermaid)
    if not mermaid.strip():
        return False
    if mmdc_available() and _render_mermaid_mmdc(mermaid, out_path, scale):
        return True
    if _playwright_available():
        return _render_mermaid_playwright(mermaid, out_path, scale)
    if _chrome_cli_available():
        return _render_mermaid_chrome_cli(mermaid, out_path, scale)
    return False


def _filing_svg_is_safe(svg_data: bytes) -> bool:
    """Accept generated SVG only when the existing filing checks find no hard issue."""
    from app.figure_compliance import MAX_SVG_BYTES, inspect_filing_figures

    if not svg_data or len(svg_data) > MAX_SVG_BYTES:
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="patent-mermaid-validate-") as temporary:
            candidate = Path(temporary) / "figure.svg"
            candidate.write_bytes(svg_data)
            return not any(
                not str(problem.kind).endswith("_confirmation")
                for problem in inspect_filing_figures([candidate])
            )
    except Exception:
        return False


def _atomic_replace_bytes(out_path: Path, data: bytes) -> bool:
    """Replace an artifact only after a complete candidate exists beside it."""
    out_path = Path(out_path)
    if not data:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = -1
    candidate: Path | None = None
    try:
        descriptor, name = tempfile.mkstemp(
            prefix=f".{out_path.name}.",
            suffix=".tmp",
            dir=str(out_path.parent),
        )
        candidate = Path(name)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(data)
            handle.flush()
        os.replace(candidate, out_path)
        return out_path.is_file() and out_path.stat().st_size == len(data)
    except Exception:
        return False
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass
        if candidate is not None:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass


def _render_mermaid_chrome_cli(mermaid: str, out_path: Path, scale: int = 2) -> bool:
    """Render Mermaid with an installed Chromium-family browser, without Playwright."""
    try:
        out_path = Path(out_path)
        suffix = out_path.suffix.lower()
        if suffix not in {".svg", ".png"}:
            return False
        svg_data = _mermaid_svg_via_chrome_cli(mermaid)
        if not _filing_svg_is_safe(svg_data):
            return False
        if suffix == ".svg":
            return (
                b"<svg" in svg_data[:1024]
                and _atomic_replace_bytes(out_path, svg_data)
            )
        return _render_svg_chrome_cli(svg_data, out_path, scale)
    except Exception:
        return False


def _chrome_cli_base_args(chrome: str, profile: Path) -> list[str]:
    return [
        chrome,
        "--headless",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-extensions",
        "--disable-sync",
        "--proxy-server=http://127.0.0.1:9",
        "--proxy-bypass-list=<-loopback>",
        "--host-resolver-rules=MAP * 0.0.0.0",
        "--metrics-recording-only",
        "--no-first-run",
        "--hide-scrollbars",
        "--allow-file-access-from-files",
        f"--user-data-dir={profile}",
    ]


def _stop_chrome_process(proc: subprocess.Popen[bytes]) -> None:
    try:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGTERM)
        elif proc.poll() is None:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        try:
            if proc.poll() is None:
                proc.terminate()
        except OSError:
            pass
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _run_chrome_until(
    command: list[str],
    ready: Callable[[bytes], bool],
    timeout: float = 20,
) -> tuple[bool, bytes]:
    """Run Chrome until its artifact is complete, then stop its process group."""
    proc: subprocess.Popen[bytes] | None = None
    output: list[bytes] = []
    chunks: queue.Queue[bytes] = queue.Queue()
    try:
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
            creationflags=(
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                if os.name == "nt"
                else 0
            ),
        )

        def read_stdout() -> None:
            assert proc is not None and proc.stdout is not None
            while True:
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    break
                chunks.put(chunk)

        threading.Thread(target=read_stdout, daemon=True).start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                output.append(chunks.get(timeout=0.1))
            except queue.Empty:
                pass
            merged = b"".join(output)
            if ready(merged):
                return True, merged
            if proc.poll() is not None and chunks.empty():
                return ready(merged), merged
        return ready(b"".join(output)), b"".join(output)
    except (OSError, ValueError):
        return False, b"".join(output)
    finally:
        if proc is not None:
            _stop_chrome_process(proc)


def _mermaid_svg_via_chrome_cli(mermaid: str) -> bytes:
    chrome = _chromium()
    if not chrome or not _MERMAID_JS.is_file():
        return b""
    encoded_source = base64.b64encode(mermaid.encode("utf-8")).decode("ascii")
    with tempfile.TemporaryDirectory(prefix="patent-mermaid-") as temporary:
        work = Path(temporary)
        shutil.copy2(_MERMAID_JS, work / "mermaid.min.js")
        profile = work / "profile"
        html_path = work / "render.html"
        html_path.write_text(
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<script src='./mermaid.min.js'></script></head><body>"
            "<script>(async()=>{try{"
            f"const raw=atob('{encoded_source}');"
            "const bytes=Uint8Array.from(raw,c=>c.charCodeAt(0));"
            "const code=new TextDecoder().decode(bytes);"
            "mermaid.initialize({startOnLoad:false,securityLevel:'strict',theme:'default'});"
            "const result=await mermaid.render('g0',code);"
            "const out=new TextEncoder().encode(result.svg);let binary='';"
            "for(let i=0;i<out.length;i+=32768){"
            "binary+=String.fromCharCode(...out.subarray(i,i+32768));}"
            "document.documentElement.innerHTML='<head></head><body data-render=\"ok\"></body>';"
            "document.body.textContent=btoa(binary);"
            "}catch(error){document.documentElement.innerHTML="
            "'<head></head><body data-render=\"error\"></body>';"
            "document.body.textContent=String(error);}})();</script></body></html>",
            encoding="utf-8",
        )
        completed, stdout = _run_chrome_until(
            _chrome_cli_base_args(chrome, profile)
            + ["--virtual-time-budget=10000", "--dump-dom", html_path.as_uri()],
            lambda output: b"</html>" in output,
            timeout=20,
        )
        if not completed:
            return b""
        match = re.search(
            r'<body\b[^>]*data-render=["\']ok["\'][^>]*>([A-Za-z0-9+/=\s]+)</body>',
            stdout.decode("utf-8", errors="replace"),
            flags=re.IGNORECASE,
        )
        if not match:
            return b""
        try:
            svg_data = base64.b64decode(re.sub(r"\s+", "", match.group(1)), validate=True)
        except Exception:
            return b""
        return svg_data if b"<svg" in svg_data[:1024] else b""


def _svg_viewport(svg_data: bytes) -> tuple[int, int]:
    text = svg_data[:131072].decode("utf-8", errors="ignore")
    viewbox = re.search(
        r'\bviewBox\s*=\s*["\']\s*[-+\d.eE]+[\s,]+[-+\d.eE]+[\s,]+'
        r'([-+\d.eE]+)[\s,]+([-+\d.eE]+)\s*["\']',
        text,
        flags=re.IGNORECASE,
    )
    width = height = 0.0
    if viewbox:
        try:
            width, height = abs(float(viewbox.group(1))), abs(float(viewbox.group(2)))
        except ValueError:
            width = height = 0.0
    if width <= 0 or height <= 0:
        width_match = re.search(r'\bwidth\s*=\s*["\']([\d.]+)', text, re.IGNORECASE)
        height_match = re.search(r'\bheight\s*=\s*["\']([\d.]+)', text, re.IGNORECASE)
        if width_match and height_match:
            width, height = float(width_match.group(1)), float(height_match.group(1))
    if width <= 0 or height <= 0:
        return 1200, 900
    shrink = min(1.0, 1400.0 / width, 2000.0 / height)
    return max(1, math.ceil(width * shrink)), max(1, math.ceil(height * shrink))


def _render_svg_chrome_cli(svg_data: bytes, out_png: Path, scale: int) -> bool:
    chrome = _chromium()
    if not chrome or not _filing_svg_is_safe(svg_data):
        return False
    try:
        width, height = _svg_viewport(svg_data)
        encoded_svg = base64.b64encode(svg_data).decode("ascii")
        with tempfile.TemporaryDirectory(prefix="patent-svg-") as temporary:
            work = Path(temporary)
            profile = work / "profile"
            html_path = work / "render.html"
            screenshot = work / "figure.png"
            html_path.write_text(
                "<!DOCTYPE html><html><head><meta charset='utf-8'><style>"
                f"html,body{{margin:0;width:{width}px;height:{height}px;overflow:hidden;"
                "background:#fff}}img{display:block;width:100%;height:100%;object-fit:contain}"
                "</style></head><body>"
                f"<img alt='' src='data:image/svg+xml;base64,{encoded_svg}'>"
                "</body></html>",
                encoding="utf-8",
            )
            def screenshot_ready(_output: bytes) -> bool:
                if not screenshot.is_file() or screenshot.stat().st_size <= 20:
                    return False
                data = screenshot.read_bytes()
                return data.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in data[-32:]

            completed, _ = _run_chrome_until(
                _chrome_cli_base_args(chrome, profile)
                + [
                    "--virtual-time-budget=5000",
                    "--run-all-compositor-stages-before-draw",
                    f"--force-device-scale-factor={max(1, min(2, int(scale)))}",
                    f"--window-size={width},{height}",
                    f"--screenshot={screenshot}",
                    html_path.as_uri(),
                ],
                screenshot_ready,
                timeout=20,
            )
            if (
                not completed
                or not screenshot.is_file()
                or not screenshot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            ):
                return False
            png_data = screenshot.read_bytes()
            if not (
                png_data.startswith(b"\x89PNG\r\n\x1a\n")
                and b"IEND" in png_data[-32:]
            ):
                return False
            return _atomic_replace_bytes(out_png, png_data)
    except Exception:
        return False


def _render_mermaid_mmdc(mermaid: str, out_path: Path, scale: int = 2) -> bool:
    """mmdc (@mermaid-js/mermaid-cli) + Chromium via a puppeteer config."""
    chrome = _chromium()
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            mmd = Path(td) / "d.mmd"
            mmd.write_text(mermaid, encoding="utf-8")
            pcfg = Path(td) / "pptr.json"
            pcfg.write_text(json.dumps({
                "executablePath": chrome,
                "args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
            }), encoding="utf-8")
            env = dict(os.environ)
            env["PUPPETEER_SKIP_DOWNLOAD"] = "1"
            proc = subprocess.run(
                [str(_MMDC), "-i", str(mmd), "-o", str(out_path),
                 "-p", str(pcfg), "-b", "white", "-s", str(scale),
                 "-w", "1400", "-H", "1000"],
                capture_output=True, text=True, timeout=90, env=env,
            )
            return proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0
    except Exception:
        return False


def _render_mermaid_playwright(mermaid: str, out_path: Path, scale: int = 2) -> bool:
    """Node-free render: drive the vendored mermaid.js inside a Playwright
    Chromium. SVG → write the rendered markup; PNG → screenshot the <svg>
    element. Best-effort; never raises."""
    chrome = _chromium()
    want_svg = out_path.suffix.lower() == ".svg"
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=chrome or None,
                args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
            )
            try:
                ctx = browser.new_context(device_scale_factor=max(1, int(scale)))
                page = ctx.new_page()
                page.set_content("<!DOCTYPE html><html><body><div id='o'></div></body></html>")
                page.add_script_tag(path=str(_MERMAID_JS))
                svg = page.evaluate(
                    """async (code) => {
                        mermaid.initialize({startOnLoad:false, securityLevel:'loose', theme:'default'});
                        const { svg } = await mermaid.render('g0', code);
                        return svg;
                    }""",
                    mermaid,
                )
                if not svg or "<svg" not in svg:
                    return False
                if want_svg:
                    out_path.write_text(svg, encoding="utf-8")
                else:
                    page.set_content(
                        "<!DOCTYPE html><html><body style='margin:0;background:#fff;"
                        f"display:inline-block'>{svg}</body></html>"
                    )
                    el = page.query_selector("svg")
                    if el is None:
                        return False
                    el.screenshot(path=str(out_path))
                return out_path.exists() and out_path.stat().st_size > 0
            finally:
                browser.close()
    except Exception:
        return False
