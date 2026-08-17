"""法律知识结构化配置：依申请公开办理的『文书类型』与四大类『情形』枚举。

设计意图（对齐官方文书模板 + 责任边界）：
- LLM 只在**枚举内选择**（选文书类型 / 选情形 code），不自由发挥、不编法条；
- 每条情形都绑定**法条**与**官方答复原文 clause**（逐字取自泰顺县依申请公开政府信息文书模板，
  保留 ×/×× 占位由 LLM 用本件具体信息填实）——命中该情形即取其 clause 作答复内容主体；
- 经办人可改选（手动改判）并复核担责。

四大类情形（与官方模板一一对应）：
  不予受理告知书 → 不予受理情形（6）
  答复函（不予公开）→ 不予公开情形（10）
  答复函（可以公开）→ 可以公开情形（4）
  答复函（无法提供）→ 无法提供情形（4）

引用法规：《中华人民共和国政府信息公开条例》（2019 修订，国令第711号）。
"""

# ============ 一、不予受理情形（6）——对应「不予受理告知书」 ============
# 每条：code 稳定标识 / name 情形名 / category 类别 / law 法条 /
#       desc 判定要点（喂 LLM 选择用）/ clause 官方答复原文（含 ×/×× 占位，AI 填实）
BUSHOULI_QINGXING = [
    {"code": "BS1", "name": "信访、投诉、举报", "category": "不予受理", "law": "第三十九条第一款",
     "desc": "以政府信息公开申请的形式进行信访、投诉、举报等活动",
     "clause": "经审查，你申请的内容属于以政府信息公开申请的形式进行（信访、投诉、举报）等活动。根据《中华人民共和国政府信息公开条例》第三十九条第一款规定，不作为政府信息公开申请处理。建议你依法定途径向××部门反映，地址：××，联系电话：×××。"},
    {"code": "BS2", "name": "重复申请", "category": "不予受理", "law": "第三十六条第六项",
     "desc": "已就同一内容申请并答复过，重复提出",
     "clause": "经审查，你于×年×月×日向本机关提出过与本申请内容相同的政府信息公开申请，本机关于×年×月×日出具了×年第×号答复函依法进行了答复。根据《中华人民共和国政府信息公开条例》第三十六条第（六）项规定，本机关不再重复处理。"},
    {"code": "BS3", "name": "要求提供出版物", "category": "不予受理", "law": "第三十九条第二款",
     "desc": "要求提供政府公报、报刊、书籍等公开出版物",
     "clause": "经审查，你要求本机关提供政府公报（报刊、书籍等公开出版物）。根据《中华人民共和国政府信息公开条例》第三十九条第二款规定，本机关不予提供你要求的上述政府公报（报刊、书籍等公开出版物）。建议你通过××××途径获取。"},
    {"code": "BS4", "name": "与履职无关信息", "category": "不予受理", "law": "第二条",
     "desc": "党务、司法、立法、人民团体信息，或行政机关作为平等民事主体参与民事活动等与履行行政管理职责无关的信息",
     "clause": "经审查，你申请的信息属于党务信息（或司法信息、立法信息、人民团体信息、行政机关作为平等民事主体参与民事活动等与履行行政管理职责无关的信息）。根据《中华人民共和国政府信息公开条例》第二条等规定，你申请公开的信息不属于《中华人民共和国政府信息公开条例》调整范围，本机关对该申请不予处理。"},
    {"code": "BS5", "name": "咨询", "category": "不予受理", "law": "第二条",
     "desc": "申请内容属于向本机关咨询，非索取特定政府信息",
     "clause": "经审查，你提交的申请内容属于向本机关咨询。根据《中华人民共和国政府信息公开条例》第二条等规定，你申请公开的信息不属于《中华人民共和国政府信息公开条例》调整范围，本机关对该申请不予处理。本机关从便民角度告知你：你咨询的事项×××××。"},
    {"code": "BS6", "name": "申请理由不合理", "category": "不予受理", "law": "第三十五条",
     "desc": "申请数量、频次明显超过合理范围，经要求说明理由后仍不合理",
     "clause": "经审查，你于×年×月×日至×年×月×日向本机关提交×次（×件）政府信息公开申请，已明显超过合理范围，本机关要求你于×年×月×日前向本机关说明理由。现本机关于×年×月×日收到你提交的理由后认为：你的申请理由不合理（具体说明）。根据《中华人民共和国政府信息公开条例》第三十五条规定，本机关对你的申请不予处理。"},
]

