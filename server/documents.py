"""文书模板引擎：套用真实措辞 + 法条，字段替换后可导出。
高亮段 <span class='hl'> 为需经办人复核的 AI 填充/定性字段。"""
import html
import re
from datetime import datetime
from . import legal


def format_document_date(value) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    matched = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?$", raw)
    if not matched:
        return raw
    year, month, day = (int(part) for part in matched.groups())
    return f"{year}年{month}月{day}日"


def _wenhao_rows(conn=None) -> list[dict]:
    from . import db

    owned = conn is None
    active_conn = conn or db.get_conn()
    try:
        return [
            dict(row)
            for row in active_conn.execute("SELECT no,org_id,org,alias FROM wenhao")
        ]
    finally:
        if owned:
            active_conn.close()


def _matching_wenhao(rows: list[dict], org: dict | None) -> list[dict]:
    org = org or {}
    org_id = org.get("org_id") or org.get("id")
    if org_id is not None:
        by_id = [
            row for row in rows
            if row.get("org_id") is not None and str(row["org_id"]) == str(org_id)
        ]
        if by_id:
            return by_id

    names = {
        str(value).strip()
        for value in (org.get("org_name"), org.get("org"), org.get("document_name"))
        if str(value or "").strip()
    }
    normalized_names = {_organization_name_key(value) for value in names}
    short = str(org.get("org_short") or "").strip()
    return [
        row for row in rows
        if (row.get("org") or "").strip() in names
        or _organization_name_key(row.get("org") or "") in normalized_names
        or (
            short
            and (
                (row.get("alias") or "").strip() == short
                or short in (row.get("org") or "")
            )
        )
    ]


def _organization_name_key(value: str) -> str:
    """兼容机构树名称、政府门户挂牌名称与正式文书名称的展示差异。"""
    name = re.sub(r"[（(][^）)]*[）)]", "", str(value or ""))
    name = re.sub(r"\s+", "", name)
    name = re.sub(r"^泰顺县", "", name)
    name = re.sub(r"^县", "", name)
    return name.replace("人民政府", "政府")


def same_organization(left: dict | None, right: dict | None) -> bool:
    left = left or {}
    right = right or {}
    left_id = left.get("org_id") or left.get("id")
    right_id = right.get("org_id") or right.get("id")
    if left_id is not None and right_id is not None and str(left_id) == str(right_id):
        return True
    left_names = {
        _organization_name_key(value)
        for value in (left.get("org_name"), left.get("org"), left.get("document_name"))
        if str(value or "").strip()
    }
    right_names = {
        _organization_name_key(value)
        for value in (right.get("org_name"), right.get("org"), right.get("document_name"))
        if str(value or "").strip()
    }
    return bool(left_names & right_names)


def _wenhao_from_rows(kind: str, rows: list[dict], org: dict | None) -> str:
    prefix = _wenhao_prefix_from_rows(kind, rows, org)
    return f"{prefix} 号" if prefix else f"泰 依{kind}〔2026〕 号"


def _wenhao_prefix_from_rows(
    kind: str, rows: list[dict], org: dict | None
) -> str:
    mine = _matching_wenhao(rows, org)
    if mine:
        for row in mine:
            if f"依{kind}" in (row.get("no") or ""):
                return str(row["no"] or "").strip()
        return str(mine[0].get("no") or "").strip()
    for row in rows:
        if f"依{kind}" in (row.get("no") or ""):
            return str(row.get("no") or "").strip()
    return ""


def _wenhao_no(kind: str, org: dict | None = None, conn=None) -> str:
    """从『文号管理』表取文号前缀 → 渲染成『××〔2026〕 号』。
    取值逻辑：优先按 org_id 取登录机构绑定文号，旧数据再兼容正式名称/机构名/简称；
    该机构有分「依复/依告」则按 kind 取，否则取其唯一文号；无绑定再回退全表 依{kind}。
    kind: '复'(答复类) / '告'(告知类)。查不到回落原字面，保证零回归。
    文号管理页改了文号/换了登录机构，这里即时反映到生成文书上（真闭环、去写死）。"""
    fallback = f"泰 依{kind}〔2026〕 号"
    try:
        return _wenhao_from_rows(kind, _wenhao_rows(conn), org)
    except Exception:
        pass
    return fallback


