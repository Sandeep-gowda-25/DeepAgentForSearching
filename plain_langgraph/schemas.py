"""Structured output schema.

Passing this as response_format to create_deep_agent makes the agent return
a validated, machine-readable object (result["structured_response"]) instead
of only free-text — useful if this agent ever feeds a Streamlit UI or another
service, rather than just being read by a human.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class TriageResult(BaseModel):
    ticker: str
    pct_change_3d: Optional[float] = Field(
        default=None, description="3-day percent price change."
    )
    severity: Literal["Normal", "Mild", "Moderate", "Severe"]
    likely_cause: Optional[str] = Field(
        default=None, description="1-3 sentence sourced summary of the likely driver."
    )
    escalated: bool = Field(
        default=False, description="Whether escalate_to_compliance was called and approved."
    )
    findings_path: Optional[str] = Field(
        default=None, description="Path to the written findings file, e.g. findings/NVDA.md"
    )
