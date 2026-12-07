from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


MatchProfile = Literal[
    "frontend_pleno",
    "fullstack_front_heavy",
    "fullstack_balanced",
    "fullstack_ai_applied",
    "backend_jr",
    "ai_automation",
]
JobSource = Literal[
    "SerpApi",
    "Gupy",
    "Indeed",
    "LinkedIn",
    "Greenhouse",
    "Lever",
    "Ashby",
    "GitHub",
    "Programathor",
    "Remotar",
    "Workable",
    "SmartRecruiters",
]


class JobPosting(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    id: str
    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    source: JobSource
    url: HttpUrl
    description: str = ""
    location: str = ""
    work_model: str = "Não informado"
    employment_type: str = ""
    posted_at: str | None = None


class MatchResult(BaseModel):
    score: int = Field(ge=0, le=100)
    profile: MatchProfile
    reason: str = Field(min_length=1)
    passed: bool


class TailoredResume(BaseModel):
    target_role: str
    tailored_summary: str
    skill_groups: list[dict[str, Any]]
    experiences: list[dict[str, Any]]
    projects: list[dict[str, Any]]
    education: list[dict[str, Any]]
    certifications_and_courses: list[dict[str, Any]]
    adaptations: list[str]
    application_notes: dict[str, Any]
