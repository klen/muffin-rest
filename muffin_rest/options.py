"""REST Options."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

import marshmallow as ma

from .filters import Filters
from .pagination import LimitOffsetPagination
from .serializers import Serializer, get_serializer
from .sorting import Sorting

if TYPE_CHECKING:
    from .handler import RESTBase
    from .pagination import Pagination


class RESTOptions:
    """Handler Options."""

    name: str = ""
    base_property: str = "name"

    # Pagination
    # ----------

    pagination: Pagination | None = None

    # Filters
    # -------

    # Base class for filters
    filters: Filters
    filters_cls: type[Filters] = Filters

    # Sorting
    # -------

    # Base class for sorting
    sorting: Sorting
    sorting_cls: type[Sorting] = Sorting

    # Serialization/Deserialization
    # -----------------------------

    # Auto generation for schemas
    schema: type | None = None
    serializer: Serializer
    schema_base: type[ma.Schema] = ma.Schema
    schema_fields: ClassVar[dict] = {}
    schema_meta: ClassVar[dict] = {}
    schema_unknown: str = ma.EXCLUDE

    @property
    def fixed_order(self) -> bool:
        """Whether the pagination strategy owns the ordering."""
        return getattr(self.pagination, "fixed_order", False)

    def __init__(self, cls: type[RESTBase]) -> None:
        """Inherit meta options."""
        for base in reversed(cls.mro()):
            if hasattr(base, "Meta"):
                for k, v in base.Meta.__dict__.items():
                    if k == "Schema":
                        raise ValueError("Meta.Schema was removed. Use Meta.schema instead.")
                    if k in {"limit", "limit_min", "limit_max", "limit_total"}:
                        raise ValueError(f"Meta.{k} was removed. Use Meta.pagination instead.")
                    if not k.startswith("_"):
                        if k == "pagination" and isinstance(v, int):
                            if isinstance(v, bool):
                                raise ValueError("Expected a positive page size or None")
                            self.pagination = LimitOffsetPagination(v, total=False)
                            continue
                        setattr(self, k, v)

        if getattr(self, self.base_property, None) is not None:
            self.setup(cls)

    def setup(self, cls: type[RESTBase]) -> None:
        """Setup the options."""
        self.name = self.name or cls.__name__.lower()
        if self.schema is None:
            name = self.name or "Unknown"
            self.schema = type(
                name.title() + "Schema",
                (self.schema_base,),
                dict(self.schema_fields, Meta=self.setup_schema_meta(cls)),
            )

        self.serializer = get_serializer(self.schema)

    def setup_schema_meta(self, _: type[RESTBase]) -> type[Any]:
        """Generate meta for schemas."""
        if "additional" in self.schema_meta:
            raise ValueError(
                "`schema_meta['additional']` is removed in marshmallow 4;"
                " declare the fields in `schema_fields` instead",
            )

        return type(
            "Meta",
            (object,),
            dict({"unknown": self.schema_unknown}, **self.schema_meta),
        )

    def __repr__(self) -> str:
        """Represent self as a string."""
        return f"<Options {self.name}>"
