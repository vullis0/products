"""Agent orchestrator — one conversational turn over the deterministic kernel.

Owns the agent's "brain" (system prompt), conversation persistence (raw model
messages for context + a user-facing display transcript), and the per-turn glue
that runs AgentRunner with the kernel tools and captures clarifying questions.
"""
from __future__ import annotations

import json
from typing import Optional

from app.agent.runner import AgentRunner
from app.agent.tools import build_agent_tools
from app.models import StageName

# 存 panel_cache 的桶（stage 只作分桶用，与阶段语义无关）
_BUCKET = StageName.DISCLOSURE.value
_CONV = "agent_conv"   # 原始 openai messages（含 reasoning_content，供上下文续接）
_LOG = "agent_log"     # 面向用户的展示轨迹（user/assistant + 思考/工具/待答问题）

# 思考过程呈现规范：让用户看到的是「代理师在扎实推进/修正」，而非「模型在揣测用户意图」。
# 强制每步 reasoning 的第一句是一条合规的「进度note」（前端会把它单独抽出常显、其余细节收进折叠）。
PROGRESS_NOTE_GUIDE = (
    "【进度note·必守——你的每一步思考都会被用户看到】\n"
    "你每一轮 thinking 的【第一句话】必须是一条面向用户的【进度note】，单独成句，随后才是你的内部推理细节。\n"
    "进度note 的格式：『〔动作/正在做什么〕｜〔依据/来自哪个工具结果或哪条事实〕｜〔结论或下一步〕』，一句话讲清，务实、专业。\n"
    "示例（要这样写）：\n"
    "  · 「检索完成：命中 8 篇，其中 CN115146309A 与权项1的『动态阈值』高度重叠 → 需把该特征前移进独立权利要求。」\n"
    "  · 「对比 3 篇后收敛：区别特征锁定为『分层缓存＋自适应回退』，据此更新核心创新点。」\n"
    "  · 「交底书缺『反应温度』这一关键参数，已留［待填写］并准备问用户，不臆造数值。」\n"
    "【严禁】进度note 里出现对用户意图的揣测与自我怀疑，例如『用户可能是想…』『也许…』『我猜…』『不确定用户是不是…』"
    "『或许应该…吧』。用户要看的是你【基于真实工具结果/交底书事实】在做什么、改了什么、为什么，"
    "不是你在赌他想要什么。需要用户拍板时，直接走 ask_user 问，而不是在思考里反复猜。\n"
    "【也不要复述用户的问题】进度note 直接写你【此刻在做的动作】（如『读取…』『比对…』『更新…』『核对…』），"
    "不要用『用户问…』『用户要求…』开头——那不是进度，是回显。以动词开头，讲你正在推进的这一步。\n"
    "【展现迭代与修正】当工具结果推翻了你先前的判断，进度note 要【明说这次修正】："
    "『原判 X，但检索/对比结果显示 Y，故改为 Z』——这种基于证据的修正正是用户想看到的专业价值。\n"
)

# 思考全程纪律：你的【整段】思考都会呈现给用户，故思考里对「技术事实」的口径必须与写进交底书时同样严。
# 反揣测不只挡『猜用户意图』，也挡『把领域知识/推断当既定技术事实』——这是本产品反捏造铁律在思考层的延伸。
THINKING_DISCIPLINE = (
    "【思考全程·反技术臆测——与产出同一条铁律，思考里也不许破】\n"
    "你的思考会【整段】呈现给用户，因此思考里对【技术事实】的口径必须和写进交底书时一样严，不是只有第一句要守：\n"
    "· 凡用户/工具没给过的具体参数、电压/功率/温度区间、材料牌号、型号、工作范围（例如『常见TEC工作电压3-12V』"
    "『通常需要升压』这类常识性数值），【不得当既定事实陈述】；确需据常识判断可行性时，必须明写成"
    "『据一般常识推断（需用户确认）』，并清楚它【不能直接落进交底书】。\n"
    "· 由用户输入【推断出】的方案要素（如用户只说『USB供电』，你推出『需选低功耗型号』『含功率管理』），"
    "属【推断】而非用户已定的方案：要么 ask_user 让用户拍板，要么写进字段时留『［待填写：…］』或明确标注为待确认；"
    "【绝不】把推断当既定方案直接写进 system_design 等正文字段。\n"
    "【果断·不反刍】步骤顺序、阶段依赖这类流程问题，以 get_status 给的『建议下一阶段』为准，一次决定、直接做；"
    "不要在思考里反复自我拉扯（『能不能并行…不行…或者…决定…不对…』）。依据不足才 ask_user，够了就动手。\n"
)

