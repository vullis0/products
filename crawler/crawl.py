"""泰顺政府信息公开·抓取器（KB「已公开信息」侧，非法条）。
数据来源真实可溯：www.ts.gov.cn，直连，不经任何代理。

流程：对每个配置栏目 → 翻页拉全部文件列表 → 逐条抓详情正文+元数据 → 标失效/废止跳过 → 落 JSONL。
用法：
  python crawler/crawl.py                 # 抓全部5个栏目、全部历史
  python crawler/crawl.py --col 1229669638 --max-pages 2   # 单栏目试跑
"""
import argparse, html as html_lib, json, os, re, ssl, time, urllib.error, urllib.request, urllib.parse
from html.parser import HTMLParser

BASE = "https://www.ts.gov.cn"
LIST_API = BASE + "/api-gateway/jpaas-publish-server/front/page/build/unit"
RAW_DIR = os.path.join(os.path.dirname(__file__), "raw")
OUT_DIR = os.path.join(os.path.dirname(__file__), "data")

# 默认公开信息源（colId → 名称）。后台同步以数据库里的完整 URL 为准。
COLUMNS = {
    "1229886249": "法定主动公开内容",
    "1229247579": "财政预决算公开",
    "1229742911": "重大建设项目",
    "1229740454": "征地补偿信息",
    "1229669638": "政策文件公开",
    "1229246208": "公告公示",
    "1229246210": "其他业务公告公示",
}
# jpaas 默认模板参数（源自站点 unitbuild.js，全站共用；每栏目会尝试用自身页面覆盖）
DEFAULT_Q = {"parseType": "bulidstatic", "webId": "2326",
             "tplSetId": "i0b4FMHGqdS3XsXroOdog", "pageType": "column",
             "tagId": "2022新闻list", "editType": "null"}
# 失效性关键词：命中即跳过
DEAD_WORDS = ("失效", "废止", "作废", "已废止", "宣布失效", "全文失效", "部分失效")
_ctx = ssl.create_default_context(); _ctx.check_hostname = False; _ctx.verify_mode = ssl.CERT_NONE


def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Referer": BASE + "/"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ctx) as r:
                raw = r.read()
            head = raw[:3000].decode("latin-1", "ignore").lower()
            enc = "gb18030" if ("gb2312" in head or "gbk" in head) else "utf-8"
            return raw.decode(enc, "ignore")
        except urllib.error.HTTPError as e:
            if e.code in {404, 410}:
                raise
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))


def column_query(col_id, source_url=None):
    """从栏目页抠出该栏目真实 queryData；抠不到则用默认模板 + pageId。"""
    q = dict(DEFAULT_Q); q["pageId"] = col_id
    try:
        html = http_get(source_url or f"{BASE}/col/col{col_id}/index.html")
        m = re.search(r'queryData="(\{[^"]+\})"', html)
        if m:
            parsed = json.loads(m.group(1).replace("'", '"'))
            q.update({k: v for k, v in parsed.items() if v})
            q["pageId"] = parsed.get("pageId", col_id)
    except Exception as e:
        print(f"  [warn] 栏目页queryData抽取失败，用默认: {e}")
    return q


def discover_column(col_id, source_url=None, max_pages=None, page_size=50, sleep=0.2):
    """发现栏目列表，返回去重后的 (url,title,date)。不抓正文、不写文件。"""
    query = column_query(col_id, source_url=source_url)
    listing, seen, page = [], set(), 1
    while True:
        items = list_page(query, page, page_size)
        for item in items:
            if item[0] not in seen:
                seen.add(item[0])
                listing.append(item)
        if not items or len(items) < page_size or (max_pages and page >= max_pages):
            break
        page += 1
        if sleep:
            time.sleep(sleep)
    return listing


def list_page(query, page_no, page_size=50):
    """取某栏目第 page_no 页，返回 [(url, title, date), ...]。"""
    q = dict(query)
    q["paramJson"] = json.dumps({"pageNo": page_no, "pageSize": page_size, "search": json.dumps("")})
    txt = http_get(LIST_API + "?" + urllib.parse.urlencode(q))
    html = json.loads(txt)["data"]["html"]
    items = []
    for li in re.findall(r"<li>(.*?)</li>", html, re.S):
        m = re.search(r'href="([^"]+)"[^>]*>(.*?)</a>', li, re.S)
        if not m:
            continue
        href = m.group(1).strip()
        title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        d = re.search(r"<span>\s*([\d-]+)\s*</span>", li)
        date = d.group(1) if d else ""
        article_url = _normalize_article_url(href)
        if article_url:
            items.append((article_url, title, date))
    return items


