"""Model capability profiles.

The platform is written once; how much it asks of the model is configured here.
When the company model gets stronger, switch KBE_LLM_PROFILE (or edit a JSON copy)
instead of changing code: larger context budgets, more tools per step, fewer retries.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class ModelProfile(BaseModel):
    name: str
    context_tokens: int = Field(32000, description="Model context window.")
    max_output_tokens: int = 4096
    temperature: float = 0.1
    # json_schema: OpenAI-style response_format; guided_json: vLLM extra body; json_object; prompt: schema in text only
    structured_output: Literal["json_schema", "guided_json", "json_object", "prompt"] = "json_schema"
    native_tools: bool = True  # OpenAI 'tools' function calling
    json_retries: int = 2  # re-ask with the validation error when JSON is invalid
    max_tools_per_step: int = 12  # how many MCP tools the assistant sees at once
    rag_api_k: int = 12  # API members put into a prompt
    rag_doc_k: int = 6  # doc / case / errorfix chunks put into a prompt
    prompt_char_budget: int = 24000  # trim retrieved context to fit
    assistant_max_steps: int = 12


BUILTIN: dict[str, ModelProfile] = {
    "small": ModelProfile(
        name="small",
        context_tokens=16000,
        max_output_tokens=2048,
        structured_output="guided_json",
        native_tools=False,
        json_retries=3,
        max_tools_per_step=6,
        rag_api_k=8,
        rag_doc_k=4,
        prompt_char_budget=12000,
        assistant_max_steps=8,
    ),
    "medium": ModelProfile(name="medium"),
    # Company MaaS / any plain chat-completions endpoint: no guided decoding, no native function calling.
    "maas": ModelProfile(name="maas", structured_output="prompt", native_tools=False, json_retries=3),
    "large": ModelProfile(
        name="large",
        context_tokens=128000,
        max_output_tokens=8192,
        json_retries=1,
        max_tools_per_step=40,
        rag_api_k=30,
        rag_doc_k=12,
        prompt_char_budget=80000,
        assistant_max_steps=30,
    ),
}


def load_profile(name_or_path: str) -> ModelProfile:
    if name_or_path in BUILTIN:
        return BUILTIN[name_or_path].model_copy()
    p = Path(name_or_path)
    if p.exists():
        return ModelProfile.model_validate(json.loads(p.read_text(encoding="utf-8")))
    raise ValueError(f"Unknown LLM profile {name_or_path!r}: use {sorted(BUILTIN)} or a JSON file path")
