"""Pipeline stages written as Pydantic AI agents (llm/agent.py): the output type and its checks live here, the
prompt text in prompts/*.md. The selection stage (选型) is the first; others move over once it proves itself."""

from __future__ import annotations

from kbe_shared.llm.agent import prompted
from pydantic_ai import Agent

from .schemas import Approach

# Approach validates itself (a recommended option must exist and must not be one judged infeasible)
approach = Agent(output_type=prompted(Approach), name="approach")
