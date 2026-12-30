"""HTTP behavior shared by all storage adapters."""


class BackendContract:
    """Subclasses register their existing endpoint fixture with pytest.usefixtures."""

    path = "/api/resource"
    id_field = "id"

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
