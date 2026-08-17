#!/usr/bin/env python3
"""验证本批落地改动。临时库隔离，绝不碰 live data/app.db。
专测：①AUTH_ENFORCE 默认强制(不设 env)②RBAC 功能权限未破坏 ③文书字段 XSS 转义。
用法(产品根)：.venv/bin/python -m server.eval.verify_deploy"""
import os, sys, time, subprocess, tempfile, signal, json, shutil
import urllib.request, urllib.error
from pathlib import Path

PROD = str(Path(__file__).resolve().parents[2])
TMP_DIR = tempfile.mkdtemp(prefix="ysgk_verify_")
DB = str(Path(TMP_DIR) / "app.db")
VEC_DB = str(Path(TMP_DIR) / "vectors.db")
PORT = "8879"; BASE = f"http://127.0.0.1:{PORT}"
PWD = os.getenv("YSGK_TEST_PASSWORD", "ts@2026")
ADMIN_PWD = os.getenv("YSGK_TEST_ADMIN_PASSWORD", "admin")
results = []


def check(n, c, d=""):
    results.append((n, c)); print(f"  {'✓' if c else '✗ FAIL'} {n}" + (f"  [{d}]" if d and not c else ""))


def req(method, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if token: r.add_header("Authorization", f"Bearer {token}")
    if data is not None: r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read().decode() or "null")
        except Exception: return e.code, None


def login(u):
    password = ADMIN_PWD if u == "admin" else PWD
    st, j = req("POST", "/api/auth/login", body={"username": u, "password": password})
    return (j or {}).get("token") if st == 200 else None, st


env = dict(os.environ, YSGK_DB_PATH=DB, YSGK_VEC_DB_PATH=VEC_DB, PORT=PORT,
           LLM_API_KEY="", OPENAI_API_KEY="", DEEPSEEK_API_KEY="")
env.pop("AUTH_ENFORCE", None)   # 关键：不设，专测『默认强制鉴权』
print(f"[setup] 临时库 {DB}，不设 AUTH_ENFORCE（测默认强制）")
subprocess.run([sys.executable, "-c", "from server import db; db.init_db(force=True)"],
               cwd=PROD, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.main:app",
                         "--host", "127.0.0.1", "--port", PORT],
                        cwd=PROD, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ready = False
for _ in range(60):
    try:
        st, _ = req("GET", "/api/health")
        if st == 200: ready = True; break
    except Exception: pass
    time.sleep(1)
try:
    if not ready: print("✗ 服务未就绪"); sys.exit(1)
    print("[setup] 就绪\n── 验证本批改动 ──")
    st, _ = req("GET", "/api/cases?tab=todo")
    check("未登录访问办件 → 401（默认强制鉴权生效，核心改动）", st == 401, f"got {st}")
    st, _ = req("GET", "/api/health")
    check("健康检查放行 → 200", st == 200, f"got {st}")
    tok, st = login("admin")
    check("admin 登录成功", tok is not None, f"got {st}")
    st, _ = req("GET", "/api/cases?tab=todo", tok)
    check("admin 登录后访问办件 → 200", st == 200, f"got {st}")
    tw, _ = login("wanng")
    st, _ = req("GET", "/api/models", tw)
    check("经办人看模型管理 → 403（RBAC 功能权限未破坏）", st == 403, f"got {st}")
    st, _ = req("GET", "/api/models", tok)
    check("admin 看模型管理 → 200", st == 200, f"got {st}")
    # XSS：文书引擎对恶意输入转义
    sys.path.insert(0, PROD)
    from server import documents
    doc = documents.build("公开类答复函",
                          {"applicant": "张三<script>alert(1)</script>", "recv_date": "2026-07-20",
                           "content": "测试<img src=x onerror=alert(1)>", "channel": "网上申请"},
                          open_type="予以公开")
    body = doc.get("body", "")
    check("文书转义：恶意脚本被中和（防存储型 XSS）",
          "<script>" not in body and "<img" not in body, "注入未中和!")

    passed = sum(1 for _, c in results if c); total = len(results)
    print(f"\n{'=' * 44}\n结果：{passed}/{total} 通过" + ("  ✅ 全绿" if passed == total else "  ❌ 有失败"))
    sys.exit(0 if passed == total else 1)
finally:
    proc.send_signal(signal.SIGTERM)
    try: proc.wait(timeout=8)
    except Exception: proc.kill()
    shutil.rmtree(TMP_DIR, ignore_errors=True)
    print(f"[teardown] 已清 {TMP_DIR}")
