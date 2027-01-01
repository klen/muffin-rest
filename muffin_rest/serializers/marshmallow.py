"""Marshmallow adapter, including ORM-aware schemas."""

from __future__ import annotations

from inspect import signature
from typing import Any

from apispec import APISpec
from apispec.ext.marshmallow import MarshmallowPlugin

from .base import Serializer


class MarshmallowSerializer(Serializer):
    def __init__(self, model: type, **options: Any):
        self.model = model
        self.schema = model(**options)
        self.fields = self.schema.fields
        self.dump_fields = self.schema.dump_fields

    def bind(self, **options: Any) -> MarshmallowSerializer:
        return type(self)(self.model, **options)

    def load(self, data: Any, *, many: bool = False, instance: Any = None) -> Any:
        if instance is None:
            return self.schema.load(data, many=many)
        # Only ORM-aware schemas accept the existing instance.
        options = (
            {"instance": instance} if "instance" in signature(self.schema.load).parameters else {}
        )
        return self.schema.load(data, many=many, partial=True, **options)

    def dump(self, data: Any, *, many: bool = False) -> Any:
        return self.schema.dump(data, many=many)

    def json_schema(self) -> dict:
        spec = APISpec(
            title="Schema", version="1", openapi_version="3.0.3", plugins=[MarshmallowPlugin()]
        )
        name = self.model.__name__
        spec.components.schema(name, schema=self.schema)
        return spec.components.schemas[name]
