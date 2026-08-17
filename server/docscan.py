"""文书体检（spec §18.9）：对『已起草文书正文』做确定性要素/法条/救济告知齐备性检查，
并复用风险规则关键词命中。与 /api/risks（扫案件）并列，不干扰既有办件流程。

设计要点：
- 核心 `scan_text` 是**纯函数**（不碰 DB、不调 LLM），确定性字符串匹配，可枚举测试；
- 风险规则（关键词命中型）作为可选入参传入，由路由层从 risk_rules 表取；
- 只做『要素是否齐备』的机检提示，法律定性仍由经办人复核担责（守铁律）。
"""
import re

# 对外答复函应具备的要素检查项（确定性，零 LLM）。每项：命中缺失即产出一条风险。
_LEVEL_ORDER = {"高": 0, "中": 1, "低": 2}


def scan_text(text: str, doc_type: str = "", rules=None) -> list:
    """对文书正文做要素体检，返回风险项列表（按等级降序）。
    text：文书正文；doc_type：文书类型（预留，用于按类型放宽/收紧规则）；
    rules：可选的关键词风险规则（形如 risk_rules 行 dict，含 keywords/level/rtype/trigger_desc/action）。"""
    t = text or ""
    out = []

    # 1) 救济告知：对外答复函须告知行政复议/行政诉讼途径，缺失＝高风险
    if not re.search(r"(行政复议|行政诉讼|复议|诉讼|人民法院)", t):
        out.append({"level": "高", "cat": "救济告知", "pos": "全文",
                    "desc": "未见行政复议 / 行政诉讼救济告知",
                    "fix": "补充救济途径告知段：可自收到之日起依法申请行政复议或提起行政诉讼及其期限"})

    # 2) 法条引用：答复函须引《条例》具体条款
    if "《" not in t or not re.search(r"第[一二三四五六七八九十百零两0-9]+条", t):
        out.append({"level": "中", "cat": "法条引用", "pos": "全文",
                    "desc": "未见规范法条引用（如《政府信息公开条例》第X条）",
                    "fix": "引用对应法定条款；法条以文书模板为准，不得自拟"})

    # 3) 落款：缺落款机关/盖章
    if not re.search(r"(人民政府|办公室|管理局|管委会|盖章|落款|署名)", t):
        out.append({"level": "低", "cat": "格式规范", "pos": "落款",
                    "desc": "未见落款机关全称 / 盖章",
                    "fix": "补落款机关全称与日期，加盖公章"})

    # 4) 保密审查：正文含定密表述须经保密审查
    for kw in ("国家秘密", "涉密", "机密", "秘密级", "绝密"):
        if kw in t:
            out.append({"level": "高", "cat": "保密审查", "pos": kw,
                        "desc": f"正文含『{kw}』，须经保密审查确认可否公开",
                        "fix": "提交保密审查，确认定密与公开范围后再出函"})
            break

    # 5) 复用风险规则（关键词命中型）——由路由从 risk_rules 表取传入
    for r in (rules or []):
        kws = [k.strip() for k in (r.get("keywords") or "").split(",") if k.strip()]
        if kws and any(k in t for k in kws):
            out.append({"level": r.get("level", "中"), "cat": r.get("rtype", "规则命中"),
                        "pos": "正文", "desc": r.get("trigger_desc", ""),
                        "fix": r.get("action", "")})

    out.sort(key=lambda x: _LEVEL_ORDER.get(x["level"], 3))
    return out


def summarize(text: str, doc_type: str = "", rules=None) -> dict:
    """单份文书体检结果 + 分级汇总。"""
    items = scan_text(text, doc_type, rules)
    return {"items": items,
            "high": sum(1 for i in items if i["level"] == "高"),
            "mid": sum(1 for i in items if i["level"] == "中"),
            "low": sum(1 for i in items if i["level"] == "低"),
            "total": len(items)}