def response_document_number(org: dict | None = None, conn=None) -> str:
    """返回已绑定的答复文号；未绑定时留空，由正式出函校验提示处理。"""
    try:
        rows = _wenhao_rows(conn)
        if not _matching_wenhao(rows, org):
            return ""
        return _wenhao_from_rows("复", rows, org)
    except Exception:
        return "泰 依复〔2026〕 号"


def notice_document_number(org: dict | None = None, conn=None) -> str:
    """Return the configured notice-letter number used by process documents."""
    return _wenhao_no("告", org, conn)


def assigned_response_document_number(conn, case_id: str) -> str:
    row = conn.execute(
        "SELECT document_number FROM response_document_numbers WHERE case_id=?",
        (case_id,),
    ).fetchone()
    return str(row["document_number"] or "").strip() if row else ""


def _response_document_scope(prefix: str, org: dict | None) -> str:
    org = org or {}
    org_id = org.get("org_id") or org.get("id")
    if org_id is not None:
        org_key = f"id:{org_id}"
    else:
        org_name = (
            org.get("org_name") or org.get("org") or org.get("document_name") or ""
        )
        org_key = f"name:{_organization_name_key(str(org_name))}"
    return f"{org_key}|prefix:{prefix}"


def assign_response_document_number(
    conn, case_id: str, org: dict | None = None
) -> str:
    """首次生成答复函时原子领取文号；不同文号前缀分别从 1 计数。"""
    existing = assigned_response_document_number(conn, case_id)
    if existing:
        return existing

    rows = _wenhao_rows(conn)
    if not _matching_wenhao(rows, org):
        return ""
    prefix = _wenhao_prefix_from_rows("复", rows, org).rstrip()
    prefix = re.sub(r"\s*号$", "", prefix).rstrip()
    if not prefix:
        return ""

    claimed = conn.execute(
        """INSERT INTO response_document_numbers(case_id)
           VALUES(?) ON CONFLICT(case_id) DO NOTHING RETURNING case_id""",
        (case_id,),
    ).fetchone()
    if not claimed:
        return assigned_response_document_number(conn, case_id)

    scope_key = _response_document_scope(prefix, org)
    counter = conn.execute(
        """INSERT INTO response_document_counters(scope_key,last_no)
           VALUES(?,1)
           ON CONFLICT(scope_key) DO UPDATE SET
             last_no=response_document_counters.last_no+1
           RETURNING last_no""",
        (scope_key,),
    ).fetchone()
    sequence_no = int(counter["last_no"])
    number = f"{prefix}{sequence_no}号"
    conn.execute(
        """UPDATE response_document_numbers
           SET scope_key=?,sequence_no=?,document_number=? WHERE case_id=?""",
        (scope_key, sequence_no, number, case_id),
    )
    return number


def current_response_document_number(
    conn, case_id: str, org: dict | None = None
) -> str:
    """读取已领取的完整文号；未领取时只返回当前配置的空流水号前缀。"""
    return assigned_response_document_number(conn, case_id) or response_document_number(
        org, conn=conn
    )


def wenhao_bound(org: dict | None = None, conn=None) -> bool:
    """当前登录机构在『文号管理』是否已登记(绑定)文号。
    未绑定时答复文书留空，前端提示用户联系管理员新建或确认。"""
    try:
        return bool(_matching_wenhao(_wenhao_rows(conn), org))
    except Exception:
        return True   # 查不到时不误报（保守：不打扰）


def with_response_document_number(document: dict, number: str) -> dict:
    """为缺少信封信息的历史答复函补入当前机构文号，不覆盖已编辑正文。"""
    result = dict(document or {})
    resolved = str(result.get("no") or number or "").strip()
    if not resolved:
        return result
    result["no"] = resolved
    bodies = {
        key: str(result.get(key) or "")
        for key in ("body", "body_html")
        if key in result
    }
    if not bodies or any("letter-number" in body for body in bodies.values()):
        return result
    prefix = f'<p class="letter-number">{html.escape(resolved)}</p>'
    for key, body in bodies.items():
        result[key] = prefix + body
    return result


