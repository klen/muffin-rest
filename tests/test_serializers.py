from dataclasses import dataclass
from datetime import date

import marshmallow as ma
import pytest
from pydantic import BaseModel

from muffin_rest import RESTHandler
from muffin_rest.openapi import render_openapi
from muffin_rest.serializers import get_serializer

from .models import Entry, EntryModel


@dataclass
class Nested:
    entry: Entry


class Child(BaseModel):
    day: date


class Parent(BaseModel, extra="forbid"):
    child: Child


class Native(ma.Schema):
    name = ma.fields.String(required=True)
    count = ma.fields.Integer(required=True)


@pytest.mark.parametrize("schema", [Entry, EntryModel, Native])
def test_adapter(schema):
    adapter = get_serializer(schema)
    assert adapter.load({"name": "x", "count": "4"})["count"] == 4
    assert adapter.dump({"name": "x", "count": 4})["name"] == "x"
    assert adapter.json_schema()["properties"]["count"]["type"] == "integer"
    assert adapter.fields["count"].deserialize("5") == 5


def test_nested_schema(api):
    @api.route
    class Parents(RESTHandler):
        class Meta:
            name = "parents"
            schema = Parent

    components = render_openapi(api)["components"]["schemas"]
    ref = components["ParentsSchema"]["properties"]["child"]["$ref"]
    assert ref == "#/components/schemas/ParentsSchema_Child"
    assert components["ParentsSchema_Child"]["properties"]["day"]["format"] == "date"


@pytest.mark.parametrize("model", [Entry, EntryModel])
async def test_explicit_schema(api, apiclient, model):
    rows = []

    @api.route
    class Entries(RESTHandler):
        class Meta:
            name = "entries"
            schema = model
            filters = ("count",)

        async def prepare_collection(self, request):
            return rows

        async def prepare_resource(self, request):
            if request["path_params"].get("id"):
                return rows[0]

        async def save(self, request, resource, *, update=False):
            if update:
                rows[0] = resource
            else:
                rows.append(resource)
            return resource

    path = "/api/entries"
    res = await apiclient.post(path, json={"name": "bad"})
    assert res.status_code == 400
    assert "count" in (await res.json())["errors"]
    res = await apiclient.post(
        path, json=[{"name": "x", "count": 1}, {"name": "y", "count": "bad"}]
    )
    assert res.status_code == 400
    assert "1" in (await res.json())["errors"]
    assert rows == []
    res = await apiclient.post(path, json=[{"name": "x", "count": "1"}, {"name": "y", "count": 2}])
    assert res.status_code == 200
    assert len(await res.json()) == 2
    res = await apiclient.put(path + "/1", json={"name": "changed"})
    assert await res.json() == {"name": "changed", "count": 1, "id": None}
    res = await apiclient.get(path, filters={"count": "1"}, query={"schema_only": "name"})
    assert await res.json() == [{"name": "changed"}]
    res = await apiclient.get(path, query={"schema_exclude": "id"})
    assert await res.json() == [{"name": "changed", "count": 1}, {"name": "y", "count": 2}]
    res = await apiclient.get("/api/openapi.json")
    schema = (await res.json())["components"]["schemas"]["EntriesSchema"]
    assert schema["properties"]["id"]["nullable"] is True
    assert "count" in schema["required"]


def test_nested_dataclass_roundtrip():
    adapter = get_serializer(Nested)
    payload = {"entry": {"name": "a", "count": 1, "id": None}}
    assert adapter.load(payload) == payload
    assert adapter.dump(payload) == payload


def test_pydantic_constraints():
    adapter = get_serializer(EntryModel)
    with pytest.raises(ma.ValidationError, match="count"):
        adapter.load({"name": "test", "count": -1})
    with pytest.raises(ma.ValidationError, match="Invalid value"):
        adapter.fields["count"].deserialize("-1")


def test_unsupported_schema():
    with pytest.raises(TypeError, match="Unsupported schema"):
        get_serializer(dict)


def test_nested_pydantic_roundtrip():
    adapter = get_serializer(Parent)
    payload = {"child": {"day": "2026-01-02"}}
    loaded = adapter.load(payload)
    assert loaded["child"]["day"] == date(2026, 1, 2)
    assert adapter.dump(loaded) == payload
    with pytest.raises(ma.ValidationError, match="unknown"):
        adapter.load({**payload, "unknown": True})


def test_removed_schema_option():
    with pytest.raises(ValueError, match=r"Use Meta\.schema"):

        class Legacy(RESTHandler):
            class Meta:
                name = "legacy"
                Schema = Native


@pytest.mark.parametrize("model", [Native, Entry, EntryModel])
async def test_resource_hook(api, apiclient, model):
    calls = []
    existing = {"name": "old", "count": 7}

    @api.route
    class Records(RESTHandler):
        class Meta:
            name = "records"
            schema = model

        async def prepare_collection(self, request):
            return []

        async def prepare_resource(self, request):
            if request["path_params"].get("id"):
                return existing

        def make_resource(self, data, resource=None):
            calls.append((data["count"], resource))
            return super().make_resource(data, resource)

        async def save(self, request, resource, *, update=False):
            return resource

    path = "/api/records"
    one = await apiclient.post(path, json={"name": "a", "count": "1"})
    assert one.status_code == 200
    batch = await apiclient.post(path, json=[{"name": "b", "count": 2}, {"name": "c", "count": 3}])
    assert batch.status_code == 200
    changed = await apiclient.put(path + "/1", json={"count": "4"})
    assert (await changed.json())["name"] == "old"
    assert calls == [(1, None), (2, None), (3, None), (4, existing)]
