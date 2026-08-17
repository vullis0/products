"""最小连通性测试：确认内网能否访问抓取接口。"""
import sys, time
sys.path.insert(0, "/workspace/tools")

BASE_URL = "http://tool.deepbe.cn:8082"

import requests

def main():
    t0 = time.time()
    try:
        # 先只测 search，负载小、快
        resp = requests.post(f"{BASE_URL}/api/search",
                             json={"keyword": "泰顺 政府信息公开", "max_results": 2},
                             headers={"Content-Type": "application/json"},
                             timeout=20)
        print("HTTP", resp.status_code, "in", round(time.time()-t0, 1), "s")
        print(resp.text[:800])
    except Exception as e:
        print("ERROR:", type(e).__name__, e, "after", round(time.time()-t0,1), "s")

if __name__ == "__main__":
    main()
