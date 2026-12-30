"""Support API filters."""

from __future__ import annotations

import operator
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Iterable, Mapping

import marshmallow as ma
from asgi_tools._compat import json_loads

from .errors import APIError
from .utils import Mutate, Mutator

if TYPE_CHECKING:
    from muffin import Request

    from muffin_rest.types import TFilterOps, TFilterValue


FILTERS_PARAM = "where"


class Filter(Mutate):
    """Base filter class."""

    operators: ClassVar[dict[str, Callable]] = {
        "$lt": operator.lt,
        "$le": operator.le,
        "$gt": operator.gt,
        "$ge": operator.ge,
        "$eq": operator.eq,
        "$ne": operator.ne,
        "$like": lambda v, c: c in v,
        # List ops
        "$in": lambda v, c: v in c,
        "$nin": lambda v, c: v not in c,
        # Logic ops
        "$or": lambda v, c: any(f(v, x) for f, x in c),
        "$and": lambda v, c: all(f(v, x) for f, x in c),
        "$not": lambda v, c: not all(f(v, x) for f, x in c),
        "$nor": lambda v, c: not any(f(v, x) for f, x in c),
    }
    operators["<"] = operators["$lt"]
    operators["<="] = operators["$lte"] = operators["$le"]
    operators[">"] = operators["$gt"]
    operators[">="] = operators["$gte"] = operators["$ge"]
    operators["=="] = operators["$eq"]
    operators["!="] = operators["$ne"]
    operators["<<"] = operators["$in"]

    list_ops: Iterable[str] = ("$in", "<<", "$nin")
    logic_ops: Iterable[str] = ("$or", "$and", "$not", "$nor")

    schema_field: ma.fields.Field = ma.fields.Raw()
    default_operator = "$eq"

    def __init__(
        self,
        name: str,
        *,
        schema_field: ma.fields.Field | None = None,
        operator: str | None = None,
        **meta: Any,
    ) -> None:
        """Initialize filter.

        :param name: The filter's name
        :param attr: Column/Property name.
        :param fields: Marshmallow Field instance

        """
        super(Filter, self).__init__(name, **meta)
        self.schema_field = schema_field or self.schema_field
        self.default_operator = operator or self.default_operator

    async def apply(
        self, collection: Any, data: Mapping[str, Any] | None = None, **ctx: Any
    ) -> tuple[TFilterOps | None, Any]:
        """Filter given collection."""
        if not data:
            return None, collection

        try:
            ops = self.parse(data)
        except ma.ValidationError:
            return None, collection

        if ops:
            collection = await self.filter(collection, *ops, **ctx)

        return ops, collection

    def condition(self, *ops: TFilterValue) -> Any:
        """Build a predicate from the given ops."""
        return lambda obj: all(op(get_value(obj, self.name), val) for op, val in ops)

    async def filter(self, collection: Any, *ops: TFilterValue, **ctx: Any) -> Any:
        """Apply the filter to collection (subclasses narrow the collection type)."""
        condition = self.condition(*ops)
        return [item for item in collection if condition(item)]

    def parse(self, data: Mapping[str, Any]) -> TFilterOps:
        """Parse operator and value from filter's data."""
        value = data.get(self.name, ma.missing)
        return tuple(self._parse(value))

    def validate_operators(self, value: Any) -> None:
        """Reject unknown operators, including those nested in logical expressions."""
        if not isinstance(value, dict):
            return
        if not value or value.keys() - self.operators.keys():
            raise APIError.BAD_REQUEST("Invalid filter operator", field=self.name)
        for op, items in value.items():
            if op in self.logic_ops and isinstance(items, list):
                for item in items:
                    self.validate_operators(item)

    def _parse(self, value: Any) -> Iterable[TFilterValue]:
        deserialize = self.schema_field.deserialize
        if isinstance(value, dict):
            for op, val in value.items():
                operator = self.operators.get(op)
                if operator is None:
                    continue

                if (op in self.list_ops or op in self.logic_ops) and not isinstance(val, list):
                    raise ma.ValidationError("Expected an array")

                if op in self.list_ops:
                    yield operator, [deserialize(v) for v in val]

                elif op in self.logic_ops:
                    yield operator, [t for v in val for t in tuple(self._parse(v))]

                else:
                    yield operator, deserialize(val)

        else:
            yield (self.operators[self.default_operator], deserialize(value))


