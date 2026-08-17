"""生产环境基础数据初始化。

这里只维护系统运行必需且来源明确的数据：初始管理员、角色权限、系统开关、
政府门户公开信息源和本县权威地名词典。除初始管理员所属县府办外，业务办件、
共享资料、模型配置、普通账号和业务机构必须由真实业务、同步任务或管理员创建，
禁止在运行时写入演示数据。
"""
import json
import os


_ROOT_ORG_NAME = "泰顺县人民政府"
_ADMIN_ORG_NAME = "泰顺县人民政府办公室（县府办）"
_ADMIN_ORG_SOURCE_NAME = "泰顺县人民政府办公室（县数据局）"
_ADMIN_ORG_MIGRATION_KEY = "admin_default_org_v1"
_ADMIN_INITIAL_PASSWORD = os.getenv("YSGK_ADMIN_INITIAL_PASSWORD", "admin")


def _ensure_admin_org(conn, root_id: int, *, canonicalize: bool):
    office = conn.execute(
        """SELECT id,name FROM orgs
           WHERE source_name=?
           ORDER BY CASE WHEN source='crawl' THEN 0 ELSE 1 END,id LIMIT 1""",
        (_ADMIN_ORG_SOURCE_NAME,),
    ).fetchone()
    if not office:
        office = conn.execute(
            "SELECT id,name FROM orgs WHERE name=? ORDER BY id LIMIT 1",
            (_ADMIN_ORG_NAME,),
        ).fetchone()
    if office:
        if canonicalize:
            conn.execute(
                """UPDATE orgs SET name=?,source_name=?,name_customized=1,
                     parent_id=COALESCE(parent_id,?),
                     type=COALESCE(NULLIF(type,''),'工作部门'),source='crawl'
                   WHERE id=?""",
                (
                    _ADMIN_ORG_NAME,
                    _ADMIN_ORG_SOURCE_NAME,
                    root_id,
                    office["id"],
                ),
            )
            return office["id"], _ADMIN_ORG_NAME
        return office["id"], office["name"]

    cursor = conn.execute(
        """INSERT INTO orgs(
             name,source_name,name_customized,parent_id,type,code,sort,source
           ) VALUES(?,?,1,?,'工作部门','',100,'crawl')""",
        (_ADMIN_ORG_NAME, _ADMIN_ORG_SOURCE_NAME, root_id),
    )
    return cursor.lastrowid, _ADMIN_ORG_NAME


