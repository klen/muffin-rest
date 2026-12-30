# Querying

List requests accept four query parameters: `where`, `sort`, `limit`/`offset`,
and `schema_only`/`schema_exclude`. Only fields declared in `Meta` are accepted.

## Filters

`where` is a JSON object of field names and values:

```
GET /api/user?where={"name": "muffin", "age": {"$gt": 18}}
```

The value can be a scalar, which means equality, or an object of operators.
Only fields listed in `Meta.filters` are applied. An unknown field is ignored.

```python
class Users(PWRESTHandler):
    class Meta:
        model = User
        filters = ("name", "age", ("created", {"field": "created_at"}))
```

Each entry can be:

- a field name: the filter name and column are the same
- a `(name, options)` tuple: `field` maps the filter name to another column,
  `schema_field` overrides the field used to deserialize values, and `operator`
  sets the default operator for scalar values
- a `Filter` instance for full control
- a Peewee `Field` or SQLAlchemy `Column` directly

Mapping a public filter name to a different column:

```python
filters = (("user", {"field": "user_id"}),)
# GET /api/order?where={"user": 42} filters on user_id
```

Changing the default operator:

```python
filters = (("name", {"operator": "$like"}),)
# GET /api/user?where={"name": "muff%"}
```

### Operators

These operators work on Peewee, SQLAlchemy, and Mongo. Mongo accepts only the
`$`-prefixed names; the aliases are for Peewee and SQLAlchemy.

| Operator | Alias | Meaning |
| -------- | ----- | ------- |
| `$eq` | `==` | equal |
| `$ne` | `!=` | not equal |
| `$lt` | `<` | less than |
| `$le` | `<=`, `$lte` | less than or equal |
| `$gt` | `>` | greater than |
| `$ge` | `>=`, `$gte` | greater than or equal |
| `$in` | `<<` | value is in a list |
| `$nin` | | value is not in a list |
| `$starts` | | string starts with |
| `$ends` | | string ends with |

Backend-specific operators:

| Backend | Extra operators |
| ------- | --------------- |
| Peewee | `$like`, `$ilike`, `$contains`, `$regexp`, `$between`, `$null`, `$none` |
| SQLAlchemy | `$like`, `$ilike`, `$notlike`, `$notilike`, `$match`, `$between` |
| Mongo | none |

`$in` and `$nin` take a list. `$between` takes a two-item list on Peewee and
SQLAlchemy, and `$null` takes a boolean on Peewee. `$like` takes a SQL pattern
on Peewee and SQLAlchemy. Mongo has no `$like`; use `$starts` and `$ends`, which
escape the value before building a regex.

Peewee's `$nin` is not implemented. Use `$not` with `$in` instead:

```json
{"name": {"$not": [{"$in": ["a", "b"]}]}}
```

### Logic operators

Peewee and SQLAlchemy support `$or`, `$and`, `$not`, and `$nor`. The value is a
list of conditions:

```json
{"age": {"$or": [{"$lt": 18}, {"$gt": 65}]}}
```

Mongo does not support these operators.

### Forgiving by design

A bad filter does not fail the request:

- invalid JSON, or a `where` value that is not an object, logs a warning and
  applies no filters
- an unknown field is ignored
- a value that fails schema validation skips that one filter; the rest still
  apply

This keeps exploratory queries from turning into `400`s. Validate the values
you care about in a custom filter if you need strict behavior.

### Custom filters

Subclass the backend filter and override `filter`:

```python
from muffin_rest.peewee.filters import PWFilter

class CaseInsensitiveFilter(PWFilter):
    async def filter(self, collection, *ops, **ctx):
        column = self.field
        return collection.where(column.ilike(f"%{ops[0][1]}%"))

class Users(PWRESTHandler):
    class Meta:
        model = User
        filters = (CaseInsensitiveFilter("name"),)
```

The base class parses values with `self.schema_field`, which is taken from the
generated schema field with the same name. Set `schema_field` explicitly when
the filter name does not match a schema field.

### Multi-field filters

`MultiFilter` reads a nested object under its own name and passes a mapping of
child name to parsed ops to `filter`. The default combines the child filters
with `AND`; override `filter` to combine them differently, for example with
`OR`:

```python
from muffin_rest import PWRESTHandler
from muffin_rest.filters import MultiFilter

class OrFilter(MultiFilter):
    """Match any of the fields."""

    async def filter(self, collection, ops, **ctx):
        conditions = [
            self.filters[name].condition(*flt_ops)  # Peewee expression
            for name, flt_ops in ops.items()
        ]
        condition = conditions[0]
        for other in conditions[1:]:
            condition |= other
        return collection.where(condition)

class Users(PWRESTHandler):
    class Meta:
        filters = (OrFilter("q", filters=("name", "email")),)
```

On Peewee the child `condition()` returns an expression, so the conditions are
combined with `|`.