# ============ 二、不予公开情形（10）——对应「答复函（不予公开）」 ============
BUKAI_QINGXING = [
    {"code": "BK1", "name": "国家秘密", "category": "不予公开", "law": "第十四条、第三十六条第三项",
     "desc": "被依法确定为国家秘密的信息",
     "clause": "你申请公开的信息被依法确定为国家秘密，根据《中华人民共和国政府信息公开条例》第十四条、第三十六条第（三）项规定，本机关对该信息不予公开。"},
    {"code": "BK2", "name": "商业秘密、个人隐私", "category": "不予公开", "law": "第十五条、第三十六条第三项",
     "desc": "涉及商业秘密或个人隐私，公开会对第三方合法权益造成损害",
     "clause": "你申请公开的信息涉及商业秘密（或个人隐私），若公开会对第三方合法权益造成损害。根据《中华人民共和国政府信息公开条例》第十五条、第三十六条第（三）项规定，本机关对该信息不予公开。"},
    {"code": "BK3", "name": "涉及“三安全一稳定”", "category": "不予公开", "law": "第十四条、第三十六条第三项",
     "desc": "公开可能危及国家安全、公共安全、经济安全和社会稳定",
     "clause": "你申请公开的信息由于×××原因（说明理由），公开可能危及国家安全、公共安全、经济安全和社会稳定（涉及社会稳定的事先需作出评估报告）。根据《中华人民共和国政府信息公开条例》第十四条、第三十六条第（三）项规定，本机关对该信息不予公开。"},
    {"code": "BK4", "name": "法律、行政法规禁止公开", "category": "不予公开", "law": "第十四条、第三十六条第三项",
     "desc": "属于法律或行政法规禁止公开的信息",
     "clause": "你申请公开的信息属于××法律（或××行政法规）禁止公开的信息。根据《中华人民共和国政府信息公开条例》第十四条、第三十六条第（三）项规定，本机关对该信息不予公开。"},
    {"code": "BK5", "name": "内部事务信息", "category": "不予公开", "law": "第十六条第一款、第三十六条第三项",
     "desc": "人事管理、后勤管理、内部工作流程等内部事务信息",
     "clause": "你申请公开的信息属于行政机关的内部事务信息（人事管理、后勤管理、内部工作流程等），根据《中华人民共和国政府信息公开条例》第十六条第一款、第三十六条第（三）项规定，本机关对该信息可以不予公开。"},
    {"code": "BK6", "name": "过程性信息", "category": "不予公开", "law": "第十六条第二款、第三十六条第三项",
     "desc": "履职过程中形成的讨论记录、过程稿、磋商信函、请示报告、课题研究等",
     "clause": "你申请公开的信息属于行政机关在履行行政管理职能过程中形成的过程性信息（讨论记录、过程稿、磋商信函、请示报告、课题研究等）。根据《中华人民共和国政府信息公开条例》第十六条第二款、第三十六条第（三）项规定，本机关对该信息可以不予公开。（法律、法规、规章规定上述信息应当公开的，从其规定）"},
    {"code": "BK7", "name": "行政执法案卷", "category": "不予公开", "law": "第十六条第二款、第三十六条第三项",
     "desc": "行政执法案卷信息",
     "clause": "你申请公开的信息属于行政执法案卷信息。根据《中华人民共和国政府信息公开条例》第十六条第二款、第三十六条第（三）项规定，本机关对该信息可以不予公开。（法律、法规、规章规定上述信息应当公开的，从其规定）"},
    {"code": "BK8", "name": "涉及第三方信息", "category": "不予公开", "law": "第十五条、第三十二条、第三十六条第三项",
     "desc": "会损害第三方权益，经征求意见第三方不同意公开且理由合理，不公开不损害公共利益",
     "clause": "你申请公开的信息会对第三方合法权益造成损害。经征求第三方意见，第三方不同意公开，且本机关认为其不同意公开的理由合理，且不公开不会对公共利益造成重大影响。根据《中华人民共和国政府信息公开条例》第十五条、第三十二条、第三十六条第（三）项规定，本机关对该信息不予公开。"},
    {"code": "BK9", "name": "单行法律另有规定/其他法定查询途径", "category": "不予公开", "law": "第三十六条第七项",
     "desc": "工商、不动产登记、户籍等有单行法律法规特别规定获取途径的信息",
     "clause": "你申请的信息属于工商信息（不动产登记资料信息；有关法律、行政法规对信息的获取有特别规定的信息；户籍信息查询）。根据《中华人民共和国政府信息公开条例》第三十六条第（七）项规定，本机关不予公开。建议你按照××法律（行政法规）的规定办理。"},
    {"code": "BK10", "name": "档案信息", "category": "不予公开",
     "law": "《中华人民共和国政府信息公开条例》、《中华人民共和国档案法》及《中华人民共和国档案法实施条例》",
     "desc": "已移交档案馆（局），适用档案管理法律法规",
     "clause": "你所申请的信息已移交××档案局。根据《中华人民共和国政府信息公开条例》、《中华人民共和国档案法》及《中华人民共和国档案法实施条例》等有关规定，建议你向××档案局（档案馆）查询，电话：×××。"},
]

