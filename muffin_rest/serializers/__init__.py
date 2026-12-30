"""Select an adapter without importing optional dependencies at startup."""

from dataclasses import is_dataclass

import marshmallow as ma

from .base import Serializer
from .marshmallow import MarshmallowSerializer

__all__ = ("Serializer", "get_serializer")


def get_serializer(schema: type) -> Serializer:
    """Select an adapter for an explicit or generated schema class."""
    if issubclass(schema, ma.Schema):
        return MarshmallowSerializer(schema)

    if is_dataclass(schema):
        try:
            from .mashumaro import MashumaroSerializer
        except ModuleNotFoundError as exc:
            if exc.name != "mashumaro":
                raise
            raise ImportError("Dataclass schemas require muffin-rest[mashumaro]") from exc

        return MashumaroSerializer(schema)

    if hasattr(schema, "model_validate"):
        from pydantic import BaseModel

        from .pydantic import PydanticSerializer

        if issubclass(schema, BaseModel):
            return PydanticSerializer(schema)

    raise TypeError(f"Unsupported schema: {schema!r}")
