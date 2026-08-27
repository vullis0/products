#!/usr/bin/env python3
"""打包 patent-agno2 → inbox/patent-agno2-vN-demo2p3.zip
根前缀 patent-agno2/，排除 .env/.venv/runtime/node_modules/__pycache__/.pyc/.tools/.pytest_cache/.git，保留 .env.example。
用法: python tools/make_zip.py v64
"""
import os, sys, zipfile, subprocess
ROOT = "/workspace/patent-agno2"
OUT = "/workspace/inbox"
def main():
    ver = sys.argv[1] if len(sys.argv) > 1 else "v64"
    out = f"{OUT}/patent-agno2-{ver}-demo2p3.zip"
    # fresh-walk: 源码目录 + 顶层白名单文件
    src_dirs = ["app", "web", "benchmark", "docs", "products", "tools", "tests", "skills"]
    top_files = ["README.md", "pytest.ini", "requirements.txt", "requirements-core.txt",
                 "requirements-cnipa.txt", "run-mac.sh", ".env.example"]
    EXCLUDE = {"__pycache__", "node_modules", ".venv", ".pytest_cache", ".tools",
               ".git", "runtime", ".env"}
    entries = []
    def walk(d):
        for dp, dns, fns in os.walk(d):
            dns[:] = [x for x in dns if x not in EXCLUDE]
            for fn in fns:
                if fn.endswith(".pyc") or fn.endswith(".DS_Store"):
                    continue
                full = os.path.join(dp, fn)
                # web_dist 保留但放 app/web_dist (rebuilt)
                rel = os.path.relpath(full, ROOT)
                entries.append(("patent-agno2/" + rel, full))
    for d in src_dirs:
        p = os.path.join(ROOT, d)
        if os.path.isdir(p):
            walk(p)
    for t in top_files:
        p = os.path.join(ROOT, t)
        if os.path.isfile(p):
            entries.append(("patent-agno2/" + t, p))
    # 去重（保留第一个）
    seen = set(); clean = []
    for arc, full in entries:
        if arc in seen: continue
        seen.add(arc); clean.append((arc, full))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, full in sorted(clean):
            z.write(full, arc)
    # 验证关键文件
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    has_dist = any("app/web_dist/assets/index-" in n and n.endswith(".js") for n in names)
    has_env = ".env" in names  # .env 不该在包内 (根)
    print(f"写出: {out}")
    print(f"  条目 {len(clean)}，含 web_dist js: {has_dist}, 含根.env: {has_env}")
    print(f"  顶层: {sorted(set(n.split('/')[1] for n in names if n.count('/')==1))}")
if __name__ == "__main__":
    main()