# ============ 三、可以公开情形（4）——对应「答复函（可以公开）」 ============
# open_type：对应公开类交付形式，供文书/前端联动
GONGKAI_QINGXING = [
    {"code": "GK1", "name": "已主动公开", "category": "可以公开", "open_type": "已主动公开", "law": "第三十六条第一项",
     "desc": "申请的信息已主动公开，可自行获取",
     "clause": "你（单位）申请公开的政府信息已主动公开。根据《中华人民共和国政府信息公开条例》第三十六条第（一）项规定，你可通过××（此处填写获取该信息的具体方式），获取该信息。"},
    {"code": "GK2", "name": "予以公开", "category": "可以公开", "open_type": "予以公开", "law": "第三十六条第二项",
     "desc": "属于可以公开范围、未主动公开，随函提供",
     "clause": "你（单位）申请公开的政府信息属于可以公开范围，根据《中华人民共和国政府信息公开条例》第三十六条第（二）项的规定，本机关将该政府信息随本答复函一并寄送给你，请查收。"},
    {"code": "GK3", "name": "可以查阅", "category": "可以公开", "open_type": "可以查阅", "law": "第四十条",
     "active": False,
     "desc": "可公开但因载体安全或成本过高，安排现场查阅、抄录",
     "clause": "你（单位）申请公开的政府信息属于可以公开范围，但因××（危及政府信息载体安全或者公开成本过高等），根据《中华人民共和国政府信息公开条例》第四十条的规定，你可至××机关现场查阅、抄录。地址：×××，电话：×××。"},
    {"code": "GK4", "name": "部分公开", "category": "可以公开", "open_type": "部分公开", "law": "第三十七条",
     "desc": "含不应公开内容但能区分处理，公开可公开部分",
     "clause": "经审查，你（单位）申请公开的政府信息含有不应当公开或者不属于政府信息的内容，该内容涉及（如国家秘密、商业秘密、个人隐私），因能够作区分处理，根据《中华人民共和国政府信息公开条例》第三十七条规定，本机关将区分处理后的部分政府信息随本答复函一并寄送给你（单位），请查收。"},
]

# ============ 四、无法提供情形（4）——对应「答复函（无法提供）」 ============
WUFA_QINGXING = [
    {"code": "WF1", "name": "申请的信息不存在", "category": "无法提供", "law": "第三十六条第四项",
     "desc": "经检索本机关不存在所申请的信息",
     "clause": "经检索，本机关不存在你所申请的上述信息。根据《中华人民共和国政府信息公开条例》第三十六条第（四）项规定告知你无法提供。"},
    {"code": "WF2", "name": "不属于本机关公开", "category": "无法提供", "law": "第三十六条第五项",
     "desc": "申请信息不属于本机关负责公开",
     "clause": "经审查，你申请的信息不属于本机关负责公开（说明理由）。根据《中华人民共和国政府信息公开条例》第三十六条第（五）项规定，本机关无法公开。并告知你向××机关申请公开（对能够确定负责公开该政府信息的行政机关的，告知申请人该行政机关的名称、联系方式）。"},
    {"code": "WF3", "name": "需加工、分析的信息", "category": "无法提供", "law": "第三十八条",
     "desc": "需要对现有政府信息进行加工、分析",
     "clause": "经审查，你申请的信息需要本机关对现有政府信息进行加工、分析。根据《中华人民共和国政府信息公开条例》第三十八条规定，本机关不予提供。"},
    {"code": "WF4", "name": "补正后申请内容仍不明确", "category": "无法提供", "law": "",
     "desc": "经通知补正后申请内容仍不明确",
     "clause": "由于申请内容不明确，本机关于×年×月×日通知你补正，你于×年×月×日提交了补正材料。经审查，补正后仍不明确，本机关无法提供。"},
]

# 四类情形合集 + 全局按 code 查表（letter/documents/advise 通用；code 全局唯一）
ALL_QINGXING = BUSHOULI_QINGXING + BUKAI_QINGXING + GONGKAI_QINGXING + WUFA_QINGXING
QINGXING_BY_CODE = {q["code"]: q for q in ALL_QINGXING}

# 官方模板中的固定条款。这里保存经核验《条例》数据集的稳定条款 ID，
# 供检索区置顶展示和文书生成校验使用，不再依赖语义召回是否碰巧命中。
TEMPLATE_CLAUSE_IDS = {
    "BS1": ("REG-39-P1",),
    "BS2": ("REG-36-6",),
    "BS3": ("REG-39-P2",),
    "BS4": ("REG-2-P1",),
    "BS5": ("REG-2-P1",),
    "BS6": ("REG-35-P1",),
    "BK1": ("REG-14-P1", "REG-36-3"),
    "BK2": ("REG-15-P1", "REG-36-3"),
    "BK3": ("REG-14-P1", "REG-36-3"),
    "BK4": ("REG-14-P1", "REG-36-3"),
    "BK5": ("REG-16-P1", "REG-36-3"),
    "BK6": ("REG-16-P2", "REG-36-3"),
    "BK7": ("REG-16-P2", "REG-36-3"),
    "BK8": ("REG-15-P1", "REG-32-P1", "REG-36-3"),
    "BK9": ("REG-36-7",),
    # 档案信息情形在模板中引用法规名称而非具体条款，见 TEMPLATE_NAMED_CITATIONS。
    "BK10": (),
    "GK1": ("REG-36-1",),
    "GK2": ("REG-36-2",),
    "GK3": ("REG-40-P1",),
    "GK4": ("REG-37-P1",),
    "WF1": ("REG-36-4",),
    "WF2": ("REG-36-5",),
    "WF3": ("REG-38-P1",),
    # 模板的“补正后仍不明确”答复段未引用具体条款，不能擅自补入第三十条。
    "WF4": (),
}

