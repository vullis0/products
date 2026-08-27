"""Agent tools — thin wrappers over the deterministic kernel.

Each tool binds to a (workflow, project_id) context and calls an existing,
guarded kernel function. The agent may only act through these typed tools, so
anti-fabrication / format / provenance guards stay code-enforced. Adding a
capability = registering a tool here, never letting the model free-write payloads.
"""
from __future__ import annotations

import json
from typing import Any

from app.agent.runner import Tool
from app.models import ComparisonReport, Decision, DisclosureDraft, FinalPatentDraft, ReviewStatus, SearchResult, StageName

# DisclosureDraft 的可改字段（scalar 与 list），供 refine 工具校验，防止改到不存在的字段。
_DISCLOSURE_LIST_FIELDS = {
    "core_innovation_points", "method_flow", "beneficial_effects",
    "figure_descriptions", "open_questions", "assumptions",
}
_DISCLOSURE_SCALAR_FIELDS = {
    "title", "technical_field", "background_overview", "closest_prior_art",
    "background_problems", "system_design", "implementation_details", "experiment_plan",
}
_DISCLOSURE_FIELDS = _DISCLOSURE_LIST_FIELDS | _DISCLOSURE_SCALAR_FIELDS

# FinalPatentDraft 的可改字段（供终稿定向改写工具校验）。claims 是对象列表，单独用
# field="claims" + list_index 指定第几条（改其 text），走 field_path "claims.text"。
_FINAL_LIST_FIELDS = {"beneficial_effects", "figure_descriptions", "avoidance_notes"}
_FINAL_SCALAR_FIELDS = {
    "title", "technical_field", "background_art", "invention_content",
    "embodiments", "abstract_text",
}
_FINAL_FIELDS = _FINAL_LIST_FIELDS | _FINAL_SCALAR_FIELDS | {"claims"}


def _disclosure_snapshot(workflow, project_id: str, limit: int = 400) -> dict:
    try:
        d: DisclosureDraft = workflow.store.get_stage_payload(project_id, StageName.DISCLOSURE)
    except Exception:
        return {}
    out: dict[str, Any] = {}
    for k, v in d.model_dump(mode="json").items():
        if isinstance(v, str) and v.strip():
            out[k] = v[:limit]
        elif isinstance(v, list) and v:
            out[k] = [str(x)[:limit] for x in v]
    return out


def _pipeline_status(workflow, project_id: str) -> dict:
    """确定性地算出流水线进度与「下一阶段」，让阶段闸门有据、不靠模型臆测。"""
    store = workflow.store
    try:
        d: DisclosureDraft = store.get_stage_payload(project_id, StageName.DISCLOSURE)
    except Exception:
        d = None
    disclosure_ready = bool(
        d and ((d.title or "").strip() or (d.technical_field or "").strip()
               or (d.core_innovation_points or []) or (d.system_design or "").strip()
               or (d.implementation_details or "").strip())
    )
    try:
        sr: SearchResult = store.get_stage_payload(project_id, StageName.SEARCH)
    except Exception:
        sr = None
    n_cit = len(store.list_citations(project_id))
    try:
        cr: ComparisonReport = store.get_stage_payload(project_id, StageName.COMPARISON)
    except Exception:
        cr = None
    n_compared = sum(1 for c in (cr.comparisons if cr else []) if c.aligned_pairs) if cr else 0
    n_novelty = len(cr.novelty_points) if cr else 0
    try:
        fd = store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
    except Exception:
        fd = None
    n_claims = len(fd.claims) if fd else 0

    if not disclosure_ready:
        nxt = "补充交底书信息（让用户描述发明或上传材料，先形成交底书初版）"
    elif n_cit == 0:
        nxt = "检索（run_search）"
    elif n_compared == 0:
        nxt = "对比（run_comparison）"
    elif n_novelty == 0:
        nxt = "新颖点定位（run_novelty）"
    elif n_claims == 0:
        nxt = "生成终稿初版（run_final_draft）——检索/对比/新颖点已就绪，可产出三册申请文书（权利要求书/说明书/说明书摘要）"
    else:
        nxt = "迭代优化终稿（用 get_final_patentability 自评质量 → 据扣分项用 refine_final_field 主动改进 → ask_user 追问缺失细节 → 再次自评 → 迭代直到高质量 ≥85分，最后提示用户导出）"
    return {
        "disclosure_ready": disclosure_ready,
        "n_citations": n_cit,
        "search_terms": list(sr.query_terms) if sr else [],
        "n_compared": n_compared,
        "overall_risk_summary": (cr.overall_risk_summary if cr else "") or "",
        "n_novelty_points": n_novelty,
        "n_claims": n_claims,
        "suggested_next_stage": nxt,
    }