def seed_admin_account(conn):
    """创建默认管理员，并一次性迁移仍绑定政府根节点的旧默认账号。"""
    from . import auth

    root = conn.execute(
        "SELECT id FROM orgs WHERE name=? ORDER BY id LIMIT 1", (_ROOT_ORG_NAME,)
    ).fetchone()
    if root:
        root_id = root["id"]
    else:
        cursor = conn.execute(
            """INSERT INTO orgs(
                 name,source_name,parent_id,type,code,sort,source
               ) VALUES(?,?,NULL,'政府','泰',0,'system')""",
            (_ROOT_ORG_NAME, _ROOT_ORG_NAME),
        )
        root_id = cursor.lastrowid

    migration_done = conn.execute(
        "SELECT 1 FROM meta WHERE key=?", (_ADMIN_ORG_MIGRATION_KEY,)
    ).fetchone()
    office_id, office_name = _ensure_admin_org(
        conn, root_id, canonicalize=not bool(migration_done)
    )
    account = conn.execute(
        """SELECT pwd_hash,pwd_salt,org,org_id
             FROM users WHERE username='admin'"""
    ).fetchone()
    if not account:
        password_hash, password_salt = auth.hash_password(_ADMIN_INITIAL_PASSWORD)
        conn.execute(
            """INSERT INTO users(
                 username,name,org,role,phone,status,org_id,title,pwd_hash,pwd_salt
               ) VALUES('admin','系统管理员',?,'系统管理员','','启用',?,'管理员',?,?)""",
            (office_name, office_id, password_hash, password_salt),
        )
    else:
        if not account["pwd_hash"] or not account["pwd_salt"]:
            password_hash, password_salt = auth.hash_password(_ADMIN_INITIAL_PASSWORD)
            conn.execute(
                "UPDATE users SET pwd_hash=?,pwd_salt=? WHERE username='admin'",
                (password_hash, password_salt),
            )
        if not migration_done and (
            account["org_id"] in (None, root_id)
            and (account["org"] or "").strip() in ("", _ROOT_ORG_NAME)
        ):
            conn.execute(
                "UPDATE users SET org=?,org_id=? WHERE username='admin'",
                (office_name, office_id),
            )
    conn.execute(
        """INSERT INTO meta(key,value) VALUES(?, '1')
           ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
        (_ADMIN_ORG_MIGRATION_KEY,),
    )
    conn.commit()


# 角色权限：perms 存 JSON {fn:{menuId:级别}, dp:{menuId:范围}}——每二级菜单配 功能/数据权限。
# 功能级别 无/查看/办理；数据范围 全部数据/本机关/仅本人/无。预留角色不可编辑。
_PERM_MENUS = {
    '收件工作台': ['intake', 'supplement', 'reject'],
    '办件工作台': ['list', 'risk', 'doc-risk'],
    '知识库管理': ['kb-share', 'kb-history', 'kb-web', 'kb-law'],
    '系统管理': ['sys-role', 'sys-flow', 'sys-risk', 'sys-model', 'sys-org', 'sys-wenhao', 'sys-acct'],
}
# 依申请公开办理的 tab 子权限点，数据范围沿用父 'list' 单键。
_LIST_SUBS = ['list.todo', 'list.suspend', 'list.done']


def _role_perms(group_levels):
    """按一级分组批量设权限。group_levels: {分组: (功能级别, 数据范围)}，缺省 ('无','无')。
    fn 里 'list' 展开为 tab 子点；dp 里 'list' 保持单键（各 tab 共享数据范围）。"""
    fn, dp = {}, {}
    for grp, ids in _PERM_MENUS.items():
        f, d = group_levels.get(grp, ('无', '无'))
        for mid in ids:
            if mid == 'list':
                for sub in _LIST_SUBS:
                    fn[sub] = f
                dp[mid] = d
            else:
                fn[mid] = f
                dp[mid] = d
    return {'fn': fn, 'dp': dp}


_ALL = {g: ('办理', '全部数据') for g in _PERM_MENUS}
# name, descr, scope(冗余保留), perms(dict), reserved, sort
_ROLES_RAW = [
    ('系统管理员', '系统配置、知识库、账号与权限管理', '全部',
     _role_perms(_ALL), 0, 0),
    ('经办人员', '办件全流程：认领、AI辅助、文书生成与定稿', '本机关',
     _role_perms({'收件工作台': ('查看', '本机关'), '办件工作台': ('办理', '本机关'),
                  '知识库管理': ('查看', '本机关'), '系统管理': ('无', '无')}), 0, 1),
    ('综合岗位人员', '收件登记、拍照上传、识别校对', '本机关',
     _role_perms({'收件工作台': ('办理', '本机关'), '办件工作台': ('查看', '本机关'),
                  '知识库管理': ('查看', '本机关'), '系统管理': ('无', '无')}), 0, 2),
    ('负责人', '延期审批、高风险事项监督', '本机关',
     _role_perms({'办件工作台': ('查看', '本机关')}), 1, 3),
]
ROLES = [(n, d, s, json.dumps(p, ensure_ascii=False), r, so) for (n, d, s, p, r, so) in _ROLES_RAW]

# 系统开关初值；default_password 配置驱动初始密码（去代码写死）
# region_code 为历史配置兼容保留；新受理编号不再包含行政区划代码。
SETTINGS = [("manual_review", "1"), ("default_password", "Ts@123456"),
            ("region_code", "330329")]

# 公开信息源只在 URL 不存在时补齐，运行状态和管理员修改永不被启动流程覆盖。
_PUBLIC_INFO_WEBSITE_NAME = "泰顺县人民政府网"
_LEGACY_PUBLIC_INFO_SOURCE_NAMES = [
    ("法定主动公开内容", "https://www.ts.gov.cn/col/col1229886249/index.html"),
    ("财政预决算公开", "https://www.ts.gov.cn/col/col1229247579/index.html"),
    ("重大建设项目", "https://www.ts.gov.cn/col/col1229742911/index.html"),
    ("征地补偿信息", "https://www.ts.gov.cn/col/col1229740454/index.html"),
    ("政策文件公开", "https://www.ts.gov.cn/col/col1229669638/index.html"),
    ("公告公示", "https://www.ts.gov.cn/col/col1229246208/index.html?number=A09"),
    ("其他业务公告公示", "https://www.ts.gov.cn/col/col1229246210/index.html?number=A0901"),
]
_LEGACY_PUBLIC_INFO_SOURCE_NAME_BY_URL = {
    url: legacy_name for legacy_name, url in _LEGACY_PUBLIC_INFO_SOURCE_NAMES
}
PUBLIC_INFO_SOURCES = [
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229886249/index.html", "主动公开"),
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229247579/index.html", "财政"),
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229742911/index.html", "工程"),
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229740454/index.html", "征地"),
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229669638/index.html", "政策"),
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229246208/index.html?number=A09", "公告"),
    (_PUBLIC_INFO_WEBSITE_NAME, "泰顺县人民政府办公室", "县府办", "https://www.ts.gov.cn/col/col1229246210/index.html?number=A0901", "公告"),
]


def public_info_website_name(name: str, url: str) -> str:
    """Present untouched built-in labels as the website name without changing custom names."""
    current = (name or "").strip()
    legacy_name = _LEGACY_PUBLIC_INFO_SOURCE_NAME_BY_URL.get((url or "").strip())
    if legacy_name and current == legacy_name:
        return _PUBLIC_INFO_WEBSITE_NAME
    return current


def seed_public_info_sources(conn):
    """幂等补齐内置政府门户栏目；只按 URL 增补，不覆盖用户维护字段。"""
    conn.executemany(
        "INSERT INTO public_info_sources"
        "(name,org,alias,url,category) VALUES(?,?,?,?,?) "
        "ON CONFLICT(url) DO NOTHING",
        PUBLIC_INFO_SOURCES,
    )
    if not conn.execute(
        "SELECT 1 FROM meta WHERE key='public_info_source_website_name_v1'"
    ).fetchone():
        conn.executemany(
            "UPDATE public_info_sources SET name=?,navigation_path='',"
            "updated_at=datetime('now','localtime') WHERE url=? AND name=?",
            [
                (_PUBLIC_INFO_WEBSITE_NAME, url, legacy_name)
                for legacy_name, url in _LEGACY_PUBLIC_INFO_SOURCE_NAMES
            ],
        )
        conn.execute(
            "INSERT INTO meta(key,value) VALUES('public_info_source_website_name_v1','1') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
    conn.commit()


def seed_settings(conn):
    """初始化通用系统设置和角色权限；模型与文号均由管理员维护。"""
    if conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0:
        conn.executemany("INSERT INTO settings(key,value) VALUES(?,?)", SETTINGS)
    # region_code 幂等补：保留旧部署配置兼容（存在则不覆盖）。
    conn.execute(
        "INSERT INTO settings(key,value) VALUES('region_code','330329') "
        "ON CONFLICT(key) DO NOTHING"
    )
    if conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO roles(name,descr,scope,perms,reserved,sort) VALUES(?,?,?,?,?,?)", ROLES)
    # 兼容历史角色名，且不覆盖管理员已经维护的权限。
    old_lead = conn.execute("SELECT id FROM roles WHERE name='负责人（预留）'").fetchone()
    new_lead = conn.execute("SELECT id FROM roles WHERE name='负责人'").fetchone()
    if old_lead and not new_lead:
        conn.execute("UPDATE roles SET name='负责人', descr='延期审批、高风险事项监督', scope='本机关' "
                     "WHERE id=?", (old_lead["id"],))
    conn.execute("UPDATE users SET role='负责人' WHERE role='负责人（预留）'")
    for row in conn.execute("SELECT id,perms FROM roles WHERE perms IS NOT NULL"):
        try:
            perms = json.loads(row["perms"])
        except (TypeError, json.JSONDecodeError):
            continue
        fn = perms.get("fn")
        dp = perms.get("dp")
        changed = False
        if isinstance(fn, dict) and "kb-history" not in fn:
            fn["kb-history"] = fn.get("kb-share", "无")
            changed = True
        if isinstance(dp, dict) and "kb-history" not in dp:
            dp["kb-history"] = dp.get("kb-share", "无")
            changed = True
        if isinstance(fn, dict) and fn.pop("list.review", None) is not None:
            changed = True
        if changed:
            conn.execute(
                "UPDATE roles SET perms=? WHERE id=?",
                (json.dumps(perms, ensure_ascii=False), row["id"]),
            )
    conn.commit()


def seed_place_names(conn):
    """灌入本县地名词典（乡镇/行政村/社区），供 OCR 后处理纠错。表非空则跳过（幂等）。
    村/社区来自 data/ts_placenames.json（泰顺县政府《山洪灾害网格责任人名单》解析，权威）；
    乡镇取自 orgs 现有节点，去「泰顺县」「人民政府」得规范名（如 三魁镇）。"""
    if conn.execute("SELECT COUNT(*) FROM place_names").fetchone()[0] > 0:
        return 0
    from pathlib import Path
    jf = Path(__file__).resolve().parent / "data" / "ts_placenames.json"
    n = 0
    towns = set()
    if jf.exists():
        data = json.loads(jf.read_text(encoding="utf-8"))
        src = data.get("source", "泰顺县政府名单")
        for village, town in (data.get("villages") or {}).items():
            level = "社区" if village.endswith("社区") else "村"
            conn.execute(
                "INSERT INTO place_names(name,town,level,source) VALUES(?,?,?,?) "
                "ON CONFLICT(name) DO NOTHING",
                (village, town, level, src))
            n += 1
            if town:
                towns.add(town)
    # 乡镇规范名：直接取自村名的 town 去重（不依赖 orgs——各库 orgs 乡镇覆盖不一），保证全县乡镇齐全
    for town in sorted(towns):
        conn.execute(
            "INSERT INTO place_names(name,town,level,source) VALUES(?,?,?,?) "
            "ON CONFLICT(name) DO NOTHING",
            (town, town, "乡镇", "泰顺县政府名单"))
        n += 1
    conn.commit()
    print(f"[seed] 本县地名词典入库：{conn.execute('SELECT COUNT(*) FROM place_names').fetchone()[0]} 条")
    return n


def reseed_role_perms_once(conn):
    """一次性把**种子内置角色**的权限重置为种子权威值（验权限以种子为准）。
    修复历史脏数据：早期库曾把经办类角色数据范围灌成『全部数据』，导致乡镇经办人越权
    看到县级机构录入的件（G0b 数据范围隔离失效）。种子已是『本机关』，据此纠正。
    guard 元标记仅执行一次，不覆盖后续 UI 合理自定义；用户新增的非种子角色一概不动。"""
    if conn.execute("SELECT 1 FROM meta WHERE key='role_perms_reseed_v1'").fetchone():
        return
    n = 0
    for (name, descr, scope, perms_json, reserved, sort) in ROLES:
        row = conn.execute("SELECT perms FROM roles WHERE name=?", (name,)).fetchone()
        if row and (row["perms"] or "") != perms_json:
            conn.execute("UPDATE roles SET perms=? WHERE name=?", (perms_json, name))
            n += 1
    conn.execute(
        "INSERT INTO meta(key,value) VALUES('role_perms_reseed_v1','1') "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    )
    conn.commit()
    if n:
        print(f"[seed] 重置内置角色权限为种子权威值(修数据范围越权): {n} 个")
    return n


def backfill_intake_verdict(conn):
    """回填收件判定结果：存量『待人工判定(biz_type_pending=1)且未存判定类型』的收件件，
    用规则判类补全 biz_type 并按把握度重置 pending（把握达标即采纳、去掉『待人工判定』）。
    幂等：只动 biz_type 空的行；不碰经办人已确认的分流件（route≠受理者跳过）。"""
    from . import advise
    rows = conn.execute(
        "SELECT id, content, purpose, applicant FROM cases "
        "WHERE biz_type_pending=1 AND (biz_type IS NULL OR biz_type='') "
        "AND (route IS NULL OR route='受理')").fetchall()
    n = 0
    for r in rows:
        try:
            v = advise.classify_intake(
                {"content": r["content"] or "", "purpose": r["purpose"] or "",
                 "applicant": r["applicant"] or ""}, fast=True)
            bt, conf = v.get("topLabel", ""), int(v.get("confidence", 0))
        except Exception:
            continue
        if not bt:
            continue
        pending = 0 if conf >= 70 else 1
        conn.execute("UPDATE cases SET biz_type=?, biz_type_pending=? WHERE id=?", (bt, pending, r["id"]))
        n += 1
    if n:
        conn.commit()
        print(f"[seed] 回填收件判定结果：{n} 件")
    return n