TEMPLATE_NAMED_CITATIONS = {
    "BK10": (
        "中华人民共和国政府信息公开条例",
        "中华人民共和国档案法",
        "中华人民共和国档案法实施条例",
    ),
}

# AI 具体情形推导不能只看情形名称或条号。这里把官方模板隐含的成立要件、
# 法定例外和必须核实的事实显式化，并与本地条例全文的稳定条款 ID 绑定。
TEMPLATE_REASONING_CLAUSE_IDS = {
    **TEMPLATE_CLAUSE_IDS,
    "BK1": ("REG-14-P1", "REG-36-3", "REG-37-P1"),
    "BK2": ("REG-15-P1", "REG-32-P1", "REG-36-3", "REG-37-P1"),
    "BK3": ("REG-14-P1", "REG-36-3", "REG-37-P1"),
    "BK4": ("REG-14-P1", "REG-36-3", "REG-37-P1"),
    "BK5": ("REG-16-P1", "REG-36-3", "REG-37-P1"),
    "BK6": ("REG-16-P2", "REG-36-3", "REG-37-P1"),
    "BK7": ("REG-16-P2", "REG-36-3", "REG-37-P1"),
    "BK8": ("REG-15-P1", "REG-32-P1", "REG-36-3", "REG-37-P1"),
    "WF3": ("REG-38-P1", "REG-37-P1"),
    "WF4": ("REG-30-P1",),
}

TEMPLATE_REASONING_RULES = {
    "BK1": {
        "elements": ("所申请信息已被依法确定为国家秘密，且定密状态仍然有效",),
        "exclusions": ("仅因信息敏感、内部使用或公开网站未检索到，不能认定为国家秘密", "能够区分处理的，应先评估部分公开"),
        "required_actions": ("核验定密依据、密级、保密期限及当前定密状态",),
        "evidence_required": True,
    },
    "BK2": {
        "elements": ("信息涉及商业秘密或个人隐私", "公开会对具体第三方合法权益造成实际损害"),
        "exclusions": ("第三方同意公开的，应予公开", "不公开会对公共利益造成重大影响的，应予公开", "能够区分处理的，应先评估部分公开"),
        "required_actions": ("识别受影响第三方、具体权益和损害路径", "评估第三方意见、公共利益和区分处理可能性"),
        "evidence_required": True,
    },
    "BK3": {
        "elements": ("存在具体事实说明公开可能危及国家安全、公共安全、经济安全或社会稳定",),
        "exclusions": ("抽象风险、管理不便或一般负面影响不足以成立", "能够区分处理的，应先评估部分公开"),
        "required_actions": ("说明风险对象、发生路径和依据", "涉及社会稳定的，核验是否已作评估"),
        "evidence_required": True,
    },
    "BK4": {
        "elements": ("存在明确、现行有效的法律或行政法规条款禁止公开该类信息",),
        "exclusions": ("仅有规章以下文件、内部规定或笼统保密要求，不能替代具体禁止公开依据", "能够区分处理的，应先评估部分公开"),
        "required_actions": ("核验禁止公开的法律或行政法规名称、具体条款及适用关系",),
        "evidence_required": True,
    },
    "BK5": {
        "elements": ("信息属于行政机关人事管理、后勤管理、内部工作流程等内部事务",),
        "exclusions": ("仅在机关内部保存不等于内部事务信息", "本情形属于可以不予公开的裁量事项，不是当然不公开"),
        "required_actions": ("核实信息用途、形成环节及是否属于纯内部事务", "评估裁量理由和区分处理可能性"),
        "evidence_required": False,
    },
    "BK6": {
        "elements": ("信息形成于行政管理职能履行过程中", "内容属于讨论记录、过程稿、磋商信函、请示报告等过程性材料"),
        "exclusions": ("已形成的最终决定或结果性材料不能仅因曾在过程中形成而认定", "法律、法规、规章规定应当公开的，从其规定"),
        "required_actions": ("核实材料形成阶段、是否已经定稿及是否存在特别公开规定",),
        "evidence_required": False,
    },
    "BK7": {
        "elements": ("信息属于具体行政执法事项的案卷材料",),
        "exclusions": ("法律、法规、规章规定应当公开的，从其规定", "本情形属于可以不予公开的裁量事项，不是当然不公开"),
        "required_actions": ("核实案卷属性、执法阶段及特别公开规定",),
        "evidence_required": False,
    },
    "BK8": {
        "elements": ("公开会损害第三方合法权益", "已书面征求第三方意见", "第三方不同意公开且理由合理", "不公开不会对公共利益造成重大影响"),
        "exclusions": ("未完成征求意见或公共利益权衡时，不得直接认定本情形", "第三方同意或公共利益重大时应依法公开", "能够区分处理的，应先评估部分公开"),
        "required_actions": ("核验征求意见过程、第三方答复及理由", "记录公共利益权衡和区分处理结论"),
        "evidence_required": True,
    },
    "BK9": {
        "elements": ("信息属于工商、不动产登记资料等具有特别获取规定的类别", "存在具体法律或行政法规规定的获取途径"),
        "exclusions": ("不能仅因其他机关可能掌握或存在一般查询渠道就适用",),
        "required_actions": ("核验特别法名称、具体条款、办理机关和获取方式",),
        "evidence_required": True,
    },
    "BK10": {
        "elements": ("所申请信息已经依法移交档案馆（局）保存",),
        "exclusions": ("仅达到归档年限、计划移交或机关内部归档，不能证明已经移交",),
        "required_actions": ("核验实际移交记录、当前保管机构及查询联系方式",),
        "evidence_required": True,
    },
    "WF1": {
        "elements": ("本机关已按合理范围和方法完成实际检索", "检索结果确认不存在所申请政府信息"),
        "exclusions": ("公开网站、资料库或 AI 检索未命中，不等于本机关不存在该信息",),
        "required_actions": ("核验实际检索部门、范围、方法、关键词和检索结果",),
        "evidence_required": True,
    },
    "WF2": {
        "elements": ("依据机关职责以及制作、获取或保存事实，所申请信息不属于本机关负责公开",),
        "exclusions": ("不得只凭常识或检索未命中推测不属于本机关",),
        "required_actions": ("核验本机关职责和信息制作、获取、保存主体", "能够确定负责机关的，补充其名称和联系方式"),
        "evidence_required": True,
    },
    "WF3": {
        "elements": ("申请要求超出现有政府信息，必须新增汇总、统计、计算、分析或判断才能形成答复",),
        "exclusions": ("已有信息的简单检索、复制、格式转换或依法区分处理，不当然属于加工分析",),
        "required_actions": ("核实是否已有可直接提供的信息，以及完成申请是否必须产生新的分析结果",),
        "evidence_required": False,
    },
    "WF4": {
        "elements": ("原申请内容不明确且已依法一次性通知补正", "申请人已经提交补正材料", "补正后仍无法确定所需具体政府信息"),
        "exclusions": ("未通知补正、申请人尚在补正期限内或仅因检索未命中，均不能适用",),
        "required_actions": ("核验补正通知、送达日期、补正材料及仍不明确的具体原因",),
        "evidence_required": True,
    },
}

