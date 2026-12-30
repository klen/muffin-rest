"""REST Options."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

import marshmallow as ma

from .filters import Filters
from .sorting import Sorting

if TYPE_CHECKING:
    from .handler import RESTBase


class RESTOptions:
    """Handler Options."""

    name: str = ""
    base_property: str = "name"

    # Pagination
    # ----------

    # limit: Paginate results (set to zero for disable pagination)
    limit: int = 0

    # limit_max: Max limit for pagination
    limit_max: int = 0

    # limit_min: Min limit for pagination. Set to 0 to allow returning all rows.
    limit_min: int = 1

    # limit_total: Return total count of results
    limit_total: bool = True

    # Filters
    # -------

    # Base class for filters
    filters_strict: bool = False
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
    Schema: type[ma.Schema]
    schema_base: type[ma.Schema] = ma.Schema
    schema_fields: ClassVar[dict] = {}
    schema_meta: ClassVar[dict] = {}
    schema_unknown: str = ma.EXCLUDE

    def __init__(self, cls: type[RESTBase]) -> None:
        """Inherit meta options."""
        for base in reversed(cls.mro()):
            if hasattr(base, "Meta"):
                for k, v in base.Meta.__dict__.items():
                    if not k.startswith("_"):
                        setattr(self, k, v)

        if getattr(self, self.base_property, None) is not None:
            self.setup(cls)

    def setup(self, cls: type[RESTBase]) -> None:
        """Setup the options."""
        self.name = self.name or cls.__name__.lower()
        if not self.Schema:
            name = self.name or "Unknown"
            self.Schema = type(
                name.title() + "Schema",
                (self.schema_base,),
                dict(self.schema_fields, Meta=self.setup_schema_meta(cls)),
            )

        if not self.limit_max:
            self.limit_max = self.limit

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
