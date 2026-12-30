"""HTTP behavior shared by all storage adapters."""

import base64
import json

import pytest

from muffin_rest import CursorPagination

from .models import Entry, EntryModel


class BackendContract:
    """Subclasses register their existing endpoint fixture with pytest.usefixtures."""

    path = "/api/resource"
    id_field = "id"
    endpoint_fixture = "ResourceEndpoint"

    async def create(self, client, name, **fields):
        res = await client.post(self.path, json={"name": name, **fields})
        assert res.status_code == 200
        item = await res.json()
        assert item["name"] == name
        assert item[self.id_field] is not None
        return item

    async def test_round_trip(self, apiclient):
        item = await self.create(apiclient, "first", active=True)
        key = item[self.id_field]
        detail = f"{self.path}/{key}"
        res = await apiclient.put(detail, json={"name": "updated"})
        assert res.status_code == 200
        assert (await res.json())[self.id_field] == key

        res = await apiclient.get(detail)
        assert res.status_code == 200
        updated = await res.json()
        assert updated[self.id_field] == key
        assert updated["name"] == "updated"
        assert updated["active"] is True

    async def test_delete_one(self, apiclient):
        item = await self.create(apiclient, "remove")
        other = await self.create(apiclient, "keep")
        detail = f"{self.path}/{item[self.id_field]}"
        res = await apiclient.delete(detail)
        assert res.status_code == 200
        res = await apiclient.get(detail)
        assert res.status_code == 404
        res = await apiclient.get(self.path)
        assert [row[self.id_field] for row in await res.json()] == [other[self.id_field]]

    async def test_invalid_create(self, apiclient):
        res = await apiclient.post(self.path, json={"active": True})
        assert res.status_code == 400
        assert "name" in (await res.json())["errors"]
        res = await apiclient.get(self.path)
        assert res.status_code == 200
        assert await res.json() == []

    async def test_filtered_page(self, apiclient):
        for name in ("beta", "delta", "alpha", "gamma"):
            await self.create(apiclient, name)
        filters = {"name": {"$in": ["alpha", "beta", "gamma"]}}
        res = await apiclient.get(self.path, filters=filters, sort="-name", limit=1, offset=2)
        assert res.status_code == 200
        assert [row["name"] for row in await res.json()] == ["alpha"]
        assert res.headers["x-limit"] == "1"
        assert res.headers["x-offset"] == "2"
        assert res.headers["x-total"] == "3"

        res = await apiclient.get(self.path, filters=filters, sort="name", limit=2)
        assert [row["name"] for row in await res.json()] == ["alpha", "beta"]

    async def test_invalid_pagination(self, apiclient):
        res = await apiclient.get(f"{self.path}?offset=bad")
        assert res.status_code == 400
        assert (await res.json())["error"] is True

    @pytest.mark.parametrize("ordering", [None, "name", "-name"])
    async def test_cursor(self, apiclient, request, ordering):
        endpoint = request.getfixturevalue(self.endpoint_fixture)
        endpoint.meta.pagination = CursorPagination(ordering=ordering, limit=2)
        items = [await self.create(apiclient, name) for name in ("b", "a", "b", "b", "z")]
        filters = {"name": {"$in": ["a", "b"]}}
        expected = items[:4]
        if ordering:
            expected.sort(
                key=lambda row: (row["name"], row[self.id_field]), reverse=ordering.startswith("-")
            )

        first = await apiclient.get(self.path, filters=filters)
        assert first.status_code == 200
        assert "x-total" not in first.headers
        assert "x-offset" not in first.headers
        assert first.headers["x-limit"] == "2"
        rows = await first.json()
        assert len(rows) == 2
        cursor = first.headers["x-next-cursor"]
        await apiclient.delete(f"{self.path}/{rows[-1][self.id_field]}")
        last = await apiclient.get(self.path, filters=filters, query={"cursor": cursor})
        assert last.status_code == 200
        assert "x-next-cursor" not in last.headers
        rows.extend(await last.json())
        assert [r[self.id_field] for r in rows] == [r[self.id_field] for r in expected]

    async def test_cursor_unknown_ordering(self, request):
        endpoint = request.getfixturevalue(self.endpoint_fixture)
        with pytest.raises(ValueError, match="missing"):

            class InvalidCursor(endpoint):
                class Meta:
                    pagination = CursorPagination(ordering="-missing")

    async def test_cursor_params(self, apiclient, request):
        endpoint = request.getfixturevalue(self.endpoint_fixture)
        endpoint.meta.pagination = CursorPagination(limit=2)
        key = "0" * 24 if self.id_field == "_id" else 1
        for payload in (["-id", key], [None], [None, key, key], [None, []], [None, {}]):
            token = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
            res = await apiclient.get(self.path, query={"cursor": token})
            assert res.status_code == 400
            assert (await res.json())["message"] == "Invalid cursor"

        for query in ({"cursor": "!"}, {"cursor": "e30"}, {"sort": "-name"}, {"offset": "1"}):
            res = await apiclient.get(self.path, query=query)
            assert res.status_code == 400
        res = await apiclient.get(self.path)
        assert await res.json() == []
        assert "x-next-cursor" not in res.headers

    async def test_cursor_keeps_query_until_get(self, apiclient, request, monkeypatch):
        endpoint = request.getfixturevalue(self.endpoint_fixture)
        endpoint.meta.pagination = CursorPagination(limit=5)
        original = endpoint.get

        async def get(handler, request, *, resource=None):
            assert not isinstance(handler.collection, list)
            return await original(handler, request, resource=resource)

        monkeypatch.setattr(endpoint, "get", get)
        batch = await apiclient.post(self.path, json=[{"name": "a"}, {"name": "b"}])
        assert len(await batch.json()) == 2
        assert "x-next-cursor" not in batch.headers
        first = await apiclient.get(self.path, limit=1, query={"schema_only": "name"})
        assert await first.json() == [{"name": "a"}]
        last = await apiclient.get(self.path, query={"cursor": first.headers["x-next-cursor"]})
        assert [row["name"] for row in await last.json()] == ["b"]
        assert "x-next-cursor" not in last.headers

    @pytest.mark.parametrize("schema_cls", [Entry, EntryModel])
    async def test_model_serializer(self, request, api, apiclient, schema_cls):
        endpoint = request.getfixturevalue(self.endpoint_fixture)

        @api.route
        class TypedEndpoint(endpoint):
            class Meta:
                name = "typed"
                schema = schema_cls
                filters = ("count",)
                pagination = CursorPagination(ordering="count", limit=1)

        path = "/api/typed"
        invalid = await apiclient.post(path, json={"name": "bad", "count": "invalid"})
        assert invalid.status_code == 400
        assert "count" in (await invalid.json())["errors"]
        res = await apiclient.post(
            path, json=[{"name": "b", "count": 2}, {"name": "a", "count": "1"}]
        )
        assert res.status_code == 200
        records = await res.json()
        assert records[0]["id"] is not None
        first = await apiclient.get(path, query={"schema_only": "name"})
        assert await first.json() == [{"name": "a"}]
        last = await apiclient.get(path, query={"cursor": first.headers["x-next-cursor"]})
        assert await last.json() == [records[0]]
        filtered = await apiclient.get(path, filters={"count": "2"})
        assert await filtered.json() == [records[0]]
        detail = f"{path}/{records[0]['id']}"
        upd = await apiclient.put(detail, json={"name": "new"})
        assert upd.status_code == 200
        assert await upd.json() == {**records[0], "name": "new"}
        res = await apiclient.get(detail)
        assert await res.json() == await upd.json()
