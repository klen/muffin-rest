"""Base class for API REST Handlers."""

import abc
import inspect
from typing import Any, ClassVar, Generic, Iterable, Literal, Sequence, cast, overload

import marshmallow as ma
from asgi_tools.response import ResponseJSON, parse_response
from http_router.types import TMethodsArg
from muffin import Request
from muffin.handler import Handler, HandlerMeta

from muffin_rest import openapi
from muffin_rest.api import API
from muffin_rest.errors import APIError
from muffin_rest.filters import Filter
from muffin_rest.serializers import Serializer
from muffin_rest.sorting import Sort
from muffin_rest.types import TSchemaRes

from .errors import HandlerNotBindedError
from .options import RESTOptions
from .pagination import Page
from .types import TVCollection, TVResource


class RESTHandlerMeta(HandlerMeta):
    """Create class options."""

    def __new__(
        mcs: type["RESTHandlerMeta"], name: str, bases: tuple[type, ...], params: dict[str, Any]
    ) -> Any:
        """Prepare options for the handler."""
        kls = cast(
            "type[RESTBase]",
            super().__new__(mcs, name, bases, params),  # type: ignore[bad-argument-type]
        )
        kls.meta = kls.meta_class(kls)

        if getattr(kls.meta, kls.meta_class.base_property, None) is not None:
            kls.meta.filters = kls.meta.filters_cls(kls, kls.meta.filters)
            kls.meta.sorting = kls.meta.sorting_cls(kls, kls.meta.sorting)

        return kls


