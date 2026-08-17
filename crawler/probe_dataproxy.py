"""探 jcms dataproxy 列表数据接口，验证能否直接取栏目下条目。"""
import ssl, urllib.request, urllib.parse

def post(url, data):
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={
        "User-Agent":"Mozilla/5.0", "Content-Type":"application/x-www-form-urlencoded",
        "Referer":"https://www.ts.gov.cn/"})
    with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
        return r.read().decode("utf-8","ignore")

# jcms 通用列表数据代理
url = "https://www.ts.gov.cn/module/web/jpage/dataproxy.jsp"
for col in ["1229669638", "1229886249"]:
    try:
        txt = post(url, {"startrecord":"1","endrecord":"20","perpage":"20",
                         "col":"1","appid":"1","webid":"2326","path":"/",
                         "columnid": col, "sourceContentType":"1",
                         "unitid":"", "webname":"泰顺", "permissiontype":"0"})
        print(f"=== col{col} len={len(txt)} ===")
        print(txt[:1200])
    except Exception as e:
        print(f"col{col} ERROR {type(e).__name__}: {e}")
    print()