def _normalize_article_url(href):
    """Return a supported portal article URL, excluding malformed list entries."""
    try:
        url = urllib.parse.urljoin(BASE + "/", (href or "").strip())
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"}:
        return ""
    if host != "ts.gov.cn" and not host.endswith(".ts.gov.cn"):
        return ""
    if "/art/" not in parsed.path:
        return ""
    return url


def _meta_pairs(html):
    """解析详情页元数据表 div.news_title>ul：label(gktt) 与其后紧邻的值。
    限定在 news_title 块内，避免被页面导航/面包屑的 li 打乱配对。"""
    blk = re.search(r'<div class="news_title">(.*?)</div>', html, re.S)
    scope = blk.group(1) if blk else html
    lis = re.findall(r'<li[^>]*>(.*?)</li>', scope, re.S)
    lis = [re.sub(r"<[^>]+>", "", x).replace("\xa0", " ").strip() for x in lis]
    pairs, i = {}, 0
    while i < len(lis) - 1:
        label = lis[i].rstrip("：:")
        if label in ("索引号", "主题分类", "发布机构", "成文日期", "有效性",
                     "发文字号", "文号", "信息名称", "公开方式", "体裁分类"):
            pairs[label] = lis[i + 1]
            i += 2
        else:
            i += 1
    return pairs


class _NavigationPathParser(HTMLParser):
    """Extract the article breadcrumb from the portal's semantic HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.site_name = ""
        self.current_div_depth = 0
        self.in_link = False
        self.link_parts = []
        self.labels = []

    @staticmethod
    def _attrs(attrs):
        return {str(key).lower(): str(value or "") for key, value in attrs}

    def handle_starttag(self, tag, attrs):
        values = self._attrs(attrs)
        source = tag.lower()
        if source == "meta" and values.get("name", "").lower() == "sitename":
            self.site_name = values.get("content", "").strip()
        if source == "div":
            classes = values.get("class", "").split()
            if self.current_div_depth:
                self.current_div_depth += 1
            elif "current" in classes:
                self.current_div_depth = 1
        if self.current_div_depth and source == "a":
            self.in_link = True
            self.link_parts = []

    def handle_endtag(self, tag):
        source = tag.lower()
        if self.current_div_depth and source == "a" and self.in_link:
            label = re.sub(r"\s+", "", "".join(self.link_parts))
            if label and label != "首页" and (not self.labels or self.labels[-1] != label):
                self.labels.append(label)
            self.in_link = False
            self.link_parts = []
        if self.current_div_depth and source == "div":
            self.current_div_depth -= 1

    def handle_data(self, data):
        if self.current_div_depth and self.in_link:
            self.link_parts.append(data)


def navigation_path(page_html):
    """Return the article's full portal breadcrumb, excluding the home link."""
    parser = _NavigationPathParser()
    parser.feed(page_html or "")
    parser.close()
    site_name = parser.site_name.strip()
    if site_name and not site_name.endswith("网"):
        site_name += "网"
    parts = [part for part in [site_name, *parser.labels] if part]
    return "-".join(parts)


def _navigation_path(page_html):
    """Backward-compatible name used by sync and crawler regression tests."""
    semantic_path = navigation_path(page_html)
    if semantic_path:
        return semantic_path
    marker = re.search(r"(?:您现在的位置|当前位置)\s*[：:]?", page_html or "", re.I)
    if not marker:
        return ""
    scope = page_html[marker.end(): marker.end() + 2400]
    boundary = re.search(r"</(?:div|nav|section)>|<script\b", scope, re.I)
    if boundary:
        scope = scope[:boundary.start()]
    scope = re.sub(r"</(?:a|span|li)>", " > ", scope, flags=re.I)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", scope))
    parts = [
        re.sub(r"\s+", "", part).strip("-—/|：:")
        for part in re.split(r"\s*(?:>|›|»|≫)\s*", text)
    ]
    parts = [part for part in parts if part and part not in {"首页", "网站首页"}]
    if parts and parts[0] not in {"泰顺县人民政府网", "泰顺县人民政府"}:
        parts.insert(0, "泰顺县人民政府网")
    return "-".join(dict.fromkeys(parts))


