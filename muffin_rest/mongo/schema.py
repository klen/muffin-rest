"""Serialize/deserialize results from mongo db."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import bson
import marshmallow as ma

if TYPE_CHECKING:
    from collections.abc import Mapping


class ObjectId(ma.fields.Field):
    """ObjectID Marshmallow Field."""

    def _deserialize(
        self,
        value: Any,
        attr: str | None,
        data: Mapping[str, Any] | None,
        **kwargs: Any,
    ) -> Any:
        try:
            return bson.ObjectId(value)
        except (ValueError, bson.errors.InvalidId) as exc:
            raise ma.ValidationError("invalid ObjectId `%s`" % value) from exc

    def _serialize(self, value: Any, attr: str | None, obj: Any, **kwargs: Any) -> Any:
        if value is None:
            return ma.missing
        return str(value)


class MongoSchema(ma.Schema):
    """Serialize/deserialize results from mongo."""

    _id = ObjectId(dump_only=True)