`q` is the filter's name. The request nests the child filters under it:
`?where={"q": {"name": "muff", "email": "muff"}}`. `filters` accepts the same
entries as `Meta.filters`: names, `(name, options)` tuples, filter instances,
or backend fields/columns. Child filters are built by the backend factory, so
their fields and schema fields resolve the same way as for ordinary filters.

## Sorting

`sort` is a comma-separated list. A leading `-` means descending:

```
GET /api/user?sort=name,-created_at
```

Fields are applied in the order given. Only fields listed in `Meta.sorting` are
used; unknown fields are ignored.

```python
class Users(PWRESTHandler):
    class Meta:
        model = User
        sorting = ("name", ("created_at", {"default": "desc"}))
```

A `default` entry sets the order used when the request has no `sort` parameter.
The value `"desc"` sorts descending; any other truthy value sorts ascending.
Default sorting is not applied when a request provides its own `sort`.

Peewee sorters put `NULL` values last. SQLAlchemy and Mongo use the database's
default null ordering.

A custom sorter subclasses the backend sorter and returns the modified query:

```python
import sqlalchemy as sa
from muffin_rest.sqlalchemy.sorting import SASort

class LengthSort(SASort):
    async def apply(self, collection, *, desc=False, **ctx):
        expr = sa.func.length(self.field)
        return collection.order_by(expr.desc() if desc else expr)
```

Use `PWSort` or `MongoSort` for the other backends.

## Pagination

For a fixed default and maximum page size without a count query, use
`pagination = 10` in `Meta`. This expands to
`LimitOffsetPagination(limit=10, total=False)`. Use a positive integer for the page size.
Use `None` to disable pagination.

### Limit and offset

Configure the bounds and total explicitly when needed:

```python
from muffin_rest import LimitOffsetPagination


class Users(PWRESTHandler):
    class Meta:
        model = User
        pagination = LimitOffsetPagination(limit=20, max_limit=100)
```

The default page size is 20. The maximum defaults to the page size.

```
GET /api/user?limit=50&offset=100
```

Negative limits return `400`. A non-negative `limit` is clamped to `[min_limit, max_limit]` and `offset` to `>= 0`. Invalid
numbers return `400`. A `limit` of `0` is clamped up to `min_limit`, so it
returns one row by default. Set `min_limit = 0` to let `limit=0` return all
rows.

Responses carry:

| Header | Meaning |
| ------ | ------- |
| `x-limit` | applied page size |
| `x-offset` | applied offset |
| `x-total` | total rows, unless `total=False` |

With `total=False`, the backend skips the count query and the `x-total`
header. This is the usual choice for large tables where an exact count is
expensive.

Setting `Meta.pagination = None` disables pagination entirely: no count, no headers,
and no `limit`/`offset` handling.

### Cursor pagination

```python
from muffin_rest import CursorPagination


class Events(PWRESTHandler):
    class Meta:
        model = Event
        pagination = CursorPagination(ordering="-created_at", limit=20, max_limit=100)
```

Start with `GET /api/event?limit=20`. Copy the response's `X-Next-Cursor`
value into `GET /api/event?limit=20&cursor=...`. Keep the same filters
throughout. Stop when the header is absent. Each request fetches at most
one extra row to detect the end, without counting or using an offset.
Invalid cursors, `sort` and `offset` return HTTP 400.

The default order is the primary key ascending. Prefix a field with `-`
for descending order. Ties use the single primary key in the same direction.
Use stable, non-null fields with an index covering the ordering and key.
Both fields must be available in the dump schema and round-trip as scalar
JSON values. Built-in backends validate the configuration when the handler
class is defined. Peewee composite primary keys require limit/offset pagination. MongoDB pipelines must preserve these fields. Cursor values are
readable and unsigned. Use only fields clients may see and apply authorization
and filters on every request. Pages do not represent a frozen snapshot.

### Custom strategies

A custom strategy implements the `Pagination` protocol. Its `openapi` property
returns a list of query parameter definitions. Its asynchronous
`apply(handler, request, collection)` returns `(query, page)`. Create a fresh
`Page` for each request or return `None` as the page to bypass pagination.

Subclass `Page` to customize `process_result(data)` and
`process_headers(headers)`. The first returns the rows to serialize and
can save metadata for the second to write to the response. The strategy
itself is shared across requests. Set `fixed_order = True` on the strategy
to bypass the handler's sorting step and omit `sort` from OpenAPI.

## Field selection

`schema_only` and `schema_exclude` take comma-separated schema field names:

```
GET /api/user?schema_only=id,name
GET /api/user?schema_exclude=password
```

The same schema is used for responses and request bodies, so a field excluded
here is also dropped from an incoming `POST` or `PUT`. Names must exist in the
schema. Use `Meta.schema_unknown = EXCLUDE` (the default) to silently drop
unknown request fields.
