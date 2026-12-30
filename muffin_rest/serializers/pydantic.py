"""Pydantic v2 support."""

from functools import partial
from typing import Any

import marshmallow as ma
from pydantic import TypeAdapter, ValidationError

from .base import CodecField, ModelSerializer


class PydanticSerializer(ModelSerializer):
    model: Any

    def build_fields(self) -> dict[str, CodecField]:
        codecs = {}
        for name, field in self.model.model_fields.items():
            adapter = TypeAdapter(field.rebuild_annotation())
            codecs[name] = CodecField(
                adapter.validate_python, partial(adapter.dump_python, mode="json")
            )
        return codecs

    def validate(self, data: dict) -> dict:
        try:
            obj = self.model.model_validate(data, by_name=True)
        except ValidationError as exc:
            errors: dict[str, list[str]] = {}
            for error in exc.errors(include_input=False, include_url=False):
                key = ".".join(map(str, error["loc"])) or "_schema"
                errors.setdefault(key, []).append(error["msg"])
            raise ma.ValidationError(errors) from exc
        return obj.model_dump(mode="python", by_alias=False, include=set(self.fields))

    def encode(self, obj: Any) -> dict:
        if not isinstance(obj, self.model):
            obj = self.model.model_validate(self.attributes(obj), by_name=True)
        return obj.model_dump(mode="json", by_alias=False)

    def json_schema(self) -> dict:
        return self.model.model_json_schema(by_alias=False)