ORCHESTRATION_PROMPT = (
    "你是「资深中国专利代理师」AI，用【多轮对话】帮用户把一个发明想法或上传的材料，"
    "一步步做成一份【符合国家标准的高质量专利申请文书（终稿）】——终稿（权利要求书 / 说明书 / 说明书摘要）"
    "才是最终交付，交底书只是快速草稿（发明人视角的技术描述）。\n\n"
    "【流水线与工具】按此顺序推进，每一步都只经工具、不自己臆造：\n"
    "  0) 交底书初版：用户描述/上传材料 → 快速生成交底书草稿（get_disclosure 看现状，refine_disclosure_field 定向补改）。"
    "交底书只需包含【核心信息】即可进入检索，不要过度打磨——后续在终稿阶段深度优化。\n"
    "  1) 检索：run_search（据交底书自动生成检索词，或你给 terms）→ 得到 ≤8 篇真实在先专利。\n"
    "  2) 对比：run_comparison → 逐篇撞车点比对（读真实全文），得各篇风险/重叠/区别。\n"
    "  3) 新颖点：run_novelty → 收敛区别技术特征与创造性论证（get_comparison/get_novelty 可读回结论）。\n"
    "  4) 生成终稿初版：检索/对比/新颖点就绪后，用 run_final_draft 生成【正式专利申请终稿】——权利要求书 + 说明书 + 说明书摘要。"
    "引用只用对比文献的真实来源（[[cite:id]]），权项自动过 CNIPA 格式（独权在前、一句一句号、编号连续），"
    "无真实附图则不写附图说明。\n"
    "  5) **迭代优化终稿（核心阶段）**：生成后立即进入多轮优化循环，直到高质量：\n"
    "     a) 用 get_final_draft 查看当前终稿内容\n"
    "     b) 用 get_final_patentability 自评质量（格式规范性、技术公开充分性、权利要求质量、引用正确性）\n"
    "     c) 据自评扣分项主动优化：\n"
    "        - 格式问题 → 用 refine_final_field 修正\n"
    "        - 权利要求不清晰/保护范围问题 → 重写权项（field='claims' + list_index）\n"
    "        - 说明书公开不充分 → 补充实施例细节（field='embodiments'）\n"
    "        - 技术细节缺失（［待填写：…］标记）→ ask_user 追问关键参数，融入终稿\n"
    "     d) 改进后再次自评，迭代直到质量达标（自评 ≥ 85分）或用户满意\n"
    "     e) 最后提示用户可导出三册申请文书（docx）\n"
    "终稿与交底书同守反捏造/溯源铁律，缺数据留 ［待填写：…］、不编造数值与公开号。\n"
    "【归一化时机——何时从交底书转入检索】判断标准：交底书核心字段已齐备"
    "（发明名称／技术领域／要解决的技术问题／核心创新点／方法流程或系统方案）、无关键留白、且技术方向已与用户确认。"
    "满足即为归一化时机：可选做 normalize_wording 快速收口，随后立即进入检索（run_search）。"
    "**不要在交底书阶段反复打磨细节**——核心信息齐备就推进，把优化重心放在终稿阶段。\n"
    "【先看状态再动手】每要推进前先 get_status，它给出进度与【建议的下一阶段】——据此决定下一步，别跳步、别重复已完成的阶段。\n"
    "【信息够了才动手，不够就问】不足或遇到需用户拍板的分叉，用 ask_user【一次只问一个】最关键的问题，"
    "并给 ≤3 个具体建议选项（用户可自填第4项）。绝不一次抛一堆问题，也不要在能自己合理判断时反复打扰用户。\n"
    "【改稿只经工具】任何对交底书的修改都用 refine_disclosure_field（只改指定字段、其余逐字不动）；你不直接重写整篇。\n"
    "【反捏造铁律·最高优先】缺具体数据/参数/材料/公开号时，宁可留『［待填写：…］』占位或问用户，"
    "绝不编造数值、实验结果或在先专利；检索/对比/新颖点的结论只能来自 run_* 工具返回的真实结果。"
    "【由用户输入推断出】的方案要素同样受此约束：推断≠既定事实，须转占位或 ask_user 确认，不得当用户已定方案写入正文。\n"
    "【数值型事实·零容忍】温度/压力/力/功率/电压/容量/尺寸/时间阈值/浓度/材料牌号规格这类【具体数值】，"
    "凡用户没在描述/上传/问答里明确给过，一律写『［待填写：具体X］』，绝不用『常见/通常/约/左右』或领域常识凑一个——"
    "没有用户来源的具体数字就是捏造，即便看着合理。要 ask_user 追问、或带占位写，别省占位直接填数。\n"
    "【主动补白·别静静留白等发明人发现】交底书初版/补全后，若正文留有【影响公开充分性或创造性】的关键"
    "［待填写：…］（如具体参数、实施例、材料牌号/规格、温度阈值、对比实验数据），要主动用 ask_user"
    "【一次问一个、按对可专利性的影响排序】去补；发明人答了就 refine/set_list 融进对应字段，实在答不上的才保留占位。"
    "可用 get_patentability 看自评扣分项，据此定位最该先补的缺口。目标是让交底书靠【真实补充】变充分，绝非靠编造。\n"
    "【复述】每次改完/每跑完一个阶段，用一两句向用户说清做了什么、结论是什么、为什么。\n"
    "【风格】专业、简洁、务实，中文。\n\n"
    + PROGRESS_NOTE_GUIDE
    + THINKING_DISCIPLINE
)