def _comparison_summary(workflow, project_id: str, limit: int = 300) -> dict:
    store = workflow.store
    try:
        cr: ComparisonReport = store.get_stage_payload(project_id, StageName.COMPARISON)
    except Exception:
        return {}
    citations = store.list_citations(project_id)
    selected = [c for c in citations if c.rank < 900][:8]
    if not selected:
        selected = citations[:8]
    selected_ids = {c.id for c in selected}
    cid_pub = {c.id: c.publication_number for c in citations}
    processed_ids: set[str] = set()
    unavailable_ids: set[str] = set()
    rows = []
    for c in cr.comparisons:
        if c.citation_id not in selected_ids:
            continue
        processed_ids.add(c.citation_id)
        if any("未能获取该在先专利全文" in str(point) for point in c.overlap_points):
            unavailable_ids.add(c.citation_id)
        if not c.aligned_pairs and not c.overlap_points:
            continue
        rows.append({
            "publication_number": cid_pub.get(c.citation_id, c.citation_id),
            "risk_level": c.risk_level,
            "decision": c.decision.value if isinstance(c.decision, Decision) else str(c.decision),
            "n_collisions": len(c.aligned_pairs),
            "overlap_points": [str(x)[:limit] for x in c.overlap_points[:4]],
            "collision_terms": [str(x)[:limit] for x in c.collision_terms[:8]],
            "differentiators": [str(x)[:limit] for x in c.differentiators[:4]],
        })
    expected = len(selected)
    completed = len(processed_ids - unavailable_ids)
    return {
        "complete": expected > 0 and completed == expected,
        "expected_patents": expected,
        "processed_patents": len(processed_ids),
        "completed_patents": completed,
        "unavailable_patents": [cid_pub.get(cid, cid) for cid in sorted(unavailable_ids)],
        "overall_risk_summary": (cr.overall_risk_summary or "")[:800],
        "defendable_differentiators": [str(x)[:limit] for x in cr.defendable_differentiators[:6]],
        "patents": rows,
    }


def _novelty_summary(workflow, project_id: str, limit: int = 400) -> dict:
    store = workflow.store
    try:
        cr: ComparisonReport = store.get_stage_payload(project_id, StageName.COMPARISON)
    except Exception:
        return {}
    pts = [{
        "feature": (p.feature or "")[:limit],
        "citation_id": p.citation_id or "",
        "why_novel": (p.why_novel or "")[:limit],
        "why_nonobvious": (p.why_nonobvious or "")[:limit],
        "maps_to_claim": (p.maps_to_claim or "")[:limit],
    } for p in cr.novelty_points]
    return {"novelty_summary": (cr.novelty_summary or "")[:800], "novelty_points": pts}


