"""破解 jpaas 列表接口：拿到栏目下的文件列表(标题/链接/日期)。
页面用 /api-gateway/jpaas-publish-server/front/page/build/unit 渲染 list 片段。
先试这个 build/unit 端点，把渲染出的列表 HTML 抠出来。"""
import ssl, json, urllib.request, urllib.parse

def http(url, data=None, headers=None):
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    h = {"User-Agent":"Mozilla/5.0", "Referer":"https://www.ts.gov.cn/"}
    if headers: h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode() if headers and "json" in headers.get("Content-Type","") else urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers=h)
    with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
        return r.status, r.read().decode("utf-8","ignore")

base = "https://www.ts.gov.cn/api-gateway/jpaas-publish-server/front/page/build/unit"
qd = {"parseType":"bulidstatic","webId":"2326","tplSetId":"i0b4FMHGqdS3XsXroOdog",
      "pageType":"column","tagId":"2022新闻list","editType":"null","pageId":"1229669638"}

# 试 GET with queryData
for attempt, (method, ct) in enumerate([("GET",None),("POST","application/x-www-form-urlencoded"),("POST","application/json")]):
    try:
        if method=="GET":
            u = base + "?" + urllib.parse.urlencode({"queryData": json.dumps(qd)})
            st, txt = http(u)
        else:
            st, txt = http(base, {"queryData": json.dumps(qd)} if "urlencoded" in ct else qd,
                           {"Content-Type": ct})
        print(f"[{attempt}] {method} {ct} -> {st}, len={len(txt)}")
        print(txt[:600].replace("\n"," "))
    except Exception as e:
        print(f"[{attempt}] {method} {ct} -> ERR {type(e).__name__}: {str(e)[:120]}")
    print("-"*60)