class RESTBase(Handler, Generic[TVResource, TVCollection], metaclass=RESTHandlerMeta):
    """Load/save resources."""

    # Handlers configure it per class (see `__route__`), while asgi-tools only annotates it.
    methods: ClassVar[TMethodsArg | None] = (  # pyrefly: ignore[bad-override]
        "get",
        "post",
        "put",
        "delete",
    )

    auth: Any
    resource: TVResource
    collection: TVCollection

    meta: RESTOptions
    meta_class: type[RESTOptions] = RESTOptions
    _api: API | None = None

    page: Page | None = None
    filters: dict[str, Any] | None = None
    sorting: dict[str, Any] | None = None

    class Meta:
        """Tune the handler."""

        # Define allowed resource sorting params
        sorting: Sequence[str | tuple[str, dict] | Sort] = ()

        # Resource filters
        filters: Sequence[str | tuple[str, dict] | Filter] = ()

        # Serialize/Deserialize Schema class
        schema: type | None = None

    @classmethod
    def __route__(
        cls,
        router: Any,
        *paths: str,
        methods: TMethodsArg | None = None,
        hosts: Any = None,
        **params: Any,
    ) -> Any:
        """Bind the class to the given router."""
        methods = methods or cls.methods
        if paths:
            router.bind(cls, *paths, methods=methods, hosts=hosts, **params)

        else:
            router.bind(cls, f"/{cls.meta.name}", methods=methods, hosts=hosts, **params)
            router.bind(cls, f"/{cls.meta.name}/{{id}}", methods=methods, hosts=hosts, **params)

        for _, method in inspect.getmembers(cls, lambda m: hasattr(m, "__route__")):
            paths, methods, hosts = method.__route__
            router.bind(cls, *paths, methods=methods, hosts=hosts, method_name=method.__name__)

        return cls

    async def __call__(self, request: Request, *, method_name: str | None = None, **_: Any) -> Any:
        """Dispatch the given request by HTTP method."""
        self.auth = await self.authorize(request)

        meta = self.meta

        self.collection = await self.prepare_collection(request)
        resource = await self.prepare_resource(request)
        method = getattr(self, method_name or request.method.lower())
        if not (request.method == "GET" and resource is None and not method_name):
            return await method(request, resource=resource)

        # Filter collection
        self.collection, self.filters = await self.filter(request, self.collection)

        # Sort collection
        if not meta.fixed_order:
            self.collection, self.sorting = await self.sort(request, self.collection)

        # Paginate the collection
        if meta.pagination is not None:
            self.collection, self.page = await meta.pagination.apply(self, request, self.collection)

        response = await method(request)

        if self.page is not None:
            response = parse_response(response)
            self.page.process_headers(response.headers)

        return response

    @property
    def api(self) -> API:
        """Check if the handler is binded to an API."""
        if self._api is None:
            raise HandlerNotBindedError
        return self._api

    async def authorize(self, request: Request) -> Any:
        """Default authorization method. Proxy auth to self.api."""
        auth = await self.api.authorize(request)
        if not auth:
            raise APIError.UNAUTHORIZED()
        return auth

    # Prepare data
    # ------------
    @abc.abstractmethod
    async def prepare_collection(self, request: Request) -> Any:
        """Prepare a collection of resources. Create queryset, db cursor and etc."""
        raise NotImplementedError

    async def prepare_resource(self, request: Request) -> Any:
        """Load a resource."""
        return request["path_params"].get("id")

    async def filter(self, request: Request, collection: TVCollection) -> tuple[TVCollection, Any]:
        """Filter the collection."""
        filters = self.meta.filters
        if filters:
            return await filters.apply(request, collection)

        return collection, None

    async def sort(self, request: Request, collection: TVCollection) -> tuple[TVCollection, Any]:
        sorting = self.meta.sorting
        if sorting:
            return await sorting.apply(request, collection)

        return collection, None

    # Paginate
    # --------
    @property
    def cursor_key(self) -> str:
        """Unique field used to break ties in cursor ordering."""
        raise NotImplementedError

    async def cursor_page(
        self,
        collection: TVCollection,
        keys: tuple[str, ...],
        position: tuple | None,
        *,
        descending: bool,
        limit: int,
    ) -> Any:
        """Build an ordered query for rows strictly beyond the supplied position."""
        raise NotImplementedError

    async def count(self, collection: TVCollection) -> int:
        """Count matching records before slicing."""
        raise NotImplementedError

    async def slice(self, collection: TVCollection, *, limit: int, offset: int) -> Any:
        """Select a page from the sorted collection."""
        raise NotImplementedError

    # Manage data
    # -----------
    @abc.abstractmethod
    async def save(
        self, request: Request, resource: TVResource, *, update: bool = False
    ) -> TVResource:
        """Save the given resource."""
        return resource

    async def save_many(
        self, request: Request, data: list[TVResource], *, update: bool = False
    ) -> list[TVResource]:
        """Save many resources."""
        return [await self.save(request, item, update=update) for item in data]

    @abc.abstractmethod
    async def remove(self, request: Request, resource: TVResource | None = None) -> Any:
        """Remove the given resource."""
        ...

    # Parse data
    # -----------
    def get_serializer(
        self, request: Request, *, resource: TVResource | None = None, **schema_options: Any
    ) -> Serializer:
        """Bind request-specific field selection to the handler serializer."""
        query = request.url.query
        for option in ("only", "exclude"):
            value = query.get(f"schema_{option}")
            if value:
                schema_options.setdefault(
                    option,
                    [item.strip() for item in value.split(",") if item.strip()],
                )
        return self.meta.serializer.bind(**schema_options)

    async def load_data(self, request: Request) -> Any:
        """Load data from request and create/update a resource."""
        try:
            data = await request.data(raise_errors=True)
        except (ValueError, TypeError) as err:
            raise APIError.BAD_REQUEST(str(err)) from err

        return data

    async def load(
        self, request: Request, resource: TVResource | None = None, **schema_options: Any
    ) -> TVResource | list[TVResource] | None:
        """Load data from request and create/update a resource."""
        serializer = self.get_serializer(request, resource=resource, **schema_options)
        data = await self.load_data(request)
        many = isinstance(data, list)
        try:
            values = serializer.load(data, many=many, instance=resource)
        except ma.ValidationError as exc:
            raise APIError.BAD_REQUEST("Bad request data", errors=exc.messages) from exc
        if many:
            return [self.make_resource(item) for item in values]
        return self.make_resource(values, resource)

    def make_resource(
        self, data: dict | TVResource, resource: TVResource | None = None
    ) -> TVResource:
        """Adapt validated Python values to a backend resource."""
        if isinstance(resource, dict) and isinstance(data, dict):
            return cast("TVResource", {**resource, **data})
        return cast("TVResource", data)

    @overload
    async def dump(  # type: ignore[misc]
        self, request: Request, data: TVResource | Iterable[TVResource], *, many: Literal[True]
    ) -> list[TSchemaRes]: ...

    @overload
    async def dump(
        self, request: Request, data: TVResource | Iterable[TVResource], *, many: bool = False
    ) -> TSchemaRes: ...

    async def dump(
        self,
        request: Request,
        data: TVResource | Iterable[TVResource],
        *,
        many: bool = False,
    ) -> TSchemaRes | list[TSchemaRes]:
        """Process a paginated collection before serializing its requested fields."""
        if many and self.page is not None:
            data = self.page.process_result(data)

        serializer = self.get_serializer(request)
        return cast("TSchemaRes | list[TSchemaRes]", serializer.dump(data, many=many))

    async def get(self, request: Request, *, resource: TVResource | None = None) -> Any:
        """Get a resource or a collection of resources.

        Specify a path param to load a resource.
        """
        res = await (
            self.dump(request, resource)
            if resource is not None
            else self.dump(request, data=self.collection, many=True)
        )
        return ResponseJSON(cast("Any", res))

    async def post(self, request: Request, *, resource: TVResource | None = None) -> Any:
        """Create a resource.

        The method accepts a single resource's data or a list of resources to create.
        """
        data = await self.load(request, resource)
        many = isinstance(data, list)
        update = resource is not None
        if many:
            data = await self.save_many(request, data, update=update)
        else:
            data = await self.save(request, cast("TVResource", data), update=update)

        res = await self.dump(request, data, many=many)
        return ResponseJSON(cast("Any", res))

    async def put(self, request: Request, *, resource: TVResource | None = None) -> Any:
        """Update a resource."""
        if resource is None:
            raise APIError.NOT_FOUND()

        return await self.post(request, resource=resource)

    async def delete(self, request: Request, resource: TVResource | None = None) -> Any:
        """Delete a resource."""
        if resource is None:
            raise APIError.NOT_FOUND()

        res = await self.remove(request, resource)
        return ResponseJSON(cast("Any", res))


class RESTHandler(RESTBase[TVResource, TVCollection], openapi.OpenAPIMixin):
    """Basic Handler Class."""
