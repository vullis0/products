#!/usr/bin/env python3
"""patent-agno2 打包脚本：打 vN.zip 进 /workspace/inbox/"""
import os, sys, zipfile, subprocess
from pathlib import Path

def main():
    # 1. 确定版本号（传参或自动递增）
    if len(sys.argv) > 1:
        ver = sys.argv[1]
    else:
        inbox = Path("/workspace/inbox")
        existing = [int(p.stem.split('-v')[1].split('-')[0])
                   for p in inbox.glob("patent-agno2-v*-demo2p3.zip")]
        ver = str(max(existing, default=0) + 1)
        print(f"📦 自动递增版本号：v{ver}")

    target = Path(f"/workspace/inbox/patent-agno2-v{ver}-demo2p3.zip")
    print(f"🎯 打包目标：{target}")

    # 2. 构建前端
    print("🔨 构建前端...")
    web = Path("/workspace/patent-agno2/web")
    subprocess.run(["npm", "run", "build"], cwd=web, check=True)

    # 3. 打包（排除 runtime/node_modules/__pycache__/.env/.venv/.tools）
    print("📦 打包...")
    root = Path("/workspace/patent-agno2")
    exclude = {
        'runtime', 'node_modules', '__pycache__', '.venv', '.tools',
        '.git', '.env', 'web/node_modules', 'web/dist'
    }

    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as zf:
        for path in root.rglob('*'):
            if path.is_file():
                rel = path.relative_to(root)
                # 跳过排除目录下的文件
                if any(ex in rel.parts for ex in exclude):
                    continue
                # 跳过 .pyc / .log / .DS_Store
                if rel.suffix in {'.pyc', '.log'} or rel.name == '.DS_Store':
                    continue
                arcname = f"patent-agno2/{rel}"
                zf.write(path, arcname)
                if len(zf.namelist()) % 100 == 0:
                    print(f"  已打包 {len(zf.namelist())} 个文件...")

    print(f"✅ 打包完成：{target}")
    size_mb = target.stat().st_size / 1024 / 1024
    print(f"   大小：{size_mb:.1f} MB，共 {len(zipfile.ZipFile(target).namelist())} 个文件")

if __name__ == "__main__":
    main()