class MultiFilter(Filter):
    """Apply one filter to several names."""

    params: tuple[Any, ...]
    filters: dict[str, Filter]

    def __init__(self, name: str, *, filters: Iterable[Any] = (), **meta: Any) -> None:
        """Initialize the filter."""
        super().__init__(name, **meta)
        self.params = tuple(filters)
        self.filters = {}

    async def apply(  # type: ignore[bad-override]
        self, collection: Any, data: Mapping[str, Any] | None = None, **ctx: Any
    ) -> tuple[dict[str, TFilterOps] | None, Any]:
        """Filter given collection."""
        values = data.get(self.name) if data else None
        if not isinstance(values, dict):
            return None, collection

        ops = {}
        for name, flt in self.filters.items():
            if name not in values:
                continue
            try:
                flt_ops = flt.parse(values)
            except ma.ValidationError:
                continue
            if flt_ops:
                ops[name] = flt_ops

        if not ops:
            return None, collection

        return ops, await self.filter(collection, ops, **ctx)

    async def filter(  # type: ignore[bad-override]
        self, collection: Any, ops: Mapping[str, TFilterOps], **ctx: Any
    ) -> Any:
        """Apply child filters (AND by default)."""
        for name, flt_ops in ops.items():
            collection = await self.filters[name].filter(collection, *flt_ops, **ctx)
        return collection


class Filters(Mutator[Filter]):
    """Build filters for handlers."""

    MUTATE_CLASS = Filter
    mutations: Mapping[str, Filter]

    async def apply(
        self, request: Request, collection: Any, **ctx: Any
    ) -> tuple[Any, dict[str, Any]]:
        """Filter the given collection."""
        raw_data = request.url.query.get(FILTERS_PARAM)
        if raw_data is None:
            return collection, {}

        strict = self.handler.meta.filters_strict
        try:
            data = json_loads(raw_data)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            if strict:
                raise APIError.BAD_REQUEST("Expected a JSON object in where")
            if self.handler._api is not None:
                self.handler._api.logger.warning("Invalid where parameter")
            return collection, {}

        if strict:
            self.validate_fields(data, self.mutations)

        filters = {}
        for name, flt in self.mutations.items():
            if name in data:
                ops, collection = await flt.apply(collection, data=data, **ctx)
                if strict:
                    self.validate_result(flt, ops, data[name])
                filters[name] = ops

        return collection, filters

    @staticmethod
    def validate_result(flt: Filter, ops: Any, value: Any) -> None:
        """MultiFilter can skip individual invalid fields."""
        if not ops or (isinstance(flt, MultiFilter) and ops.keys() != value.keys()):
            raise APIError.BAD_REQUEST("Invalid filter value", field=flt.name)

    @staticmethod
    def validate_fields(data: dict, fields: Mapping[str, Filter]) -> None:
        """Check field names and operators before applying strict filters."""
        for name, value in data.items():
            flt = fields.get(name)
            if flt is None:
                raise APIError.BAD_REQUEST("Unknown filter", field=name)
            if isinstance(flt, MultiFilter):
                if not isinstance(value, dict):
                    raise APIError.BAD_REQUEST("Invalid filter value", field=name)
                Filters.validate_fields(value, flt.filters)
            else:
                flt.validate_operators(value)

    def convert(self, obj: Any, **meta: Any) -> Filter | None:
        """Convert params to filters."""
        if isinstance(obj, MultiFilter):
            return self.convert_multi(obj)

        if isinstance(obj, self.MUTATE_CLASS):
            return obj

        field = meta.pop("field", None) or obj
        schema_field = meta.pop("schema_field", None)
        if schema_field is None and field:
            schema_field = self.handler.meta.Schema._declared_fields.get(field)
        return self.MUTATE_CLASS(obj, field=field, schema_field=schema_field, **meta)

    def convert_multi(self, multi: MultiFilter) -> MultiFilter:
        """Bind a single filter for each config entry."""
        for param in multi.params:
            obj, meta = param if isinstance(param, tuple) else (param, {})
            flt = self.convert(obj, **meta)
            if flt:
                multi.filters[flt.name] = flt
        return multi

    @property
    def openapi(self) -> dict:
        """Prepare OpenAPI params."""
        return {
            "name": FILTERS_PARAM,
            "in": "query",
            "description": str(self),
            "content": {"application/json": {"schema": {"type": "object"}}},
        }


def get_value(obj: Any, name: str) -> Any:
    """Get value from object by name."""
    if isinstance(obj, dict):
        return obj.get(name)

    return getattr(obj, name, obj)
