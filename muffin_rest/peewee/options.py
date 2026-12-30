from __future__ import annotations

from typing import TYPE_CHECKING, Any, Generic, cast

import peewee as pw
from marshmallow_peewee import ModelSchema
from marshmallow_peewee.types import TVModel

from muffin_rest.options import RESTOptions
from muffin_rest.pagination import CursorPagination

if TYPE_CHECKING:
    from peewee_aio import Manager

    from muffin_rest.handler import RESTBase

from .filters import PWFilters
from .sorting import PWSorting


class PWRESTOptions(RESTOptions, Generic[TVModel]):
    """Support Peewee."""

    # Base filters class
    filters_cls = PWFilters

    # Base sorting class
    sorting_cls = PWSorting

    Schema: type[ModelSchema]  # type: ignore[override]

    # Schema auto generation params
    schema_base = ModelSchema

    base_property: str = "model"

    model: type[TVModel]
    model_pk: pw.Field

    manager: Manager

    # Recursive delete
    delete_recursive = False

    def setup(self, cls: type[RESTBase]) -> None:
        """Prepare meta options."""
        meta = self.model._meta  # type: ignore[]
        self.name = self.name or meta.table_name.lower()
        self.model_pk = cast("pw.Field", getattr(self, "model_pk", None) or meta.primary_key)
        manager = getattr(self, "manager", getattr(self.model, "_manager", None))
        if manager is None:
            raise RuntimeError("Peewee-AIO ORM Manager is not available")

        self.manager = manager

        super().setup(cls)
        if isinstance(self.pagination, CursorPagination):
            if isinstance(self.model_pk, pw.CompositeKey) or not self.model_pk:
                raise ValueError("CursorPagination requires a single primary key")
            self.pagination.validate(self.model_pk.name, self.Schema, meta.fields)

    def setup_schema_meta(self, _: type[RESTBase]) -> type[Any]:
        """Prepare a schema."""
        return type(
            "Meta",
            (object,),
            dict(
                {"unknown": self.schema_unknown, "model": self.model},
                **self.schema_meta,
            ),
        )