def fetch_detail(url):
    html = http_get(url)
    meta = _meta_pairs(html)
    meta["栏目路径"] = navigation_path(html)
    # 正文：圈定 div.content 区域（切到 zoom/附件/相关 前），只取其中 <p> 文本
    cs = re.search(r'<div class="content"[^>]*>', html)
    scope = ""
    if cs:
        tail = html[cs.end():]
        cut = re.search(r'<div\s+id="zoom"|<div[^>]*class="[^"]*(fujian|xgxx|xglj|xg_)|相关(链接|信息)|打印本页', tail)
        scope = tail[:cut.start()] if cut else tail[:20000]
    scope = re.sub(r'<div id="zclj">.*?</div>', "", scope, flags=re.S)
    scope = re.sub(r"<script.*?</script>", "", scope, flags=re.S)
    paras = re.findall(r'<p[^>]*>(.*?)</p>', scope, re.S)
    lines = []
    for p in paras:
        txt = re.sub(r"<[^>]+>", "", p).replace("\xa0", " ")
        txt = re.sub(r"[ \t]+", " ", txt).strip()
        if txt:
            lines.append(txt)
    body = "\n".join(lines)
    # 少数正文不用 p 标签的，退回取 content 纯文本兜底
    if len(body) < 30:
        raw = re.sub(r"<script.*?</script>", "", scope, flags=re.S)
        raw = re.sub(r"<[^>]+>", "", raw)
        body = re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", raw)).strip()
    t = re.search(r'<h2[^>]*>(.*?)</h2>', html, re.S)
    title = re.sub(r"<[^>]+>", "", t.group(1)).strip() if t else ""
    return meta, title, body


def is_dead(meta, title=""):
    """失效/废止判断：有效性元数据字段命中，或标题以「（失效）/（废止）」等前缀开头。
    注意：标题中段出现「废止」多为「关于废止…的通知」这类本身有效的文件，不算。"""
    v = meta.get("有效性", "")
    if any(w in v for w in DEAD_WORDS):
        return True
    return bool(re.match(r"^[（(]\s*(失效|废止|作废|已废止|部分失效|全文失效)\s*[）)]", (title or "").strip()))


def crawl_column(col_id, name, max_pages=None, page_size=50, sleep=0.6, source_url=None):
    """逐条落盘 + 断点续抓：已在输出文件里的 URL 跳过；每抓一条立即 append。"""
    print(f"\n=== 栏目 {name} (col{col_id}) ===", flush=True)
    out = os.path.join(OUT_DIR, f"col{col_id}.jsonl")
    done_urls = set()
    if os.path.exists(out):
        for line in open(out, encoding="utf-8"):
            try:
                done_urls.add(json.loads(line)["url"])
            except Exception:
                pass
        if done_urls:
            print(f"  断点续抓：已存 {len(done_urls)} 条，跳过这些", flush=True)
    # 1) 翻页收集全部列表
    try:
        listing = discover_column(
            col_id, source_url=source_url, max_pages=max_pages,
            page_size=page_size, sleep=sleep,
        )
    except Exception as e:
        print(f"  [err] 列表发现失败: {e}", flush=True)
        listing = []
    # 2) 逐条抓详情，立即落盘
    added, skipped, dead = 0, 0, 0
    f = open(out, "a", encoding="utf-8")
    for idx, (url, title, date) in enumerate(listing, 1):
        if url in done_urls:
            skipped += 1
            continue
        try:
            meta, dtitle, body = fetch_detail(url)
        except Exception as e:
            print(f"  [err] 详情失败 {url}: {e}", flush=True); continue
        if is_dead(meta, dtitle or title):
            dead += 1
            continue
        rec = {
            "col_id": col_id, "column": name, "url": url,
            "navigation_path": meta.get("栏目路径", ""),
            "title": dtitle or title, "list_date": date,
            "index_no": meta.get("索引号", ""), "org": meta.get("发布机构", ""),
            "doc_date": meta.get("成文日期", ""), "doc_no": meta.get("发文字号", meta.get("文号", "")),
            "topic": meta.get("主题分类", ""), "validity": meta.get("有效性", ""),
            "body": body, "body_len": len(body),
        }
        f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
        added += 1
        if added % 50 == 0:
            print(f"  进度 {idx}/{len(listing)} 新增{added} 跳过失效{dead}", flush=True)
        time.sleep(sleep)
    f.close()
    print(f"  完成: 列表{len(listing)} 新增{added} 已存跳过{skipped} 失效废止{dead}", flush=True)
    return added


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--col", help="只抓某个 colId")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--page-size", type=int, default=50)
    ap.add_argument("--sleep", type=float, default=0.6, help="每次请求间隔秒")
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    cols = {args.col: COLUMNS.get(args.col, args.col)} if args.col else COLUMNS
    summary = {}
    for cid, name in cols.items():
        added = crawl_column(cid, name, max_pages=args.max_pages, page_size=args.page_size, sleep=args.sleep)
        out = os.path.join(OUT_DIR, f"col{cid}.jsonl")
        total = sum(1 for _ in open(out, encoding="utf-8")) if os.path.exists(out) else 0
        summary[name] = {"added": added, "total": total, "file": out}
    print("\n=== 汇总 ===", flush=True)
    for k, v in summary.items():
        print(f"  {k}: 文件共{v['total']}条(本次新增{v['added']}) -> {v['file']}", flush=True)


if __name__ == "__main__":
    main()
