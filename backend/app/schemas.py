from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, HttpUrl


class AnalyzeRequest(BaseModel):
    repo_url: HttpUrl = Field(..., description="GitHub repository URL")


class AnalyzeResponse(BaseModel):
    project_id: str
    cached: bool
    status: str


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)


class ProjectResponse(BaseModel):
    id: str
    repo_url: str
    repo_key: str
    status: str
    repo_path: str | None = None
    report: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: str
    updated_at: str
