# Schemas

Schemas do two jobs: validate incoming data and serialize outgoing resources.
Each backend generates one from the model or table, and you can replace it or
extend it.

## Explicit Python models

Use `Meta.schema` to select an adapter. Only Marshmallow schemas are generated
automatically. Neither optional library is imported by the default path.

```bash
pip install "muffin-rest[pydantic]"
# or
pip install "muffin-rest[mashumaro]"
```

With Pydantic v2, declare a model with the fields your handler exposes:

```python
from pydantic import BaseModel, Field
from muffin_rest.peewee import PWRESTHandler


class PetSchema(BaseModel):
    name: str
    age: int = Field(ge=0)
    id: int | None = None


@api.route
class Pets(PWRESTHandler):
    class Meta:
        model = Pet
        schema = PetSchema
        filters = ("age",)
```

For Mashumaro, replace the schema declaration with an ordinary dataclass.
No mixin is needed.

```python
from dataclasses import dataclass


@dataclass
class PetSchema:
    name: str
    age: int
    id: int | None = None
```

Use field names that match the stored attributes. Give database-generated
fields a default so that the model accepts creates without them. On MongoDB,
declare `id: str | None = None` for the public string form of `_id`.
The cursor still uses the native ObjectId. For updates, the adapter validates
submitted values together with the existing record and writes only the
submitted fields. Bulk validation errors use item indices.

The two libraries follow their own coercion and validation rules. Mashumaro
does not apply Pydantic constraints such as `Field(ge=0)`. For Python models,
`schema_only` and `schema_exclude` select top-level fields. Required fields
still have to be available to construct a valid model. Filters and cursor keys
use individual field codecs. Whole-model validators run on model input.

## Serializer API

```python
from muffin_rest.serializers import get_serializer

serializer = get_serializer(PetSchema)
values = serializer.load({"name": "Ada", "age": "3"})
public = serializer.bind(only=["name"]).dump(values)
assert public == {"name": "Ada"}
```

`handler.meta.serializer` holds the adapter for the handler class.
`handler.get_serializer(request)` binds field selection to the current request.
Adapters expose `load`, `dump`, `fields`, `dump_fields` and `json_schema()`.
All adapters pass their loaded values through `make_resource(data, resource=None)`
once per item. The generated schemas return dictionaries. If a custom
Marshmallow `post_load` returns a model instance, the hook receives that
instance instead.

## The generated schema

`Meta.schema` is created when you do not provide one. The name is
`{Meta.name.title()}Schema`, and the base class comes from the backend:

| Backend | Base | Fields come from |
| ------- | ---- | ---------------- |
| `RESTHandler` | `marshmallow.Schema` | `schema_fields` only |
| Peewee | `marshmallow_peewee.ModelSchema` | the model |
| SQLAlchemy | `SQLAlchemyAutoSchema` | the table |
| Mongo | `MongoSchema` | `_id` plus `schema_fields` |

A plain `RESTHandler` has no model, so its generated schema has no fields. Add
them with `schema_fields` or a custom `schema`.

```python
class Pets(RESTHandler):
    class Meta:
        name = "pet"
        schema_fields = {
            "name": ma.fields.String(required=True),
            "age": ma.fields.Integer(),
        }
```

For Mongo, the same pattern is the normal case:

```python
class Pets(MongoRESTHandler):
    class Meta:
        collection = pets
        schema_fields = {
            "name": ma.fields.String(required=True),
            "status": ma.fields.String(),
        }
```

## Custom schemas

Pass a schema class in `Meta`:

```python
class PetSchema(ma.Schema):
    name = ma.fields.String(required=True)
    status = ma.fields.String(load_default="available")

class Pets(PWRESTHandler):
    class Meta:
        model = Pet
        schema = PetSchema
```

The schema is used for both `dump` and `load`. It also becomes the OpenAPI
component for the resource.

A schema can be nested inside `Meta`:

```python
class Pets(RESTHandler):
    class Meta:
        name = "pet"

        class schema(ma.Schema):
            name = ma.fields.String(required=True)
```

## Schema options

`schema_base`, `schema_fields`, and `schema_meta` control the generated schema
without writing one:

```python
class Pets(PWRESTHandler):
    class Meta:
        model = Pet
        schema_base = MyModelSchema
        schema_fields = {"extra": ma.fields.String()}
        schema_meta = {"dump_only": ("created_at",)}
        schema_unknown = ma.EXCLUDE
```

`schema_unknown` maps to Marshmallow's `unknown` option. The default is
`EXCLUDE`, so unknown request fields are dropped silently. Use `INCLUDE` to keep
them or `RAISE` to reject them.

`schema_meta` is merged into the generated `Meta`. For Peewee and SQLAlchemy it
can override generated settings such as `model`, `table`, `include_fk`, or
`dump_only`. For Mongo it only carries options understood by `MongoSchema`.
The `additional` option was removed in marshmallow 4 and is rejected: declare
such fields in `schema_fields` instead.

## Validation

Incoming data is validated by `load`. A validation error returns `400` with the
Marshmallow messages:

```json
{
  "error": true,
  "message": "Bad request data",
  "errors": {"name": ["Missing data for required field."]}
}
```

Invalid JSON returns `400` with the parser message and no `errors` key.

For Marshmallow, required fields must be present. On update (`PUT`, or `POST` with an
id), the schema is loaded with `partial=True`, so missing fields keep their
current values.

SQLAlchemy fills column defaults on create before the insert. Peewee and Mongo
use their own defaults.

## Reading and writing data

The default pipeline is:

```
request body -> load_data -> serializer.load -> save -> serializer.dump -> response
```

Override `load_data` when the body is not plain JSON:

```python
async def load_data(self, request):
    return await request.form()
```

Override `load` to change validation options or post-process the result:

```python
async def load(self, request, resource=None, **options):
    data = await super().load(request, resource=resource, **options)
    data["updated_by"] = self.auth
    return data
```

Override `dump` to add computed fields or reshape the response:

```python
async def dump(self, request, data, *, many=False):
    result = await super().dump(request, data, many=many)
    if many:
        for item in result:
            item["url"] = f"/api/pet/{item['id']}"
    else:
        result["url"] = f"/api/pet/{result['id']}"
    return result
```

Override `get_serializer` for per-request options. For example, exclude an
internal field even when the client explicitly requests it:

```python
def get_serializer(self, request, *, resource=None, **options):
    options["exclude"] = ("internal_notes",)
    return super().get_serializer(request, resource=resource, **options)
```

## Field selection

`schema_only` and `schema_exclude` are applied inside `get_serializer`:

```
GET /api/pet?schema_only=id,name
GET /api/pet?schema_exclude=password
```

Selection applies to both input and output. This trims responses and limits what a request body can write,
but it is not access control: the client chooses the query parameter. Enforce
permissions in `authorize` or in the write hooks.

## Enum fields

`muffin_rest.schemas.EnumField` serializes an enum by value and validates on
deserialize:

```python
import enum
from muffin_rest.schemas import EnumField

class Status(enum.Enum):
    AVAILABLE = "available"
    SOLD = "sold"

class PetSchema(ma.Schema):
    status = EnumField(Status)
```

Pass `by_value=False` to use enum names instead of values. Peewee fields from
`muffin_peewee` (`StrEnumField`, `IntEnumField`) are converted to this field
automatically.

## Backend notes

Peewee schemas can return model instances from `post_load`, which is useful for
creating related records. SQLAlchemy and Mongo handlers merge the loaded data
into the existing row or document on update. See [Backends](backends.md) for
the exact behavior.