QINGXING_ALIASES = {
    "商业秘密": "BK2",
    "个人隐私": "BK2",
    "商业秘密、个人隐私": "BK2",
    "三安全一稳定": "BK3",
    "涉及“三安全一稳定”": "BK3",
    "法律法规禁止公开": "BK4",
    "内部事务": "BK5",
    "内部事务信息": "BK5",
    "过程性": "BK6",
    "过程性信息": "BK6",
    "行政执法案卷信息": "BK7",
    "第三方信息": "BK8",
    "涉及第三方合法权益": "BK8",
    "特别查询途径": "BK9",
    "档案馆保管": "BK10",
    "信息不存在": "WF1",
    "申请的信息不存在": "WF1",
    "本机关不存在": "WF1",
    "不属于本机关公开": "WF2",
    "非本机关制作或保存": "WF2",
    "需加工、分析": "WF3",
    "需加工、分析的信息": "WF3",
    "补正后仍不明确": "WF4",
    "补正后申请内容仍不明确": "WF4",
}

for _qingxing in ALL_QINGXING:
    _qingxing["clause_ids"] = list(TEMPLATE_CLAUSE_IDS[_qingxing["code"]])
    _qingxing["reasoning_clause_ids"] = list(
        TEMPLATE_REASONING_CLAUSE_IDS[_qingxing["code"]]
    )
    _qingxing["reasoning"] = TEMPLATE_REASONING_RULES.get(_qingxing["code"], {})

# 类别 → 情形列表（研判提示词按所选类别枚举、前端下拉分组用）
QINGXING_BY_CATEGORY = {
    "不予受理": BUSHOULI_QINGXING,
    "不予公开": BUKAI_QINGXING,
    "可以公开": GONGKAI_QINGXING,
    "无法提供": WUFA_QINGXING,
}