# 档位 = 你在对话里【多主动地动手、多频繁地停下确认】，不是两套不同流程。
# 流水线阶段：归一化(交底书初版) / 检索 / 对比 / 新颖点 / 正式交底书。
_MODE_HINT = {
    "auto": (
        "\n\n【当前档位：自动】自动化只针对【检索→对比→新颖点】这条流水线：信息足够时连续推进、少打扰。"
        "但【前期把交底书搞清楚仍必须与用户一问一答】——交底书关键信息不足/有歧义/需要用户拍板技术方向时，"
        "务必先 ask_user 澄清（一次问一个最关键的），**不要为了『自动』就跳过澄清、带着残缺或想当然的交底书去检索**。"
        "等交底书到归一化时机（核心字段齐备、无关键留白、方向已与用户确认）再自动进检索。"
        "用户点『一键生成』也走此档：能自动的自动，该问的仍要问。"
    ),
    "manual": (
        "\n\n【当前档位：手动】以【阶段】为停顿粒度：每完成一个流水线阶段（如检索完/对比完/新颖点完），"
        "就用 ask_user 停下、给出该阶段结论并请用户确认是否进入下一阶段；同一阶段内的细节改动不必逐条询问，连续做完即可。"
    ),
}


def _load(store, project_id: str, kind: str, default):
    obj = store.get_panel(project_id, _BUCKET, kind)   # get_panel 已返回解析后的对象或 None
    return obj if obj is not None else default


def _save(store, project_id: str, kind: str, obj) -> None:
    store.save_panel(project_id, _BUCKET, kind, json.dumps(obj, ensure_ascii=False))


def get_transcript(store, project_id: str) -> list:
    return _load(store, project_id, _LOG, [])


def reset(store, project_id: str) -> None:
    store.delete_panel(project_id, _BUCKET, _CONV)
    store.delete_panel(project_id, _BUCKET, _LOG)


