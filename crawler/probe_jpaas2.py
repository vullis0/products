"""按 unitbuild.js 的真实姿势调 jpaas：GET, queryData各字段平铺 + paramJson。
返回 data.html 即栏目列表渲染片段。"""
import ssl, json, re, urllib.request, urllib.parse

def get(url, params):
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    u = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0","Referer":"https://www.ts.gov.cn/"})
    with urllib.request.urlopen(req, timeout=25, context=ctx) as r:
        return r.status, r.read().decode("utf-8","ignore")

URL = "https://www.ts.gov.cn/api-gateway/jpaas-publish-server/front/page/build/unit"
q = {"parseType":"bulidstatic","webId":"2326","tplSetId":"i0b4FMHGqdS3XsXroOdog",
     "pageType":"column","tagId":"2022新闻list","editType":"null","pageId":"1229669638",
     "paramJson": json.dumps({"pageNo":1,"pageSize":30,"search":json.dumps("")})}

st, txt = get(URL, q)
print("HTTP", st, "len", len(txt))
try:
    j = json.loads(txt)
    print("success=", j.get("success"), "keys=", list(j.get("data",{}).keys()) if isinstance(j.get("data"),dict) else type(j.get("data")))
    html = (j.get("data") or {}).get("html","") if isinstance(j.get("data"),dict) else ""
    print("html len=", len(html))
    # 抽列表条目：a标签 href + 文本 + 可能的日期
    items = re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)
    print(f"--- {len(items)} 条 ---")
    for href, t in items[:15]:
        t = re.sub(r"<[^>]+>","",t).strip()
        if t: print(f"  {t[:50]}  ->  {href}")
except Exception as e:
    print("非JSON或解析失败:", type(e).__name__, e)
    print(txt[:500])
