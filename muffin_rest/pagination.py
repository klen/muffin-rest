"""Pagination strategies for collection requests."""

from __future__ import annotations

import base64
import json
import operator
from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING, Any, Protocol

import marshmallow as ma

from .errors import APIError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from muffin import Request

    from .handler import RESTBase


class Pagination(Protocol):
    """Reusable, stateless pagination strategy."""

    @property
    def openapi(self) -> list[dict]: ...

    async def apply(
        self, handler: RESTBase, request: Request, collection: Any
    ) -> tuple[Any, dict[str, str]]: ...


def _page_size(request: Request, default: int, minimum: int, maximum: int) -> int:
    try:
        limit = int(request.url.query.get("limit", default))
    except ValueError as exc:
        raise APIError.BAD_REQUEST("Pagination params are invalid") from exc
    if limit < 0:
        raise APIError.BAD_REQUEST("Pagination params are invalid")
    return min(max(limit, minimum), maximum)


def _limit_param(default: int, minimum: int, maximum: int) -> dict:
    return {
        "name": "limit",
        "in": "query",
        "schema": {"type": "integer", "minimum": minimum, "maximum": maximum, "default": default},
        "description": "The number of items to return",
    }


@dataclass(frozen=True)
class LimitOffsetPagination:
    """Paginate a filtered collection, optionally counting all matching records."""

    limit: int = 20
    min_limit: int = 1
    max_limit: int | None = None
    total: bool = True

    def __post_init__(self) -> None:
        if self.limit <= 0 or not 0 <= self.min_limit <= self.limit <= self.maximum:
            raise ValueError("Expected 0 <= min_limit <= limit <= max_limit and a positive limit")

    @property
    def maximum(self) -> int:
        return self.limit if self.max_limit is None else self.max_limit

    def parse(self, request: Request) -> tuple[int, int]:
        """Parse and bound the requested page."""
        query = request.url.query
        try:
            offset = max(0, int(query.get("offset", 0)))
        except ValueError as exc:
            raise APIError.BAD_REQUEST("Pagination params are invalid") from exc
        return _page_size(request, self.limit, self.min_limit, self.maximum), offset

    async def apply(
        self, handler: RESTBase, request: Request, collection: Any
    ) -> tuple[Any, dict[str, str]]:
        """Return the page and its response headers."""
        limit, offset = self.parse(request)
        if not limit:
            return collection, {}

        headers = {"x-limit": str(limit), "x-offset": str(offset)}
        if self.total:
            headers["x-total"] = str(await handler.count(collection))
        return await handler.slice(collection, limit=limit, offset=offset), headers

    @property
    def openapi(self) -> list[dict]:
        """Describe the configured bounds and defaults."""
        return [
            _limit_param(self.limit, self.min_limit, self.maximum),
            {
                "name": "offset",
                "in": "query",
                "schema": {"type": "integer", "minimum": 0, "default": 0},
                "description": "The offset of items to return",
            },
        ]


@dataclass(frozen=True)
class CursorPagination:
    """Forward keyset pagination on one non-null field and the primary key."""

    fixed_order = True
    ordering: str | None = None
    limit: int = 20
    max_limit: int | None = None

    def __post_init__(self) -> None:
        if self.limit <= 0 or (self.max_limit is not None and self.max_limit < self.limit):
            raise ValueError("Expected 0 < limit <= max_limit")
        if self.ordering is not None and not self.ordering.removeprefix("-").isidentifier():
            raise ValueError("Expected a field name optionally prefixed with '-'")

    @property
    def openapi(self) -> list[dict]:
        return [
            _limit_param(self.limit, 1, self.max_limit or self.limit),
            {
                "name": "cursor",
                "in": "query",
                "schema": {"type": "string"},
                "description": "X-Next-Cursor from the preceding page",
            },
        ]

    def decode(self, token: str, keys: tuple[str, ...], fields: dict) -> tuple:
        """Restore typed values using the same schema as the outgoing cursor."""
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            data = json.loads(raw)
            if not isinstance(data, list) or len(data) != len(keys) + 1 or data[0] != self.ordering:
                raise APIError.BAD_REQUEST("Invalid cursor")
            if any(type(value) not in (str, int, float, bool) for value in data[1:]):
                raise APIError.BAD_REQUEST("Invalid cursor")
            return tuple(
                fields[key].deserialize(value) for key, value in zip(keys, data[1:], strict=True)
            )
        except (ValueError, TypeError, OverflowError, RecursionError, ma.ValidationError) as exc:
            raise APIError.BAD_REQUEST("Invalid cursor") from exc

    async def apply(
        self, handler: RESTBase, request: Request, collection: Any
    ) -> tuple[Any, dict[str, str]]:
        query = request.url.query
        if "sort" in query or "offset" in query:
            raise APIError.BAD_REQUEST("Cursor pagination does not accept sort or offset")
        limit = _page_size(request, self.limit, 1, self.max_limit or self.limit)
        keys = self.keys(handler)
        order = self.ordering or handler.cursor_key
        token = query.get("cursor")
        position = None
        if token is not None:
            position = self.decode(token, keys, handler.meta.Schema().dump_fields)
        page = await handler.cursor_page(
            collection, keys, position, descending=order.startswith("-"), limit=limit + 1
        )
        return page, {"x-limit": str(limit)}

    def keys(self, handler: RESTBase) -> tuple[str, ...]:
        pk = handler.cursor_key
        name = (self.ordering or pk).removeprefix("-")
        return (pk,) if name == pk else (name, pk)

    def process(self, handler: RESTBase, data: Iterable, headers: dict[str, str]) -> list:
        """Trim the lookahead row and encode the last visible row before field selection."""
        limit = int(headers["x-limit"])
        rows = list(islice(data, limit + 1))
        if len(rows) > limit:
            rows.pop()
            keys = self.keys(handler)
            fields = handler.meta.Schema().dump_fields
            if not all(key in fields for key in keys):
                raise ValueError(f"Cursor fields must be available in the schema: {keys}")
            values = [fields[key].serialize(key, rows[-1]) for key in keys]
            if any(value is None for value in values):
                raise ValueError("Cursor fields must be non-null")
            raw = json.dumps([self.ordering, *values], allow_nan=False).encode()
            headers["x-next-cursor"] = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        return rows


def seek_query(query: Any, columns: list, position: tuple | None, *, descending: bool) -> Any:
    """Apply a lexicographic boundary to a Peewee or SQLAlchemy query."""
    if position is not None:
        compare = operator.lt if descending else operator.gt
        predicate = compare(columns[-1], position[-1])
        if len(columns) == 2:
            field = columns[0]
            predicate = compare(field, position[0]) | ((field == position[0]) & predicate)
        query = query.where(predicate)
    return query.order_by(*(column.desc() if descending else column.asc() for column in columns))
