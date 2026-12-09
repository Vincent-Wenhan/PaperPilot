# PaperPilot 2.0

[中文](README_ZH.md)
![CI](https://github.com/Vincent-Wenhan/PaperPilot/actions/workflows/ci.yml/badge.svg)

PaperPilot is a safety-bounded multi-agent workbench for paper reproduction and research-to-product prototyping. Reproduce Mode analyzes papers and optional GitHub repositories, plans safe reproduction steps, and can generate a small runnable reproduction project. Productize Mode extracts research capabilities, builds a PRD/MVP plan, evaluates it, and generates a mock-first static web prototype with a reviewed adapter boundary.

PaperPilot does not claim automatic full paper reproduction, production-ready model integration, or reproduced metrics.

## Current App Surface

The active UI is the Next.js Agent Workbench backed by FastAPI. The old Streamlit host UI has been removed.

![PaperPilot Workbench UI](docs/images/paperpilot_target_ui_workbench.png)

```text
frontend/        Next.js workbench
backend/         FastAPI API, WebSocket events, run/action/file/patch services
graphs/          LangGraph reproduce and productize workflows
pipeline/        Backward-compatible pipeline entry points
productize/      Static product scaffold and inspector
tools/           PDF, repository, command, code-quality, and file tools
workspace/runs/  Run-scoped workbench outputs
outputs/         Backward-compatible local pipeline outputs
```

## Features

- Parse text-based PDFs and gather paper evidence.
- Shallow-scan optional public GitHub repositories.
- Build structured research understanding, repository understanding, reproduction plans, and reports.
- Generate bounded reproduction code from an implementation blueprint.
- Gate generated code with deterministic quality checks, blueprint coverage, syntax checks, smoke-test expectations, assertion-bearing tests, and placeholder-name rejection.
- Route risky commands and patch application through reviewable actions.
- Stream workbench events over WebSocket from the backend event service.
- Productize one or multiple papers into capability cards, method composition, PRD, MVP scope, prototype plan, and evaluation.
- Generate a browser prototype with a FastAPI adapter, a manifest, a product specification and local start instructions.

## Install

Use Python 3.12 and Node.js 22.12 or later.

```bash
python -m pip install --upgrade pip
python -m pip install -c constraints.txt -r requirements.txt
python -m pip install -c constraints.txt -r requirements-dev.txt
python -m pip check
python -c "import fitz, langgraph, openai, yaml; print('imports ok')"
```

For the workbench frontend:

```bash
cd frontend
npm ci
```

## Run

Start the FastAPI backend:

```bash
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Start the Next.js frontend in another terminal:

```bash
cd frontend
npm run dev
```

Open `http://localhost:3000`.

## LLM Configuration

Select Mock Mode in the new run dialog to try both workflows locally. For a live model, enter a session key in the workbench or copy .env.example to .env at the repository root and configure LLM_API_KEY, LLM_BASE_URL and LLM_MODEL. The environment key is scoped to its provider endpoint. The workbench saves model preferences. To persist a key through the configuration API, install and configure an OS keyring.

## Reproduce Mode

Reproduce Mode follows this high-level graph:

```text
parse paper -> research understanding
            -> repository preparation -> repository understanding
            -> reproduction planning -> optional implementation
            -> code review / revision / sandbox checks
            -> execution diagnosis -> reports
```

Generated reproduction code is written to a separate generated repository and copied into run outputs for browsing. Workbench-created runs write artifacts under:

```text
workspace/runs/<run_id>/outputs/
workspace/runs/<run_id>/outputs/code/
```

Backward-compatible direct pipeline calls still use `outputs/`.

## Productize Mode

Productize Mode generates proposals first, then executes a selected proposal:

```text
papers -> capability cards -> synthesis -> PRD/MVP
      -> prototype plan -> evaluation/revision -> static scaffold
```

Each selected proposal produces a mock-first prototype under
`workspace/runs/<run_id>/generated_product/`. Its manifest lists the browser
entrypoint, FastAPI adapter, commands and generated files. Open the bundle's
README to run that prototype. The Python library also exports a Next.js
generator for callers that need a separate App Router project.

## Running the local release

Start the API with a single worker on 127.0.0.1. In the frontend directory,
run `npm run build` and `npm start`. The workbench is designed for a trusted local
user. Run history, file previews, full-file downloads and pending reviews are
available after a page reload.

The workbench uses static checks during generation. Approving a project command
requires the optional Docker SDK (`python -m pip install docker`), a running
daemon and the local `python:3.12-alpine` image. Fetch it once with
`docker pull python:3.12-alpine`. The command runs on a disposable copy with
network access disabled. Use PAPERPILOT_RUNNER_IMAGE to select a local image with the project dependencies installed.

## Verification

```bash
python -m compileall main.py config.py
python -m compileall agents tools pipeline productize schemas runtime graphs backend
python -m pytest tests/ -q
cd frontend && npm run lint && npm test && npm run build
```
