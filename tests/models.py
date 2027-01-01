"""Explicit schemas shared by the serializer and backend tests."""

from dataclasses import dataclass

from pydantic import BaseModel, Field


@dataclass
class Entry:
    name: str
    count: int
    id: int | str | None = None


class EntryModel(BaseModel):
    name: str
    count: int = Field(ge=0)
    id: int | str | None = None
