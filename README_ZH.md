# PaperPilot 2.0

[English](README.md)
![CI](https://github.com/Vincent-Wenhan/PaperPilot/actions/workflows/ci.yml/badge.svg)

PaperPilot 是一个有安全边界的论文复现与 Research-to-Product 多 Agent Workbench。Reproduce Mode 用于分析论文和可选 GitHub 仓库，生成复现计划，并可生成一个小型可运行复现项目。Productize Mode 用于提取论文能力、生成 PRD/MVP、评估产品方案，并生成 mock-first 的静态 Web 产品原型。

系统不承诺自动完整复现实验、不承诺复现论文指标，也不会自动把研究仓库接成生产级模型服务。

## 当前入口

当前主界面是 Next.js Agent Workbench + FastAPI。旧的 Streamlit 主界面已删除。

![PaperPilot Workbench UI](docs/images/paperpilot_target_ui_workbench.png)

```text
frontend/        Next.js workbench
backend/         FastAPI API、WebSocket、run/action/file/patch 服务
graphs/          Reproduce / Productize LangGraph 工作流
pipeline/        兼容旧调用方式的 pipeline 入口
productize/      静态产品原型 scaffold 与 inspector
tools/           PDF、仓库、命令、代码质量、文件工具
workspace/runs/  Workbench run 级输出目录
outputs/         兼容旧 pipeline 的本地输出目录
```

## 安装

使用 Python 3.12 和 Node.js 22.12 或更新版本。

```bash
python -m pip install --upgrade pip
python -m pip install -c constraints.txt -r requirements.txt
python -m pip install -c constraints.txt -r requirements-dev.txt
python -m pip check
python -c "import fitz, langgraph, openai, yaml; print('imports ok')"
```

前端依赖：

```bash
cd frontend
npm ci
```

## 运行

启动后端：

```bash
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

另开终端启动前端：

```bash
cd frontend
npm run dev
```

浏览器打开 `http://localhost:3000`。

## LLM 配置

PaperPilot 使用兼容 OpenAI Chat Completions 的接口。首次体验可在新建任务时选择 Mock Mode。连接真实模型时，在工作台输入当次会话的密钥，或将仓库根目录的 .env.example 复制为 .env，填写供应商的 LLM_API_KEY、LLM_BASE_URL 和 LLM_MODEL。环境密钥仅发往对应的端点。工作台会保存模型偏好，会话密钥在页面关闭后需要重新输入。通过配置 API 持久保存密钥需要可用的系统密钥环。

## Reproduce Mode

大致流程：

```text
解析论文 -> 研究理解
       -> 仓库准备 -> 仓库理解
       -> 复现规划 -> 可选代码生成
       -> 代码审查 / 修订 / sandbox 检查
       -> 执行诊断 -> 报告
```

Workbench 创建的新 run 会把输出写到：

```text
workspace/runs/<run_id>/outputs/
workspace/runs/<run_id>/outputs/code/
```

直接调用旧 pipeline 时仍兼容 `outputs/`。

## Productize Mode

流程：

```text
论文 -> 能力卡 -> 综合分析 -> PRD/MVP
    -> 原型计划 -> 评估/修订 -> 静态产品原型
```

选定方案后，产物位于 `workspace/runs/<run_id>/generated_product/`。其中的
manifest 列出浏览器入口、FastAPI 适配器、文件清单和启动命令，运行方式见产物内的
README。Python 库还提供可单独调用的 Next.js 应用生成器。

## 本地发布运行方式

使用单个后端进程监听 127.0.0.1。在 frontend 目录执行 `npm run build` 和 `npm start`。
工作台面向受信任的单个本机用户。右上角历史记录可重开任务，刷新后可继续审阅或下载文件。

生成阶段执行静态检查。要执行已审批的项目命令，需安装可选 Docker SDK
（`python -m pip install docker`）、启动 Docker，并预先执行
`docker pull python:3.12-alpine`。容器离线运行，可写副本在退出时清除。
已安装项目依赖的本地镜像可用环境变量 PAPERPILOT_RUNNER_IMAGE 指定。

发布审查的验收条件和验证记录见 [本地工作台发布审查](docs/release-review.zh-CN.md)。

## 验证

```bash
python -m compileall main.py config.py
python -m compileall agents tools pipeline productize schemas runtime graphs backend
python -m pytest tests/ -q
cd frontend && npm run lint && npm test && npm run build
```
