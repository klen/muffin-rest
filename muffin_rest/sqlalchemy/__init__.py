"""SQLAlchemy Core support."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import marshmallow as ma
import sqlalchemy as sa
from marshmallow_sqlalchemy import ModelConverter
from marshmallow_sqlalchemy import SQLAlchemyAutoSchema as BaseSQLAlchemyAutoSchema

from muffin_rest.errors import APIError
from muffin_rest.handler import RESTHandler, RESTOptions
from muffin_rest.pagination import CursorPagination, seek_query
from muffin_rest.sqlalchemy.filters import SAFilters
from muffin_rest.sqlalchemy.sorting import SASorting

if TYPE_CHECKING:
    from muffin import Request
    from muffin_databases import Plugin as Database

    from muffin_rest.handler import RESTBase


from .types import TVCollection, TVResource

ModelConverter._get_field_name = lambda _, prop_or_column: str(prop_or_column.key)  # type: ignore[assignment]


class SQLAlchemyAutoSchema(BaseSQLAlchemyAutoSchema):
    """Allow partial updates for tables."""

    @ma.pre_load
    def fill_defaults(self, data: Any, *, partial: bool = False, **_: Any) -> Any:
        """Insert default params for SQLAlchemy because databases don't.

        https://github.com/encode/databases/issues/72
        """
        cols_to_fields = {f.attribute or f.name: f for f in self.declared_fields.values()}
        if not partial:
            table = self.opts.table  # type: ignore[]
            for column in table.columns:
                field = cols_to_fields.get(column.name)
                if not field:
                    continue

                data_key = field.data_key or field.name
                if data_key not in data and column.default is not None:
                    value = column.default.arg
                    if callable(value):
                        value = value(column)

                    data[data_key] = field._serialize(
                        value,
                        field.attribute or field.name,
                        None,
                    )

        return data

    @ma.post_load
    def make_instance(self, data: Any, **kwargs: Any) -> Any:
        """Update a table instance."""
        if self.instance is not None:
            instance = dict(self.instance)
            instance.update(data)
            return instance
        return super().make_instance(data, **kwargs)


class SARESTOptions(RESTOptions):
    """Support SQLAlchemy Core."""

    filters_cls = SAFilters
    sorting_cls = SASorting

    # Schema auto generation params
    schema_base = SQLAlchemyAutoSchema

    table: sa.Table
    table_pk: sa.Column
    database: Database

    base_property = "table"

    def setup(self, cls: type[RESTBase]) -> None:
        """Prepare meta options."""
        if self.database is None:
            raise ValueError("'SARESTHandler.Meta.database' is required")

        self.name = self.name or self.table.name
        self.table_pk = getattr(self, "table_pk", None) or self.table.c.id  # pyrefly: ignore[read-only]

        super().setup(cls)
        if isinstance(self.pagination, CursorPagination):
            self.pagination.validate(self.table_pk.key, self.serializer, self.table.c.keys())

    def setup_schema_meta(self, _: type[RESTBase]) -> type[Any]:
        """Prepare a schema."""
        return type(
            "Meta",
            (object,),
            dict(
                {
                    "unknown": self.schema_unknown,
                    "table": self.table,
                    "include_fk": True,
                    "dump_only": (self.table_pk.name,),
                },
                **self.schema_meta,
            ),
        )


class SARESTHandler(RESTHandler[TVResource, TVCollection]):
    """Support SQLAlchemy Core."""

    meta: SARESTOptions  # type: ignore[bad-override]
    meta_class = SARESTOptions

    async def prepare_collection(self, request: Request) -> sa.sql.Select:
        """Initialize Peeewee QuerySet for a binded to the resource model."""
        return self.meta.table.select()

    @property
    def cursor_key(self) -> str:
        return self.meta.table_pk.key

    async def cursor_page(
        self,
        collection: sa.sql.Select,
        keys: tuple[str, ...],
        position: tuple | None,
        *,
        descending: bool,
        limit: int,
    ) -> sa.sql.Select:
        columns = [self.meta.table.c[key] for key in keys]
        query = seek_query(collection.order_by(None), columns, position, descending=descending)
        return query.limit(limit)

    async def count(self, collection: sa.sql.Select) -> int:
        sqs = collection.order_by(None).subquery()
        return await self.meta.database.fetch_val(sa.select(sa.func.count()).select_from(sqs))

    async def slice(self, collection: sa.sql.Select, *, limit: int, offset: int) -> sa.sql.Select:
        return collection.offset(offset).limit(limit)

    async def get(self, request: Request, *, resource: TVResource | None = None) -> Any:
        """Get resource or collection of resources."""
        if resource is not None:
            return await self.dump(request, resource)

        rows = await self.meta.database.fetch_all(self.collection)
        return await self.dump(request, rows, many=True)

    async def prepare_resource(self, request: Request) -> TVResource | None:
        """Load a resource."""
        key = request["path_params"].get("id")
        if not key:
            return None

        qs = self.collection.where(self.meta.table_pk == key)
        resource = await self.meta.database.fetch_one(qs)
        if resource is None:
            raise APIError.NOT_FOUND("Resource not found")
        return cast("TVResource", dict(resource))

    def make_resource(self, data: dict, resource: TVResource | None = None) -> TVResource:
        data.pop(self.meta.table_pk.name, None)
        return super().make_resource(data, resource)

    async def save(
        self, request: Request, resource: TVResource, *, update: bool = False
    ) -> TVResource:
        """Save the given resource."""
        meta = self.meta
        insert_query = meta.table.insert()
        table_pk = meta.table_pk
        if update:
            update_query = self.meta.table.update().where(table_pk == resource[table_pk.name])  # type: ignore[call-overload]
            await meta.database.execute(update_query, resource)

        else:
            resource[table_pk.name] = await meta.database.execute(insert_query, resource)  # type: ignore[call-overload]

        return resource

    async def remove(self, request: Request, resource: TVResource | None = None) -> Any:
        """Remove the given resource."""
        table_pk = self.meta.table_pk
        keys = [resource[table_pk.name]] if resource is not None else await request.data()
        if not keys:
            raise APIError.NOT_FOUND()

        delete = self.meta.table.delete().where(table_pk.in_(cast("list[Any]", keys)))
        await self.meta.database.execute(delete)

    delete = remove
