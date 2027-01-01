"""Mashumaro codecs for ordinary dataclasses."""

from dataclasses import asdict, fields
from typing import Any, get_type_hints

import marshmallow as ma
from mashumaro.codecs.basic import BasicDecoder, BasicEncoder
from mashumaro.exceptions import MissingField
from mashumaro.jsonschema import build_json_schema

from .base import CodecField, ModelSerializer


class MashumaroSerializer(ModelSerializer):
    def __init__(self, model: type):
        super().__init__(model)
        self.decoder = BasicDecoder(model)
        self.encoder = BasicEncoder(model)

    def build_fields(self) -> dict[str, CodecField]:
        hints = get_type_hints(self.model, include_extras=True)
        return {
            f.name: CodecField(
                BasicDecoder(hints[f.name]).decode, BasicEncoder(hints[f.name]).encode
            )
            for f in fields(self.model)
            if f.init
        }

    def validate(self, data: dict) -> dict:
        try:
            obj = self.decoder.decode(data)
        except (MissingField, ValueError, TypeError, OverflowError) as exc:
            name = getattr(exc, "field_name", "_schema")
            message = (
                "Missing required field." if isinstance(exc, MissingField) else "Invalid value."
            )
            raise ma.ValidationError({name: [message]}) from exc
        return asdict(obj)

    def encode(self, obj: Any) -> dict:
        if not isinstance(obj, self.model):
            values = self.attributes(obj)
            for name, value in values.items():
                if isinstance(value, (dict, list)):
                    values[name] = self.fields[name].deserialize(value)
            obj = self.model(**values)
        return self.encoder.encode(obj)

    def json_schema(self) -> dict:
        return build_json_schema(self.model).to_dict()
