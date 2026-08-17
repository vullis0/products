"""直连抓取 ts.gov.cn 页面，落盘留档 + 打印结构。政务数据来源真实可溯。"""
import sys, os, ssl, urllib.request, re

RAW_DIR = os.path.join(os.path.dirname(__file__), "raw")
os.makedirs(RAW_DIR, exist_ok=True)

def fetch(url):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml",
    })
    with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
        raw = r.read()
    head = raw[:3000].decode("latin-1", "ignore").lower()
    enc = "gb18030" if ("gb2312" in head or "gbk" in head) else "utf-8"
    return raw, raw.decode(enc, "ignore"), enc

if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.ts.gov.cn/col/col1237971/index.html"
    name = re.sub(r"[^0-9a-zA-Z]", "_", url.split("//")[-1])[:60]
    raw, text, enc = fetch(url)
    out = os.path.join(RAW_DIR, name + ".html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"URL={url}\nHTTP OK bytes={len(raw)} enc={enc}\nsaved={out}\n--- title ---")
    m = re.search(r"<title>(.*?)</title>", text, re.S | re.I)
    print(m.group(1).strip() if m else "(no title)")
    # 抓所有 <a> 链接 + 文本，找法规条目
    links = re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', text, re.S | re.I)
    print(f"--- {len(links)} links, 含关键字的 ---")
    for href, txt in links:
        t = re.sub(r"<[^>]+>", "", txt).strip()
        if t and any(k in t for k in ["条例","规定","办法","法","制度","公开","通知","方案","细则","指南"]):
            print(f"  {t[:40]}  ->  {href}")