def _foot(parent_name: str = "") -> str:
    """救济告知段：行政复议机关取值 = **账号所在机构的上一级机构名称**（数据驱动，去写死）。
    上级机构未维护时回落占位『上一级单位』（hl，经办人复核）。"""
    rev = (f"<span class='hl'>{parent_name.strip()}</span>" if (parent_name or "").strip()
           else "<span class='hl'>上一级单位</span>")
    return ("如你（单位）认为本机关本次答复不符合《中华人民共和国政府信息公开条例》规定要求，"
            "可根据《中华人民共和国行政复议法》和《中华人民共和国行政诉讼法》规定，"
            f"在收到本答复之日起60日内向{rev}提起行政复议，"
            "或在6个月内向具有管辖权的人民法院提起行政诉讼。")


def _link_html(link: str) -> str:
    """已主动公开答复函的『获取链接』：有研判命中的真实政府网地址则渲染可点链接；
    没有则给克制兜底（不再出假占位链接）。"""
    link = (link or "").strip()
    if link:
        return (f"（获取链接：<a href=\"{link}\" target=\"_blank\" rel=\"noopener noreferrer\">{link}</a>）")
    return "（可在该公开专栏检索获取）"


def _build_template(doc_type: str, case: dict, open_type: str = "", attach=None, qingxing=None, link: str = "", org: dict | None = None) -> dict:
    A = f"<span class='hl'>{html.escape(str(case.get('applicant', '')))}</span>"
    D = f"<span class='hl'>{html.escape(format_document_date(case.get('recv_date')))}</span>"
    CT = f"“<span class='hl'>{html.escape(str(case.get('content', '')))}</span>”"
    attach = attach or []
    qingxing = qingxing or []  # 不予公开/部分公开情形 code 列表
    # 办理机关信息：从操作人会话上下文（current_ctx）取，绝不写死机构名；
    # 地址/电话机构表未维护时留 hl 占位（经办人填），非身份字面量。
    org = org or {}
    ORG_NAME = (org.get("org_name") or org.get("org_short") or org.get("name")
                or org.get("org") or "").strip() or "<span class='hl'>（办理机关名称）</span>"
    ORG_ADDR = (org.get("org_address") or org.get("address") or "").strip() or "××"
    ORG_PHONE = (org.get("org_phone") or org.get("phone") or "").strip() or "××"
    # 救济告知：行政复议机关 = 账号所在机构的上一级机构名（数据驱动）；文号按登录机构取值
    FOOT = _foot(org.get("org_parent_name") or "")

    def _wh(kind):
        return _wenhao_no(kind, org)

    if doc_type == "不予受理告知书":
        picked = [legal.QINGXING_BY_CODE[c] for c in qingxing if c in legal.QINGXING_BY_CODE]
        clauses = "".join(f"<span class='hl'>{q['clause']}</span>" for q in picked) if picked else \
            ("<span class='hl'>你（单位）所提事项不属于《中华人民共和国政府信息公开条例》所指政府信息公开申请，"
             "请经办人从不予受理情形中选定具体情形及依据。</span>")
        risk = (f"不予受理属高风险定性！命中情形：{'、'.join(q['name'] for q in picked)}"
                f"（{'、'.join(dict.fromkeys(q['law'] for q in picked))}）。请核对法定情形，最终由经办人判定担责。"
                if picked else "请从不予受理 6 类情形中选定具体情形后再出函。")
        return dict(title="不作为政府信息公开申请处理告知书", no=_wh("告"), attach=[],
            qingxing=[q["code"] for q in picked], risk=risk,
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的申请，内容为{CT}。<br>"
                  f"　　经审查，现答复如下：<br>　　{clauses}<br>　　{FOOT}"))

    if doc_type == "补正通知":
        return dict(title="补正通知书", no=_wh("告"), attach=[],
            risk="系统检测：申请内容指向不够明确。请确认需补正的具体事项与补正期限。",
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经审查，上述申请公开的政府信息内容描述不明确，本机关无法根据上述描述确定你（单位）所需要的政府信息。"
                  f"为能准确提供你（单位）所需要的政府信息，根据《中华人民共和国政府信息公开条例》第三十条的规定，"
                  f"现就你（单位）所申请的信息需要明确之处告知如下：<br>　　<span class='hl'>1. 请明确所申请信息的具体名称、文号或形成年度；"
                  f"2. 请明确所申请信息的用途及范围。</span><br>"
                  f"　　请你（单位）自收到本通知之日起<span class='hl'>15个工作日内</span>作出补正。"
                  f"本机关的答复期限自收到你（单位）补正的申请之日起计算；<span class='hl'>无正当理由逾期不补正的，视为放弃本次申请。</span>"))

    if doc_type == "公开类答复函":
        if open_type == "予以公开":
            clause = legal.QINGXING_BY_CODE["GK2"]["clause"]
            return dict(title="答复函", sub="（可以公开 · 予以公开）", no=_wh("复"),
                risk="", attach=attach, qingxing=["GK2"], template_version="20231008",
                body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                      f"　　经审查，现答复如下：<br>　　<span class='hl'>{clause}</span><br>　　{FOOT}"))
        clause = legal.QINGXING_BY_CODE["GK1"]["clause"].replace(
            "××（此处填写获取该信息的具体方式）",
            f"泰顺县人民政府门户网站相应公开专栏{_link_html(link)}",
        )
        return dict(title="答复函", sub="（可以公开 · 已主动公开）", no=_wh("复"),
            risk="", attach=[], qingxing=["GK1"], template_version="20231008",
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经审查，现答复如下：<br>　　<span class='hl'>{clause}</span><br>　　{FOOT}"))

    if doc_type == "非公开类答复函":
        # 按经办人/AI 选定的情形 code 渲染规范措辞 + 法条（可多情形）；未选则给通用兜底
        picked = [legal.QINGXING_BY_CODE[c] for c in qingxing if c in legal.QINGXING_BY_CODE]
        if picked:
            clauses = "".join(f"<span class='hl'>{q['clause']}</span>" for q in picked)
            laws = "、".join(dict.fromkeys(q["law"] for q in picked))  # 去重法条
            risk = (f"不予公开属高风险定性！命中情形：{'、'.join(q['name'] for q in picked)}"
                    f"（{laws}）。请务必核实法定情形与依据，最终由经办人员判定担责。")
        else:
            clauses = ("<span class='hl'>你申请公开的信息涉及不予公开的法定情形，"
                       "请经办人选定具体情形（第十四条至第十六条）及依据。</span>")
            risk = "不予公开属高风险定性！尚未选定具体情形，请经办人从不予公开10类情形中选定后再出函。"
        return dict(title="答复函", sub="（不予公开）", no=_wh("复"), attach=[],
            qingxing=[q["code"] for q in picked], risk=risk,
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经审查，现答复如下：<br>　　{clauses}<br>　　{FOOT}"))

    if doc_type == "部分公开答复函":
        clause = legal.QINGXING_BY_CODE["GK4"]["clause"]
        return dict(title="答复函", sub="（可以公开 · 部分公开）", no=_wh("复"),
            attach=attach, qingxing=["GK4"], template_version="20231008",
            risk="部分公开须能明确区分处理：可公开部分予以公开，不予公开部分说明情形与依据。请逐项核对区分是否成立。",
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经审查，现答复如下：<br>　　<span class='hl'>{clause}</span><br>　　{FOOT}"))

    if doc_type == "可以查阅答复函":
        clause = legal.QINGXING_BY_CODE["GK3"]["clause"]
        clause = clause.replace("××（危及政府信息载体安全或者公开成本过高等）", "公开成本过高")
        clause = clause.replace("××机关", ORG_NAME)
        clause = clause.replace("地址：×××", f"地址：{ORG_ADDR}")
        clause = clause.replace("电话：×××", f"电话：{ORG_PHONE}")
        return dict(title="答复函", sub="（可以公开 · 可以查阅）", no=_wh("复"), attach=[],
            qingxing=["GK3"], template_version="20231008",
            risk="安排查阅适用于信息量较大或档案原件等情形。请在函中明确查阅的时间、地点与联系方式。",
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经审查，现答复如下：<br>　　<span class='hl'>{clause}</span><br>　　{FOOT}"))

    if doc_type == "协助查询函":
        return dict(title="协助查询告知函", no=_wh("告"), attach=[],
            risk="用于非本机关职责/不掌握时，一并告知申请人可向掌握该信息的机关查询。请核实建议查询的机关名称与联系方式。",
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经检索，本机关不掌握你（单位）所申请的政府信息。根据《中华人民共和国政府信息公开条例》第三十六条第四项规定，"
                  f"本机关无法提供。<br>　　经了解，上述信息可能由<span class='hl'>××机关（单位）</span>制作或保存，"
                  f"建议你（单位）向该机关查询，联系方式：<span class='hl'>××</span>。特此告知。<br>　　{FOOT}"))

    if doc_type == "无法提供答复函":
        picked = [legal.QINGXING_BY_CODE[c] for c in qingxing if c in legal.QINGXING_BY_CODE]
        clauses = "".join(f"<span class='hl'>{q['clause']}</span>" for q in picked) if picked else \
            ("<span class='hl'>经检索，本机关不存在你所申请的上述信息。"
             "根据《中华人民共和国政府信息公开条例》第三十六条第（四）项规定告知你无法提供。</span>")
        risk = (f"命中无法提供情形：{'、'.join(q['name'] for q in picked)}。请确认检索/职责判定成立。"
                if picked else "请确认已完成检索确无该信息；若属不属本机关公开职责，应改选『不属于本机关公开』情形。")
        return dict(title="答复函", sub="（无法提供）", no=_wh("复"), attach=[], template_version="20231008",
            qingxing=[q["code"] for q in picked], risk=risk,
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。<br>"
                  f"　　经审查，现答复如下：<br>　　{clauses}<br>　　{FOOT}"))

    if doc_type == "第三方征求意见":
        return dict(title="征求第三方意见函", no=_wh("告"), attach=[],
            risk="涉第三方权益。第三方逾期未提出意见的，由本机关依法决定是否公开；请留存送达凭证。",
            body=(f"<span class='hl'>××（第三方姓名或单位名称）</span>：<br>　　你好！本机关于{D}收到申请人{A}通过"
                  f"<span class='hl'>{html.escape(str(case.get('channel', '')))}</span>提交的政府信息公开申请。申请的主要内容：{CT}。<br>"
                  f"　　本机关认为上述信息涉及你（单位）的合法权益。根据《中华人民共和国政府信息公开条例》第三十二条规定，"
                  f"特向你（单位）书面征求是否同意公开该信息的意见。请你（单位）将书面意见于"
                  f"<span class='hl'>收到本函之日起15个工作日内</span>反馈本机关。如你（单位）不同意公开，请一并说明理由。"
                  f"<span class='hl'>逾期未提出意见的，由本机关依照《条例》规定决定是否公开。</span>"))

    if doc_type == "延期答复通知":
        return dict(title="延期答复告知书", no=_wh("告"), attach=[],
            risk="延期答复法定须经工作机构负责人审批，请确认已履行审批手续。",
            body=(f"{A}（申请人姓名或单位名称）：<br>　　本机关于{D}收到你（单位）提出的政府信息公开申请，内容为{CT}。"
                  f"根据《中华人民共和国政府信息公开条例》第三十三条的规定，本机关将延期至"
                  f"<span class='hl'>2026年8月12日</span>前作出答复。<br>　　特此告知。"))

    return dict(title=doc_type, no=_wh("复"), risk="", attach=[], body="（演示文书正文）")


def build(
    doc_type: str,
    case: dict,
    open_type: str = "",
    attach=None,
    qingxing=None,
    link: str = "",
    org: dict | None = None,
    document_number: str | None = None,
) -> dict:
    """生成页面可编辑的完整文书；下载层只负责重排这份已确认正文。"""
    result = _build_template(doc_type, case, open_type, attach, qingxing, link, org)
    if "答复函" not in str(doc_type or ""):
        return result
    if document_number is not None:
        result["no"] = str(document_number).strip()

    org = org or {}
    org_name = str(
        org.get("document_name")
        or org.get("org_name")
        or org.get("org_short")
        or org.get("org")
        or ""
    ).strip() or "（办理机关名称）"
    department = str(org.get("contact_department") or "").strip()
    phone = str(org.get("phone") or org.get("org_phone") or "").strip()
    now = datetime.now()
    issue_date = f"{now.year}年{now.month}月{now.day}日"
    contact_unit = f"{org_name}{department}" if department else org_name
    contact_parts = [f"联系单位及科室：{contact_unit}" if department else f"联系单位：{contact_unit}"]
    if phone:
        contact_parts.append(f"联系电话：{phone}")

    body = str(result.get("body") or "")
    number = str(result.get("no") or "").strip()
    if number and "letter-number" not in body:
        body = f'<p class="letter-number">{html.escape(number)}</p>{body}'
    body += (
        f'<p class="letter-signature">{html.escape(org_name)}<br>'
        f'{html.escape(issue_date)}</p>'
        f'<p class="letter-contact">（{html.escape("，".join(contact_parts))}）</p>'
    )
    result["body"] = body
    result["org_name"] = org_name
    result["issue_date"] = issue_date
    return result
