"""看列表接口返回的单条HTML结构(标题/链接/日期)，为正式解析定位字段。"""
import ssl, json, urllib.request, urllib.parse

def get(url, params):
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    u = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0","Referer":"https://www.ts.gov.cn/"})
    with urllib.request.urlopen(req, timeout=25, context=ctx) as r:
        return r.read().decode("utf-8","ignore")

URL = "https://www.ts.gov.cn/api-gateway/jpaas-publish-server/front/page/build/unit"
q = {"parseType":"bulidstatic","webId":"2326","tplSetId":"i0b4FMHGqdS3XsXroOdog",
     "pageType":"column","tagId":"2022新闻list","editType":"null","pageId":"1229669638",
     "paramJson": json.dumps({"pageNo":1,"pageSize":3,"search":json.dumps("")})}
j = json.loads(get(URL, q))
html = j["data"]["html"]
print(html[:2500])