# ---------------- 文书类型枚举（业务流程图最终结果） ----------------
# code = documents.build 用的 doc_type 键；label 展示名；law 主要法条；category 归类；
# open_type 仅公开类需要填；needs_qingxing 是否需要选『情形』
DOC_TYPES = [
    {"code": "不予受理告知书", "label": "不作为政府信息公开申请处理告知书", "law": "第三十九条",
     "category": "不予受理", "open_type": "", "needs_qingxing": True},
    {"code": "补正通知", "label": "补正通知书", "law": "第三十条",
     "category": "程序性", "open_type": "", "needs_qingxing": False},
    {"code": "无法提供答复函", "label": "答复函（无法提供）", "law": "第三十六条第四、五项/第三十八条",
     "category": "无法提供", "open_type": "", "needs_qingxing": True},
    {"code": "协助查询函", "label": "协助查询告知函", "law": "第三十六条第四项",
     "category": "无法提供", "open_type": "", "needs_qingxing": False},
    {"code": "非公开类答复函", "label": "答复函（不予公开）", "law": "第十四条至第十六条",
     "category": "不予公开", "open_type": "", "needs_qingxing": True},
    {"code": "公开类答复函", "label": "答复函（已主动公开）", "law": "第三十六条第一项",
     "category": "可以公开", "open_type": "已主动公开", "needs_qingxing": False},
    {"code": "公开类答复函", "label": "答复函（予以公开）", "law": "第三十六条第二项",
     "category": "可以公开", "open_type": "予以公开", "needs_qingxing": False},
    {"code": "可以查阅答复函", "label": "答复函（安排查阅）", "law": "第四十条",
     "category": "可以公开", "open_type": "可以查阅", "needs_qingxing": False,
     "active": False},
    {"code": "部分公开答复函", "label": "答复函（部分公开）", "law": "第三十七条",
     "category": "可以公开", "open_type": "部分公开", "needs_qingxing": True},
    {"code": "第三方征求意见", "label": "征求第三方意见函", "law": "第三十二条",
     "category": "过程性", "open_type": "", "needs_qingxing": False},
    {"code": "延期答复通知", "label": "延期答复告知书", "law": "第三十三条",
     "category": "程序性", "open_type": "", "needs_qingxing": False},
]

# 合法集合（校验 LLM 输出用；同 code 不同 open_type 视为合法组合）
VALID_DOC_TYPES = {d["code"] for d in DOC_TYPES if d.get("active", True)}
VALID_OPEN_TYPES = {"", "已主动公开", "予以公开", "部分公开"}
VALID_QINGXING = {
    q["code"] for q in ALL_QINGXING if q.get("active", True)
}


# ---------------- 收件受理判类 ----------------
INTAKE_CLASSES = ["依申请公开件", "咨询", "信访/投诉举报"]


# ---------------- 供 advise/前端 用的辅助 ----------------
def qingxing_options(category: str = ""):
    """情形选项（研判确认/手动改判下拉）。给定 category 只返回该类，否则返回全部。
    每项含 code/name/law/category，供前端分组展示。"""
    src = QINGXING_BY_CATEGORY.get(category, ALL_QINGXING) if category else ALL_QINGXING
    src = [q for q in src if q.get("active", True)]
    return [{"code": q["code"], "name": q["name"], "law": q["law"],
             "category": q["category"]} for q in src]


def qingxing_enum_text(category: str, exclude_codes=()) -> str:
    """把某类情形枚举成给 LLM 选择的文本（code｜name｜law｜desc）。"""
    excluded = set(exclude_codes or ())
    lines = []
    for q in QINGXING_BY_CATEGORY.get(category, []):
        if not q.get("active", True) or q["code"] in excluded:
            continue
        reasoning = q.get("reasoning") or {}
        elements = "；".join(reasoning.get("elements") or ())
        exclusions = "；".join(reasoning.get("exclusions") or ())
        law = "模板固定依据（成文阶段注入）" if q["code"] == "BK10" else q["law"]
        detail = f"  - {q['code']}｜{q['name']}｜{law}｜{q['desc']}"
        if elements:
            detail += f"｜成立要件：{elements}"
        if exclusions:
            detail += f"｜排除/例外：{exclusions}"
        lines.append(detail)
    return "\n".join(lines)


def doc_type_options():
    """给前端文书类型下拉用的列表（含 open_type 组合）。"""
    return [{"code": d["code"], "label": d["label"], "law": d["law"],
             "category": d["category"], "open_type": d["open_type"],
             "needs_qingxing": d["needs_qingxing"]} for d in DOC_TYPES
            if d.get("active", True)]


def doc_label(doc_type: str, open_type: str = "") -> str:
    """由 doc_type(+open_type) 反查展示标签；找不到返回 doc_type 原值。"""
    for d in DOC_TYPES:
        if d["code"] == doc_type and (not open_type or d["open_type"] == open_type):
            return d["label"]
    for d in DOC_TYPES:
        if d["code"] == doc_type:
            return d["label"]
    return doc_type


def _verdict_document(code: str) -> tuple[str, str]:
    if code in {"GK1", "GK2"}:
        return "公开类答复函", QINGXING_BY_CODE[code]["open_type"]
    if code == "GK3":
        return "可以查阅答复函", "可以查阅"
    if code == "GK4":
        return "部分公开答复函", "部分公开"
    if code.startswith("BK"):
        return "非公开类答复函", ""
    if code.startswith("WF"):
        return "无法提供答复函", ""
    if code.startswith("BS"):
        return "不予受理告知书", ""
    return "", ""


