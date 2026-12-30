"""REST helpers for Muffin Framework."""

from contextlib import suppress

from .api import API
from .errors import APIError
from .handler import RESTHandler
from .pagination import (
    CursorPage,
    CursorPagination,
    LimitOffsetPage,
    LimitOffsetPagination,
    Page,
    Pagination,
)

# Just an alias to support legacy style
Api = API


__all__ = (
    "API",
    "APIError",
    "Api",
    "CursorPage",
    "CursorPagination",
    "LimitOffsetPage",
    "LimitOffsetPagination",
    "MongoFilter",
    "MongoFilters",
    "MongoRESTHandler",
    "MongoSort",
    "MongoSorting",
    "PWFilter",
    "PWFilters",
    "PWRESTHandler",
    "PWSort",
    "PWSorting",
    "Page",
    "Pagination",
    "RESTHandler",
    "SAFilter",
    "SAFilters",
    "SARESTHandler",
    "SASort",
    "SASorting",
)

# Support Peewee ORM
with suppress(ImportError):
    from .peewee import PWRESTHandler
    from .peewee.filters import PWFilter, PWFilters
    from .peewee.sorting import PWSort, PWSorting


# Support SQLAlchemy ORM
with suppress(ImportError):
    from .sqlalchemy import SARESTHandler
    from .sqlalchemy.filters import SAFilter, SAFilters
    from .sqlalchemy.sorting import SASort, SASorting


# Support Mongo ORM
with suppress(ImportError):
    from .mongo import MongoRESTHandler
    from .mongo.filters import MongoFilter, MongoFilters
    from .mongo.sorting import MongoSort, MongoSorting
