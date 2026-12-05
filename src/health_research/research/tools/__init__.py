"""Toolset builder scoped by investigation context policy (spec §11, §12, A23)."""

from __future__ import annotations

from typing import Literal

from pydantic_ai.toolsets import FunctionToolset

from health_research.research.deps import ResearchDeps
from health_research.research.tools.analysis import register_analysis_tools
from health_research.research.tools.delegation import register_delegation_tools
from health_research.research.tools.evidence import register_evidence_tools
from health_research.research.tools.knowledge import register_knowledge_tools
from health_research.research.tools.literature import register_literature_tools
from health_research.research.tools.notebook import register_notebook_tools
from health_research.research.tools.questions import register_question_tools
from health_research.research.tools.records import register_records_tools


def build_toolset(
    context_policy: Literal["informed", "fresh_evidence", "targeted_challenge"],
) -> FunctionToolset[ResearchDeps]:
    """Build the FunctionToolset exposed to the agent for the given context policy."""
    toolset: FunctionToolset[ResearchDeps] = FunctionToolset()
    register_analysis_tools(toolset)
    register_records_tools(toolset)
    register_evidence_tools(toolset)
    register_knowledge_tools(toolset, context_policy=context_policy)
    register_literature_tools(toolset)
    register_notebook_tools(toolset)
    register_delegation_tools(toolset)
    register_question_tools(toolset)
    return toolset
