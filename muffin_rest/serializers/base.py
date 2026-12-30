"""Serializer contracts and helpers for explicit Python model schemas."""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import copy
from typing import TYPE_CHECKING, Any

import marshmallow as ma
from marshmallow.utils import get_value

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


class Serializer(ABC):
    """Reusable schema adapter. Request-specific options belong to bind()."""

    loads_resource = False
    fields: dict[str, Any]
    dump_fields: dict[str, Any]

    @abstractmethod
    def bind(
        self, *, only: Iterable[str] | None = None, exclude: Iterable[str] = ()
    ) -> Serializer: ...

    @abstractmethod
    def load(self, data: Any, *, many: bool = False, instance: Any = None) -> Any: ...

    @abstractmethod
    def dump(self, data: Any, *, many: bool = False) -> Any: ...

    @abstractmethod
    def json_schema(self) -> dict: ...


class CodecField:
    """Expose scalar codecs to filters and cursor pagination."""

    def __init__(self, decode: Callable, encode: Callable):
        self.decode = decode
        self.encode = encode

    def deserialize(self, value: Any) -> Any:
        try:
            return self.decode(value)
        except (ValueError, TypeError, OverflowError, LookupError) as exc:
            raise ma.ValidationError("Invalid value") from exc

    def serialize(self, name: str, obj: Any) -> Any:
        return self.encode(get_value(obj, name))


class ModelSerializer(Serializer):
    """Validate writes against a full model, applying only submitted changes on update."""

    def __init__(self, model: type):
        self.model = model
        self.fields = self.build_fields()
        self.dump_fields = self.fields.copy()
        self.readers: dict[str, Callable] = {}
        self.selected = set(self.fields)

    def bind(
        self, *, only: Iterable[str] | None = None, exclude: Iterable[str] = ()
    ) -> ModelSerializer:
        if only is None and not exclude:
            return self
        bound = copy(self)
        bound.selected = (set(only) if only is not None else set(self.fields)) - set(exclude)
        return bound

    @abstractmethod
    def build_fields(self) -> dict[str, CodecField]: ...

    @abstractmethod
    def validate(self, data: dict) -> dict: ...

    @abstractmethod
    def encode(self, obj: Any) -> dict: ...

    def attributes(self, obj: Any) -> dict:
        result = {}
        for key in self.fields:
            reader = self.readers.get(key)
            value = reader(obj) if reader else get_value(obj, key, ma.missing)
            if value is not ma.missing:
                result[key] = value
        return result

    def _load(self, data: Any, instance: Any) -> dict:
        if not isinstance(data, dict):
            raise ma.ValidationError({"_schema": ["Expected an object."]})
        # Forward unknown keys to the model's own extra-field policy.
        submitted = {k: v for k, v in data.items() if k in self.selected or k not in self.fields}
        if instance is None:
            values = self.validate(submitted)
            return {k: v for k, v in values.items() if k in self.selected}
        current = self.encode(instance)
        values = self.validate({**current, **submitted})
        return {k: values[k] for k in submitted if k in self.selected and k in values}

    def load(self, data: Any, *, many: bool = False, instance: Any = None) -> Any:
        if not many:
            return self._load(data, instance)
        if instance is not None:
            raise ma.ValidationError({"_schema": ["Expected one object for an update."]})
        result = []
        errors = {}
        for index, item in enumerate(data):
            try:
                result.append(self._load(item, None))
            except ma.ValidationError as exc:
                errors[index] = exc.messages
        if errors:
            raise ma.ValidationError(errors)
        return result

    def dump(self, data: Any, *, many: bool = False) -> Any:
        if many:
            return [self.dump(item) for item in data]
        return {k: v for k, v in self.encode(data).items() if k in self.selected}