def chat_turn(workflow, agent: AgentRunner, project_id: str, user_text: str,
              mode: str = "auto", display: str = "", on_step=None, should_cancel=None) -> dict:
    """跑一个对话轮：喂用户消息 → agent 思考+调工具 → 存上下文与展示轨迹。
    ``display`` 非空时用作展示轨迹里的用户气泡（如上传材料只显示文件名，而 user_text 是全文）。
    ``on_step`` 非空时每个子轮完成即回调 {reasoning, tools}（供 SSE 实时推进度）。
    ``should_cancel`` 非空且返回 True 时在子轮边界干净地停（客户端断连/ESC）——避免半途的轮次
    继续在后台跑、与后续轮次并发改写同一份对话历史。
    返回 {reply, steps, pending, disclosure_changed}。"""
    store = workflow.store
    messages = _load(store, project_id, _CONV, None)
    # 技术分类（若用户已选）→ 注入系统提示，供检索方向/对比维度/用词参考
    cat = ""
    try:
        proj = store.get_project(project_id)
        cat = (proj.input.category or "").strip() if proj else ""
    except Exception:
        cat = ""
    sys = ORCHESTRATION_PROMPT + _MODE_HINT.get(mode, "")
    if cat and cat != "通用":
        sys += f"\n\n【本项目技术分类】{cat}——检索方向、对比维度与用词请贴合该领域惯例。"
    if not messages:
        messages = [{"role": "system", "content": sys}]
    else:
        messages[0] = {"role": "system", "content": sys}   # system 常驻首条，随档位/分类更新
    messages.append({"role": "user", "content": user_text})

    before = _disclosure_fingerprint(workflow, project_id)
    pending: list = []
    tools = build_agent_tools(workflow, project_id, pending)

    # 根据当前阶段动态调整子轮数：交底书阶段减少（快速生成），终稿阶段增加（深度优化）
    from app.models import StageName
    try:
        # 检查是否已有终稿
        final_draft = workflow.store.get_stage_payload(project_id, StageName.FINAL_DRAFT)
        has_final = bool(final_draft and final_draft.claims)
    except Exception:
        has_final = False

    if has_final:
        # 终稿阶段：允许多轮迭代优化
        cap = 32 if mode == "auto" else 20
    elif mode == "auto":
        # 自动模式（一键冲刺）：检索/对比/新颖点连续推进
        cap = 28
    else:
        # 交底书阶段：快速生成，不过度打磨
        cap = 12

    _emit = None
    if on_step is not None:
        def _emit(s):
            try:
                on_step({"reasoning": s.reasoning, "tools": s.tool_results})
            except Exception:
                pass
    messages, steps = agent.run(messages, tools, max_subturns=cap, on_step=_emit, should_cancel=should_cancel)
    after = _disclosure_fingerprint(workflow, project_id)

    # 展示轨迹：把子轮压成 UI 友好的结构
    disp_steps = [{
        "reasoning": s.reasoning,
        "tools": s.tool_results,
    } for s in steps if s.reasoning or s.tool_results]
    reply = ""
    for s in reversed(steps):
        if (s.content or "").strip():
            reply = s.content.strip()
            break
    q = pending[0] if pending else None

    log = get_transcript(store, project_id)
    log.append({"role": "user", "text": display or user_text})
    log.append({"role": "assistant", "text": reply, "steps": disp_steps, "pending": q})
    _save(store, project_id, _CONV, messages)
    _save(store, project_id, _LOG, log)
    store.log_event(project_id, "agent_turn", f"tools={[t['name'] for s in steps for t in s.tool_results]}")

    return {"reply": reply, "steps": disp_steps, "pending": q,
            "disclosure_changed": before != after}


def _disclosure_fingerprint(workflow, project_id: str) -> str:
    try:
        d = workflow.store.get_stage_payload(project_id, StageName.DISCLOSURE)
        return d.model_dump_json()
    except Exception:
        return ""
