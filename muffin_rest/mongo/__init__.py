"""Mongo DB support."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import bson
from bson.errors import InvalidId

from muffin_rest.errors import APIError
from muffin_rest.handler import RESTHandler, RESTOptions
from muffin_rest.mongo.filters import MongoFilters
from muffin_rest.mongo.schema import MongoSchema, ObjectId
from muffin_rest.mongo.sorting import MongoSorting
from muffin_rest.mongo.utils import MongoChain
from muffin_rest.pagination import CursorPagination
from muffin_rest.serializers.base import ModelSerializer

from .types import TVCollection, TVResource

if TYPE_CHECKING:
    from motor import motor_asyncio as motor
    from muffin import Request

    from muffin_rest.handler import RESTBase


class MongoRESTOptions(RESTOptions):
    """Support Mongo DB."""

    filters_cls = MongoFilters
    sorting_cls = MongoSorting
    schema_base = MongoSchema

    aggregate: list | None = None  # Support aggregation. Set to pipeline.
    collection_id: str = "_id"
    collection: motor.AsyncIOMotorCollection

    base_property: str = "collection"

    def setup(self, cls: type[RESTBase]) -> None:
        """Prepare meta options."""
        if self.collection is None:
            raise RuntimeError("MongoResthandler.Meta.collection is required")
        self.name = getattr(self, "name", self.collection.name.lower())
        self.name = self.name or self.collection.name.lower()
        super().setup(cls)
        if isinstance(self.serializer, ModelSerializer):
            key = self.collection_id
            self.serializer.dump_fields[key] = ObjectId()
            if "id" in self.serializer.fields:
                self.serializer.readers["id"] = lambda row: str(row[key]) if key in row else None
        if isinstance(self.pagination, CursorPagination):
            self.pagination.validate(self.collection_id, self.serializer)


class MongoRESTHandler(RESTHandler[TVResource, TVCollection]):
    """Support Mongo DB."""

    meta: MongoRESTOptions  # type: ignore[bad-override]
    meta_class = MongoRESTOptions

    async def prepare_collection(self, request: Request) -> MongoChain:
        """Initialize Peeewee QuerySet for a binded to the resource model."""
        return MongoChain(self.meta.collection)

    @property
    def cursor_key(self) -> str:
        return self.meta.collection_id

    async def cursor_page(
        self,
        collection: MongoChain,
        keys: tuple[str, ...],
        position: tuple | None,
        *,
        descending: bool,
        limit: int,
    ) -> Any:
        sorting = [(key, -1 if descending else 1) for key in keys]
        boundary = None
        if position is not None:
            op = "$lt" if descending else "$gt"
            boundary = {keys[-1]: {op: position[-1]}}
            if len(keys) == 2:
                boundary = {
                    "$or": [
                        {keys[0]: {op: position[0]}},
                        {keys[0]: position[0], **boundary},
                    ]
                }
        if self.meta.aggregate:
            pipeline = list(map(dict, self.meta.aggregate))
            if boundary:
                pipeline.append({"$match": boundary})
            pipeline.extend([{"$sort": dict(sorting)}, {"$limit": limit}])
            return collection.aggregate(pipeline)
        if boundary:
            collection.find(boundary)
        collection.sort(sorting)
        return collection.limit(limit)

    async def count(self, collection: MongoChain) -> int:
        if self.meta.aggregate:
            pipeline = [*map(dict, self.meta.aggregate), {"$count": "total"}]
            counts = await collection.aggregate(pipeline).to_list(None)
            return counts[0]["total"] if counts else 0
        return await collection.count()

    async def slice(self, collection: MongoChain, *, limit: int, offset: int) -> Any:
        if self.meta.aggregate:
            pipeline = [*map(dict, self.meta.aggregate), {"$skip": offset}, {"$limit": limit}]
            return collection.aggregate(pipeline)
        return collection.skip(offset).limit(limit)

    async def get(self, request: Request, *, resource: TVResource | None = None) -> Any:
        """Get resource or collection of resources."""
        if resource is not None:
            return await self.dump(request, resource)

        docs = await self.collection.to_list(None)
        return await self.dump(request, docs, many=True)

    async def prepare_resource(self, request: Request) -> TVResource | None:
        """Load a resource."""
        key = request["path_params"].get("id")
        if not key:
            return None

        try:
            resource = await self.collection.find_one(
                {self.meta.collection_id: bson.ObjectId(key)},
            )
        except InvalidId as exc:
            raise APIError.NOT_FOUND() from exc

        if resource is None:
            raise APIError.NOT_FOUND()
        return resource

    def make_resource(self, data: dict, resource: TVResource | None = None) -> TVResource:
        if isinstance(self.meta.serializer, ModelSerializer):
            data.pop("id", None)
        data.pop(self.meta.collection_id, None)
        return super().make_resource(data, resource)

    async def save(
        self, request: Request, resource: TVResource, *, update: bool = False
    ) -> TVResource:
        """Save the given resource."""
        meta = self.meta
        collection_id = meta.collection_id
        if update:
            await self.collection.replace_one({collection_id: resource[collection_id]}, resource)

        else:
            updated = await meta.collection.insert_one(resource)
            resource[collection_id] = updated.inserted_id

        return resource

    async def delete(self, request: Request, resource: TVResource | None = None) -> Any:
        """Remove the given resource(s)."""
        meta = self.meta
        oids = (
            [resource[meta.collection_id]]
            if resource is not None
            else cast("list[str]", await request.data())
        )
        if not oids:
            raise APIError.NOT_FOUND()

        if not isinstance(oids, list):
            raise APIError.BAD_REQUEST()

        oids = [bson.ObjectId(idx) for idx in oids]
        await meta.collection.delete_many({meta.collection_id: {"$in": oids}})
