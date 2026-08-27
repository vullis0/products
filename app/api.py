"""
FastAPI application — honest, thin HTTP layer over the workflow + store.

Endpoints (all under /api):
  GET    /api/health
  GET    /api/projects                      list projects
  POST   /api/projects                      create project (InventionInput)
  GET    /api/projects/{pid}                full project view (stages+citations)
  GET    /api/projects/{pid}/stages/{stage} typed stage payload + state
  PUT    /api/projects/{pid}/stages/{stage} save edited payload (human reflux)
  POST   /api/projects/{pid}/stages/{stage}/run       (re)generate stage
  POST   /api/projects/{pid}/stages/{stage}/approve   set approved
  POST   /api/projects/{pid}/stages/{stage}/refine    targeted field rewrite
  GET    /api/projects/{pid}/citations                list citations
  POST   /api/projects/{pid}/citations                add manual citation
  PUT    /api/projects/{pid}/citation-ranks           atomically reorder citations
  PATCH  /api/projects/{pid}/citations/{cid}          update citation fields
  DELETE /api/projects/{pid}/citations/{cid}          remove citation
  POST   /api/projects/{pid}/search                   run CNIPA search (terms)
  GET    /api/projects/{pid}/export/disclosure        download disclosure docx
"""

from __future__ import annotations

import tempfile
import uuid
import shutil
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Request
from starlette.background import BackgroundTask
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel

from app.citations import expand_markers_markdown
from app.config import AppConfig
from app.models import (
    STAGE_PAYLOAD_MODEL,
    Annotation,
    Citation,
    ComparisonReport,
    FinalPatentDraft,
    InventionInput,
    Project,
    ReviewStatus,
    SearchResult,
    StageName,
)
from app.renderers import (
    render_disclosure_docx,
    render_document_docx,
    render_documents,
    render_documents_zip,
    render_final_draft_markdown,
)
from app.runner import StructuredRunner
from app import mermaid as MM, skills
from app.store.db import CitationRankConflictError, CitationRankNotFoundError, Store
from app.workflow.engine import Workflow


class CreateProjectRequest(BaseModel):
    input: InventionInput


class RefineRequest(BaseModel):
    field_path: str
    instruction: str
    list_index: Optional[int] = None


class SearchRequest(BaseModel):
    terms: list[str]
    provider: str = "cnipa"  # "cnipa" | "anysearch"
    cn_only: bool = False     # AnySearch: keep only Chinese (CN) patents


class ManualCitationRequest(BaseModel):
    publication_number: str = ""
    title: str = ""
    url: str = ""
    abstract: str = ""


class CitationRankUpdateRequest(BaseModel):
    id: str
    rank: int
    expected_rank: int


class CitationRanksRequest(BaseModel):
    updates: list[CitationRankUpdateRequest]


class AnnotationRequest(BaseModel):
    field: str = ""
    quote: str = ""
    note: str = ""


class AnswerRequest(BaseModel):
    answer: str = ""
    dismissed: bool = False


class DecisionRequest(BaseModel):
    decision: str = "pending"                       # accepted | rejected | pending
    accepted_pairs: Optional[list[int]] = None      # confirmed 撞车点 indices (replaces flags)


class ComplianceWaiverRequest(BaseModel):
    waived: bool = True
    reason: str


class AbstractFigureRequest(BaseModel):
    figure_index: int | None = None


def _parse_stage(stage: str) -> StageName:
    try:
        return StageName(stage)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Unknown stage: {stage}")