def verdict_options(
    include_intake: bool = False,
    include_inactive: bool = False,
) -> list[dict]:
    """返回官方模板情形；默认只暴露当前启用的研判选项。"""
    options = []
    for qingxing in ALL_QINGXING:
        code = qingxing["code"]
        if not include_intake and code.startswith("BS"):
            continue
        if not include_inactive and not qingxing.get("active", True):
            continue
        doc_type, open_type = _verdict_document(code)
        prefix = {
            "可以公开": "可以公开",
            "不予公开": "不予公开",
            "无法提供": "无法提供",
            "不予受理": "不予受理",
        }[qingxing["category"]]
        options.append({
            "code": code,
            "name": qingxing["name"],
            "doc_type": doc_type,
            "open_type": open_type,
            "label": f"{prefix} · {qingxing['name']}",
            "category": qingxing["category"],
            "law": qingxing["law"],
            "clause": qingxing["clause"],
            "clause_ids": list(TEMPLATE_CLAUSE_IDS[code]),
            "reasoning_clause_ids": list(TEMPLATE_REASONING_CLAUSE_IDS[code]),
            "reasoning": dict(TEMPLATE_REASONING_RULES.get(code, {})),
        })
    return options


def verdict_option(code: str) -> dict | None:
    """按官方模板情形代码返回完整答复选项；不暴露不予受理情形。"""
    return next(
        (
            option for option in verdict_options(include_inactive=True)
            if option["code"] == str(code or "").strip()
        ),
        None,
    )


def _compact_law(value: str) -> str:
    import re

    law = re.sub(r"\s+", "", str(value or ""))
    law = law.replace("（", "(").replace("）", ")")
    law = re.sub(r"条第\(([一二三四五六七八九十]+)\)项", r"条\1项", law)
    law = re.sub(r"条第([一二三四五六七八九十]+)项", r"条\1项", law)
    return law.replace("(", "").replace(")", "")


def resolve_qingxing_code(
    doc_type: str,
    open_type: str = "",
    code: str = "",
    reason: str = "",
    law: str = "",
) -> str:
    """将新旧结论字段收敛成单一官方模板情形代码。"""
    doc_type = str(doc_type or "").strip()
    open_type = str(open_type or "").strip()
    code = str(code or "").strip()
    reason = str(reason or "").strip()

    if code in QINGXING_BY_CODE:
        expected = _verdict_document(code)
        if expected[0] == doc_type and (not expected[1] or expected[1] == open_type):
            return code
        return ""

    inferred = QINGXING_ALIASES.get(reason)
    if not inferred:
        inferred = next(
            (item["code"] for item in ALL_QINGXING if item["name"] == reason),
            "",
        )
    if inferred:
        expected = _verdict_document(inferred)
        if expected[0] == doc_type and (not expected[1] or expected[1] == open_type):
            return inferred

    candidates = [
        item for item in ALL_QINGXING
        if _verdict_document(item["code"])[0] == doc_type
        and (not _verdict_document(item["code"])[1]
             or _verdict_document(item["code"])[1] == open_type)
    ]
    compact_law = _compact_law(law)
    if compact_law:
        matches = [
            item for item in candidates
            if compact_law in _compact_law(item["law"])
            or _compact_law(item["law"]) in compact_law
        ]
        if len(matches) == 1:
            return matches[0]["code"]
    return candidates[0]["code"] if len(candidates) == 1 else ""


def template_verdict(
    doc_type: str,
    open_type: str = "",
    code: str = "",
    reason: str = "",
    law: str = "",
) -> dict | None:
    resolved = resolve_qingxing_code(doc_type, open_type, code, reason, law)
    if not resolved:
        return None
    qingxing = QINGXING_BY_CODE[resolved]
    expected_doc, expected_open = _verdict_document(resolved)
    return {
        "code": resolved,
        "name": qingxing["name"],
        "category": qingxing["category"],
        "desc": qingxing["desc"],
        "label": next(
            option["label"] for option in verdict_options(
                include_intake=True, include_inactive=True
            )
            if option["code"] == resolved
        ),
        "doc_type": expected_doc,
        "open_type": expected_open,
        "law": qingxing["law"],
        "clause": qingxing["clause"],
        "clause_ids": list(TEMPLATE_CLAUSE_IDS[resolved]),
        "reasoning_clause_ids": list(TEMPLATE_REASONING_CLAUSE_IDS[resolved]),
        "reasoning": dict(TEMPLATE_REASONING_RULES.get(resolved, {})),
    }


def template_reasoning_laws(conn, code: str) -> list[dict]:
    """读取某模板情形推导所需的条例原文，顺序与配置一致。"""
    clause_ids = TEMPLATE_REASONING_CLAUSE_IDS.get(code, ())
    if not clause_ids:
        return []
    placeholders = ",".join("?" for _ in clause_ids)
    rows = conn.execute(
        f"SELECT * FROM regulation_clauses WHERE clause_id IN ({placeholders})",
        clause_ids,
    ).fetchall()
    rows_by_id = {row["clause_id"]: dict(row) for row in rows}
    from . import regulations

    return [
        {
            "clause_id": clause_id,
            "label": (
                f"{row['regulation_name']} {regulations.clause_label(row)}"
            ),
            "text": row["text"],
        }
        for clause_id in clause_ids
        if (row := rows_by_id.get(clause_id))
    ]


PUBLIC_DELIVERY_TEMPLATE_CODES = ("GK1", "GK2")
SELECTABLE_CONDITION_CATEGORIES = {"不予公开", "无法提供"}


