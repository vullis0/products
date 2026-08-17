# 泰顺依申请公开辅助办理系统

FastAPI 后端、Vue 3/Vite 前端以及政务公开知识采集工具组成的协作项目。

## 项目结构

- `server/`：后端 API、鉴权、文书、OCR、RAG 与业务逻辑。
- `frontend/`：Vue 3 前端源码。
- `web/`：当前部署构建产物，按项目约定纳入版本控制。
- `crawler/`：采集脚本以及纳入版本管理的 `data/`、`raw/` 基线。
- `tests/`：后端测试。
- `app/`：工作站 GPK 清单、入口、Nginx 和 X1 覆盖配置。
- `requirements.workstation.txt`：X1 容器运行依赖，不包含仅本地向量模型使用的 Torch/ModelScope。

运行数据库、上传材料、收件图片、真实 `.env`、前端依赖和测试截图不会进入 Git。

## Gerrit 仓库

项目代码和 GPK 元数据维护在 Gerrit 仓库 `geekseek-app-ysqgk` 中：

```bash
git clone https://<用户名>@dev-gerrit-bi.ge.cn/geekseek-app-ysqgk
cd geekseek-app-ysqgk
curl -kLo "$(git rev-parse --git-dir)/hooks/commit-msg" \
  https://<用户名>@dev-gerrit-bi.ge.cn/tools/hooks/commit-msg
chmod +x "$(git rev-parse --git-dir)/hooks/commit-msg"
```

## 本地开发

完整依赖锁定了 `torch==2.3.0` 等机器学习组件，建议使用 Python 3.11：

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

在 `.env` 中填写本机或内网凭据，禁止提交 `.env`。本地启动或重启统一使用仓库脚本，
由 FastAPI 在固定的 `http://127.0.0.1:8000` 同时提供 API 和前端：

```bash
tools/restart-local
tools/restart-local status
```

运行测试和前端构建：

```bash
python -m pytest tests -q
npm --prefix frontend ci
npm --prefix frontend run build
```

`crawler/test_*.py` 是依赖已填充运行数据库的诊断脚本，不属于独立单元测试集。

## Gerrit 提交

开始修改前同步 `master`：

```bash
git switch master
git status --short
git pull --rebase origin master
```

完成修改和测试后提交 Gerrit 评审：

```bash
git add --patch
git commit -m "清楚描述本次修改"
git pull --rebase origin master
git push origin HEAD:refs/for/master
```

遇到 rebase 冲突或非快进推送时停止并报告，不覆盖他人提交，不强制推送。

## X1 构建与 GPK 打包

本项目使用工作站 App 文档中的本地 Chart 方式。已经打包的 Chart 保存在
`app/services/geekseek-app-ysqgk/services/`，`app/MANIFEST.yaml` 通过相对路径引用它；GPK 流水线
使用官方脚手架生成的 `build.json` 和 `app/` 生成安装包，不再依赖 Harbor Chart 仓库。

本地 Chart 内固定引用应用镜像 `harbor.ge.cn/ailab/geekseek/geekseek-app-ysqgk:1.0.0`。
触发 GPK 前必须先确认该镜像已由服务构建流程发布且可拉取。详细步骤见
`docs/deployment/x1-gpk-release.md`。

X1 首次安装后访问 `/apps/ysqgk/`，管理员初始账号密码为 `admin/admin`。
该密码只在新数据库首次初始化时使用，升级不会重置已有密码。
