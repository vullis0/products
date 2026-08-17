"""Relational data facade with SQLite and PostgreSQL runtime adapters."""
import sqlite3
import os
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from . import pre_letters
from .portal_urls import absolute_portal_url

_DB_BACKEND = (os.getenv("YSGK_DB_BACKEND", "sqlite").strip().lower() or "sqlite")
if _DB_BACKEND not in {"sqlite", "postgres"}:
    raise RuntimeError("YSGK_DB_BACKEND 必须是 sqlite 或 postgres")
if _DB_BACKEND == "postgres":
    from . import postgres_db as _postgres_adapter
    IntegrityError = _postgres_adapter.IntegrityError
else:
    _postgres_adapter = None
    IntegrityError = sqlite3.IntegrityError

DB_PATH = Path(os.environ.get("YSGK_DB_PATH") or
               (Path(__file__).resolve().parent.parent / "data" / "app.db"))

# 向量/切片独立库：law_chunks / kb_chunks / chunk_vectors 上万条会把主库撑到数百 MB，
# 拖慢每个连接的首查（大文件首次触盘 ~0.6s）→ 所有无关 CRUD 变慢。故拆到独立 vectors.db，
# 主库仅存业务表（~1.4MB），CRUD 秒回；RAG/知识库路径按需 ATTACH 为 schema `vec`。
VEC_DB_PATH = Path(os.environ.get("YSGK_VEC_DB_PATH") or (DB_PATH.parent / "vectors.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id            TEXT PRIMARY KEY,      -- 申请件编号
  applicant     TEXT NOT NULL,
  applicant_type TEXT,                 -- 个人 / 单位
  idcard        TEXT,
  phone         TEXT,
  purpose       TEXT,                  -- 用途描述
  application_statement TEXT NOT NULL DEFAULT '', -- 完整申请陈述（含请求区域内的背景和引导）
  supplemental_purpose TEXT NOT NULL DEFAULT '',  -- 陈述之外另填的用途，答复函仅补充此部分
  context_json  TEXT NOT NULL DEFAULT '{}', -- 用途等字段提取的案件上下文实体
  reply_way     TEXT,                  -- 指定答复方式
  get_way       TEXT,                  -- 申请获取方式
  channel       TEXT,                  -- 申请渠道
  content       TEXT,                  -- 申请内容
  handler       TEXT,                  -- 经办人
  recv_date     TEXT,                  -- 收到日期
  due_date      TEXT,                  -- 截止时间
  due_left      INTEGER,               -- 剩余工作日(null=已办结/不计)；正式版按工作日历实时算
  status        TEXT DEFAULT '待认领', -- 待认领/办理中/待答复/已办结
  doc           TEXT,                  -- 已出文书类型
  open_type     TEXT,                  -- 已主动公开 / 予以公开
  ai_state      TEXT,                  -- ''/pending/running/done/error
  ai_done       INTEGER DEFAULT 0,
  ai_error      TEXT NOT NULL DEFAULT '',
  ai_run_no     INTEGER NOT NULL DEFAULT 0,
  ai_org_id     INTEGER,               -- 本次 AI 研判的账号机构快照（orgs.id）
  ai_material_owner TEXT,              -- '*'=县级全库；其他值=本次研判可检索的上传账号
  ai_started_at TEXT,
  ai_finished_at TEXT,
  attach        TEXT DEFAULT '[]',     -- JSON 随函附件
  keywords      TEXT DEFAULT '[]',     -- JSON AI 提取的检索标签
  work_unit     TEXT,                  -- 工作单位（图片抽取）
  id_type       TEXT,                  -- 证件类型（身份证等，图片抽取）
  email         TEXT,                  -- 电子邮箱（电子送达用）
  postcode      TEXT,                  -- 邮政编码（纸质送达用）
  address       TEXT,                  -- 通信地址（纸质送达用）
  apply_date    TEXT,                  -- 申请日期（图片抽取）
  advise_result TEXT,                  -- JSON AI检索研判结论(持久化,刷新后可复看)
  orig_file     TEXT,                  -- 用户上传的申请原件文件（相对 data/ 路径），供“查看申请原件”返回真件
  biz_type      TEXT,                  -- 受理业务类型：依申请公开件/咨询/信访投诉举报（AI研判+人工确认）
  biz_type_pending INTEGER DEFAULT 0,  -- 1=AI研判但登记员经验不足未准确判定，待经办人复判
  composite     INTEGER DEFAULT 0,     -- 1=复合件（一件多项，逐项区分处理），明细在 case_items
  route         TEXT DEFAULT '受理',   -- 分流：受理/不予受理/疑似补正
  confirmed_type TEXT,                 -- 复合件人工确认的综合结论文案
  divert_reason TEXT,                  -- 分流原因：疑似补正事项/疑似不予受理情形（补正、不予受理列表展示）
  review_state  TEXT DEFAULT '',        -- 历史复核状态，迁移时保留审计信息
  org_id        INTEGER,               -- 受理机构 id（orgs.id）：数据范围隔离(本机关)依据；收件按登记人机构写入
  workflow_version INTEGER NOT NULL DEFAULT 1,
  workflow_migration_state TEXT NOT NULL DEFAULT '',
  created_at    TEXT DEFAULT (datetime('now','localtime')),
  updated_at    TEXT DEFAULT (datetime('now','localtime'))
);

-- 办件分项：复合件（一件多项）的逐条申请明细，逐项区分处理后合成一封复合答复函。
CREATE TABLE IF NOT EXISTS case_items (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id       TEXT NOT NULL,           -- 所属办件
  no            INTEGER,                 -- 项序号 1..N（对应中文书签 诉求一/二…）
  text          TEXT,                    -- 该项申请内容原文
  keywords      TEXT DEFAULT '[]',       -- JSON 该项关键词
  type          TEXT,                    -- 该项答复类型：公开类答复函/非公开类答复函/无法提供答复函
  open_type     TEXT,                    -- 公开类交付形式：已主动公开/予以公开/可以查阅
  qingxing_code TEXT DEFAULT '',         -- 官方模板具体情形：GK1/BK2/WF1 等
  reason        TEXT,                    -- 非公开/无法提供的法定情形：个人隐私/过程性信息/内部事务信息/非本机关制作或保存…
  law           TEXT,                    -- 引用法条：第十五条/第十六条第二款/第三十六条第（四）项
  source        TEXT,                    -- 依据来源库标注
  adopted       TEXT DEFAULT '[]',       -- JSON 已采纳依据 key（src|title）
  hits          TEXT DEFAULT '[]',       -- JSON AI 检索命中依据 [{src,t,rel,d,from,url?}]
  attach        TEXT DEFAULT '[]',       -- JSON 该项随函附件
  confirmed     INTEGER DEFAULT 0,       -- 该项是否已人工复核
  pre_letter    TEXT,                    -- 前置文书类型：thirdparty(征求第三方意见函)/assist(协助查询函)
  pre_letter_ok INTEGER,                 -- 前置文书人工判定：null待判/1需出/0不涉及
  pre_letter_sent INTEGER DEFAULT 0,     -- 前置函已发出待回执
  pre_letter_reply TEXT,                 -- JSON 外部回执 {result,date,file}
  defer         INTEGER DEFAULT 0,       -- 该项是否延期
  defer_reason  TEXT,
  retrieval_state TEXT DEFAULT '',        -- 收件后台先行检索状态：''/pending/searching/done/error
  advise_result TEXT,                     -- JSON AI 研判建议摘要（先行检索落库，打开即见）
  text_resolved TEXT,                     -- 指代消解后的内部研判文本；人工核对始终展示 text 原文
  reply_explanation TEXT DEFAULT '',       -- 经办人确认的该项答复事实与处理说明
  reply_segments TEXT DEFAULT '[]'         -- JSON 同一申请事项内的多个答复分段
);

-- v2 统一事项结构。id 是跨版本稳定 UUID，(id, version) 保存不可覆盖历史。
CREATE TABLE IF NOT EXISTS request_groups (
  id                 TEXT NOT NULL,
  case_id            TEXT NOT NULL,
  source_document_id TEXT,
  source_label       TEXT NOT NULL,
  source_order       INTEGER NOT NULL CHECK(source_order > 0),
  raw_text           TEXT NOT NULL CHECK(length(trim(raw_text)) > 0),
  normalized_text    TEXT NOT NULL,
  page_no            INTEGER,
  span_start         INTEGER,
  span_end           INTEGER,
  extract_version    TEXT NOT NULL DEFAULT '',
  confirmed_by       TEXT,
  confirmed_at       TEXT,
  version            INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
  is_current         INTEGER NOT NULL DEFAULT 1 CHECK(is_current IN (0,1)),
  created_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  PRIMARY KEY(id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_request_groups_current_id
  ON request_groups(id) WHERE is_current=1;
CREATE UNIQUE INDEX IF NOT EXISTS idx_request_groups_current_order
  ON request_groups(case_id, source_order) WHERE is_current=1;
CREATE INDEX IF NOT EXISTS idx_request_groups_case_history
  ON request_groups(case_id, id, version);

CREATE TABLE IF NOT EXISTS request_items (
  id                 TEXT NOT NULL,
  case_id            TEXT NOT NULL,
  group_id           TEXT NOT NULL,
  item_order         INTEGER NOT NULL CHECK(item_order > 0),
  raw_quote          TEXT NOT NULL CHECK(length(trim(raw_quote)) > 0),
  normalized_request TEXT NOT NULL,
  requested_object   TEXT NOT NULL DEFAULT '',
  requested_form     TEXT NOT NULL DEFAULT '',
  time_range         TEXT NOT NULL DEFAULT '',
  agency_hint        TEXT NOT NULL DEFAULT '',
  location_hint      TEXT NOT NULL DEFAULT '',
  document_number    TEXT NOT NULL DEFAULT '',
  page_no            INTEGER,
  span_start         INTEGER,
  span_end           INTEGER,
  split_reason       TEXT NOT NULL DEFAULT '',
  split_confidence   REAL,
  ambiguity_json     TEXT NOT NULL DEFAULT '{}',
  context_refs_json  TEXT NOT NULL DEFAULT '[]',
  version            INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
  state              TEXT NOT NULL DEFAULT 'EXTRACTED',
  is_current         INTEGER NOT NULL DEFAULT 1 CHECK(is_current IN (0,1)),
  created_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  PRIMARY KEY(id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_request_items_current_id
  ON request_items(id) WHERE is_current=1;
CREATE UNIQUE INDEX IF NOT EXISTS idx_request_items_current_order
  ON request_items(group_id, item_order) WHERE is_current=1;
CREATE INDEX IF NOT EXISTS idx_request_items_case_history
  ON request_items(case_id, id, version);

CREATE TABLE IF NOT EXISTS workflow_invalidations (
  id             TEXT PRIMARY KEY,
  case_id        TEXT NOT NULL,
  item_id        TEXT,
  scope          TEXT NOT NULL,
  reason         TEXT NOT NULL,
  source_version INTEGER NOT NULL,
  actor          TEXT NOT NULL,
  created_at     TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_workflow_invalidations_case
  ON workflow_invalidations(case_id, created_at);

CREATE TABLE IF NOT EXISTS case_documents (
  id                  TEXT PRIMARY KEY,
  case_id             TEXT,
  role                TEXT NOT NULL CHECK(role IN (
                        'APPLICATION','SUPPLEMENT','INTERNAL_PROCESS',
                        'ASSIST_REQUEST','ASSIST_REPLY','THIRD_PARTY_REPLY',
                        'FINAL_REPLY','ATTACHMENT','UNKNOWN')),
  file_ref            TEXT NOT NULL,
  sha256              TEXT NOT NULL,
  page_start          INTEGER,
  page_end            INTEGER,
  ocr_text            TEXT NOT NULL DEFAULT '',
  ocr_layout_json     TEXT NOT NULL DEFAULT '{}',
  role_confidence     REAL,
  role_ambiguity_json TEXT NOT NULL DEFAULT '[]',
  created_at          TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  FOREIGN KEY(case_id) REFERENCES cases(id)
);
CREATE INDEX IF NOT EXISTS idx_case_documents_case_role
  ON case_documents(case_id, role);

CREATE TABLE IF NOT EXISTS structure_runs (
  id                     TEXT PRIMARY KEY,
  case_id                TEXT,
  input_hash             TEXT NOT NULL,
  prompt_version         TEXT NOT NULL,
  model                  TEXT NOT NULL,
  reasoning_effort       TEXT NOT NULL DEFAULT '',
  status                 TEXT NOT NULL CHECK(status IN (
                           'RUNNING','VALID_LOCAL','VALID','INVALID',
                           'MODEL_ERROR','REPAIRED')),
  response_json          TEXT NOT NULL DEFAULT '{}',
  validation_errors_json TEXT NOT NULL DEFAULT '[]',
  repair_of_id           TEXT,
  created_at             TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  FOREIGN KEY(case_id) REFERENCES cases(id),
  FOREIGN KEY(repair_of_id) REFERENCES structure_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_structure_runs_case_created
  ON structure_runs(case_id, created_at);
CREATE INDEX IF NOT EXISTS idx_structure_runs_cache
  ON structure_runs(input_hash, prompt_version, model, status);

CREATE TABLE IF NOT EXISTS search_queries (
  id         TEXT PRIMARY KEY,
  item_id    TEXT NOT NULL,
  query_json TEXT NOT NULL,
  version    INTEGER NOT NULL CHECK(version > 0),
  is_current INTEGER NOT NULL DEFAULT 1 CHECK(is_current IN (0,1)),
  updated_by TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_search_queries_current_item
  ON search_queries(item_id) WHERE is_current=1;
CREATE UNIQUE INDEX IF NOT EXISTS idx_search_queries_item_version
  ON search_queries(item_id, version);

CREATE TABLE IF NOT EXISTS search_runs (
  id              TEXT PRIMARY KEY,
  item_id         TEXT NOT NULL,
  query_id        TEXT NOT NULL,
  query_version   INTEGER NOT NULL,
  actor           TEXT NOT NULL,
  status          TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','ERROR')),
  result_count    INTEGER NOT NULL DEFAULT 0,
  retrieval_model TEXT NOT NULL,
  index_version   TEXT NOT NULL,
  error           TEXT NOT NULL DEFAULT '',
  created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  completed_at    TEXT,
  FOREIGN KEY(query_id) REFERENCES search_queries(id)
);
CREATE INDEX IF NOT EXISTS idx_search_runs_item_created
  ON search_runs(item_id, created_at);

CREATE TABLE IF NOT EXISTS evidence_snapshots (
  evidence_id        TEXT PRIMARY KEY,
  search_run_id      TEXT NOT NULL,
  item_id            TEXT NOT NULL,
  source_kind        TEXT NOT NULL,
  source_document_id TEXT NOT NULL,
  source_chunk_id    TEXT NOT NULL,
  title              TEXT NOT NULL,
  excerpt            TEXT NOT NULL,
  url                TEXT NOT NULL DEFAULT '',
  source_agency      TEXT NOT NULL DEFAULT '',
  published_at       TEXT NOT NULL DEFAULT '',
  crawled_at         TEXT NOT NULL DEFAULT '',
  content_hash       TEXT NOT NULL,
  query_text         TEXT NOT NULL,
  retrieval_score    REAL NOT NULL,
  retrieval_model    TEXT NOT NULL,
  index_version      TEXT NOT NULL,
  metadata_json      TEXT NOT NULL DEFAULT '{}',
  created_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  FOREIGN KEY(search_run_id) REFERENCES search_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_snapshots_run
  ON evidence_snapshots(search_run_id);
CREATE INDEX IF NOT EXISTS idx_evidence_snapshots_item
  ON evidence_snapshots(item_id, created_at);
CREATE TRIGGER IF NOT EXISTS trg_evidence_snapshots_no_update
BEFORE UPDATE ON evidence_snapshots
BEGIN
  SELECT RAISE(ABORT, 'evidence snapshots are immutable');
END;
CREATE TRIGGER IF NOT EXISTS trg_evidence_snapshots_no_delete
BEFORE DELETE ON evidence_snapshots
BEGIN
  SELECT RAISE(ABORT, 'evidence snapshots are immutable');
END;

CREATE TABLE IF NOT EXISTS item_evidence_adoptions (
  seq         INTEGER PRIMARY KEY AUTOINCREMENT,
  id          TEXT NOT NULL UNIQUE,
  item_id     TEXT NOT NULL,
  evidence_id TEXT NOT NULL,
  action      TEXT NOT NULL CHECK(action IN ('ADOPT','REMOVE')),
  actor       TEXT NOT NULL,
  created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  FOREIGN KEY(evidence_id) REFERENCES evidence_snapshots(evidence_id)
);
CREATE INDEX IF NOT EXISTS idx_item_evidence_adoptions_latest
  ON item_evidence_adoptions(item_id, evidence_id, seq);

CREATE TABLE IF NOT EXISTS documents (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id     TEXT,
  doc_type    TEXT,                    -- 公开类答复函 / 补正通知 ...
  open_type   TEXT,
  title       TEXT,
  body        TEXT,                    -- 定稿正文（HTML/纯文本）
  attach      TEXT DEFAULT '[]',
  adopted     TEXT DEFAULT '[]',       -- 采纳依据
  status      TEXT DEFAULT '草稿',     -- 草稿 / 定稿
  editor      TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}', -- 过程性函件的收件单位、关联诉求等稳定元数据
  created_at  TEXT DEFAULT (datetime('now','localtime')),
  updated_at  TEXT DEFAULT (datetime('now','localtime'))
);

-- v2 答复文书采用不可覆盖版本链；documents 继续只承载旧流程草稿和正式定稿导出。
CREATE TABLE IF NOT EXISTS document_versions (
  id                TEXT PRIMARY KEY,
  case_id           TEXT NOT NULL,
  parent_version_id TEXT,
  kind              TEXT NOT NULL CHECK(kind IN (
                      'MODEL_DRAFT','HUMAN_EDIT','FINAL')),
  doc_type          TEXT NOT NULL,
  open_type         TEXT NOT NULL DEFAULT '',
  title             TEXT NOT NULL,
  body_html         TEXT NOT NULL,
  attachments_json  TEXT NOT NULL DEFAULT '[]',
  adopted_json      TEXT NOT NULL DEFAULT '[]',
  metadata_json     TEXT NOT NULL DEFAULT '{}',
  editor            TEXT NOT NULL,
  version           INTEGER NOT NULL CHECK(version > 0),
  created_at        TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  UNIQUE(case_id, version),
  FOREIGN KEY(case_id) REFERENCES cases(id),
  FOREIGN KEY(parent_version_id) REFERENCES document_versions(id)
);
CREATE INDEX IF NOT EXISTS idx_document_versions_case_created
  ON document_versions(case_id, version DESC);

CREATE TABLE IF NOT EXISTS document_heads (
  case_id            TEXT PRIMARY KEY,
  current_version_id TEXT NOT NULL,
  updated_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  FOREIGN KEY(case_id) REFERENCES cases(id),
  FOREIGN KEY(current_version_id) REFERENCES document_versions(id)
);

CREATE TRIGGER IF NOT EXISTS trg_document_versions_no_update
BEFORE UPDATE ON document_versions
BEGIN
  SELECT RAISE(ABORT, 'document versions are immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_document_versions_no_delete
BEFORE DELETE ON document_versions
BEGIN
  SELECT RAISE(ABORT, 'document versions are immutable');
END;

CREATE TABLE IF NOT EXISTS users (
  username  TEXT PRIMARY KEY,
  name      TEXT,
  org       TEXT,
  role      TEXT,
  phone     TEXT,
  status    TEXT DEFAULT '启用',
  pwd_hash  TEXT,
  pwd_salt  TEXT,
  org_id    INTEGER,
  title     TEXT
);

CREATE TABLE IF NOT EXISTS kb_items (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  kind      TEXT,        -- share(资料共享) / web(公开网站) / law(法律法规)
  name      TEXT,
  meta      TEXT,        -- 部门/URL/文号 等
  category  TEXT,
  status    TEXT,
  url       TEXT,
  source_id INTEGER,
  published_at TEXT,
  crawled_at TEXT,
  content_hash TEXT,
  original_name TEXT,
  file_size INTEGER,
  uploaded_at TEXT,
  chunk_count INTEGER NOT NULL DEFAULT 0,
  vector_count INTEGER NOT NULL DEFAULT 0,
  uploaded_by TEXT,                    -- 共享资料上传账号；NULL 为历史未归属资料
  shared_project_id INTEGER,           -- 可空的共享资料项目归属
  tags TEXT NOT NULL DEFAULT '[]',     -- JSON 人工资料标签
  orig_file TEXT                       -- 原始上传文件相对数据根目录的路径
);
CREATE INDEX IF NOT EXISTS idx_kb_items_kind_content_hash
  ON kb_items(kind, content_hash);

CREATE TABLE IF NOT EXISTS shared_material_projects (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  name       TEXT NOT NULL,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  UNIQUE(created_by, name)
);

-- 历史件是完整归档包，不进入实时办件状态机，也不拆成互不关联的共享资料。
CREATE TABLE IF NOT EXISTS historical_cases (
  id                    TEXT PRIMARY KEY,
  original_case_no      TEXT NOT NULL DEFAULT '',
  applicant             TEXT NOT NULL DEFAULT '',
  received_date         TEXT NOT NULL DEFAULT '',
  request_content       TEXT NOT NULL DEFAULT '',
  reply_no              TEXT NOT NULL DEFAULT '',
  reply_date            TEXT NOT NULL DEFAULT '',
  reply_result          TEXT NOT NULL DEFAULT '',
  status                TEXT NOT NULL DEFAULT 'DRAFT'
                        CHECK(status IN ('DRAFT','ARCHIVED')),
  recognition_status    TEXT NOT NULL DEFAULT 'NOT_STARTED'
                        CHECK(recognition_status IN (
                          'NOT_STARTED','RUNNING','COMPLETED','FAILED'
                        )),
  recognition_error     TEXT NOT NULL DEFAULT '',
  recognition_json      TEXT NOT NULL DEFAULT '{}',
  confirmed_fields_json TEXT NOT NULL DEFAULT '[]',
  org_id                INTEGER,
  created_by            TEXT NOT NULL,
  created_at            TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  updated_at            TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  archived_at           TEXT
);
CREATE INDEX IF NOT EXISTS idx_historical_cases_scope
  ON historical_cases(org_id,created_by,updated_at);

CREATE TABLE IF NOT EXISTS historical_case_documents (
  id                 TEXT PRIMARY KEY,
  historical_case_id TEXT NOT NULL,
  role               TEXT NOT NULL CHECK(role IN (
                       'APPLICATION','FINAL_REPLY','ATTACHMENT'
                     )),
  sequence_no        INTEGER NOT NULL DEFAULT 1 CHECK(sequence_no > 0),
  file_ref           TEXT NOT NULL,
  original_name      TEXT NOT NULL,
  content_type       TEXT NOT NULL DEFAULT '',
  file_size          INTEGER NOT NULL DEFAULT 0,
  sha256             TEXT NOT NULL,
  page_count         INTEGER,
  extracted_text     TEXT NOT NULL DEFAULT '',
  extraction_status  TEXT NOT NULL DEFAULT 'COMPLETED'
                     CHECK(extraction_status IN ('COMPLETED','FAILED')),
  extraction_error   TEXT NOT NULL DEFAULT '',
  created_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  FOREIGN KEY(historical_case_id) REFERENCES historical_cases(id)
);
CREATE INDEX IF NOT EXISTS idx_historical_case_documents_case
  ON historical_case_documents(historical_case_id,role,sequence_no);
CREATE UNIQUE INDEX IF NOT EXISTS idx_historical_case_primary_role
  ON historical_case_documents(historical_case_id,role)
  WHERE role IN ('APPLICATION','FINAL_REPLY');

-- 公开信息源：定义政府门户中纳入检索证据库的栏目入口。
CREATE TABLE IF NOT EXISTS public_info_sources (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  name            TEXT NOT NULL,
  navigation_path TEXT NOT NULL DEFAULT '',
  org             TEXT NOT NULL DEFAULT '',
  alias           TEXT NOT NULL DEFAULT '',
  url             TEXT NOT NULL UNIQUE,
  category        TEXT NOT NULL DEFAULT '',
  enabled         INTEGER NOT NULL DEFAULT 1,
  status          TEXT NOT NULL DEFAULT '待同步',
  last_started_at TEXT,
  last_synced_at  TEXT,
  last_success_at TEXT,
  last_error      TEXT NOT NULL DEFAULT '',
  last_new_count  INTEGER NOT NULL DEFAULT 0,
  last_updated_count INTEGER NOT NULL DEFAULT 0,
  check_status    TEXT NOT NULL DEFAULT '',
  check_error     TEXT NOT NULL DEFAULT '',
  last_checked_at TEXT,
  last_reconciled_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  updated_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 已发现页面是增量水位：URL 唯一，内容哈希用于判断是否需要重切片、重建向量。
CREATE TABLE IF NOT EXISTS public_info_documents (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id       INTEGER NOT NULL,
  url             TEXT NOT NULL UNIQUE,
  kb_id           INTEGER,
  navigation_path TEXT NOT NULL DEFAULT '',
  list_date       TEXT NOT NULL DEFAULT '',
  list_title      TEXT NOT NULL DEFAULT '',
  content_hash    TEXT NOT NULL DEFAULT '',
  active          INTEGER NOT NULL DEFAULT 1,
  sync_state      TEXT NOT NULL DEFAULT 'SYNCED',
  detected_at     TEXT,
  last_checked_at TEXT,
  sync_error      TEXT NOT NULL DEFAULT '',
  retry_at        TEXT,
  first_seen_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  last_seen_at    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  last_synced_at  TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_public_info_documents_source
  ON public_info_documents(source_id, last_seen_at);

-- 人工与定时同步共用同一任务表。部分唯一索引从数据库层拒绝重复运行。
CREATE TABLE IF NOT EXISTS public_info_sync_jobs (
  id              TEXT PRIMARY KEY,
  trigger_type    TEXT NOT NULL,
  actor           TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','ERROR')),
  source_total    INTEGER NOT NULL DEFAULT 0,
  source_done     INTEGER NOT NULL DEFAULT 0,
  discovered_count INTEGER NOT NULL DEFAULT 0,
  new_count       INTEGER NOT NULL DEFAULT 0,
  updated_count   INTEGER NOT NULL DEFAULT 0,
  unchanged_count INTEGER NOT NULL DEFAULT 0,
  failed_count    INTEGER NOT NULL DEFAULT 0,
  vector_count   INTEGER NOT NULL DEFAULT 0,
  current_source TEXT NOT NULL DEFAULT '',
  message         TEXT NOT NULL DEFAULT '',
  error           TEXT NOT NULL DEFAULT '',
  started_at      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  finished_at     TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_public_info_one_running
  ON public_info_sync_jobs(status) WHERE status='RUNNING';

-- 经核验的《中华人民共和国政府信息公开条例》条、款、项。
CREATE TABLE IF NOT EXISTS regulation_clauses (
  clause_id         TEXT PRIMARY KEY,
  regulation_name  TEXT NOT NULL,
  article_no        INTEGER NOT NULL,
  paragraph_no      INTEGER NOT NULL,
  item_no           INTEGER,
  text              TEXT NOT NULL,
  effective_version TEXT NOT NULL,
  source_hash       TEXT NOT NULL,
  status            TEXT NOT NULL CHECK(status IN ('ACTIVE','RETIRED'))
);

-- 结论只保存确定性前置事实、可用条例条款和文书类型；后续研判不得由 Prompt 自造映射。
CREATE TABLE IF NOT EXISTS decision_rules (
  outcome_code                TEXT PRIMARY KEY,
  required_facts_json         TEXT NOT NULL,
  clause_ids_json             TEXT NOT NULL,
  allowed_document_types_json TEXT NOT NULL,
  rule_version                TEXT NOT NULL,
  enabled                     INTEGER NOT NULL DEFAULT 1
);

-- 法规切片 law_chunks / 资料切片 kb_chunks / 切片向量 chunk_vectors 已迁至独立库 vectors.db
-- （见下方 VEC_SCHEMA），主库不再持有，避免上万条向量撑大主库拖慢所有 CRUD。

-- 审计留痕：一切操作可倒查
CREATE TABLE IF NOT EXISTS audit_log (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id   TEXT,
  actor     TEXT,
  action    TEXT,
  detail    TEXT,
  ts        TEXT DEFAULT (datetime('now','localtime'))
);

-- 判定过程记录：保存每次 AI 研判与经办人最终改判的对照，用于审计和准确率评估。
-- 这些记录不作为后续 AI 研判的提示词或证据来源。
-- stage: advise(AI初判) / correct(人工改判)；同一 (case_id,item_no) 可多条，按 ts 追溯全过程。
CREATE TABLE IF NOT EXISTS verdict_log (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id     TEXT,
  item_no     INTEGER,             -- 分项序号；单件为 NULL
  stage       TEXT,                -- 'advise' 机器初判 / 'correct' 人工终判
  actor       TEXT,                -- 操作人（AI 初判为 '泰小助'）
  content     TEXT,                -- 该项/该件申请内容原文（语料输入）
  doc_type    TEXT,                -- 文书类型
  open_type   TEXT,                -- 公开交付形式
  qingxing    TEXT,                -- JSON：命中情形 code 列表
  reason      TEXT,                -- 情形/理由文本
  law         TEXT,                -- 引用法条
  confidence  INTEGER,             -- AI 把握度（人工改判为 NULL）
  llm_live    INTEGER,             -- 1=走了真实 LLM，0=规则兜底
  changed     INTEGER DEFAULT 0,   -- correct 阶段：相对 AI 初判是否发生改判（1=被纠偏，金标准里最珍贵）
  ts          TEXT DEFAULT (datetime('now','localtime'))
);

-- 组织架构树：泰顺县人民政府 → 机关/科室 → 乡镇。code=机关代字，对齐申请件编号前缀。
CREATE TABLE IF NOT EXISTS orgs (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  name      TEXT,
  source_name TEXT,              -- 政府门户原始名称；人工修改 name 后仍用于后续同步匹配
  name_customized INTEGER NOT NULL DEFAULT 0,
  parent_id INTEGER,          -- 上级机构 id；顶级为 NULL
  type      TEXT,             -- 政府 / 机关 / 科室 / 乡镇
  code      TEXT,             -- 机关代字（泰 / 泰住建 …）
  sort      INTEGER DEFAULT 0,
  document_name TEXT,         -- 正式文书落款全称；为空时使用机构名称
  contact_department TEXT,    -- 政府信息公开联系科室
  review_org TEXT,            -- 行政复议机关（独立配置，不从组织树推断）
  litigation_court TEXT,      -- 行政诉讼管辖法院表述
  duty TEXT,
  short TEXT,
  phone TEXT,
  address TEXT,
  gaikuang_url TEXT,
  source TEXT
);

-- 登录会话：服务端 token，可强制下线、可审计。
CREATE TABLE IF NOT EXISTS sessions (
  token       TEXT PRIMARY KEY,
  username    TEXT,
  name        TEXT,
  role        TEXT,
  org         TEXT,
  created_at  TEXT DEFAULT (datetime('now','localtime')),
  expires_at  TEXT,
  ua          TEXT
);

-- 系统配置：键值对。
CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- 模型对接：私有化 LLM/OCR/向量模型配置。enabled=1 的模型驱动实时推理（互斥，仅一个启用）。
CREATE TABLE IF NOT EXISTS models (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT,
  base        TEXT,             -- 基座 / 版本
  use         TEXT,             -- 用途
  deploy      TEXT,             -- 部署方式：本地私有化 / 私有云 / API 接入
  addr        TEXT,             -- 接口地址 base_url
  model_id    TEXT,             -- 传给接口的 model 名
  api_key     TEXT,             -- API 密钥（内网私有化多为空）
  temperature TEXT DEFAULT '0.2',
  max_tokens  TEXT DEFAULT NULL,
  timeout     TEXT DEFAULT '60',
  enabled     INTEGER DEFAULT 0,
  sort        INTEGER DEFAULT 0
);

-- 角色：角色 + 功能/数据权限（perms 存 JSON）。userCount 查询时按 users.role 统计，不入库。
CREATE TABLE IF NOT EXISTS roles (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  name      TEXT,
  descr     TEXT,
  scope     TEXT,              -- 数据范围
  perms     TEXT,              -- JSON：勾选的功能权限点 + 数据权限
  reserved  INTEGER DEFAULT 0, -- 预留角色（待客户确认，不可编辑）
  sort      INTEGER DEFAULT 0
);

-- 风险规则：驱动 /api/risks 扫描。computed=0 关键词命中型(用 keywords)，=1 计算型(时限/文书要素等,逻辑内置)。
CREATE TABLE IF NOT EXISTS risk_rules (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  name         TEXT,
  rtype        TEXT,           -- 风险类型：舆情 / 法律
  trigger_desc TEXT,           -- 触发条件（展示用）
  keywords     TEXT,           -- 逗号分隔敏感词（computed=0 时用于命中）
  scope_field  TEXT,           -- 命中字段：content(正文) / applicant(申请人)，computed=0 时用
  level        TEXT,           -- 风险等级：高 / 中 / 低
  action       TEXT,           -- 处置方式
  computed     INTEGER DEFAULT 0,
  enabled      INTEGER DEFAULT 1,
  sort         INTEGER DEFAULT 0
);

-- 文号：文书自动编号基础数据。按机构维护文号前缀。
CREATE TABLE IF NOT EXISTS wenhao (
  id    INTEGER PRIMARY KEY AUTOINCREMENT,
  org_id INTEGER,                -- 绑定机构 orgs.id；名称/别名仅保留为展示快照和旧数据兼容
  no    TEXT,                  -- 文号前缀，如 泰依复〔2026〕
  org   TEXT,                  -- 机构名称
  alias TEXT                   -- 机构别名
);

-- 答复函流水号按文号前缀独立计数；办件首次生成答复函时领取且终身复用。
CREATE TABLE IF NOT EXISTS response_document_counters (
  scope_key TEXT PRIMARY KEY,
  last_no   INTEGER NOT NULL CHECK(last_no > 0)
);

CREATE TABLE IF NOT EXISTS response_document_numbers (
  case_id         TEXT PRIMARY KEY,
  scope_key       TEXT,
  sequence_no     INTEGER CHECK(sequence_no > 0),
  document_number TEXT,
  created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  UNIQUE(scope_key, sequence_no),
  FOREIGN KEY(case_id) REFERENCES cases(id)
);
CREATE INDEX IF NOT EXISTS idx_response_document_numbers_scope
  ON response_document_numbers(scope_key, sequence_no);

-- 本县地名/专名词典：OCR 后处理纠错的权威依据（乡镇/行政村/社区）。
-- 复杂字（如「戬州村」的戬）被 mobile 识别模型误判为形近字/漏识别时，据此确定性校正。
-- 数据可维护、可增补；种子来自 data/ts_placenames.json（泰顺县政府权威名单解析）。
CREATE TABLE IF NOT EXISTS place_names (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  name   TEXT UNIQUE,          -- 规范名，如 戬州村
  town   TEXT,                 -- 所属乡镇，如 三魁镇
  level  TEXT,                 -- 村 / 社区 / 乡镇
  source TEXT                  -- 数据来源
);
"""


# 向量/切片库 schema（独立 vectors.db；RAG/知识库路径 ATTACH 为 vec 后访问）。
# 表定义与旧主库一致，迁移时 INSERT ... SELECT 列序对齐。
VEC_SCHEMA = """
CREATE TABLE IF NOT EXISTS law_chunks (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  clause_id TEXT,
  law       TEXT,
  article   TEXT,
  article_no INTEGER,
  paragraph_no INTEGER,
  item_no   INTEGER,
  keywords  TEXT,
  text      TEXT
);
CREATE TABLE IF NOT EXISTS kb_chunks (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  kb_id     INTEGER,
  name      TEXT,
  kind      TEXT,
  seq       INTEGER,
  text      TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_kb_id ON kb_chunks(kb_id);
CREATE TABLE IF NOT EXISTS chunk_vectors (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  source    TEXT,
  ref_id    INTEGER,
  model     TEXT,
  vec       TEXT,
  UNIQUE(source, ref_id, model)
);
"""


def init_vectors_db():
    """创建/迁移独立向量库 vectors.db 的三张表（幂等）。"""
    if backend_name() == "postgres":
        return
    VEC_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(VEC_DB_PATH)
    c.executescript(VEC_SCHEMA)
    cols = {row[1] for row in c.execute("PRAGMA table_info(law_chunks)")}
    for col, ddl in (
        ("clause_id", "clause_id TEXT"),
        ("article_no", "article_no INTEGER"),
        ("paragraph_no", "paragraph_no INTEGER"),
        ("item_no", "item_no INTEGER"),
    ):
        if col not in cols:
            c.execute(f"ALTER TABLE law_chunks ADD COLUMN {ddl}")
    c.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_law_chunks_clause_id "
        "ON law_chunks(clause_id) WHERE clause_id IS NOT NULL"
    )
    c.commit()
    c.close()


def attach_vectors(conn):
    """把向量库 ATTACH 为 schema `vec`（幂等）。仅 RAG/知识库检索路径调用；
    热 CRUD 路径不 attach，连接只碰 ~1.4MB 主库，首查即秒回。
    ATTACH 后 law_chunks/kb_chunks/chunk_vectors 仅存在于 vec，未加限定名也会解析到 vec。"""
    if backend_name() == "postgres":
        return
    if not any(row[1] == "vec" for row in conn.execute("PRAGMA database_list")):
        conn.execute("ATTACH DATABASE ? AS vec", (str(VEC_DB_PATH),))


def _migrate_vectors_out(conn):
    """一次性迁移：老主库残留的向量三表 → vectors.db，随后 DROP + VACUUM 主库瘦身。
    幂等：目标非空/主库已无该表则跳过。"""
    if backend_name() == "postgres":
        return
    main_tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    legacy = [t for t in ("chunk_vectors", "kb_chunks", "law_chunks") if t in main_tables]
    if not legacy:
        return
    attach_vectors(conn)
    for t in legacy:
        src = conn.execute(f"SELECT COUNT(*) FROM main.{t}").fetchone()[0]
        tgt = conn.execute(f"SELECT COUNT(*) FROM vec.{t}").fetchone()[0]
        if src > 0 and tgt == 0:
            src_cols = {r[1] for r in conn.execute(f"PRAGMA main.table_info({t})")}
            dst_cols = [r[1] for r in conn.execute(f"PRAGMA vec.table_info({t})")]
            common = [col for col in dst_cols if col in src_cols]
            cols = ",".join(common)
            conn.execute(f"INSERT INTO vec.{t}({cols}) SELECT {cols} FROM main.{t}")
        conn.execute(f"DROP TABLE main.{t}")
    conn.commit()
    conn.execute("VACUUM")   # 收缩主库（VACUUM 只作用于 main）
    conn.commit()
    print(f"[db] 向量表已迁出主库并瘦身：{legacy}")


_POOL_CONNECTIONS: dict[int, "_PooledConnection"] = {}
_POOL_CONNECTIONS_LOCK = threading.RLock()


def _register_pooled_connection(conn: "_PooledConnection") -> None:
    with _POOL_CONNECTIONS_LOCK:
        _POOL_CONNECTIONS[id(conn)] = conn


def _forget_pooled_connection(conn: "_PooledConnection") -> None:
    with _POOL_CONNECTIONS_LOCK:
        _POOL_CONNECTIONS.pop(id(conn), None)


def _close_all_pooled_connections() -> None:
    with _POOL_CONNECTIONS_LOCK:
        connections = list(_POOL_CONNECTIONS.values())
    for conn in connections:
        try:
            conn._hard_close()
        except Exception:
            pass
    if _postgres_adapter is not None:
        _postgres_adapter.close_all()


class _PooledConnection(sqlite3.Connection):
    """线程内复用的连接：close() 改为「回滚+保活」，把连接留给同线程的下个请求复用。
    持久盘上每个新连接的首查要 0.6-1.0s(OS 页缓存跨连接不生效)，而同一连接第2查即 0.0000s——
    故复用热连接（整库进该连接的 page cache）后所有查询秒回。真正关闭用 _hard_close()。"""
    def close(self):
        try:
            self.rollback()   # 释放：清掉本请求可能遗留的未提交事务，连接不真关
        except Exception:
            pass

    def _hard_close(self):
        try:
            super().close()
        finally:
            _forget_pooled_connection(self)


_POOL = threading.local()   # 每线程一个热连接（uvicorn 同步端点跑在线程池，线程被复用）
_T = TypeVar("_T")


class DatabaseBusy(RuntimeError):
    """A bounded foreground write could not acquire SQLite's writer lock."""


def _busy_retry_delays() -> tuple[float, ...]:
    raw = os.getenv("YSGK_DB_WRITE_RETRY_DELAYS", "0.05,0.1,0.2,0.4,0.8")
    try:
        delays = tuple(max(0.0, float(value.strip())) for value in raw.split(","))
    except ValueError:
        delays = ()
    return delays or (0.05, 0.1, 0.2, 0.4, 0.8)


def _is_database_busy(exc: sqlite3.OperationalError) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or any(
        marker in str(exc).lower() for marker in ("database is locked", "database is busy")
    )


def write_with_retry(conn, operation: Callable[[], _T]) -> _T:
    """Run one idempotent write transaction with bounded busy-lock retries."""
    if backend_name() == "postgres":
        try:
            result = operation()
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
    delays = _busy_retry_delays()
    for attempt in range(len(delays) + 1):
        try:
            result = operation()
            conn.commit()
            return result
        except sqlite3.OperationalError as exc:
            conn.rollback()
            if not _is_database_busy(exc):
                raise
            if attempt == len(delays):
                raise DatabaseBusy("数据库繁忙，请稍后重试") from exc
            time.sleep(delays[attempt])
        except Exception:
            conn.rollback()
            raise
    raise AssertionError("unreachable")


def _configure(conn):
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA journal_mode=WAL;")       # 库级持久属性，设一次即可
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")      # 并发写等锁 5s，避免 database is locked
    conn.execute("PRAGMA cache_size=-4000;")       # 4MB page cache，足够常驻 ~1.4MB 主库
    return conn


def get_conn():
    """返回本线程的热连接（复用，避免每请求重开付慢盘冷首查代价）。
    获取时先 rollback 清掉上个请求的遗留事务（保证隔离）；连接坏了自动重建。"""
    if backend_name() == "postgres":
        return _postgres_adapter.get_conn()
    conn = getattr(_POOL, "conn", None)
    if conn is not None:
        try:
            conn.rollback()
            return conn
        except Exception:
            try:
                conn._hard_close()
            except Exception:
                pass
            _POOL.conn = None
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, factory=_PooledConnection)
    try:
        _configure(conn)
    except Exception:
        conn._hard_close()
        raise
    _register_pooled_connection(conn)
    _POOL.conn = conn
    return conn


def _raw_conn():
    """非池化的独立连接（init_db / 迁移 / VACUUM 用；真正 close 释放文件句柄）。"""
    if backend_name() == "postgres":
        return _postgres_adapter.raw_conn()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _configure(conn)
    return conn


def backend_name() -> str:
    """Return the configured relational database adapter name."""
    return _DB_BACKEND


def table_columns(conn, table: str) -> set[str]:
    """Return table column names without exposing backend catalog details."""
    if backend_name() == "postgres":
        return _postgres_adapter.table_columns(conn, table)
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def contains_sql(expression: str) -> str:
    """Return a backend-specific literal substring predicate with one placeholder."""
    if not all(char.isalnum() or char in "._" for char in expression):
        raise ValueError("substring expression must be a column reference")
    if backend_name() == "postgres":
        return f"strpos({expression}, ?) > 0"
    return f"instr({expression}, ?) > 0"


def verify_ready() -> None:
    """Fail startup when a non-owner runtime cannot read an initialized schema."""
    conn = get_conn()
    try:
        for table in ("meta", "historical_cases", "historical_case_documents"):
            try:
                conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            except Exception as exc:
                raise RuntimeError(
                    f"共享数据库缺少必需表或当前连接不可用：{table}"
                ) from exc
    finally:
        conn.close()


def row_to_case(r) -> dict:
    d = dict(r)
    d["attach"] = json.loads(d.get("attach") or "[]")
    d["keywords"] = json.loads(d.get("keywords") or "[]")
    d["case_context"] = json.loads(d.get("context_json") or "{}")
    d.pop("context_json", None)
    d["advise_result"] = json.loads(d["advise_result"]) if d.get("advise_result") else None
    d["ai_done"] = bool(d.get("ai_done"))
    return d


def row_to_case_summary(r) -> dict:
    d = dict(r)
    for key in ("ai_done", "biz_type_pending", "composite"):
        d[key] = bool(d.get(key))
    return d


def row_to_item(r) -> dict:
    """case_items 行 → dict，JSON 字段解码。"""
    d = dict(r)
    for k in ("keywords", "adopted", "hits", "attach", "reply_segments"):
        d[k] = json.loads(d.get(k) or "[]")
    # AI 研判建议（收件后台先行检索落库的摘要）：{doc,openType,qingxing,suggest,confidence,llm_live}
    d["advise_result"] = json.loads(d["advise_result"]) if d.get("advise_result") else None
    # 兼容旧研判结果：过程性文书曾只写入 type，未同步写 pre_letter。
    d["pre_letter"] = pre_letters.normalize(d.get("pre_letter"), d.get("type"))
    d["pre_letter_reply"] = json.loads(d["pre_letter_reply"]) if d.get("pre_letter_reply") else None
    if (
        d["pre_letter"] == "thirdparty"
        and not d.get("pre_letter_sent")
        and not d.get("pre_letter_reply")
    ):
        # 第三方意见函改为整件统一生成，旧版“涉及/不涉及”状态不再参与流程。
        d["pre_letter_ok"] = 1
    advice = d.get("advise_result") or {}
    legacy_auto_assist = (
        not (d.get("type") or "").strip()
        and d.get("pre_letter") == "assist"
        and d.get("pre_letter_ok") is None
        and not d.get("pre_letter_sent")
        and not d.get("pre_letter_reply")
        and advice.get("doc") == "协助查询函"
        and advice.get("assistApplied") is True
        and advice.get("assistSource") != "operator"
    )
    if legacy_auto_assist:
        # 旧版 AI 自动协助候选不再进入当前人工流程；重新检索后会由后端清理旧建议。
        d["pre_letter"] = None
        d["advise_result"] = None
    # 检索状态：''=未检索(老件兜底) / pending 排队 / searching 检索中 / done 已就绪 / error 失败
    d["retrieval_state"] = d.get("retrieval_state") or ""
    # 指代消解后的诉求文本（案涉项目→具体项目名）；空则前端回退原文 text
    d["text_resolved"] = d.get("text_resolved") or ""
    d["confirmed"] = bool(d.get("confirmed"))
    d["defer"] = bool(d.get("defer"))
    return d


def backfill_case_items(conn, case_id: str | None = None) -> int:
    """为旧单事项受理件补一条诉求，使单项和多项共用逐项办理流程。"""
    params: list = []
    scope = ""
    if case_id is not None:
        scope = "AND c.id=?"
        params.append(case_id)
    rows = conn.execute(
        "SELECT c.id,c.content,c.keywords,c.advise_result,c.ai_state "
        "FROM cases c WHERE COALESCE(c.route,'受理')='受理' "
        "AND TRIM(COALESCE(c.content,''))<>'' "
        "AND NOT EXISTS (SELECT 1 FROM case_items i WHERE i.case_id=c.id) "
        f"{scope} ORDER BY c.created_at,c.id",
        params,
    ).fetchall()
    for row in rows:
        try:
            advice = json.loads(row["advise_result"] or "{}")
        except (TypeError, json.JSONDecodeError):
            advice = {}
        if not isinstance(advice, dict):
            advice = {}
        hits = []
        for group in advice.get("groups") or []:
            if isinstance(group, dict):
                hits.extend(item for item in (group.get("items") or []) if isinstance(item, dict))
        hits.extend(item for item in (advice.get("hits") or []) if isinstance(item, dict))
        unique_hits = []
        seen_hits = set()
        for hit in hits:
            key = (hit.get("src"), hit.get("t"), hit.get("url"), hit.get("kb_id"))
            if key in seen_hits:
                continue
            seen_hits.add(key)
            unique_hits.append(hit)
        adopted = [
            value for value in (advice.get("defaultAdopted") or [])
            if isinstance(value, str) and value.strip()
        ]
        state = ""
        if (row["ai_state"] or "") == "done" and advice:
            state = "done"
        elif (row["ai_state"] or "") == "error":
            state = "error"
        conn.execute(
            """INSERT INTO case_items(
                 case_id,no,text,keywords,adopted,hits,retrieval_state,advise_result
               ) VALUES(?,1,?,?,?,?,?,?)""",
            (
                row["id"],
                row["content"],
                row["keywords"] or "[]",
                json.dumps(adopted, ensure_ascii=False),
                json.dumps(unique_hits, ensure_ascii=False),
                state,
                json.dumps(advice, ensure_ascii=False) if advice else None,
            ),
        )
    if rows:
        conn.commit()
    return len(rows)


def audit(conn, case_id, actor, action, detail=""):
    conn.execute(
        "INSERT INTO audit_log(case_id,actor,action,detail) VALUES(?,?,?,?)",
        (case_id, actor, action, detail),
    )
    conn.commit()


def log_verdict(conn, *, case_id, item_no=None, stage, actor="",
                content="", doc_type="", open_type="", qingxing=None,
                reason="", law="", confidence=None, llm_live=None, changed=0):
    """记录一次判定过程。stage='advise'(AI初判)/'correct'(人工终判)。
    容错：回流失败绝不阻断主流程（外层 try 包裹调用即可）。"""
    conn.execute(
        "INSERT INTO verdict_log(case_id,item_no,stage,actor,content,doc_type,open_type,"
        "qingxing,reason,law,confidence,llm_live,changed) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (case_id, item_no, stage, actor, content, doc_type, open_type,
         json.dumps(qingxing or [], ensure_ascii=False), reason, law,
         confidence, (1 if llm_live else 0) if llm_live is not None else None, 1 if changed else 0),
    )
    conn.commit()


def backfill_wenhao_org_ids(conn) -> int:
    """把旧文号文本绑定迁移到稳定的机构 ID；无法唯一识别的记录保留旧匹配。"""
    columns = table_columns(conn, "wenhao")
    if "org_id" not in columns:
        return 0
    updated = 0
    rows = conn.execute(
        "SELECT id,org,alias FROM wenhao WHERE org_id IS NULL"
    ).fetchall()
    for row in rows:
        org_name = (row["org"] or "").strip()
        alias = (row["alias"] or "").strip()
        match = None
        if org_name:
            match = conn.execute(
                """SELECT id FROM orgs WHERE trim(COALESCE(name,''))=?
                   ORDER BY CASE WHEN source='crawl' THEN 0 ELSE 1 END,id LIMIT 1""",
                (org_name,),
            ).fetchone()
        if not match and org_name:
            match = conn.execute(
                """SELECT id FROM orgs WHERE trim(COALESCE(source_name,''))=?
                   ORDER BY CASE WHEN source='crawl' THEN 0 ELSE 1 END,id LIMIT 1""",
                (org_name,),
            ).fetchone()
        if not match and org_name:
            match = conn.execute(
                """SELECT id FROM orgs WHERE trim(COALESCE(document_name,''))=?
                   ORDER BY CASE WHEN source='crawl' THEN 0 ELSE 1 END,id LIMIT 1""",
                (org_name,),
            ).fetchone()
        if not match and alias:
            match = conn.execute(
                """SELECT id FROM orgs WHERE trim(COALESCE(short,''))=?
                   ORDER BY CASE WHEN source='crawl' THEN 0 ELSE 1 END,id LIMIT 1""",
                (alias,),
            ).fetchone()
        if match:
            conn.execute(
                "UPDATE wenhao SET org_id=? WHERE id=?", (match["id"], row["id"])
            )
            updated += 1
    return updated


def migrate_public_info_sync_state(conn) -> None:
    """Add discovery state without ever queueing existing public documents."""
    source_columns = table_columns(conn, "public_info_sources")
    for column, ddl in (
        ("navigation_path", "navigation_path TEXT NOT NULL DEFAULT ''"),
        ("check_status", "check_status TEXT NOT NULL DEFAULT ''"),
        ("check_error", "check_error TEXT NOT NULL DEFAULT ''"),
        ("last_checked_at", "last_checked_at TEXT"),
        ("last_reconciled_at", "last_reconciled_at TEXT"),
    ):
        if column not in source_columns:
            conn.execute(f"ALTER TABLE public_info_sources ADD COLUMN {ddl}")
    conn.execute(
        "UPDATE public_info_sources SET "
        "last_checked_at=COALESCE(last_checked_at,last_success_at),"
        "last_reconciled_at=COALESCE(last_reconciled_at,last_success_at,datetime('now','localtime'))"
    )
    conn.execute(
        "UPDATE public_info_sources SET check_status='OK' "
        "WHERE TRIM(COALESCE(check_status,''))='' AND last_checked_at IS NOT NULL"
    )

    document_columns = table_columns(conn, "public_info_documents")
    for column, ddl in (
        ("list_title", "list_title TEXT NOT NULL DEFAULT ''"),
        ("sync_state", "sync_state TEXT NOT NULL DEFAULT 'SYNCED'"),
        ("detected_at", "detected_at TEXT"),
        ("last_checked_at", "last_checked_at TEXT"),
        ("sync_error", "sync_error TEXT NOT NULL DEFAULT ''"),
        ("retry_at", "retry_at TEXT"),
    ):
        if column not in document_columns:
            conn.execute(f"ALTER TABLE public_info_documents ADD COLUMN {ddl}")
    conn.execute(
        "UPDATE public_info_documents SET sync_state='SYNCED' "
        "WHERE sync_state IS NULL OR TRIM(sync_state)=''"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_public_info_documents_pending "
        "ON public_info_documents(sync_state,source_id)"
    )


def _normalize_org_source_urls(conn) -> int:
    rows = conn.execute(
        "SELECT id,gaikuang_url FROM orgs "
        "WHERE source='crawl' AND TRIM(COALESCE(gaikuang_url,''))!=''"
    ).fetchall()
    changed = 0
    for row in rows:
        normalized = absolute_portal_url(row["gaikuang_url"])
        if normalized == row["gaikuang_url"]:
            continue
        conn.execute(
            "UPDATE orgs SET gaikuang_url=? WHERE id=?", (normalized, row["id"])
        )
        changed += 1
    return changed


def init_db(force: bool = False):
    if backend_name() == "postgres":
        if force:
            raise RuntimeError("PostgreSQL 共享库禁止 force 重建；请使用显式迁移工具")
        conn = _raw_conn()
        _postgres_adapter.initialize_schema(conn, SCHEMA, VEC_SCHEMA)
    else:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        if force:
            _close_all_pooled_connections()
            _POOL.conn = None
        if force and DB_PATH.exists():
            DB_PATH.unlink()
        conn = _raw_conn()   # 独立连接：init/迁移/VACUUM 需真正 close 释放文件句柄，不进池
        conn.executescript(SCHEMA)
        # 向量/切片独立库：先建 vectors.db，再把老主库残留的向量三表迁出并瘦身主库（幂等）。
        if force and VEC_DB_PATH.exists():
            VEC_DB_PATH.unlink()
        init_vectors_db()
        _migrate_vectors_out(conn)
        attach_vectors(conn)   # 后续 seed 写 law_chunks / 建索引落到 vec
    # 幂等迁移：老库（CREATE TABLE IF NOT EXISTS 不会补列）补齐新增列
    _cols = table_columns(conn, "cases")
    for _col, _ddl in (
        ("keywords", "keywords TEXT DEFAULT '[]'"),
        ("work_unit", "work_unit TEXT"),
        ("id_type", "id_type TEXT"),
        ("email", "email TEXT"),
        ("postcode", "postcode TEXT"),
        ("address", "address TEXT"),
        ("apply_date", "apply_date TEXT"),
        ("advise_result", "advise_result TEXT"),
        ("ai_error", "ai_error TEXT NOT NULL DEFAULT ''"),
        ("ai_run_no", "ai_run_no INTEGER NOT NULL DEFAULT 0"),
        ("ai_org_id", "ai_org_id INTEGER"),
        ("ai_material_owner", "ai_material_owner TEXT"),
        ("ai_started_at", "ai_started_at TEXT"),
        ("ai_finished_at", "ai_finished_at TEXT"),
        ("orig_file", "orig_file TEXT"),       # 申请原件文件路径（相对 data/），查看原件返回真件
        ("biz_type", "biz_type TEXT"),
        ("biz_type_pending", "biz_type_pending INTEGER DEFAULT 0"),
        ("composite", "composite INTEGER DEFAULT 0"),
        ("route", "route TEXT DEFAULT '受理'"),
        ("confirmed_type", "confirmed_type TEXT"),
        ("divert_reason", "divert_reason TEXT"),
        ("org_id", "org_id INTEGER"),          # 受理机构 id（orgs.id）——数据范围隔离(本机关)依据
        ("workflow_version", "workflow_version INTEGER NOT NULL DEFAULT 1"),
        ("workflow_migration_state", "workflow_migration_state TEXT NOT NULL DEFAULT ''"),
        ("context_json", "context_json TEXT NOT NULL DEFAULT '{}'"),
        ("application_statement", "application_statement TEXT NOT NULL DEFAULT ''"),
        ("supplemental_purpose", "supplemental_purpose TEXT NOT NULL DEFAULT ''"),
    ):
        if _col not in _cols:
            conn.execute(f"ALTER TABLE cases ADD COLUMN {_ddl}")
    # kb_items 增补：上传原件与公开网站统一来源元数据。
    _kbcols = table_columns(conn, "kb_items")
    for _col, _ddl in (
        ("orig_file", "orig_file TEXT"),
        ("source_id", "source_id INTEGER"),
        ("published_at", "published_at TEXT"),
        ("crawled_at", "crawled_at TEXT"),
        ("content_hash", "content_hash TEXT"),
        ("original_name", "original_name TEXT"),
        ("file_size", "file_size INTEGER"),
        ("uploaded_at", "uploaded_at TEXT"),
        ("chunk_count", "chunk_count INTEGER NOT NULL DEFAULT 0"),
        ("vector_count", "vector_count INTEGER NOT NULL DEFAULT 0"),
        ("uploaded_by", "uploaded_by TEXT"),
        ("shared_project_id", "shared_project_id INTEGER"),
        ("tags", "tags TEXT NOT NULL DEFAULT '[]'"),
    ):
        if _col not in _kbcols:
            conn.execute(f"ALTER TABLE kb_items ADD COLUMN {_ddl}")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_kb_items_kind_uploaded_by "
        "ON kb_items(kind, uploaded_by)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_shared_material_projects_created_by "
        "ON shared_material_projects(created_by, updated_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_kb_items_shared_project "
        "ON kb_items(shared_project_id) WHERE kind='share'"
    )
    # 现有来源从最近成功时间计算巡检周期；存量文档保持已同步。
    migrate_public_info_sync_state(conn)
    # case_items 增补：收件后台先行检索的状态与 AI 研判建议（打开办理台即见结果/检索中）
    _cicols = table_columns(conn, "case_items")
    for _col, _ddl in (
        ("retrieval_state", "retrieval_state TEXT DEFAULT ''"),  # ''/pending/searching/done/error
        ("advise_result", "advise_result TEXT"),                 # JSON AI 研判建议摘要
        ("text_resolved", "text_resolved TEXT"),                 # 指代消解后的诉求文本
        ("qingxing_code", "qingxing_code TEXT DEFAULT ''"),      # 官方模板具体情形代码
        ("reply_explanation", "reply_explanation TEXT DEFAULT ''"),
        ("reply_segments", "reply_segments TEXT DEFAULT '[]'"),
    ):
        if _col not in _cicols:
            conn.execute(f"ALTER TABLE case_items ADD COLUMN {_ddl}")
    _doccols = table_columns(conn, "documents")
    for _col, _ddl in (
        ("metadata_json", "metadata_json TEXT NOT NULL DEFAULT '{}'"),
        ("updated_at", "updated_at TEXT"),
    ):
        if _col not in _doccols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {_ddl}")
    conn.execute(
        "UPDATE documents SET updated_at=created_at "
        "WHERE updated_at IS NULL OR TRIM(updated_at)=''"
    )
    # 历史送审件恢复到当前可办理状态。
    conn.execute(
        "UPDATE cases SET status='办理中',"
        "updated_at=datetime('now','localtime') "
        "WHERE status IN ('待上级复核','已复核')"
    )
    conn.execute("DELETE FROM settings WHERE key='review_required'")
    # 旧版把第三方意见函/协助查询函作为答复类型存储；回填后可直接进入外部反馈流程。
    pre_letters.backfill(conn)
    _ricols = table_columns(conn, "request_items")
    if "context_refs_json" not in _ricols:
        conn.execute(
            "ALTER TABLE request_items ADD COLUMN "
            "context_refs_json TEXT NOT NULL DEFAULT '[]'"
        )
    # users 增补：账号体系（密码/机构/职务），老库就地补列
    _ucols = table_columns(conn, "users")
    for _col, _ddl in (
        ("pwd_hash", "pwd_hash TEXT"),
        ("pwd_salt", "pwd_salt TEXT"),
        ("org_id", "org_id INTEGER"),
        ("title", "title TEXT"),
    ):
        if _col not in _ucols:
            conn.execute(f"ALTER TABLE users ADD COLUMN {_ddl}")
    # orgs 增补：机构名录字段（职责/电话/地址/概况链接/来源），供组织机构管理列表
    _ocols = table_columns(conn, "orgs")
    for _col, _ddl in (
        ("duty", "duty TEXT"),                  # 机构职责（概况页全文）
        ("short", "short TEXT"),                # 机构简称（概况页字段）
        ("phone", "phone TEXT"),                # 联系电话
        ("address", "address TEXT"),            # 办公地址
        ("gaikuang_url", "gaikuang_url TEXT"),  # 机构概况原页链接
        ("source", "source TEXT"),              # crawl=政府网爬取 / 空=账号树手工节点
        ("source_name", "source_name TEXT"),    # 政府门户原名，用于同步稳定匹配
        ("name_customized", "name_customized INTEGER NOT NULL DEFAULT 0"),
        ("document_name", "document_name TEXT"),
        ("contact_department", "contact_department TEXT"),
        ("review_org", "review_org TEXT"),
        ("litigation_court", "litigation_court TEXT"),
    ):
        if _col not in _ocols:
            conn.execute(f"ALTER TABLE orgs ADD COLUMN {_ddl}")
    conn.execute(
        "UPDATE orgs SET source_name=name "
        "WHERE source='crawl' AND TRIM(COALESCE(source_name,''))=''"
    )
    _normalize_org_source_urls(conn)
    # wenhao 增补：以 org_id 建立稳定关联，名称和简称不再承担实体标识职责。
    _wcols = table_columns(conn, "wenhao")
    if "org_id" not in _wcols:
        conn.execute("ALTER TABLE wenhao ADD COLUMN org_id INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wenhao_org_id ON wenhao(org_id)")
    # 元数据表：记录一次性数据修复和结构迁移状态。
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()

    # 生产基础数据不包含办件、共享资料、模型配置、普通账号或业务机构。
    from . import seed
    seed.seed_settings(conn)
    seed.seed_admin_account(conn)
    backfill_wenhao_org_ids(conn)
    conn.commit()
    seed.seed_public_info_sources(conn)
    # 一次性纠正历史脏角色数据范围（经办类被灌成"全部数据"→越权看跨机构件），按种子重置为本机关
    seed.reseed_role_perms_once(conn)
    # 本县地名词典种子：OCR 纠错依据，表空才灌（273 村/社区 + 23 乡镇），幂等
    seed.seed_place_names(conn)
    # 回填收件判定结果：存量「待人工判定且无判定类型」的件用规则判类补全，把握达标即采纳（幂等）
    seed.backfill_intake_verdict(conn)
    # 单事项也落一条 case_items，统一进入逐项办理台；composite 仍仅表示事项数大于 1。
    backfill_case_items(conn)
    # v2 先作为影子结构回填；旧分项和结论原样保留，不会自动成为确认事实。
    from . import request_items
    request_items.backfill(conn)
    # 权威条例同步独立于演示种子：每次启动幂等核对，清除旧摘要及其他法律索引。
    from . import regulations
    regulations.sync(conn)
    conn.close()
