"""Support for Peewee ORM (https://github.com/coleifer/peewee)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import marshmallow as ma
from apispec.ext.marshmallow import MarshmallowPlugin
from marshmallow_peewee import ForeignKey
from peewee import CompositeKey, PeeweeException
from peewee_aio.model import AIOModel

from muffin_rest.errors import APIError
from muffin_rest.handler import RESTBase
from muffin_rest.pagination import seek_query
from muffin_rest.peewee.openapi import PeeweeOpenAPIMixin
from muffin_rest.peewee.utils import id_to_composite_keys

from .options import PWRESTOptions
from .schemas import EnumField
from .types import TVCollection, TVResource

if TYPE_CHECKING:
    from muffin import Request


# TODO: Patch apispec.MarshmallowPlugin to support ForeignKeyField
MarshmallowPlugin.Converter.field_mapping[ForeignKey] = ("integer", None)

assert issubclass(EnumField, ma.fields.Field)  # just register EnumField


class PWRESTHandler(PeeweeOpenAPIMixin, RESTBase[TVResource, TVCollection]):
    """Support Peeweee."""

    if TYPE_CHECKING:
        resource: TVResource
        meta: PWRESTOptions[TVResource]  # type: ignore[override]

    meta_class = PWRESTOptions[TVResource]  # pyrefly: ignore[invalid-type-var]

    # NOTE: there is not a default sorting for peewee (conflict with muffin-admin)
    async def prepare_collection(self, request: Request) -> TVCollection:
        """Initialize Peeewee QuerySet for a binded to the resource model."""
        return cast("TVCollection", self.meta.model.select())

    async def prepare_resource(self, request: Request) -> TVResource | None:
        """Load a resource."""
        key = request["path_params"].get("id")
        if not key:
            return None

        meta = self.meta
        model_pk = meta.model_pk

        try:
            if isinstance(model_pk, CompositeKey):
                keys = id_to_composite_keys(model_pk, key)
                where = []
                for name, value in keys.items():
                    field = getattr(meta.model, name)
                    where.append(field == field.python_value(value))
                query = self.collection.where(*where)
            else:
                query = self.collection.where(model_pk == model_pk.python_value(key))

            resource = await meta.manager.fetchone(query)

        except PeeweeException:
            resource = None

        except (TypeError, ValueError, AttributeError) as exc:
            raise APIError.BAD_REQUEST("Invalid resource ID") from exc

        if resource is None:
            raise APIError.NOT_FOUND("Resource not found")

        return cast("TVResource", resource)

    @property
    def cursor_key(self) -> str:
        return self.meta.model_pk.name

    async def cursor_page(
        self,
        collection: TVCollection,
        keys: tuple[str, ...],
        position: tuple | None,
        *,
        descending: bool,
        limit: int,
    ) -> TVCollection:
        columns = [self.meta.model._meta.fields[key] for key in keys]
        query = seek_query(collection, columns, position, descending=descending)
        return query.limit(limit)

    async def count(self, collection: TVCollection) -> int:
        cqs = collection.order_by()
        if cqs._group_by:  # type: ignore[misc]
            cqs._returning = cqs._group_by  # type: ignore[misc]
            cqs._having = None  # type: ignore[misc]
        return await self.meta.manager.count(cqs)

    async def slice(self, collection: TVCollection, *, limit: int, offset: int) -> TVCollection:
        return collection.offset(offset).limit(limit)

    async def get(self, request: Request, *, resource: TVResource | None = None) -> Any:
        """Get resource or collection of resources."""
        if resource is not None:
            return await self.dump(request, resource)

        resources = await self.meta.manager.fetchall(self.collection)
        return await self.dump(request, cast("list[TVResource]", resources), many=True)

    def make_resource(
        self, data: dict | TVResource, resource: TVResource | None = None
    ) -> TVResource:
        if not isinstance(data, dict):
            return data
        pk = self.meta.model_pk
        if not isinstance(pk, CompositeKey) and pk.auto_increment:
            data.pop(pk.name, None)
        if resource is None:
            return self.meta.model(**data)
        for key, value in data.items():
            setattr(resource, key, value)
        return resource

    async def save(
        self, request: Request, resource: TVResource, *, update: bool = False
    ) -> TVResource:
        """Save the given resource."""
        meta = self.meta
        manager = meta.manager
        if issubclass(meta.model, AIOModel):
            await resource.save(force_insert=not update)  # pyrefly: ignore[not-async]
        else:
            await manager.save(resource, force_insert=not update)

        return resource

    async def remove(self, request: Request, resource: TVResource | None = None) -> Any:
        """Remove the given resource."""
        meta = self.meta
        if resource is not None:
            resources = [resource]

        else:
            data = await request.data()
            if not data:
                return

            resources = await meta.manager.fetchall(self.collection.where(meta.model_pk << data))  # type: ignore[]

        if not resources:
            raise APIError.NOT_FOUND()

        is_aiomodel = issubclass(meta.model, AIOModel)
        if is_aiomodel:
            for res in resources:
                await res.delete_instance(recursive=meta.delete_recursive)  # pyrefly: ignore[not-async]
        else:
            for res in resources:
                await meta.manager.delete_instance(res, recursive=meta.delete_recursive)

        return resource.get_id() if resource is not None else [r.get_id() for r in resources]

    async def delete(self, request: Request, resource: TVResource | None = None) -> Any:
        return await self.remove(request, resource)
