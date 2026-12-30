"""Pagination strategies for collection requests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from .errors import APIError

if TYPE_CHECKING:
    from muffin import Request

    from .handler import RESTBase


class Pagination(Protocol):
    """Reusable, stateless pagination strategy."""

    @property
    def openapi(self) -> list[dict]: ...

    async def apply(
        self, handler: RESTBase, request: Request, collection: Any
    ) -> tuple[Any, dict[str, str]]: ...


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
            limit = int(query.get("limit", self.limit))
            offset = max(0, int(query.get("offset", 0)))
        except ValueError as exc:
            raise APIError.BAD_REQUEST("Pagination params are invalid") from exc
        if limit < 0:
            raise APIError.BAD_REQUEST("Pagination params are invalid")
        return min(max(limit, self.min_limit), self.maximum), offset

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
            {
                "name": "limit",
                "in": "query",
                "schema": {
                    "type": "integer",
                    "minimum": self.min_limit,
                    "maximum": self.maximum,
                    "default": self.limit,
                },
                "description": "The number of items to return",
            },
            {
                "name": "offset",
                "in": "query",
                "schema": {"type": "integer", "minimum": 0, "default": 0},
                "description": "The offset of items to return",
            },
        ]