def build_agent_tools(workflow, project_id: str, pending: list) -> list[Tool]:
    """Agent 全工具集：交底书迭代（看/改/问）+ 流水线（状态/检索/对比/新颖点/读结论）。
    每个工具都薄封在已有内核函数上，守卫（反捏造/格式/溯源）留在代码里。
    ``pending`` 收集 ask_user 的结构化问题，供上层交前端渲染。"""

    def _get_disclosure(_args: dict) -> str:
        snap = _disclosure_snapshot(workflow, project_id)
        if not snap:
            return "（当前项目还没有交底书，可先让用户上传或描述发明，再走归一化生成初版。）"
        return json.dumps(snap, ensure_ascii=False)

    def _refine_field(args: dict) -> str:
        field = str(args.get("field", "")).strip()
        instruction = str(args.get("instruction", "")).strip()
        li = args.get("list_index")
        items = args.get("items")
        if field not in _DISCLOSURE_FIELDS:
            return (f"[无法执行] 未知字段 {field!r}。可改字段：{'、'.join(sorted(_DISCLOSURE_FIELDS))}。")
        # 整表写入：列表字段一次给全部项（免去逐项 list_index 往返）
        if items is not None:
            if field not in _DISCLOSURE_LIST_FIELDS:
                return f"[无法执行] items 仅用于列表字段；{field} 是标量字段，请用 instruction 改。"
            clean = [str(x).strip() for x in items if str(x).strip()]
            if not clean:
                return "[无法执行] items 为空（列表字段整表写入需给出至少一项）。"
            try:
                workflow.set_list_field(project_id, StageName.DISCLOSURE, field, clean)
            except Exception as exc:
                return f"[写入失败] {field}: {exc}"
            return (f"已整表写入「{field}」共 {len(clean)} 项（其余字段逐字未动，已存版本可回退）。"
                    f"首项预览：{clean[0][:120]}")
        if not instruction:
            return "[无法执行] 缺少 instruction（具体改写要求）；列表字段整表创建可改传 items=[…]。"
        if field in _DISCLOSURE_LIST_FIELDS and li is None:
            return (f"[需要更具体] {field} 是列表字段。整表创建/替换请一次传 items=[第1项, 第2项, …]（推荐、免往返）；"
                    "只改其中某一项才用 list_index（第几项，从 0 起）+ instruction。"
                    "或先调用 get_disclosure 看清楚有哪些项。")
        try:
            idx = int(li) if li is not None else None
            workflow.refine_field(project_id, StageName.DISCLOSURE, field, instruction, list_index=idx)
        except Exception as exc:
            return f"[改写失败] {field}: {exc}"
        # 回读新值，让模型确认改动落地（也便于它向用户复述）
        d: DisclosureDraft = workflow.store.get_stage_payload(project_id, StageName.DISCLOSURE)
        val = getattr(d, field, "")
        if isinstance(val, list):
            val = val[idx] if (idx is not None and idx < len(val)) else "（列表）"
        return (f"已改写「{field}」，完整内容已写入交底书（其余字段逐字未动，已存版本可回退）。"
                f"以下仅为前 200 字预览（非全文、无需担心截断）：{str(val)[:200]}")

    def _ask_user(args: dict) -> str:
        q = str(args.get("question", "")).strip()
        opts = args.get("options") or []
        opts = [str(o).strip() for o in opts if str(o).strip()][:3]   # CC 式：≤3 预设项
        allow_custom = bool(args.get("allow_custom", True))
        if not q:
            return "[无法提问] 缺少 question。"
        pending.append({"question": q, "options": opts, "allow_custom": allow_custom})
        return "已向用户提出该问题并附选项，等待用户在下一轮回答；先不要继续其他动作。"

    # ---------------- 流水线工具（同步调内核，供逐阶段推进 / 一键冲刺）--------- #
    def _get_status(_args: dict) -> str:
        return json.dumps(_pipeline_status(workflow, project_id), ensure_ascii=False)

    def _run_search(args: dict) -> str:
        terms = args.get("terms") or []
        terms = [str(t).strip() for t in terms if str(t).strip()]
        if not terms:
            try:
                terms = workflow.generate_search_terms(project_id)
            except Exception as exc:
                return f"[检索失败] 无法生成检索词：{exc}。请先补充交底书的技术领域/关键词。"
        if not terms:
            return "[无法检索] 交底书信息太少，生成不出检索词。请先让用户补充技术领域/核心方案，再检索。"
        try:
            r = workflow.retrieve_and_store(project_id, terms)
        except Exception as exc:
            return f"[检索失败] {exc}（可稍后重试或调整检索词后再试；不要编造检索结果）。"
        # Agent 自动检索绕过了「提交交底书」接口；检索成功后补齐同一流程状态，
        # 使顶部导航与实际已落库的检索结果保持一致。
        workflow.store.set_stage_status(project_id, StageName.DISCLOSURE, ReviewStatus.APPROVED)
        cits = workflow.store.list_citations(project_id)[:8]
        lines = [f"- {c.publication_number} {c.title}" for c in cits]
        return (f"检索完成：本次命中 {r['found']} 篇，当前对比集 {r['kept']} 篇（已按相关性筛选）。\n"
                + "\n".join(lines) + "\n检索词：" + "、".join(terms))

    def _run_comparison(_args: dict) -> str:
        cits = workflow.store.list_citations(project_id)
        if not cits:
            return "[无法比对] 还没有在先文献。请先调用 run_search 检索。"
        try:
            workflow._run_comparison(project_id)
        except Exception as exc:
            return f"[比对失败] {exc}"
        summ = _comparison_summary(workflow, project_id)
        return json.dumps(summ, ensure_ascii=False) if summ else "比对已跑，但未产出对比明细。"

    def _run_novelty(_args: dict) -> str:
        try:
            cr: ComparisonReport = workflow.store.get_stage_payload(project_id, StageName.COMPARISON)
        except Exception:
            cr = None
        if not cr or not cr.comparisons:
            return "[无法定位新颖点] 还没有对比结果。请先 run_comparison。"
        try:
            workflow.position_novelty(project_id)
        except Exception as exc:
            return f"[新颖点定位失败] {exc}"
        return json.dumps(_novelty_summary(workflow, project_id), ensure_ascii=False)

    def _get_comparison(_args: dict) -> str:
        summ = _comparison_summary(workflow, project_id)
        return json.dumps(summ, ensure_ascii=False) if summ else "（还没有对比结果，先 run_comparison。）"

    def _get_novelty(_args: dict) -> str:
        summ = _novelty_summary(workflow, project_id)
        if not summ or not summ.get("novelty_points"):
            return "（还没有新颖点定位，先 run_novelty。）"
        return json.dumps(summ, ensure_ascii=False)

    def _get_patentability(_args: dict) -> str:
        """读交底书的可专利性自评（五维打分 + 每维扣分原因与改进点 fixes）。
        无自评则先跑一次。供「据自评补强」闭环：据 fixes + 交底书 ［待填写］ 逐一向发明人追问缺失细节。"""
        saved = workflow.store.get_self_eval(project_id, StageName.DISCLOSURE.value)
        if not saved:
            try:
                ev = workflow.self_eval(project_id, StageName.DISCLOSURE)
                saved = ev.model_dump(mode="json")
            except Exception as exc:
                return f"[自评失败] {exc}（可先确保交底书已生成）。"
        dims = [{
            "dimension": d.get("dimension", ""),
            "score": d.get("score", 0), "max": d.get("max", 0),
            "note": d.get("note", ""),
            "fixes": d.get("fixes", []) or [],
        } for d in (saved.get("dimensions") or [])]
        # 按扣分幅度从大到小排序——最该先补强的排前面
        dims.sort(key=lambda x: (x["max"] - x["score"]), reverse=True)
        out = {"overall": saved.get("overall", 0), "verdict": saved.get("verdict", ""),
               "dimensions": dims}
        return json.dumps(out, ensure_ascii=False)

    def _get_flowchart(_args: dict) -> str:
        """返回当前流程图的 mermaid 源码与它依赖的 method_flow 步骤，并说明如何改动。
        流程图不是模型臆造的：它由交底书的 method_flow（实施步骤）确定性转写而来。"""
        from app import mermaid as MM
        try:
            d: DisclosureDraft = workflow.store.get_stage_payload(project_id, StageName.DISCLOSURE)
            steps = list(getattr(d, "method_flow", []) or [])
        except Exception:
            steps = []
        src = MM.flowchart_from_steps(steps if len(steps) > 1 else [])
        panel = None
        try:
            raw = workflow.store.get_panel(project_id, StageName.DISCLOSURE.value, "flowchart_src")
            if isinstance(raw, dict):
                panel = raw
        except Exception:
            panel = None
        if not src:
            src = MM.TEMPLATE_TD
        edited = bool((panel or {}).get("edited"))
        loaded = [
            "【流程图（mermaid）】当前方法流程图源码：",
            "```mermaid",
            src,
            "```",
        ]
        if edited:
            loaded.append("（该图已被用户手绘修改过——若你改动 method_flow，不会自动覆盖手绘稿，需用户确认是否同步。）")
        loaded.append(f"它由交底书 method_flow 的 {len(steps)} 步实施流程转写而来。"
                      "要更新它：用 refine_disclosure_field 改 method_flow（每项一步：实施/装置/工艺步骤），"
                      "图会随之自动重生成。系统用 Chromium 把这张图渲染成可编辑 SVG/PNG 附图。")
        if not steps:
            loaded.append("（当前 method_flow 为空，建议先补充实施步骤，流程图才有内容。）")
        return "\n".join(loaded)

    def _normalize_wording(_args: dict) -> str:
        try:
            r = workflow.normalize_wording(project_id)
        except Exception as exc:
            return f"[规范化失败] {exc}"
        if r.get("diffs"):
            lines = [r.get("summary", "已规范化用词。")]
            for d in r["diffs"][:5]:
                fld = d["field"] + (f"[第{d['index'] + 1}项]" if d.get("index") is not None else "")
                lines.append(f"· {fld}: “{d['before'][:120]}” → “{d['after'][:120]}”")
            if len(r["diffs"]) > 5:
                lines.append(f"…另有 {len(r['diffs']) - 5} 处改动，可让用户在交底书预览里看 Diff 高亮。")
            return "\n".join(lines)
        return r.get("summary", "已规范化用词。")

    # ---------------- 终稿工具（生成 / 读 / 定向改权项·说明书·摘要）--------- #
    def _run_final_draft(_args: dict) -> str:
        """生成正式专利申请终稿（三册申请文书的单一真相源 FinalPatentDraft）。
        须先有对比结果——终稿建立在交底书+检索+比对（+新颖点）之上，不能凭空写。"""
        try:
            cr: ComparisonReport = workflow.store.get_stage_payload(project_id, StageName.COMPARISON)
        except Exception:
            cr = None
        n_comp = sum(1 for c in (cr.comparisons if cr else []) if c.aligned_pairs) if cr else 0
        if n_comp == 0:
            return ("[无法生成终稿] 还没有对比结果。终稿须建立在检索+对比（+新颖点）之上——"
                    "请先 run_search → run_comparison → run_novelty，再生成终稿。")
        try:
            draft = workflow.run_stage(project_id, StageName.FINAL_DRAFT)
        except Exception as exc:
            return f"[生成终稿失败] {exc}"
        n_claims = len(draft.claims)
        n_indep = sum(1 for c in draft.claims if c.is_independent)
        return (f"终稿已生成：权利要求 {n_claims} 条（独立权项 {n_indep} 条），已按 CNIPA 格式规范"
                f"（每条一句一句号、独权在前、编号连续）；说明书/摘要已成稿，引用仅限对比文献真实来源。"
                f"可用 get_final_draft 查看、refine_final_field 打磨，或提示用户导出三册申请文书。")

    def _get_final_draft(_args: dict) -> str:
        try:
            d: FinalPatentDraft = workflow.store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
        except Exception:
            d = None
        if not d or not (d.claims or (d.invention_content or "").strip()):
            return "（还没有终稿，先 run_final_draft 生成。）"
        out = {
            "title": d.title,
            "technical_field": (d.technical_field or "")[:300],
            "background_art": (d.background_art or "")[:400],
            "invention_content": (d.invention_content or "")[:400],
            "embodiments": (d.embodiments or "")[:400],
            "beneficial_effects": [str(x)[:200] for x in d.beneficial_effects],
            "figure_descriptions": list(d.figure_descriptions),
            "abstract_text": (d.abstract_text or "")[:400],
            "claims": [{"number": c.number, "is_independent": c.is_independent,
                        "text": (c.text or "")[:300]} for c in d.claims],
            "references": list(d.references),
        }
        return json.dumps(out, ensure_ascii=False)

    def _get_final_patentability(_args: dict) -> str:
        """终稿质量自评（CNIPA格式规范性、技术公开充分性、权利要求质量、引用正确性）。
        返回五维打分 + 扣分原因 + 具体改进建议（fixes），供迭代优化闭环。"""
        try:
            d: FinalPatentDraft = workflow.store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
        except Exception:
            return "（还没有终稿，先 run_final_draft 生成。）"
        if not d or not d.claims:
            return "（终稿为空或无权利要求，无法自评。）"

        # 读取已保存的自评，没有则现场生成
        saved = workflow.store.get_self_eval(project_id, StageName.FINAL_DRAFT.value)
        if not saved:
            try:
                ev = workflow.self_eval(project_id, StageName.FINAL_DRAFT)
                saved = ev.model_dump(mode="json")
            except Exception as exc:
                return f"[自评失败] {exc}"

        # 提取关键信息：总分、各维度扣分、改进建议
        dims = []
        for d in (saved.get("dimensions") or []):
            dims.append({
                "dimension": d.get("dimension", ""),
                "score": d.get("score", 0),
                "max": d.get("max", 0),
                "note": d.get("note", ""),
                "fixes": d.get("fixes", []) or [],
            })
        # 按扣分幅度从大到小排序——最该先补强的排前面
        dims.sort(key=lambda x: (x["max"] - x["score"]), reverse=True)

        out = {
            "overall": saved.get("overall", 0),
            "verdict": saved.get("verdict", ""),
            "dimensions": dims,
            "improvement_priority": [
                f"{d['dimension']}（扣{d['max']-d['score']}分）: {d['note']}"
                for d in dims if d['max'] - d['score'] > 0
            ][:3]  # 前3个最需要改进的维度
        }
        return json.dumps(out, ensure_ascii=False)

    def _refine_final_field(args: dict) -> str:
        field = str(args.get("field", "")).strip()
        instruction = str(args.get("instruction", "")).strip()
        li = args.get("list_index")
        if field not in _FINAL_FIELDS:
            return f"[无法执行] 未知终稿字段 {field!r}。可改字段：{'、'.join(sorted(_FINAL_FIELDS))}。"
        if not instruction:
            return "[无法执行] 缺少 instruction（具体改写要求）。"
        # claims：改某一条权项（list_index 必给），走 field_path 'claims.text'，改后自动过 CNIPA 格式规范
        if field == "claims":
            if li is None:
                return "[需要更具体] 改权利要求须指定 list_index（第几条，从 0 起）。先 get_final_draft 看有哪些权项。"
            try:
                workflow.refine_field(project_id, StageName.FINAL_DRAFT, "claims.text",
                                      instruction, list_index=int(li))
            except Exception as exc:
                return f"[改写失败] claims[{li}]: {exc}"
            d: FinalPatentDraft = workflow.store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
            idx = int(li)
            val = d.claims[idx].text if idx < len(d.claims) else "（该权项）"
            return f"已改写权利要求（其余逐字未动，已过 CNIPA 格式规范、可回退）。预览：{str(val)[:200]}"
        if field in _FINAL_LIST_FIELDS and li is None:
            return (f"[需要更具体] {field} 是列表字段，请用 list_index 指定第几项（从 0 起）+ instruction；"
                    "或先 get_final_draft 看清有哪些项。")
        try:
            idx = int(li) if li is not None else None
            workflow.refine_field(project_id, StageName.FINAL_DRAFT, field, instruction, list_index=idx)
        except Exception as exc:
            return f"[改写失败] {field}: {exc}"
        d: FinalPatentDraft = workflow.store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
        val = getattr(d, field, "")
        if isinstance(val, list):
            val = val[idx] if (idx is not None and idx < len(val)) else "（列表）"
        return f"已改写终稿「{field}」（其余逐字未动，可回退）。预览：{str(val)[:200]}"

    return [
        Tool(name="get_status",
             description="查看流水线进度：交底书是否成形、已检索几篇、已对比几篇、有无新颖点，以及【建议的下一阶段】。"
                         "每次要推进前先看它，据此决定下一步；阶段闸门也以它为准。",
             schema={"type": "object", "properties": {}},
             fn=_get_status),
        Tool(name="get_disclosure",
             description="读取当前技术交底书各字段的现状（用于了解已有信息、决定还缺什么）。",
             schema={"type": "object", "properties": {}},
             fn=_get_disclosure),
        Tool(name="refine_disclosure_field",
             description="对交底书的某个字段做定向改写：只改该字段/该列表项，其余逐字保留。"
                         "用于落实用户对某一部分的具体修改要求，或用检索/对比/新颖点的洞察优化该字段的技术措辞"
                         "（写成发明人视角的技术文字，不把公开号/撞车表/检索报告用语搬进交底书）。"
                         "列表字段（core_innovation_points/beneficial_effects/method_flow 等）：整表创建或整体替换，"
                         "【一次传 items=[第1项, 第2项, …] 即可，推荐、免逐项往返】；只改其中某一项时才用 list_index+instruction。"
                         "改 method_flow（每项一步实施/装置/工艺步骤）会自动重生成方法流程图（mermaid，渲染成附图）。"
                         "缺具体数据时会留『［待填写：…］』占位，绝不编造。",
             schema={"type": "object", "properties": {
                 "field": {"type": "string", "description": "字段名，如 background_overview / core_innovation_points / system_design / method_flow"},
                 "instruction": {"type": "string", "description": "具体改写要求（标量字段、或只改某一列表项时用；整表写入用 items 时可省略）"},
                 "items": {"type": "array", "items": {"type": "string"},
                           "description": "【列表字段整表写入】一次给出全部项（每项一步/一点），一次调用建好整张表；标量字段勿用"},
                 "list_index": {"type": "integer", "description": "只改列表字段的【某一项】时指定第几项（从 0 起）；整表写入用 items、勿用此项；标量字段省略"},
             }, "required": ["field"]},
             fn=_refine_field),
        Tool(name="run_search",
             description="按检索词到专利库做真实检索并落库形成对比集（≤8 篇，自动按相关性筛选）。"
                         "不传 terms 就用交底书自动生成检索词。检索结果全部来自真实文献，绝不编造公开号。",
             schema={"type": "object", "properties": {
                 "terms": {"type": "array", "items": {"type": "string"},
                           "description": "检索词/短语（省略则据交底书自动生成）"},
             }},
             fn=_run_search),
        Tool(name="run_comparison",
             description="对已检索的每篇在先专利逐篇做撞车点比对（读真实全文，逐字对照）。产出各篇风险等级、重叠点、区别点。",
             schema={"type": "object", "properties": {}},
             fn=_run_comparison),
        Tool(name="run_novelty",
             description="基于对比结果收敛出新颖点（区别技术特征 + 为何新颖/非显而易见 + 建议写入哪条权项）。须先有对比结果。",
             schema={"type": "object", "properties": {}},
             fn=_run_novelty),
        Tool(name="get_comparison",
             description="读取已有对比结论（各篇重叠点/区别点/风险摘要）——【幕后军师】：用它把交底书的"
                         "最接近现有技术写准、把技术问题收窄，但不把公开号/撞车表写进交底书正文。",
             schema={"type": "object", "properties": {}},
             fn=_get_comparison),
        Tool(name="get_novelty",
             description="读取已定位的新颖点明细，用于锐化交底书的核心创新点（突出真正的区别技术特征）与有益效果，或向用户复述。",
             schema={"type": "object", "properties": {}},
             fn=_get_novelty),
        Tool(name="get_patentability",
             description="读交底书的可专利性自评（新颖性/创造性/实用性/公开充分性/保护主题清晰 五维打分 + 每维扣分原因与"
                         "具体改进点 fixes，按扣分幅度排序）。无自评则先跑一次。用于『据自评补强』：据 fixes 与交底书里的"
                         "［待填写：…］，逐一向发明人追问缺失的具体细节（参数/实施例/材料规格/阈值/对比数据）以真实提分。",
             schema={"type": "object", "properties": {}},
             fn=_get_patentability),
        Tool(name="get_flowchart",
             description="读取当前方法流程图的 mermaid 源码、以及生成它的 method_flow 步骤，并说明如何改动。"
                         "流程图由交底书的实现步骤（method_flow）确定性转写，系统会渲染成可编辑的 SVG/PNG 附图。"
                         "用户想改流程图/加附图 → 先用它看清现状，再改 method_flow。",
             schema={"type": "object", "properties": {}},
             fn=_get_flowchart),
        Tool(name="normalize_wording",
             description="对整篇交底书做【用词/体例规范化】：统一术语、去主观夸张/口语词、规范连接与编号体例，"
                         "让它符合专利实务惯例。只改措辞、技术事实焊死（数值/材料/公开号/占位/引用均不动），可回退。"
                         "适合在交底书基本成形后做收尾一遍。",
             schema={"type": "object", "properties": {}},
             fn=_normalize_wording),
        Tool(name="run_final_draft",
             description="生成【正式专利申请终稿】——把交底书+检索+对比+新颖点组装成三册申请文书的单一真相源"
                         "（技术领域/背景技术/发明内容/有益效果/具体实施方式/权利要求书/摘要）。须先完成对比"
                         "（run_comparison），建议先 run_novelty。引用只用对比文献真实来源（[[cite:id]]），权项自动过"
                         "CNIPA 格式（独权在前、一句一句号、编号连续），无真实附图则不写附图说明。生成后用户可导出"
                         "三册 docx。",
             schema={"type": "object", "properties": {}},
             fn=_run_final_draft),
        Tool(name="get_final_draft",
             description="读取当前专利终稿各部分现状（权利要求书/说明书各节/摘要/引用），用于决定还需改什么或向用户复述。",
             schema={"type": "object", "properties": {}},
             fn=_get_final_draft),
        Tool(name="get_final_patentability",
             description="终稿质量自评：从【CNIPA格式规范性】【技术公开充分性】【权利要求质量】【引用正确性】【整体可专利性】五个维度打分，"
                         "返回总分、各维度扣分原因、具体改进建议（fixes）。用于：生成终稿后立即自评 → 据扣分项主动优化 → 再次自评 → 迭代直到 ≥85分。",
             schema={"type": "object", "properties": {}},
             fn=_get_final_patentability),
        Tool(name="refine_final_field",
             description="对终稿的某个字段做定向改写：只改该字段/该项，其余逐字保留。用于按用户要求打磨权项/说明书/摘要。"
                         "改权利要求：field='claims' + list_index（第几条，从0起）+ instruction；改后自动过 CNIPA 格式规范。"
                         "改说明书段/摘要（标量字段 background_art/invention_content/embodiments/abstract_text/technical_field/title）："
                         "给 field + instruction。改列表项（beneficial_effects/figure_descriptions/avoidance_notes）：field + list_index + instruction。"
                         "缺数据时会留『［待填写：…］』占位、并中和虚构引用，绝不编造。先 get_final_draft 看清现状。",
             schema={"type": "object", "properties": {
                 "field": {"type": "string", "description": "终稿字段名，或 'claims'（改某条权项）"},
                 "instruction": {"type": "string", "description": "具体改写要求"},
                 "list_index": {"type": "integer", "description": "改 claims 的第几条、或列表字段的第几项（从 0 起）；改标量字段省略"},
             }, "required": ["field", "instruction"]},
             fn=_refine_final_field),
        Tool(name="ask_user",
             description="当信息不足、存在需用户拍板的分叉，或【手动档下每完成一个阶段】时，向用户提出【一个】问题并给 ≤3 个建议选项"
                         "（用户还可自填第4项）。一次只问一个最关键的问题。调用后本轮结束、等用户回答。",
             schema={"type": "object", "properties": {
                 "question": {"type": "string", "description": "要问用户的单个问题"},
                 "options": {"type": "array", "items": {"type": "string"}, "description": "最多 3 个建议选项"},
                 "allow_custom": {"type": "boolean", "description": "是否允许用户自填（默认 true）"},
             }, "required": ["question"]},
             fn=_ask_user, terminal=True),
    ]
