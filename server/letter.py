"""答复函 LLM 辅助填充：以官方权威模板(server/templates/)为结构基准，
用案件真实数据 + 经办人采纳的依据，填出最终答复函正文。
硬约束：只按选定的答复方案/情形对应模板措辞与法条填充，不杜撰/不改法条；
经办人"出函前确认"复核担责。LLM 不可用则返回 None，调用方回退 documents.build 规则模板。"""
import os
from . import llm, legal

TPL_DIR = os.path.join(os.path.dirname(__file__), "templates")

# (doc_type, open_type) → 模板文件名
_TPL = {
    ("公开类答复函", "已主动公开"): "09_答复函_可以公开",
    ("公开类答复函", "予以公开"): "09_答复函_可以公开",
    ("可以查阅答复函", ""): "09_答复函_可以公开",
    ("部分公开答复函", ""): "09_答复函_可以公开",
    ("非公开类答复函", ""): "08_答复函_不予公开",
    ("无法提供答复函", ""): "10_答复函_无法提供",
    ("不予受理告知书", ""): "02_不予受理告知书",
    ("补正通知", ""): "03_补正通知书",
    ("第三方征求意见", ""): "04_征求第三方意见函",
    ("协助查询函", ""): "05_协助查询函",
    ("延期答复通知", ""): "07_延期答复告知书",
}

_SYS = (
    "你是泰顺县政府依申请公开『答复函』起草助手。依据【权威模板】【申请内容】【已采纳依据】，"
    "起草最终答复函正文。这是严肃的政务法律文书，严格遵守：\n"
    "① 只依据【答复方案】选定的情形对应的那一段模板措辞与法条起草，法条表述逐字保留，"
    "不得引用其他情形、不得杜撰或改动法条；\n"
    "①b 【法条引用：只能用给定清单，零自由裁量】：正文引用的法条**有且仅有**【法条引用清单】里列出的那些，"
    "逐字照用、顺序不限但一条不多一条不少；**严禁**添加清单以外的任何法条，即使你认为相关（例如不得自行补充“第二十一条”等）。"
    "把清单里的法条自然融入答复句子（如“根据A、B规定，……”），不要在结尾另起零散罗列句。清单只有一条就只引一条。\n"
    "② 用真实信息替换模板里的××占位：收到日期、申请的具体信息名称及文号（从申请内容原文提取，"
    "保留书名号《》和文号）、获取途径与链接、联系单位科室电话；\n"
    "③ 若为『已主动公开』，获取途径写明栏目导航路径（如『泰顺县人民政府网-政务公开-基本信息公开-…』），"
    "并附【获取链接】给定的真实链接；链接为空则用占位；\n"
    "④ 全文用『您』称呼申请人，措辞庄重规范；\n"
    "⑤ 行政复议机关写【行政复议机关】栏给定的机关名（即申请受理机关的上一级机构），"
    "该栏为占位提示时才保留『上一级单位』，不得自行杜撰其他政府名；\n"
    "⑥ 结尾保留救济告知（收到之日起60日内向上一级单位复议 / 6个月内向法院诉讼）；\n"
    "⑦ 凡需经办人复核确认的填充项（获取链接、联系方式、上一级单位、落款日期等），"
    "用 <span class='hl'>…</span> 包裹；段落换行用 <br>；\n"
    "⑧ 只输出答复函正文 HTML，不要任何解释。不得编造申请内容里没有的事项。\n"
    "⑨ 【范围】只输出从『申请人称谓那一行（如“陈××：”）』开始、到『救济告知段（60日复议/6个月诉讼）』结束的正文；"
    "不要输出标题（答复函）、文号（依复〔〕号）、落款盖章、落款日期、联系单位电话——这些由系统另行渲染，重复即为错误。"
)


def _load_template(name: str) -> str:
    p = os.path.join(TPL_DIR, name + ".txt")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def fill(doc_type: str, case: dict, open_type: str = "", qingxing=None,
         adopted=None, gov_link: str = "", adopted_laws=None, rev_org: str = "") -> str | None:
    """返回填好的答复函正文 HTML；LLM 不可用/无对应模板则返回 None。
    adopted_laws：经办人采纳的法律依据（法条名称列表），动态引用进正文。
    rev_org：行政复议机关名（=账号所在机构的上一级机构名），有则据此写、无则占位『上一级单位』。"""
    tpl_name = _TPL.get((doc_type, open_type)) or _TPL.get((doc_type, ""))
    template = _load_template(tpl_name) if tpl_name else ""
    if not template:
        return None

    scheme = legal.doc_label(doc_type, open_type)
    picked = [legal.QINGXING_BY_CODE[c] for c in (qingxing or []) if c in legal.QINGXING_BY_CODE]
    qx = "、".join(q["name"] for q in picked)
    # 命中情形的官方答复原文（逐字权威）：正文答复段据此，只把 ×/×× 占位换成本件真实信息。
    clause_block = "\n".join(f"- {q['clause']}" for q in picked) or "（无特定情形，按模板结构起草）"
    ev_lines = []
    for a in (adopted or []):
        t = (a.get("title") or "").strip()
        if t:
            ev_lines.append(f"- [{a.get('src', '')}] {t}"
                            + (f"（{a.get('url')}）" if a.get("url") else ""))

    # 处置核心法条：来自选定答复方案（legal.DOC_TYPES），是该情形的法律基础，恒定引用。
    core_law = ""
    for d in legal.DOC_TYPES:
        if d["code"] == doc_type and (not open_type or d.get("open_type") == open_type):
            core_law = d.get("law", "")
            break
    # 法条引用清单 = 核心法条 + 采纳法条（去重）；LLM 只能逐字用这些，零自由裁量。
    cite = []
    if core_law:
        cite.append(f"《中华人民共和国政府信息公开条例》{core_law}")
    for l in (adopted_laws or []):
        s = str(l).strip()
        if s and s not in cite:
            cite.append(s)
    cite_block = "\n".join(f"- {c}" for c in cite) or "（无，正文可不引用法条）"

    user = (
        f"【答复方案（经办人二次确认选定，务必据此）】{scheme}"
        f"{'｜命中情形：' + qx if qx else ''}\n"
        f"【申请人】{case.get('applicant', '')}\n"
        f"【收到日期】{case.get('recv_date', '')}\n"
        f"【申请内容原文】{case.get('content', '')}\n"
        f"【命中情形的官方答复原文（正文答复段据此逐字采用，只把其中 ×/×× 占位替换为本件真实信息；措辞与法条不得改写、不得合并其他情形）】\n{clause_block}\n"
        f"【法条引用清单（正文有且仅有这些法条，逐字照用，禁止增删改）】\n{cite_block}\n"
        f"【已采纳材料依据】\n{chr(10).join(ev_lines) or '（无）'}\n"
        f"【获取链接（真实，用于已主动公开）】{gov_link or '（无，请留占位）'}\n"
        f"【行政复议机关（务必用此机关名写入救济告知段，替换“上一级单位”占位；仍用 <span class='hl'> 包裹待复核）】"
        f"{rev_org or '上一级单位（上级机构未维护，保留占位）'}\n"
        f"【权威模板（提供文书整体结构：称谓、收到告知、答复段、救济告知、落款；答复段以上方官方答复原文为准）】\n{template}"
    )
    res = llm.chat(
        [{"role": "system", "content": _SYS}, {"role": "user", "content": user}],
        temperature=0.2, max_tokens=None)
    if not res.get("live"):
        return None
    body = (res.get("text") or "").strip()
    if body.startswith("```"):  # 去掉可能的代码围栏
        body = body.strip("`").lstrip("html").strip()
    return body or None