def create_app(config: AppConfig) -> FastAPI:
    store = Store(config.db_path)
    runner = StructuredRunner(config.model, base_instructions=skills.PATENT_AGENT_SKILL)
    workflow = Workflow(store, runner, config)
    from app.agent.runner import AgentRunner
    agent = AgentRunner(config.model)
    config.artifacts_root.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="Patent Drafting v2")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Any unhandled error → JSON {detail}. Without this, FastAPI returns a plain
    # "Internal Server Error" body; the frontend's req() then can't parse it and
    # (under HTTP/2, where statusText is empty) surfaces a blank error message.
    from fastapi.requests import Request as _Request
    from fastapi.responses import JSONResponse as _JSONResponse

    @app.exception_handler(Exception)
    async def _unhandled(_req: _Request, exc: Exception):
        return _JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}"})

    def _require_project(pid: str) -> Project:
        p = store.get_project(pid)
        if p is None:
            raise HTTPException(status_code=404, detail="Unknown project")
        return p

    class _SearchUnavailable(RuntimeError):
        pass

    def _build_searcher(pid: str, provider: str, cn_only: bool = False,
                        max_results: int = 8):
        """Pick the search provider. Both expose search_terms(pid, terms,
        on_progress=...) -> (citations, notes), so callers are provider-blind.
        User selects the source explicitly (manual source selection)."""
        snap = config.artifacts_root / pid / "snapshots"
        if provider == "anysearch":
            if not config.anysearch_enabled:
                raise _SearchUnavailable("AnySearch 已禁用")
            from app.search.anysearch import AnySearchProvider
            return AnySearchProvider(
                api_key=config.anysearch_api_key, snapshot_dir=snap,
                max_results=max_results, cn_only=cn_only,
                proxy_url=config.anysearch_proxy_url,
            )
        # default: cnipa
        if not config.cnipa_enabled:
            raise _SearchUnavailable("CNIPA 检索已禁用（需 Playwright+Chromium）")
        from app.search.cnipa import CnipaSearcher
        return CnipaSearcher(snapshot_dir=snap, max_parallel=config.search_max_parallel)

    # ------------------------------------------------------------------ #
    # SPA hosting: serve the built React app (app/web_dist) at / with its
    # hashed assets. Falls back to the legacy single-page HTML if not built.
    _WEB_DIST = Path(__file__).resolve().parent / "web_dist"
    _LEGACY = Path(__file__).resolve().parent / "static" / "index.html"

    if (_WEB_DIST / "assets").is_dir():
        from fastapi.staticfiles import StaticFiles
        app.mount("/assets", StaticFiles(directory=str(_WEB_DIST / "assets")), name="assets")

    @app.get("/", response_class=HTMLResponse)
    def index():
        spa = _WEB_DIST / "index.html"
        if spa.is_file():
            return HTMLResponse(spa.read_text(encoding="utf-8"))
        if _LEGACY.is_file():
            return HTMLResponse(_LEGACY.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>Patent v2 backend</h1>")

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "model_ready": bool(config.model.api_key),
            "figure_render_available": MM.svg_render_available(),
        }

    @app.get("/api/projects")
    def list_projects():
        return {"projects": store.list_projects()}

    @app.post("/api/projects")
    def create_project(req: CreateProjectRequest):
        pid = f"proj-{uuid.uuid4().hex[:10]}"
        # When no explicit name is given, summarize a concise title from the
        # idea via DeepSeek (avoids long raw-text truncations in the nav).
        name = req.input.project_name or ""
        if not name.strip():
            name = workflow.summarize_title(req.input.idea) or (req.input.idea or pid)[:16]
            req.input.project_name = name
        project = Project(id=pid, name=name, input=req.input)
        store.create_project(project)
        return {"project_id": pid, "name": project.name}

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str):
        _require_project(pid)
        store.delete_project(pid)
        # also remove the project's on-disk artifacts (snapshots, figures,
        # exported docx) so deleting a project doesn't leak files.
        import shutil
        shutil.rmtree(config.artifacts_root / pid, ignore_errors=True)
        return {"ok": True}

    @app.post("/api/projects/{pid}/archive")
    def archive_project(pid: str, body: dict):
        _require_project(pid)
        store.set_archived(pid, bool((body or {}).get("archived", True)))
        return {"ok": True}

    @app.post("/api/projects/{pid}/rename")
    def rename_project(pid: str, body: dict):
        _require_project(pid)
        name = ((body or {}).get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="名称不能为空")
        store.rename_project(pid, name)
        return {"ok": True, "name": name}

    # ----- revision audit trail (每一轮修改的来龙去脉) --------------- #
    @app.get("/api/projects/{pid}/revisions")
    def list_revisions(pid: str):
        _require_project(pid)
        return {"revisions": store.list_revisions(pid)}

    def _revision_preview(stage: str, payload: dict) -> str:
        """从版本快照里抽一段可读预览（供资料库展开显示）。"""
        if not isinstance(payload, dict):
            return ""
        def g(k):
            v = payload.get(k)
            return v if isinstance(v, str) else ""
        if stage == StageName.DISCLOSURE.value:
            head = g("title") or "技术交底书"
            body = g("background_overview") or "；".join(payload.get("core_innovation_points", [])[:3])
            return f"{head}\n{body[:400]}"
        if stage == StageName.INTAKE.value:
            return f"{g('title_candidate') or '发明简报'}\n要解决：{g('problem_statement')[:300]}"
        if stage == StageName.FINAL_DRAFT.value:
            head = g("title") or "专利终稿"
            body = g("invention_content") or g("technical_field") or g("abstract_text")
            return f"{head}\n{body[:400]}"
        return (str(payload)[:300])

    @app.get("/api/projects/{pid}/revisions/{rid}")
    def get_revision(pid: str, rid: str):
        """取某个版本快照的可读预览（资料库点击展开用）。"""
        _require_project(pid)
        rev = store.get_revision(pid, rid)
        if not rev:
            raise HTTPException(status_code=404, detail="版本不存在")
        payload_json = (rev.get("payload_json") or "").strip()
        preview = ""
        if payload_json:
            try:
                import json as _json
                preview = _revision_preview(rev["stage"], _json.loads(payload_json))
            except Exception:
                preview = ""
        return {"id": rev["id"], "stage": rev["stage"], "kind": rev["kind"],
                "summary": rev.get("summary", ""), "created_at": rev["created_at"],
                "has_snapshot": bool(payload_json), "preview": preview}

    @app.post("/api/projects/{pid}/revisions/{rid}/restore")
    def restore_revision(pid: str, rid: str):
        """回退到某个版本：把该快照写回为当前阶段内容，并记一条「回退」版本（可再回退）。"""
        _require_project(pid)
        rev = store.get_revision(pid, rid)
        if not rev:
            raise HTTPException(status_code=404, detail="版本不存在")
        stage = store.restore_revision(pid, rid)
        if not stage:
            raise HTTPException(status_code=400, detail="该记录没有可回退的版本快照")
        ts = (rev.get("created_at") or "")[:19].replace("T", " ")
        store.add_revision(pid, stage, "restore", summary=f"回退到 {ts} 的版本")
        return {"ok": True, "stage": stage}

    # ----- per-conversation knowledge base (uploaded materials) ------- #
    @app.get("/api/projects/{pid}/attachments")
    def list_attachments(pid: str):
        _require_project(pid)
        return {"attachments": store.list_attachments(pid)}

    @app.post("/api/projects/{pid}/attachments")
    async def add_attachment(pid: str, file: UploadFile = File(...)):
        """Parse an uploaded material (pdf/docx/md/txt/xlsx) into text and add it
        to this conversation's knowledge base (injected as context on later
        turns — the "hot start")."""
        from app.ingest import extract_text, IngestError
        _require_project(pid)
        data = await file.read()
        try:
            text = extract_text(file.filename or "", data)
        except IngestError as e:
            raise HTTPException(status_code=422, detail=str(e))
        rec = store.add_attachment(
            pid, file.filename or "上传文件", file.content_type or "", text
        )
        return {"ok": True, "attachment": rec}

    @app.delete("/api/projects/{pid}/attachments/{aid}")
    def delete_attachment(pid: str, aid: str):
        _require_project(pid)
        store.delete_attachment(pid, aid)
        return {"ok": True}

    @app.get("/api/projects/{pid}/attachments/{aid}")
    def get_attachment(pid: str, aid: str):
        _require_project(pid)
        rec = store.get_attachment(pid, aid)
        if not rec:
            raise HTTPException(status_code=404, detail="附件不存在")
        return {"attachment": rec}

    @app.put("/api/projects/{pid}/attachments/{aid}")
    def update_attachment(pid: str, aid: str, body: dict):
        """Overwrite the attachment's text (inline knowledge-base edit)."""
        _require_project(pid)
        if store.get_attachment(pid, aid) is None:
            raise HTTPException(status_code=404, detail="附件不存在")
        text = (body or {}).get("text", "")
        rec = store.update_attachment_text(pid, aid, text)
        return {"ok": True, "attachment": rec}

    # ----- figures extracted from an uploaded disclosure -------------- #
    _RASTER_EXT = {"png", "jpg", "jpeg", "gif", "bmp", "webp"}
    _RASTER_PRIORITY = {extension: index for index, extension in enumerate(
        ("png", "jpg", "jpeg", "gif", "bmp", "webp")
    )}

    def _figure_units(pid: str):
        """One entry per figure (dedup by stem). A figure may have a .svg
        (crisp/editable — shown on the web) and/or a raster .png/.jpg (for docx
        embedding). Returns [{stem, display, raster}] — display = svg 优先, raster
        = 位图 (None if only svg exists)."""
        fdir = config.artifacts_root / pid / "figures"
        if not fdir.is_dir():
            return []
        by_stem: dict[str, dict] = {}
        for p in sorted(fdir.iterdir(), key=lambda path: path.name):
            if not p.is_file():
                continue
            ext = p.suffix.lstrip(".").lower()
            if ext != "svg" and ext not in _RASTER_EXT:
                continue
            u = by_stem.setdefault(
                p.stem,
                {"stem": p.stem, "svg": None, "rasters": []},
            )
            if ext == "svg":
                u["svg"] = p
            elif ext in _RASTER_EXT:
                u["rasters"].append(p)
        units = []
        for u in by_stem.values():
            rasters = sorted(
                u["rasters"],
                key=lambda path: (
                    _RASTER_PRIORITY[path.suffix.lstrip(".").lower()],
                    path.name,
                ),
            )
            raster = rasters[0] if rasters else None
            units.append({
                "stem": u["stem"],
                "display": u["svg"] or raster,
                "svg": u["svg"],
                "raster": raster,
            })
        # svg 优先展示；无 svg 则展示位图。稳定排序（短 stem 在前，上传 fig* 先于 gen_*）
        units.sort(key=lambda u: (len(u["stem"]), u["stem"]))
        return units

    def _figure_rasters(pid: str):
        """Stored raster paths in stable logical-figure order."""
        return [u["raster"] for u in _figure_units(pid) if u["raster"]]

    def _prepare_webp_for_docx(source: Path, output: Path) -> bool:
        """Normalize WebP because python-docx has no WebP image header parser."""
        try:
            from PIL import Image

            output.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as opened:
                opened.seek(0)
                rgba = opened.convert("RGBA")
            try:
                with Image.new("RGBA", rgba.size, (255, 255, 255, 255)) as white:
                    white.alpha_composite(rgba)
                    with white.convert("RGB") as rgb:
                        rgb.save(output, format="PNG")
            finally:
                rgba.close()
            return output.is_file() and output.stat().st_size > 0
        except Exception:
            try:
                output.unlink(missing_ok=True)
            except Exception:
                pass
            return False

    def _export_figure_rasters(pid: str, temporary_directory: Path) -> list[Path]:
        """Prepare exactly one DOCX-compatible raster per logical figure."""
        prepared: list[Path] = []
        for index, unit in enumerate(_figure_units(pid), start=1):
            raster = unit["raster"]
            if raster is not None:
                if raster.suffix.lower() == ".webp":
                    converted = temporary_directory / f"figure-{index}.png"
                    if not _prepare_webp_for_docx(raster, converted):
                        raise HTTPException(
                            status_code=400,
                            detail="WebP附图转换失败，不能导出正式申请文件",
                        )
                    prepared.append(converted)
                else:
                    prepared.append(raster)
                continue
            source_svg = unit["svg"]
            converted = temporary_directory / f"figure-{index}.png"
            try:
                rendered = bool(
                    source_svg
                    and MM.render_svg_png(source_svg, converted, scale=2)
                )
            except Exception:
                rendered = False
            if not rendered:
                raise HTTPException(
                    status_code=400,
                    detail="SVG附图转换失败，不能导出正式申请文件",
                )
            prepared.append(converted)
        return prepared

    def _figures_payload(pid: str):
        return [
            {
                "index": i + 1,
                "name": u["display"].name,
                "url": f"api/projects/{pid}/figures/{i + 1}",
                "editable": u["stem"] == "gen_flow",
            }
            for i, u in enumerate(_figure_units(pid))
        ]

    @app.get("/api/projects/{pid}/figures")
    def list_figures(pid: str):
        _require_project(pid)
        return {"figures": _figures_payload(pid)}

    @app.get("/api/projects/{pid}/figures/{n}")
    def get_figure(pid: str, n: int):
        _require_project(pid)
        units = _figure_units(pid)
        if n < 1 or n > len(units):
            raise HTTPException(status_code=404, detail="Unknown figure")
        f = units[n - 1]["display"]
        ext = f.suffix.lstrip(".").lower()
        media = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "bmp": "image/bmp",
            "webp": "image/webp",
            "svg": "image/svg+xml",
        }.get(ext, "application/octet-stream")
        return FileResponse(str(f), media_type=media)

    @app.post("/api/projects/{pid}/figures/generate")
    def generate_figures(pid: str):
        """Generate 说明书附图 from the disclosure's method_flow steps (svg + png).
        交底书流程图：把方法流程步骤渲成流程图，位图供 docx 嵌入。"""
        _require_project(pid)
        from app import mermaid as MM
        if not MM.figures_available():
            raise HTTPException(status_code=503, detail="图示渲染不可用（未找到 Chromium；本地请先跑 run-mac.sh 安装）")

        # flowchart from the disclosure's method_flow steps (svg + png)
        disc = store.get_stage_payload(pid, StageName.DISCLOSURE)
        steps = list(getattr(disc, "method_flow", []) or [])
        mmd = MM.flowchart_from_steps(steps)
        if not mmd:
            raise HTTPException(status_code=400, detail="尚无方法流程步骤，无法生成附图")
        fdir = config.artifacts_root / pid / "figures"
        if not MM.render_mermaid_svg(mmd, fdir / "gen_flow.svg"):
            raise HTTPException(status_code=500, detail="流程图渲染失败")
        MM.render_mermaid_png(mmd, fdir / "gen_flow.png")   # 位图供 docx 嵌入
        return {"ok": True, "figures": _figures_payload(pid)}

    # ----- 流程图 mermaid 在线编辑（源码编辑 + CNIPA 样式 + 存为附图） --------- #
    @app.get("/api/mermaid.js")
    def mermaid_js():
        """服务仓库自带的 mermaid.min.js，供前端做客户端实时预览（无需引 npm）。"""
        from app import mermaid as MM
        f = Path(MM.__file__).resolve().parent / "vendor" / "mermaid.min.js"
        if not f.is_file():
            raise HTTPException(status_code=404, detail="mermaid.js 不存在")
        return FileResponse(str(f), media_type="application/javascript")

    def _render_flow_figure(pid: str, src: str) -> bool:
        """把流程图源码用 CNIPA 样式渲成官方 SVG+PNG 落进 figures/（成为图N）。缺 Chromium 时静默跳过。"""
        from app import mermaid as MM
        if not (src or "").strip() or not MM.figures_available():
            return False
        try:
            fdir = config.artifacts_root / pid / "figures"
            styled = MM.apply_cnipa_style(src)
            if MM.render_mermaid_svg(styled, fdir / "gen_flow.svg"):
                MM.render_mermaid_png(styled, fdir / "gen_flow.png")
                return True
        except Exception:
            pass
        return False

    def _flow_state(pid: str, do_render: bool) -> dict:
        """流程图随交底书 method_flow 走：
        - 未手改（edited=False）→ 静默按当前 method_flow 生成/跟随（指纹变了就重生成，可选重渲图）；
        - 已手改（edited=True）→ 不覆盖手绘，仅标记 stale=（method_flow 已变）。
        返回 {source, edited, stale}。source 是确定性转写（非模型臆造），落图安全。"""
        import json as _json
        from app import mermaid as MM
        try:
            disc = store.get_stage_payload(pid, StageName.DISCLOSURE)
            steps = list(getattr(disc, "method_flow", []) or [])
        except Exception:
            steps = []
        cur_fp = MM.flow_fingerprint(steps)
        panel = store.get_panel(pid, StageName.DISCLOSURE.value, "flowchart_src")
        src, edited, fp = "", False, ""
        if isinstance(panel, dict):
            src = (panel.get("source") or "").strip()
            edited = bool(panel.get("edited"))
            fp = panel.get("fp") or ""

        def _persist(s: str, ed: bool):
            store.save_panel(pid, StageName.DISCLOSURE.value, "flowchart_src",
                             _json.dumps({"source": s, "edited": ed, "fp": cur_fp}, ensure_ascii=False))

        stale = False
        if not src:
            gen = MM.flowchart_from_steps(steps)
            src = gen or MM.TEMPLATE_TD
            _persist(src, False)
            if gen and do_render:
                _render_flow_figure(pid, src)
        elif not edited:
            gen = MM.flowchart_from_steps(steps)
            # Also refresh legacy auto-generated sources that used to truncate
            # every node at 60 characters, even when the step fingerprint did
            # not change.
            if gen and (fp != cur_fp or src != gen):
                src = gen
                _persist(src, False)
                if do_render:
                    _render_flow_figure(pid, src)
        else:
            stale = bool(steps) and fp != cur_fp
        return {"source": src, "edited": edited, "stale": stale}

    @app.get("/api/projects/{pid}/flowchart")
    def get_flowchart(pid: str):
        """取当前流程图源码。未手改则随 method_flow 自动跟随（并顺手落一张附图）；手改则原样返回 + stale 标记。"""
        _require_project(pid)
        from app import mermaid as MM
        st = _flow_state(pid, do_render=True)
        return {"source": st["source"], "edited": st["edited"], "stale": st["stale"],
                "cnipa_init": MM.CNIPA_INIT,
                "templates": {"td": MM.TEMPLATE_TD, "lr": MM.TEMPLATE_LR},
                "render_available": MM.figures_available()}

    @app.post("/api/projects/{pid}/flowchart")
    def save_flowchart(pid: str, body: dict):
        """存手改的流程图源码（标记 edited=True，之后不再自动跟随）；渲成官方图落 figures/。"""
        _require_project(pid)
        import json as _json
        from app import mermaid as MM
        src = ((body or {}).get("source") or "").strip()
        if not src:
            raise HTTPException(status_code=400, detail="流程图源码为空")
        try:
            disc = store.get_stage_payload(pid, StageName.DISCLOSURE)
            cur_fp = MM.flow_fingerprint(list(getattr(disc, "method_flow", []) or []))
        except Exception:
            cur_fp = ""
        store.save_panel(pid, StageName.DISCLOSURE.value, "flowchart_src",
                         _json.dumps({"source": src, "edited": True, "fp": cur_fp}, ensure_ascii=False))
        rendered = _render_flow_figure(pid, src)
        return {"ok": True, "rendered": rendered, "figures": _figures_payload(pid)}

    @app.post("/api/projects/{pid}/flowchart/sync")
    def sync_flowchart(pid: str, body: dict):
        """迭代动作：mode=regenerate → 丢弃手改、按当前 method_flow 重生成（edited=False）；
        mode=keep → 保留手绘、只把指纹对齐到当前（消除过时提示）。"""
        _require_project(pid)
        import json as _json
        from app import mermaid as MM
        mode = ((body or {}).get("mode") or "").strip()
        try:
            disc = store.get_stage_payload(pid, StageName.DISCLOSURE)
            steps = list(getattr(disc, "method_flow", []) or [])
        except Exception:
            steps = []
        cur_fp = MM.flow_fingerprint(steps)
        if mode == "regenerate":
            src = MM.flowchart_from_steps(steps) or MM.TEMPLATE_TD
            store.save_panel(pid, StageName.DISCLOSURE.value, "flowchart_src",
                             _json.dumps({"source": src, "edited": False, "fp": cur_fp}, ensure_ascii=False))
            _render_flow_figure(pid, src)
            return {"ok": True, "source": src, "edited": False, "stale": False,
                    "figures": _figures_payload(pid)}
        elif mode == "keep":
            panel = store.get_panel(pid, StageName.DISCLOSURE.value, "flowchart_src")
            src = (panel.get("source") if isinstance(panel, dict) else "") or ""
            store.save_panel(pid, StageName.DISCLOSURE.value, "flowchart_src",
                             _json.dumps({"source": src, "edited": True, "fp": cur_fp}, ensure_ascii=False))
            return {"ok": True, "source": src, "edited": True, "stale": False}
        raise HTTPException(status_code=400, detail="mode 须为 regenerate 或 keep")

    # ----- 问答 / 待办存档：留白(［待填写］) + 对话澄清问答 → Markdown 表 -------- #
    _QA_FIELD_LABELS = {
        "title": "发明名称", "technical_field": "技术领域", "background_overview": "背景技术",
        "closest_prior_art": "最接近现有技术", "background_problems": "要解决的技术问题",
        "core_innovation_points": "核心创新点", "method_flow": "方法流程", "system_design": "系统方案",
        "beneficial_effects": "有益效果", "implementation_details": "具体实施方式",
        "experiment_plan": "实验方案", "figure_descriptions": "附图说明",
    }

    @app.get("/api/projects/{pid}/qa-archive")
    def qa_archive(pid: str):
        """汇总【待填写留白】+【对话澄清问答】为 Markdown 表，供审阅/存档。"""
        _require_project(pid)
        import re as _re

        placeholders: list[dict] = []
        try:
            disc = store.get_stage_payload(pid, StageName.DISCLOSURE)
            for f, label in _QA_FIELD_LABELS.items():
                v = getattr(disc, f, None)
                texts = v if isinstance(v, list) else [v]
                for t in texts:
                    for need in _re.findall(r"［待填写[:：]?\s*([^］]*)］", str(t or "")):
                        placeholders.append({"field": f, "label": label, "need": need.strip()})
        except Exception:
            pass

        qa: list[dict] = []
        try:
            log = store.get_panel(pid, StageName.DISCLOSURE.value, "agent_log") or []
            for i, e in enumerate(log):
                if e.get("role") == "assistant" and e.get("pending"):
                    q = (e["pending"] or {}).get("question", "").strip()
                    ans = ""
                    for j in range(i + 1, len(log)):
                        if log[j].get("role") == "user":
                            ans = (log[j].get("text") or "").strip(); break
                    if q:
                        qa.append({"question": q, "answer": ans})
        except Exception:
            pass

        def _esc(s: str) -> str:
            return (s or "").replace("|", "\\|").replace("\n", " ").strip()
        lines: list[str] = []
        if placeholders:
            lines.append("## 待填写留白（需补充）\n")
            lines.append("| 栏目 | 待补内容 |\n|---|---|")
            lines += [f"| {_esc(p['label'])} | {_esc(p['need']) or '（见原文）'} |" for p in placeholders]
            lines.append("")
        if qa:
            lines.append("## 澄清问答记录\n")
            lines.append("| 问 | 答 |\n|---|---|")
            lines += [f"| {_esc(x['question'])} | {_esc(x['answer']) or '（未答）'} |" for x in qa]
        markdown = "\n".join(lines).strip() or "（暂无待办或问答）"
        return {"placeholders": placeholders, "qa": qa, "markdown": markdown}

    @app.get("/api/projects/{pid}/disclosure/suspect-values")
    def suspect_values(pid: str):
        """只读扫描：交底书正文里【无用户来源】的具体数值（温度/压力/功率/尺寸/材料规格…）。
        与【用户来源语料】（项目描述+上传材料+澄清问答）做归一化包含判断，未命中即疑似编造。
        判定【宁漏勿误】——不确定倾向「有来源」，避免把用户给过的数标可疑。不写库、不改交底书，仅供前端高亮提示。"""
        _require_project(pid)
        import re as _re

        # 归一化：去空白、全角数字/符号→半角、温度/区间符号统一，便于跨写法比对
        def _norm(s: str) -> str:
            s = (s or "")
            trans = {ord("０") + k: ord("0") + k for k in range(10)}
            trans.update({ord("．"): ord("."), ord("～"): ord("~"), ord("－"): ord("-"),
                          ord("—"): ord("-"), ord("﹣"): ord("-"), ord("　"): ord(" ")})
            s = s.translate(trans)
            s = s.replace("℃", "c").replace("°C", "c").replace("°", "").lower()
            s = _re.sub(r"到|至", "-", s)          # 中文区间词「1到2」「1至2」→「1-2」
            s = _re.sub(r"[~～\-–—]", "-", s)   # 各种连接号归一
            s = _re.sub(r"\s+", "", s)
            return s

        # 用户来源语料：项目描述 idea/context + 上传材料抽取文本 + 问答里用户的回答
        corpus_parts: list[str] = []
        try:
            proj = store.get_project(pid)
            if proj and proj.input:
                corpus_parts.append(proj.input.idea or "")
                corpus_parts.append(proj.input.context or "")
        except Exception:
            pass
        try:
            for _fn, txt in store.get_attachment_texts(pid):
                corpus_parts.append(txt or "")
        except Exception:
            pass
        try:
            log = store.get_panel(pid, StageName.DISCLOSURE.value, "agent_log") or []
            for e in log:
                if e.get("role") == "user":
                    corpus_parts.append(e.get("text") or "")
        except Exception:
            pass
        corpus = _norm("\n".join(corpus_parts))

        # 数值型片段：带单位（℃/N/W/V/A/mAh/mm/cm/kg/g/s/ms/Hz/% 等）或数字区间。
        # 单字母单位（N/W/V/A）只接【≤4 位】数字，避免把公开号 CN115146309A 的「…309A」当成 309 安培。
        # 多字符单位（mAh/mm/…）与温标/百分号不限位数。数字前加边界（非数字/字母），杜绝吃进长串中段。
        BOUND = r"(?<![0-9A-Za-z])"
        SHORT = r"\d{1,4}(?:\.\d+)?"
        NUM = r"\d+(?:\.\d+)?"
        UNIT_MULTI = r"(?:℃|°C|mAh|mm|cm|kg|mg|ms|min|Hz|kHz|dB|kPa|MPa|Pa|rpm|nm|μm|um|%)"
        UNIT_SINGLE = r"(?:[NnWwVv]|[Aa](?![Za-z]))"   # 单字母单位，后面不接字母（避免 Ah/An 之类）
        num_re = _re.compile(
            BOUND + NUM + r"\s*[~～\-–—]\s*" + NUM + r"\s*" + UNIT_MULTI       # 区间带多字符单位 38～42℃
            + r"|" + BOUND + SHORT + r"\s*[~～\-–—]\s*" + SHORT + r"\s*" + UNIT_SINGLE  # 区间带单字母单位 1~2N
            + r"|" + BOUND + NUM + r"\s*[~～\-–—]\s*" + NUM + r"(?![0-9A-Za-z])"  # 纯数字区间 1~2
            + r"|" + BOUND + NUM + r"\s*" + UNIT_MULTI                          # 单值带多字符单位 2000mAh
            + r"|" + BOUND + SHORT + r"\s*" + UNIT_SINGLE                       # 单值带单字母单位 2N / 5V
        )
        # 公开号形态（CN115146309A、115146309A、US20210123456A1 等）不是参数，直接排除
        # 匹配：6位以上数字+字母 或 2字母+6位以上数字+可选字母（不用 \b，中文上下文不触发词边界）
        patent_re = _re.compile(r"(?:[A-Z]{2}\d{6,}[A-Z]?\d?|\d{6,}[A-Z]\d?)")
        # 日期形态（2025-01 / 2025-1-8）不是测量参数，排除以降噪
        date_re = _re.compile(r"^(?:19|20)\d{2}[-–]\d{1,2}(?:[-–]\d{1,2})?$")

        suspects: list[dict] = []
        seen: set = set()
        for f, label in _QA_FIELD_LABELS.items():
            try:
                v = getattr(store.get_stage_payload(pid, StageName.DISCLOSURE), f, None)
            except Exception:
                v = None
            texts = v if isinstance(v, list) else [v]
            for idx, t in enumerate(texts):
                t = str(t or "")
                if not t:
                    continue
                # 抠掉 ［待填写：…］ 段——占位里的字样不算数值；抠掉公开号，防误当参数
                scan = _re.sub(r"［待填写[^］]*］", "", t)
                scan = patent_re.sub(" ", scan)
                for m in num_re.finditer(scan):
                    val = m.group(0).strip()
                    if date_re.match(val):     # 日期非参数，跳过降噪
                        continue
                    nval = _norm(val)
                    # 有用户来源 → 跳过。判定【宁漏勿误】：先看归一化全串是否在语料；
                    # 再退一步只看【数字核心】（如 38-42 / 5）是否出现——用户写「38-42摄氏度」而正文写
                    # 「38～42℃」时单位写法不同，只要数字对得上就当有来源，避免误报。
                    num_core = "".join(_re.findall(r"[\d.]+|-", nval))
                    if not nval or nval in corpus or (num_core and len(num_core) >= 2 and num_core in corpus):
                        continue
                    key = (f, idx, val)
                    if key in seen:
                        continue
                    seen.add(key)
                    # 取所在句作 context，供前端定位高亮
                    start = scan.rfind("。", 0, m.start()) + 1
                    end = scan.find("。", m.end())
                    ctx = scan[start:(end + 1 if end >= 0 else len(scan))].strip()[:120]
                    suspects.append({"field": f, "label": label,
                                     "index": idx if isinstance(v, list) else None,
                                     "value": val, "context": ctx})
        return {"suspects": suspects, "n": len(suspects)}

    @app.post("/api/projects/{pid}/ingest-file")
    async def ingest_file(pid: str, file: UploadFile = File(...)):
        """把上传的交底书注入【已存在的项目】：抽文本+内嵌图，归一成 intake+disclosure，
        并按 AI 评估自动重命名。用于「上传交底书」页内直传（不必回首页聊天框）。"""
        _require_project(pid)
        from app.ingest import extract_text, extract_images, extract_comments, IngestError
        data = await file.read()
        try:
            text = extract_text(file.filename or "", data)
        except IngestError as e:
            raise HTTPException(status_code=422, detail=str(e))
        try:
            imgs = extract_images(file.filename or "", data)
            if imgs:
                fdir = config.artifacts_root / pid / "figures"
                fdir.mkdir(parents=True, exist_ok=True)
                for i, (blob, ext) in enumerate(imgs, 1):
                    (fdir / f"fig{i}.{ext}").write_bytes(blob)
        except Exception:
            pass
        try:
            result = workflow.ingest_disclosure(pid, text)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"解析/评估失败：{exc}")
        # 导入文件内嵌的批注（docx 修订批注 / pdf 高亮·便签）→ 批注板块，可一键交 agent。
        imported = 0
        try:
            imported = workflow.import_disclosure_comments(
                pid, extract_comments(file.filename or "", data))
        except Exception:
            imported = 0
        p = store.get_project(pid)
        return {"project_id": pid, "name": p.name if p else pid,
                "imported_comments": imported, **result}

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        p = _require_project(pid)
        stages = {}
        for st in StageName:
            if st not in STAGE_PAYLOAD_MODEL:
                continue   # 已剥离的阶段（如 final_draft 终稿）不再有载荷，跳过
            state = store.get_stage_state(pid, st)
            payload = store.get_stage_payload(pid, st)
            stages[st.value] = {
                "status": state.status.value,
                "updated_at": state.updated_at,
                "last_edited_by": state.last_edited_by,
                "payload": payload.model_dump(mode="json"),
            }
        return {
            "project": {"id": p.id, "name": p.name, "input": p.input.model_dump(mode="json")},
            "stages": stages,
            "citations": [c.model_dump(mode="json") for c in store.list_citations(pid)],
        }

    @app.get("/api/projects/{pid}/stages/{stage}")
    def get_stage(pid: str, stage: str):
        _require_project(pid)
        st = _parse_stage(stage)
        state = store.get_stage_state(pid, st)
        payload = store.get_stage_payload(pid, st)
        return {
            "stage": st.value,
            "status": state.status.value,
            "last_edited_by": state.last_edited_by,
            "payload": payload.model_dump(mode="json"),
        }

    @app.put("/api/projects/{pid}/stages/{stage}")
    def save_stage(pid: str, stage: str, payload: dict):
        _require_project(pid)
        st = _parse_stage(stage)
        model_cls = STAGE_PAYLOAD_MODEL.get(st)
        if model_cls is None:
            raise HTTPException(status_code=400, detail=f"该阶段不可编辑（已剥离）：{stage}")
        try:
            obj = model_cls.model_validate(payload)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        # Human edit -> written to the single source of truth.
        store.save_stage_payload(pid, st, obj, edited_by="human")
        if st == StageName.FINAL_DRAFT:
            store.add_revision(
                pid,
                st.value,
                "manual_edit",
                summary="人工编辑并保存专利终稿",
            )
        return {"ok": True, "last_edited_by": "human"}

    @app.post("/api/projects/{pid}/stages/{stage}/run")
    def run_stage(pid: str, stage: str):
        _require_project(pid)
        st = _parse_stage(stage)
        try:
            payload = workflow.run_stage(pid, st)
        except Exception as exc:
            import traceback
            traceback.print_exc()  # 打印完整堆栈到日志
            raise HTTPException(status_code=500, detail=str(exc))
        return {"ok": True, "payload": payload.model_dump(mode="json")}

    @app.post("/api/projects/{pid}/disclosure/submit")
    def submit_disclosure(pid: str):
        """Mark the disclosure done and return auto-generated search terms.

        The chat shell calls this when the user submits the disclosure, then
        opens the SSE search stream with the returned terms (no manual term
        confirmation). Terms come from the confirmed intake keywords.
        """
        _require_project(pid)
        store.set_stage_status(pid, StageName.DISCLOSURE, ReviewStatus.APPROVED)
        try:
            terms = workflow.generate_search_terms(pid)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        # persist the auto terms onto the search stage so they're editable later
        sr: SearchResult = store.get_stage_payload(pid, StageName.SEARCH)
        if not sr.query_terms:
            sr.query_terms = terms
            store.save_stage_payload(pid, StageName.SEARCH, sr, status=ReviewStatus.READY_FOR_REVIEW)
        # 交底书定稿即顺手落一张流程图附图（据 method_flow 确定性生成，零点击）
        try:
            _flow_state(pid, do_render=True)
        except Exception:
            pass
        return {"ok": True, "query_terms": terms}

    @app.post("/api/projects/{pid}/disclosure/normalize-wording")
    def normalize_wording(pid: str):
        """整篇交底书用词/体例规范化（只改措辞、事实焊死、可回退）。"""
        _require_project(pid)
        try:
            r = workflow.normalize_wording(pid)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"规范化失败：{exc}")
        return {"ok": True, **r}

    @app.post("/api/projects/{pid}/optimize-prompt")
    def optimize_prompt(pid: str, body: dict):
        """把用户对话框草稿润成更清晰完整的指令（保真、不编造），填回输入框供其修改/发送。"""
        _require_project(pid)
        text = (body or {}).get("text", "")
        try:
            optimized = workflow.optimize_prompt(pid, text)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"优化失败：{exc}")
        return {"ok": True, "optimized": optimized}

    @app.post("/api/projects/{pid}/stages/{stage}/refine")
    def refine_stage(pid: str, stage: str, req: RefineRequest):
        _require_project(pid)
        st = _parse_stage(stage)
        try:
            payload = workflow.refine_field(
                pid, st, req.field_path, req.instruction, list_index=req.list_index
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {"ok": True, "payload": payload.model_dump(mode="json")}

    # ----- agent chat (对话编排层：多轮对话 + 直接改 artifact) --------- #
    @app.post("/api/projects/{pid}/category")
    def set_category(pid: str, body: dict):
        p = _require_project(pid)
        cat = (body or {}).get("category", "").strip()
        p.input.category = cat
        store.update_project_input(pid, p.input)
        return {"ok": True, "category": cat}

    @app.get("/api/projects/{pid}/agent")
    def agent_get(pid: str):
        _require_project(pid)
        from app.agent import orchestrator
        return {"transcript": orchestrator.get_transcript(store, pid)}

    # 每项目串行锁：同一项目同一时刻只允许一个 agent 轮次改写对话历史，
    # 避免"暂停后残留的后台轮次"与新轮次并发导致消息序错乱（DeepSeek 400）。
    import threading as _threading_mod
    _agent_locks: dict = {}
    def _agent_lock(pid: str):
        lk = _agent_locks.get(pid)
        if lk is None:
            lk = _agent_locks[pid] = _threading_mod.Lock()
        return lk

    @app.post("/api/projects/{pid}/agent/chat/stream")
    async def agent_chat_stream(pid: str, body: dict, request: Request):
        """与 /agent/chat 同逻辑，但用 SSE 把【每个子轮】实时推给前端：
        每当 agent 思考完一步 / 跑完一个工具，就冒一条 turn 事件（含 reasoning + tools），
        最后一条 done 事件带完整结果。让用户看得到进度、判断是在推进还是卡住。
        客户端断连（ESC 暂停）→ 置 cancel → agent 在下个子轮边界干净停下，不留后台残轮。"""
        _require_project(pid)
        from app.agent import orchestrator
        import asyncio as _asyncio
        import json as _json
        import queue as _queue
        import threading as _threading
        text = (body or {}).get("message", "").strip()
        mode = (body or {}).get("mode", "auto")
        if not text:
            raise HTTPException(status_code=400, detail="消息为空")

        q: "_queue.Queue" = _queue.Queue()
        cancel = _threading.Event()

        def worker():
            lk = _agent_lock(pid)
            lk.acquire()   # 串行：等上一轮（含被取消的残轮）真正结束再开跑
            try:
                if cancel.is_set():
                    q.put({"step": "done", "result": {"reply": "", "steps": [], "pending": None, "disclosure_changed": False}})
                    return
                result = orchestrator.chat_turn(
                    workflow, agent, pid, text, mode=mode,
                    on_step=lambda ev: q.put({"step": "turn", **ev}),
                    should_cancel=cancel.is_set,
                )
                q.put({"step": "done", "result": result})
            except Exception as exc:
                q.put({"step": "error", "detail": str(exc)})
            finally:
                lk.release()
                try: store.close()
                except Exception: pass
                q.put(None)

        async def event_gen():
            _threading.Thread(target=worker, daemon=True).start()
            yield f"data: {_json.dumps({'step': 'start'})}\n\n"
            while True:
                if await request.is_disconnected():
                    cancel.set()          # ESC/断连 → 让后台轮次在子轮边界停
                    break
                try:
                    ev = q.get_nowait()
                except _queue.Empty:
                    await _asyncio.sleep(0.3)
                    continue
                if ev is None:
                    break
                yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    @app.post("/api/projects/{pid}/agent/upload")
    async def agent_upload(pid: str, file: UploadFile = File(...), mode: str = Form("auto")):
        """在对话框里上传【材料】（文字/PDF/DOCX/MD）：抽取正文喂给 agent，让它据此整理交底书。
        不再当作『交底书』直接归一——只是对话里的一份材料。"""
        _require_project(pid)
        from app.ingest import extract_text, IngestError
        from app.agent import orchestrator
        data = await file.read()
        fn = file.filename or "材料"
        try:
            text = extract_text(fn, data)
        except IngestError as e:
            raise HTTPException(status_code=422, detail=str(e))
        prompt = (f"我上传了一份材料《{fn}》，正文如下（请阅读并据此帮我整理/完善技术交底书，"
                  f"缺关键信息就一次问我一个）：\n\n{text[:20000]}")
        try:
            with _agent_lock(pid):
                result = orchestrator.chat_turn(workflow, agent, pid, prompt, mode=mode,
                                                display=f"📎 上传材料《{fn}》")
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"处理材料失败：{exc}")
        return result

    @app.delete("/api/projects/{pid}/agent")
    def agent_reset(pid: str):
        _require_project(pid)
        from app.agent import orchestrator
        orchestrator.reset(store, pid)
        return {"ok": True}

    # ----- annotations (lightweight review notes -> feedback) --------- #
    @app.get("/api/projects/{pid}/stages/{stage}/annotations")
    def list_annotations(pid: str, stage: str):
        _require_project(pid)
        st = _parse_stage(stage)
        anns = store.list_annotations(pid, st)
        return {"annotations": [a.model_dump(mode="json") for a in anns]}

    @app.post("/api/projects/{pid}/stages/{stage}/annotations")
    def add_annotation(pid: str, stage: str, req: AnnotationRequest):
        _require_project(pid)
        st = _parse_stage(stage)
        import uuid as _uuid

        ann = Annotation(
            id=f"ann-{_uuid.uuid4().hex[:10]}", stage=st,
            field=req.field, quote=req.quote, note=req.note,
        )
        store.add_annotation(pid, ann)
        return {"ok": True, "annotation": ann.model_dump(mode="json")}

    @app.delete("/api/projects/{pid}/annotations/{ann_id}")
    def delete_annotation(pid: str, ann_id: str):
        _require_project(pid)
        store.delete_annotation(pid, ann_id)
        return {"ok": True}

    @app.put("/api/projects/{pid}/annotations/{ann_id}")
    def update_annotation(pid: str, ann_id: str, body: dict):
        """逐条编辑批注正文（只改 note）。"""
        _require_project(pid)
        note = (body or {}).get("note", "")
        n = store.update_annotation_note(pid, ann_id, note)
        if not n:
            raise HTTPException(status_code=404, detail="批注不存在")
        return {"ok": True}

    @app.post("/api/projects/{pid}/stages/{stage}/annotations/submit")
    def submit_annotations(pid: str, stage: str):
        """Compile open annotations into feedback and regenerate the stage."""
        _require_project(pid)
        st = _parse_stage(stage)
        try:
            payload = workflow.apply_annotations(pid, st)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {"ok": True, "payload": payload.model_dump(mode="json")}

    # ----- clarifying questions (agent asks on demand) ---------------- #
    @app.get("/api/projects/{pid}/stages/{stage}/questions")
    def list_questions(pid: str, stage: str):
        _require_project(pid)
        st = _parse_stage(stage)
        qs = store.list_questions(pid, st)
        return {"questions": [q.model_dump(mode="json") for q in qs]}

    @app.post("/api/projects/{pid}/stages/{stage}/questions/generate")
    def generate_questions(pid: str, stage: str):
        _require_project(pid)
        st = _parse_stage(stage)
        try:
            made = workflow.generate_questions(pid, st)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {"ok": True, "questions": [q.model_dump(mode="json") for q in made]}

    @app.post("/api/projects/{pid}/questions/{q_id}/answer")
    def answer_question(pid: str, q_id: str, req: AnswerRequest):
        _require_project(pid)
        store.answer_question(pid, q_id, answer=req.answer, dismissed=req.dismissed)
        return {"ok": True}

    # ----- citations (human curation) --------------------------------- #
    @app.get("/api/projects/{pid}/citations")
    def list_citations(pid: str):
        _require_project(pid)
        return {"citations": [c.model_dump(mode="json") for c in store.list_citations(pid)]}

    @app.post("/api/projects/{pid}/citations")
    def add_citation(pid: str, req: ManualCitationRequest):
        _require_project(pid)
        import hashlib

        key = req.publication_number or req.url or req.title
        cid = "cit-" + hashlib.sha1(f"{pid}:{key}".encode()).hexdigest()[:12]
        # Derive a public Google Patents link from the publication number when
        # the reviewer didn't supply one (keeps manual citations traceable too).
        from app.patents import public_patent_url
        url = req.url or public_patent_url(req.publication_number)
        c = Citation(
            id=cid,
            publication_number=req.publication_number,
            title=req.title,
            url=url,
            abstract=req.abstract,
            added_by="manual",
            rank=999,
        )
        store.upsert_citation(pid, c)
        return {"ok": True, "citation": c.model_dump(mode="json")}

    @app.put("/api/projects/{pid}/citation-ranks")
    def update_citation_ranks(pid: str, req: CitationRanksRequest):
        """Atomically reorder citations, rejecting writes based on stale UI state."""
        _require_project(pid)
        if not req.updates:
            raise HTTPException(status_code=400, detail="名次更新不能为空")
        ids = [update.id for update in req.updates]
        ranks = [update.rank for update in req.updates]
        if len(ids) != len(set(ids)):
            raise HTTPException(status_code=400, detail="文献名次更新中存在重复 ID")
        if any(rank < 0 for rank in ranks):
            raise HTTPException(status_code=400, detail="文献名次不能为负数")
        if len(ranks) != len(set(ranks)):
            raise HTTPException(status_code=400, detail="文献名次不能重复")
        try:
            store.update_citation_ranks(
                pid, [update.model_dump() for update in req.updates]
            )
        except CitationRankNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except CitationRankConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "ok": True,
            "citations": [
                citation.model_dump(mode="json")
                for citation in store.list_citations(pid)
            ],
        }

    @app.patch("/api/projects/{pid}/citations/{cid}")
    def update_citation(pid: str, cid: str, body: dict):
        """更新对比文献的部分字段（如 rank、decision）。"""
        _require_project(pid)
        c = store.get_citation(cid)
        if c is None:
            raise HTTPException(status_code=404, detail="该对比文献不存在")
        # 只允许更新部分字段，防止误改其他关键数据
        allowed = {"rank", "decision", "title", "abstract"}
        for k, v in body.items():
            if k in allowed:
                setattr(c, k, v)
        store.upsert_citation(pid, c)
        return {"ok": True, "citation": c.model_dump(mode="json")}

    @app.delete("/api/projects/{pid}/citations/{cid}")
    def delete_citation(pid: str, cid: str):
        _require_project(pid)
        if not store.delete_citation(pid, cid):
            raise HTTPException(status_code=404, detail="该对比文献不存在")
        return {"ok": True}

    # ----- CNIPA search ----------------------------------------------- #
    @app.post("/api/projects/{pid}/search/terms/generate")
    def generate_terms(pid: str, body: Optional[dict] = None):
        """（重新）生成检索词——分类导向 LLM。LLM 失败即如实报错，不静默降级。

        合并语义：保留 keep（当前框里的词，含用户手动加的）在前，再补充新生成的、
        去重，最多 12 个。既能"重新生成"跟上交底书变化，又不丢手动加的词。
        """
        _require_project(pid)
        keep = [(t or "").strip() for t in ((body or {}).get("keep") or []) if (t or "").strip()]
        try:
            fresh = workflow.generate_search_terms(pid)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        merged: list[str] = []
        for t in keep + fresh:          # keep 在前 → 手动/现有词绝不被挤掉
            if t and t not in merged:
                merged.append(t)
            if len(merged) >= 12:
                break
        sr: SearchResult = store.get_stage_payload(pid, StageName.SEARCH)
        sr.query_terms = merged
        store.save_stage_payload(
            pid, StageName.SEARCH, sr, status=ReviewStatus.READY_FOR_REVIEW
        )
        return {"ok": True, "query_terms": merged}

    @app.post("/api/projects/{pid}/search/curate")
    def curate_search(pid: str):
        """智能筛选: widen the candidate pool, let the agent rank by relevance
        to the invention, keep the best ≤8 with a reason each.

        Best-effort widening — if a fresh wide retrieval fails (network/WAF),
        fall back to reranking the already-stored citations so it still adds
        value (relevance ordering + reasons) and never hard-fails.
        """
        _require_project(pid)
        sr: SearchResult = store.get_stage_payload(pid, StageName.SEARCH)
        stored = store.list_citations(pid)

        pool = list(stored)
        # try a wider retrieval to give the reranker more to choose from
        if sr.query_terms:
            provider = "anysearch" if config.anysearch_enabled else "cnipa"
            try:
                searcher = _build_searcher(pid, provider, cn_only=True, max_results=24)
                found, _notes = searcher.search_terms(pid, sr.query_terms)
                pool = list(stored) + list(found)
            except Exception:
                pool = list(stored)  # degrade gracefully to the stored set

        if not pool:
            raise HTTPException(status_code=400, detail="没有可筛选的候选文献，请先检索。")

        try:
            ranked = workflow.rerank_citations(pid, pool)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"筛选失败：{exc}")

        cits = store.list_citations(pid)
        return {
            "ok": True,
            "ranked": ranked,
            "citations": [c.model_dump(mode="json") for c in cits],
        }

    @app.post("/api/projects/{pid}/search")
    def run_search(pid: str, req: SearchRequest):
        _require_project(pid)
        try:
            searcher = _build_searcher(pid, req.provider, cn_only=req.cn_only)
        except _SearchUnavailable as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        try:
            citations, notes = searcher.search_terms(pid, req.terms)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        for c in citations:
            store.upsert_citation(pid, c)
        # Merge, don't clobber: keep any manually-added citations already in
        # the stage, append newly-found ids, preserve terms.
        prev: SearchResult = store.get_stage_payload(pid, StageName.SEARCH)
        merged_ids = list(dict.fromkeys(prev.citation_ids + [c.id for c in citations]))
        sr = SearchResult(
            query_terms=req.terms,
            citation_ids=merged_ids,
            retrieval_notes=notes,
            ranked=prev.ranked,   # keep any 智能筛选 relevance reasons
        )
        store.save_stage_payload(pid, StageName.SEARCH, sr, status=ReviewStatus.READY_FOR_REVIEW)
        return {
            "ok": True,
            "provider": req.provider,
            "notes": notes,
            "citations": [c.model_dump(mode="json") for c in citations],
        }

    @app.get("/api/projects/{pid}/search/stream")
    def search_stream(pid: str, terms: str, provider: str = "cnipa", cn_only: bool = False, auto: bool = False):
        """Run search and stream honest step progress via SSE.

        ``terms`` is a comma-separated query string; ``provider`` selects the
        source (cnipa | anysearch). Emits progress events (warming_waf /
        waf_ready / term i/n / done / error) as they happen, then a final
        ``result`` event. The blocking search runs in a worker thread; events
        flow through a queue to the SSE generator.
        """
        _require_project(pid)
        term_list = [t.strip() for t in terms.replace("，", ",").split(",") if t.strip()]

        import json as _json
        import queue as _queue
        import threading as _threading

        q: "_queue.Queue" = _queue.Queue()

        def worker():
            try:
                # 拉宽候选池：每词多取一些（默认 8 太窄，reranker 等于没得挑，
                # 更相关的文献根本进不了池子）。与手动「智能筛选」的 24 一个量级。
                searcher = _build_searcher(pid, provider, cn_only=cn_only, max_results=20)
            except _SearchUnavailable as exc:
                q.put({"step": "error", "detail": str(exc)})
                q.put(None)
                return
            try:
                citations, notes = searcher.search_terms(
                    pid, term_list, on_progress=lambda ev: q.put(ev)
                )
                for c in citations:
                    store.upsert_citation(pid, c)
                prev: SearchResult = store.get_stage_payload(pid, StageName.SEARCH)
                merged_ids = list(
                    dict.fromkeys(prev.citation_ids + [c.id for c in citations])
                )
                store.save_stage_payload(
                    pid,
                    StageName.SEARCH,
                    SearchResult(
                        query_terms=term_list,
                        citation_ids=merged_ids,
                        retrieval_notes=notes,
                        ranked=prev.ranked,   # keep any 智能筛选 relevance reasons
                    ),
                    status=ReviewStatus.READY_FOR_REVIEW,
                )
                # Auto 智能筛选: only on the automatic pipeline (auto=true) AND
                # only when there's actually something to trim (pool > 8) — a
                # manual re-search from the panel keeps its own explicit
                # 「重新智能筛选」button and shouldn't silently spend an LLM call.
                ranked = []
                try:
                    pool = store.list_citations(pid)
                    if auto and len(pool) > 8:
                        q.put({"step": "curate", "detail": f"智能筛选最相关 8 篇（共 {len(pool)} 篇候选）…"})
                        ranked = workflow.rerank_citations(pid, pool)
                except Exception:
                    ranked = []   # curation is best-effort; never fail the search
                q.put({
                    "step": "result",
                    "citations": [c.model_dump(mode="json") for c in citations],
                    "notes": notes,
                    "ranked": ranked,
                })
            except Exception as exc:  # pragma: no cover
                q.put({"step": "error", "detail": repr(exc)})
            finally:
                # this worker runs on its own thread → close its thread-local
                # sqlite connection so it isn't left dangling until GC.
                try: store.close()
                except Exception: pass
                q.put(None)

        def event_gen():
            _threading.Thread(target=worker, daemon=True).start()
            while True:
                ev = q.get()
                if ev is None:
                    break
                yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    # ----- side-by-side comparison ----------------------------------- #
    @app.post("/api/projects/{pid}/comparison/pair/{cid}")
    def compare_pair(pid: str, cid: str, source: str = "anysearch"):
        """Side-by-side compare the disclosure against ONE prior-art patent.
        ``source`` picks the full-text fetch backend (anysearch|agentbrowser|playwright)."""
        _require_project(pid)
        try:
            comp = workflow.compare_one(pid, cid, source=source)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {"ok": True, "comparison": comp.model_dump(mode="json")}

    @app.post("/api/projects/{pid}/novelty")
    def position_novelty(pid: str):
        """收敛全部对比结果为锚定的新颖点定位（驱动独权）。"""
        _require_project(pid)
        try:
            report = workflow.position_novelty(pid)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        # 把 [[cite:id]] 溯源标记展开成人类可读的公开号，并给每条新颖点补 citation_label
        from app.citations import strip_markers
        known = {c.id: c for c in store.list_citations(pid)}
        def _cite_label(cid: str) -> str:
            c = known.get(cid)
            return (c.publication_number or c.title or cid) if c else cid
        pts = []
        for p in report.novelty_points:
            d = p.model_dump(mode="json")
            for k in ("feature", "why_novel", "why_nonobvious", "maps_to_claim"):
                d[k] = strip_markers(d.get(k) or "", known)
            d["citation_label"] = _cite_label(p.citation_id) if p.citation_id else ""
            pts.append(d)
        return {"ok": True,
                "novelty_points": pts,
                "novelty_summary": strip_markers(report.novelty_summary or "", known)}

    @app.post("/api/projects/{pid}/self-eval/{stage}")
    def self_eval(pid: str, stage: str):
        """AI 自评：对照 rubric 打分 + 列改进点（供人审，不改稿）。跑完落库。"""
        _require_project(pid)
        st = _parse_stage(stage)
        try:
            report = workflow.self_eval(pid, st)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {"ok": True, "eval": report.model_dump(mode="json")}

    @app.get("/api/projects/{pid}/self-eval/{stage}")
    def get_self_eval(pid: str, stage: str):
        """回填已保存的自评（改稿后会被清空 → 返回 null）。"""
        _require_project(pid)
        st = _parse_stage(stage)
        saved = store.get_self_eval(pid, st.value)
        return {"eval": saved}

    @app.get("/api/projects/{pid}/comparison/fulltext/{cid}")
    def get_fulltext(pid: str, cid: str, source: str = "anysearch"):
        """Return the prior-art patent's full text (right pane), fetch if needed.
        ``source`` = anysearch|agentbrowser|playwright（首选档，失败按固定顺序回退）。"""
        _require_project(pid)
        try:
            text, source_used = workflow.ensure_fulltext(pid, cid, source=source)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        cit = store.get_citation(cid)
        pdf_url = (cit.pdf_url if cit else "") or ""
        if text:
            return {"ok": True, "fulltext": text, "source": "fulltext",
                    "source_used": source_used, "pdf_url": pdf_url}
        # No full text (e.g. a brand-new patent not yet in public databases):
        # degrade gracefully to the abstract so the pane is informative, not
        # an error. Comparison still runs on the abstract.
        abstract = (cit.abstract if cit else "") or ""
        note = "⚠ 公开库暂无该专利全文（可能太新/未收录），以下为摘要，对比基于摘要进行。"
        body = (note + "\n\n" + abstract) if abstract else note + "\n\n（该专利也无可用摘要）"
        return {"ok": True, "fulltext": body, "source": "abstract",
                "source_used": "", "pdf_url": pdf_url}

    @app.post("/api/projects/{pid}/comparison/{cid}/decision")
    def set_comparison_decision(pid: str, cid: str, req: DecisionRequest):
        """Reviewer decision on one comparison row.

        ``decision`` sets the patent-level verdict (accepted|rejected|pending),
        which drives whether this source feeds the final draft. ``accepted_pairs``
        (optional) is the set of collision-point indices the reviewer confirmed
        individually — when provided it replaces the per-pair accepted flags, so
        the reviewer can accept the whole patent, only selected 撞车点, or none.
        """
        _require_project(pid)
        report: ComparisonReport = store.get_stage_payload(pid, StageName.COMPARISON)
        found = False
        for c in report.comparisons:
            if c.citation_id == cid:
                found = True
                c.decision = req.decision  # validated by enum coercion
                if req.accepted_pairs is not None:
                    keep = set(req.accepted_pairs)
                    for i, p in enumerate(c.aligned_pairs):
                        p.accepted = i in keep
        if not found:
            raise HTTPException(status_code=404, detail="该对比行不存在（可能尚未对比或已被清理）")
        store.save_stage_payload(pid, StageName.COMPARISON, report)
        return {"ok": True}

    @app.post("/api/projects/{pid}/comparison/finalize")
    def finalize_comparison(pid: str):
        """完成比对 → 自动执行两步：1) 优化交底书措辞  2) 生成专利终稿。
        若新颖点还没收敛，先收敛新颖点；再触发 agent 把比对/新颖点的洞察【化】进交底书相关字段的
        技术文字里——交底书是发明人视角的技术描述，不是检索报告：不搬公开号、不写"检索到/命中"、
        不做撞车表；用重叠点收窄技术问题（越小越可授权），用区别点锐化创新点与现有技术缺陷的对照。
        交底书优化完成后，自动调用 run_final_draft 生成专利申请终稿（权利要求书+说明书+摘要）。"""
        _require_project(pid)
        from app.agent import orchestrator
        # 新颖点若缺失，先自动收敛（比对完成即生成，不必等用户先去新颖点面板手动触发）
        try:
            cmp: ComparisonReport = store.get_stage_payload(pid, StageName.COMPARISON)
            if not cmp.novelty_points:
                workflow.position_novelty(pid)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"无法读取比对结果：{exc}")

        # 第一步：优化交底书措辞
        prompt_refine = (
            "比对与新颖点定位已完成。现在把这些洞察【化进交底书的技术文字】——注意：交底书是"
            "【发明人视角的技术描述】，不是检索报告，也不是终稿。因此：\n"
            "【硬性边界】\n"
            "- 绝不把公开号（CNxxxxxxx）、'检索到/命中N篇/风险等级/撞车'这类检索报告用语写进交底书正文；\n"
            "- 不新增'对比文献'章节、不列表格；比对结果只在【幕后】帮你把措辞写准。\n"
            "- 只优化措辞，绝不编造技术事实/数值；缺数据保持 ［待填写：…］ 占位。\n"
            "【步骤】\n"
            "1. 先 get_comparison + get_novelty 读比对的重叠点(overlap_points)/撞车词(collision_terms)/"
            "区别点(differentiators)/可辩护区别点、以及新颖点；\n"
            "2. 【防撞车·凸显而非掩盖】对 collision_terms（我方与现有技术撞车的用词）：凡我方是用【泛化说法】"
            "（如'处理模块''智能控制''优化方法'）撞上的，把它改写成【贴我方实际实现的具体术语】"
            "（结构/步骤/参数/连接关系级），让本发明与现有技术的真实区别浮出来——这是把措辞写准、写具体，"
            "【不是】给标准术语改名来假装不同（那是玩文字游戏）。若某处是真重合、无从区分，就如实保留、"
            "靠 differentiators 在别处凸显，绝不靠换词掩盖。\n"
            "3. 用 refine_disclosure_field 优化下列字段的【文字表述】（只改措辞，不搬报告）：\n"
            "   - closest_prior_art（最接近现有技术）：写成一段发明人口吻的技术文字——客观介绍该类现有"
            "方案的主要原理，再实事求是指出其缺陷（这些缺陷要能被本发明解决）。【仅当发明人本就知道某"
            "公开号时才引证它】，否则只描述技术、不写号。\n"
            "   - background_problems（要解决的技术问题）：用重叠点把技术问题【收窄】到小而具体（越小"
            "越可授权），聚焦本方案相对现有技术真正解决的那个点。\n"
            "   - core_innovation_points（核心创新点）：用区别点/新颖点【锐化】——突出与现有技术真正不同"
            "的区别技术特征，而非泛泛的优点。\n"
            "   - beneficial_effects（有益效果）：与背景缺陷一一对应，尽量具体，不空谈。\n"
            "只更新这些字段，其余保持不变。目标是让交底书读起来像一份专业代理师笔下的技术交底，"
            "而不是把撞车结论抄进去。")

        # 第二步：生成终稿
        prompt_final = (
            "交底书优化完成。现在用 run_final_draft 生成【正式专利申请终稿】——权利要求书 + 说明书 + 说明书摘要。\n"
            "终稿须严格遵循 CNIPA 格式规范：\n"
            "- 权利要求：独权在前、一句一句号、编号连续、用 [[cite:id]] 引用对比文献；\n"
            "- 说明书：技术领域/背景技术/发明内容/附图说明（若有附图）/具体实施方式；\n"
            "- 摘要：100-300字概括本发明要解决的问题、技术方案和主要用途。\n"
            "生成后立即用 get_final_patentability 自评质量，确保格式规范、公开充分、权项合理。")

        try:
            with _agent_lock(pid):
                # 步骤1：优化交底书
                result1 = orchestrator.chat_turn(workflow, agent, pid, prompt_refine, mode="auto",
                                               display="🎯 步骤1/2：优化交底书措辞")
                disclosure_changed = result1.get("disclosure_changed", False)

                # 步骤2：生成终稿
                result2 = orchestrator.chat_turn(workflow, agent, pid, prompt_final, mode="auto",
                                               display="📝 步骤2/2：生成专利申请终稿")

            return {
                "ok": True,
                "reply": f"✓ 交底书已优化\n✓ 专利终稿已生成\n\n{result2['reply']}",
                "disclosure_changed": disclosure_changed,
                "final_draft_generated": True
            }
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"完成比对失败：{exc}")


    # ----- export ----------------------------------------------------- #
    @app.get("/api/projects/{pid}/export/disclosure")
    def export_disclosure(pid: str):
        """导出【技术交底书】docx：严格按模版排版（楷体/行距1.5/六章骨架），并嵌入流程图。
        与终稿四册（/export/final，宋体申请文书）不同——这是交底书本身，供人工审阅/留档。"""
        _require_project(pid)
        draft: DisclosureDraft = store.get_stage_payload(pid, StageName.DISCLOSURE)
        rasters = _figure_rasters(pid)   # 流程图/附图位图（png/jpg）供嵌入
        out = config.artifacts_root / pid / "技术交底书.docx"
        render_disclosure_docx(draft, out, figures=rasters)
        return FileResponse(
            str(out),
            filename="技术交底书.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    # ----- final draft compliance ------------------------------------ #
    @app.get("/api/projects/{pid}/final-compliance")
    def get_final_compliance(pid: str):
        _require_project(pid)
        try:
            return workflow.get_final_compliance(pid)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{pid}/final-compliance/review")
    def review_final_compliance(pid: str):
        _require_project(pid)
        try:
            report = workflow.review_final_compliance(pid)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"report": report.model_dump(mode="json")}

    @app.post("/api/projects/{pid}/final-compliance/repair")
    def repair_final_compliance(pid: str):
        _require_project(pid)
        try:
            draft, report = workflow.repair_final_compliance(pid)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {
            "payload": draft.model_dump(mode="json"),
            "report": report.model_dump(mode="json"),
        }

    @app.post(
        "/api/projects/{pid}/final-compliance/issues/{issue_key}/waive"
    )
    def waive_final_compliance_issue(
        pid: str,
        issue_key: str,
        req: ComplianceWaiverRequest,
    ):
        _require_project(pid)
        if not req.reason.strip():
            raise HTTPException(status_code=422, detail="标记不适用必须填写理由")
        try:
            return workflow.waive_final_issue(
                pid,
                issue_key,
                req.reason,
                req.waived,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/projects/{pid}/abstract-figure")
    def set_abstract_figure(pid: str, req: AbstractFigureRequest):
        _require_project(pid)
        figure_count = len(_figure_units(pid))
        if req.figure_index is not None:
            if figure_count == 0:
                raise HTTPException(
                    status_code=400,
                    detail="没有真实附图，不能设置摘要附图",
                )
            if not 1 <= req.figure_index <= figure_count:
                raise HTTPException(
                    status_code=400,
                    detail=f"摘要附图序号应在1至{figure_count}范围内",
                )
        draft: FinalPatentDraft = store.get_stage_payload(
            pid, StageName.FINAL_DRAFT
        )
        candidate = draft.model_copy(
            deep=True,
            update={"abstract_figure_index": req.figure_index},
        )
        try:
            report = workflow._report_for_draft(pid, candidate)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="合规检查未完成，摘要附图未保存",
            )
        saved = store.save_stage_payload_if_current(
            pid,
            StageName.FINAL_DRAFT,
            draft,
            candidate,
            edited_by="human",
        )
        if not saved:
            raise HTTPException(
                status_code=409,
                detail="终稿在设置摘要附图期间已更新，请重新操作",
            )
        store.add_revision(
            pid,
            StageName.FINAL_DRAFT.value,
            "manual_edit",
            summary="调整终稿摘要附图设置",
        )
        return {
            "abstract_figure_index": req.figure_index,
            "report": report.model_dump(mode="json"),
        }

    # ----- final draft export (三册或五册申请文书) -------------------- #
    @app.get("/api/projects/{pid}/export/final")
    def export_final(pid: str, doc: str = "all"):
        """Export a guarded three- or five-book formal filing package."""
        _require_project(pid)
        supported = {
            "all", "claims", "spec", "abstract", "abstract_figure", "figures"
        }
        if doc not in supported:
            raise HTTPException(status_code=400, detail="未知的文档类型")

        try:
            report = workflow.get_final_compliance(pid)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="合规检查未完成，不能导出正式申请文件",
            )
        if report.blocking_count > 0:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "终稿仍有必改项，不能导出正式申请文件",
                    "report": report.model_dump(mode="json"),
                },
            )

        draft: FinalPatentDraft = store.get_stage_payload(pid, StageName.FINAL_DRAFT)
        citations = store.list_citations(pid)
        figure_units = _figure_units(pid)
        if doc == "abstract_figure" and not figure_units:
            raise HTTPException(
                status_code=400,
                detail="没有真实附图，不能导出摘要附图",
            )
        if doc == "figures" and not figure_units:
            raise HTTPException(
                status_code=400,
                detail="没有真实附图，不能导出说明书附图",
            )
        if figure_units and draft.abstract_figure_index is None:
            draft = draft.model_copy(
                deep=True,
                update={"abstract_figure_index": 1},
            )

        image_document = doc in {"all", "abstract_figure", "figures"}
        temporary = Path(tempfile.mkdtemp(prefix="patent-final-export-"))
        try:
            rasters = (
                _export_figure_rasters(pid, temporary / "figures")
                if image_document and figure_units
                else []
            )
            if doc == "all":
                out = temporary / f"{uuid.uuid4().hex}.zip"
                try:
                    render_documents_zip(draft, citations, out, figures=rasters)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc))
                return FileResponse(
                    str(out),
                    filename="专利申请文件.zip",
                    media_type="application/zip",
                    background=BackgroundTask(
                        shutil.rmtree, temporary, ignore_errors=True
                    ),
                )
            names = {
                "claims": "权利要求书",
                "spec": "说明书",
                "abstract": "说明书摘要",
                "abstract_figure": "摘要附图",
                "figures": "说明书附图",
            }
            out = temporary / f"{uuid.uuid4().hex}.docx"
            try:
                render_document_docx(draft, citations, out, which=doc, figures=rasters)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            return FileResponse(
                str(out),
                filename=f"{names[doc]}.docx",
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                background=BackgroundTask(
                    shutil.rmtree, temporary, ignore_errors=True
                ),
            )
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    @app.get("/api/projects/{pid}/documents")
    def get_documents(pid: str):
        """The four filing documents split out: three text docs as markdown
        (权利要求书 / 说明书 / 说明书摘要) + the figure list (说明书附图, images
        served via the figures endpoints)."""
        _require_project(pid)
        draft: FinalPatentDraft = store.get_stage_payload(pid, StageName.FINAL_DRAFT)
        citations = store.list_citations(pid)
        docs = render_documents(draft, citations)
        docs["figures"] = _figures_payload(pid)
        return docs

    @app.get("/api/projects/{pid}/preview/final")
    def preview_final(pid: str):
        _require_project(pid)
        draft: FinalPatentDraft = store.get_stage_payload(pid, StageName.FINAL_DRAFT)
        citations = store.list_citations(pid)
        return {"markdown": render_final_draft_markdown(draft, citations)}

    return app
