"""Shared request and response building blocks."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


def normalise_email(email: str) -> str:
    return email.strip().lower()


class Strict(BaseModel):
    """Request bodies: unknown fields are an error, so typos don't pass silently."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
