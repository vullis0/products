#!/usr/bin/env python3
"""爬取泰顺县政府门户「政府机构」三个栏目的机构名录 + 机构职责。

数据源（框架页，机构清单由 jpaas unit 接口动态渲染）：
  col1229888180 县政府工作部门 / col1229888181 县政府直属机构 / col1229888182 乡镇人民政府
接口返回 data.html 是一张 <table>，每个 <tr> 一个机构，字段：
  td1 机构名称 · td2 机构概况链接(art_*.html) · td3 信息公开链接 · td4 办公地址 · td5 联系电话
机构职责：进 td2 的「机构概况」页，用 crawl.fetch_detail 抽全文正文。

产物：data/orgs_crawl.json（结构化，供 ingest_orgs.py 落库）。
复用 crawl.py 的 http_get / column_query / fetch_detail 配方（同一套反爬/编码/重试）。
"""
import sys, os, re, json, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crawl

COLS = {
    "1229888180": "工作部门",
    "1229888181": "直属机构",
    "1229888182": "乡镇",
}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "orgs_crawl.json")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).replace("\xa0", " ").strip()


def list_orgs(col_id: str):
    """取某栏目的机构清单（解析 unit 接口返回的 <table> 每个 <tr>）。"""
    q = crawl.column_query(col_id)
    raw = crawl.http_get(crawl.LIST_API + "?" + urllib.parse.urlencode(q))
    html = json.loads(raw)["data"]["html"]
    orgs = []
    for tr in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 2:
            continue
        name = _clean(tds[0])
        if not name:
            continue
        # 概况链接：第 2 个 td 里的 <a href>
        m = re.search(r'href="([^"]+)"', tds[1]) if len(tds) > 1 else None
        gaikuang_url = crawl._normalize_article_url(m.group(1)) if m else ""
        # 地址/电话：在剩余 td 里按前缀识别（顺序偶有差异，用关键词而非固定列位）
        address, phone = "", ""
        for td in tds[2:]:
            t = _clean(td)
            if "地址" in t:
                address = re.sub(r"^.*?地址[：: ]*", "", t)
            elif "电话" in t or re.search(r"\d{3,4}-?\d{6,8}", t):
                phone = re.sub(r"^.*?电话[：: ]*", "", t)
        orgs.append({"name": name, "gaikuang_url": gaikuang_url,
                     "address": address, "phone": phone})
    return orgs


def fetch_gaikuang(url: str) -> dict:
    """进机构概况页抽 {简称, 职责}。
    - 机构简称：概况页信息表里「机构简称」字段（如 县发改局 / 泰顺县府办 / 罗阳镇）；
    - 职责：正文 id="zoom" 区（与普通文章页 div.content 不同）。"""
    if not url:
        return {"short": "", "duty": ""}
    full = url if url.startswith("http") else crawl.BASE + url
    try:
        html = crawl.http_get(full)
    except Exception as e:
        print(f"    [warn] 概况页抓取失败 {full}: {e}", flush=True)
        return {"short": "", "duty": ""}
    # 简称：「机构简称」标签后紧邻的 td 值
    short = ""
    ms = re.search(r"机构简称.*?</td>\s*<td[^>]*>(.*?)</td>", html, re.S)
    if ms:
        short = re.sub(r"<[^>]+>", "", ms.group(1)).replace("\xa0", "").strip()
    # 职责：id="zoom" 区
    m = re.search(r'<div[^>]*id="zoom"[^>]*>(.*?)</div>\s*(?:<div|<script|<!--|$)', html, re.S)
    scope = m.group(1) if m else ""
    duty = ""
    if scope:
        scope = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", scope, flags=re.S)
        paras = re.findall(r"<p[^>]*>(.*?)</p>", scope, re.S)
        if paras:
            duty = "\n".join(x for x in (_clean(p) for p in paras) if x)
        else:
            duty = re.sub(r"\n\s*\n+", "\n", _clean(re.sub(r"<br\s*/?>", "\n", scope)))
    return {"short": short, "duty": duty.strip()}


def crawl_all(verbose=True):
    """爬取三个栏目全部机构 + 职责，返回结构化 list。供 CLI 与后端定时/手动同步复用。"""
    result = []
    for col_id, otype in COLS.items():
        if verbose:
            print(f"\n=== 栏目 col{col_id}（{otype}）===", flush=True)
        try:
            orgs = list_orgs(col_id)
        except Exception as e:
            if verbose:
                print(f"  [err] 清单抓取失败: {e}", flush=True)
            continue
        if verbose:
            print(f"  机构 {len(orgs)} 个", flush=True)
        for i, o in enumerate(orgs, 1):
            o["type"] = otype
            o["col_id"] = col_id
            gk = fetch_gaikuang(o["gaikuang_url"])
            o["short"] = gk["short"]
            o["duty"] = gk["duty"]
            if verbose:
                print(f"  [{i}/{len(orgs)}] {o['name']}  简称={o['short'] or '—'}  "
                      f"电话={o['phone'] or '—'}  职责={len(gk['duty'])}字", flush=True)
            result.append(o)
            time.sleep(0.5)  # 温和抓取
    return result


def main():
    result = crawl_all(verbose=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n✓ 共 {len(result)} 个机构 → {OUT}", flush=True)


if __name__ == "__main__":
    main()