def _template_condition_options(verdict: dict) -> list[tuple[dict, int]]:
    """Return all selectable conditions beside a selected final-reply type."""
    selected_code = verdict.get("code") or ""
    qingxing = QINGXING_BY_CODE.get(selected_code) or {}
    category = qingxing.get("category") or ""
    if category in SELECTABLE_CONDITION_CATEGORIES:
        codes = [
            item["code"] for item in QINGXING_BY_CATEGORY.get(category, [])
            if item.get("active", True)
        ]
    elif selected_code in PUBLIC_DELIVERY_TEMPLATE_CODES:
        codes = list(PUBLIC_DELIVERY_TEMPLATE_CODES)
    else:
        codes = [selected_code]

    numbered = {
        item["code"]: index
        for index, item in enumerate(QINGXING_BY_CATEGORY.get(category, []), 1)
    }
    ordered_codes = [selected_code, *(code for code in codes if code != selected_code)]
    options = []
    for code in ordered_codes:
        doc_type, open_type = _verdict_document(code)
        option = verdict if code == selected_code else template_verdict(
            doc_type, open_type, code=code
        )
        if option:
            options.append((option, numbered.get(code, 1)))
    return options


def template_law_hits(conn, verdict: dict | None) -> list[dict]:
    """把官方模板情形及其固定依据转为置顶、可选择的检索项。

    不予公开、无法提供会展示该主类型下的全部模板情形；一个情形涉及多条
    法规时逐条展示。当前情形的全部法规默认采纳，其余情形作为备选。
    """
    if not verdict:
        return []
    selected_code = verdict.get("code") or ""
    verdicts = _template_condition_options(verdict)
    clause_ids = [
        clause_id
        for option, _ in verdicts
        for clause_id in (option.get("clause_ids") or [])
    ]
    rows_by_id = {}
    if clause_ids:
        placeholders = ",".join("?" for _ in clause_ids)
        rows_by_id = {
            row["clause_id"]: dict(row)
            for row in conn.execute(
                f"SELECT * FROM regulation_clauses WHERE clause_id IN ({placeholders})",
                clause_ids,
            ).fetchall()
        }
    hits = []
    for option, condition_no in verdicts:
        is_selected = option["code"] == selected_code
        option_clause_ids = list(option.get("clause_ids") or [])
        rows = [
            rows_by_id[clause_id]
            for clause_id in option_clause_ids
            if clause_id in rows_by_id
        ]
        citations = list(TEMPLATE_NAMED_CITATIONS.get(option["code"], ()))
        condition_label = f"情形{condition_no}：{option['name']}"
        bases = []
        if rows:
            from . import regulations

            for row in rows:
                clause_id = row["clause_id"]
                clause_label = regulations.clause_label(row)
                bases.append({
                    "law_title": f"{row['regulation_name']} {clause_label}",
                    "detail": f"{clause_label}：{row['text']}",
                    "from": "条例全文",
                    "clause_id": clause_id,
                    "template_key": f"condition:{option['code']}:clause:{clause_id}",
                })
        for citation_index, citation in enumerate(citations, 1):
            bases.append({
                "law_title": citation,
                "detail": f"法规依据：《{citation}》",
                "from": "法规依据",
                "clause_id": None,
                "template_key": (
                    f"condition:{option['code']}:citation:{citation_index}"
                ),
            })
        for basis in bases:
            law_title = basis["law_title"]
            title = (
                f"{law_title}｜{condition_label}"
                if option.get("category") in SELECTABLE_CONDITION_CATEGORIES
                else law_title
            )
            clause_id = basis["clause_id"]
            hits.append({
                "t": title,
                "law_title": law_title,
                "d": basis["detail"],
                "src": "法律法规库",
                "from": basis["from"],
                "rel": 100,
                "clause_id": clause_id,
                "clause_ids": [clause_id] if clause_id else [],
                "template_key": basis["template_key"],
                "template_condition_code": option["code"],
                "template_condition_name": option["name"],
                "template_condition_label": condition_label,
                "template_condition_no": condition_no,
                "template_doc_type": option["doc_type"],
                "template_open_type": option["open_type"],
                "template_selectable": option.get("category") in SELECTABLE_CONDITION_CATEGORIES,
                "template_required": is_selected,
                "template_option": not is_selected,
                "default_adopted": is_selected,
            })
    return hits


def pin_template_laws(conn, hits: list[dict], verdict: dict | None) -> tuple[list[dict], list[str]]:
    """替换旧模板依据、保留其余检索内容，并返回初次默认采纳的稳定 key。"""
    required = template_law_hits(conn, verdict)
    required_clause_ids = {
        clause_id
        for item in required
        for clause_id in (item.get("clause_ids") or [])
    }
    retained = [
        item for item in (hits or [])
        if not item.get("template_required")
        and not item.get("template_option")
        and not (item.get("clause_id") and item.get("clause_id") in required_clause_ids)
    ]
    merged = required + retained
    adopted = [
        f"{item['src']}|{item['t']}"
        for item in required if item.get("default_adopted")
    ]
    return merged, adopted
