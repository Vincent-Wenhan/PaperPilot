"""Main orchestration entry point for PaperPilot.

Delegates to pipeline modules for specific workflows.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from config import MAIN_GOAL_DEBUG
from pipeline.hitl_context import PipelineHITL
from pipeline.reproduce_pipeline import run_reproduce_pipeline
from tools.llm_client import LLMClient


PipelineResult = dict[str, Any]


def run_paperpilot(
    pdf_path: str,
    github_url: str = "",
    hardware: str = "Not provided",
    gpu_info: str = "",
    goal: str = "minimal training experiment",
    llm_client: LLMClient | None = None,
    progress_callback: Callable[[str], None] | None = None,
    user_idea: str = "",
    paper_name: str = "",
    hitl: PipelineHITL | None = None,
    generate_code: bool = True,
    implementation_model: str = "",
    output_dir: str | Path | None = None,
    hitl_thread_id: str | None = None,
    hitl_action: str | None = None,
    hitl_stage: str | None = None,
    hitl_correction: str = "",
    trusted_execution: bool = False,
) -> dict[str, Any]:
    """Run the PaperPilot analysis pipeline.

    Dispatches to the reproduce pipeline based on goal.
    """
    if goal == MAIN_GOAL_DEBUG:
        result: PipelineResult = {
            "pipeline_status": "skipped",
            "llm_attempts": 0,
            "llm_failures": 0,
            "llm_unavailable_clients": [],
            "research_understanding": {},
            "repository_understanding": {},
            "reproduction_plan": {},
            "execution_diagnosis": {},
            "implementation_bundle": {},
            "implementation_model": "",
            "resource_links": [],
            "paper_context": {},
            "paper_info": "",
            "method_info": "",
            "repo_path": "",
            "repo_source": "",
            "generated_repo_path": "",
            "generated_files": [],
            "code_info": "",
            "repo_info": "",
            "env_plan": "",
            "experiment_plan": "",
            "report": "",
            "run_sh": "",
            "errors": [
                "Pipeline skipped under debug goal. Please paste logs in the Debug section for analysis."
            ],
        }
        return result

    if llm_client is None:
        llm_client = LLMClient()

    return run_reproduce_pipeline(
        pdf_path=pdf_path,
        github_url=github_url,
        hardware=hardware,
        gpu_info=gpu_info,
        goal=goal,
        llm_client=llm_client,
        progress_callback=progress_callback,
        user_idea=user_idea,
        paper_name=paper_name,
        hitl=hitl,
        generate_code=generate_code,
        implementation_model=implementation_model,
        output_dir=output_dir,
        hitl_thread_id=hitl_thread_id,
        hitl_action=hitl_action,
        hitl_stage=hitl_stage,
        hitl_correction=hitl_correction,
        trusted_execution=trusted_execution,
    )
