import uuid

from httpx import AsyncClient

from tests.conftest import make_asset, make_sensor, make_site

URL = "/api/v1/assets"


async def test_create_with_defaults(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    asset = await make_asset(db_client, site["id"], tag="pmp-01", rated_power_kw=15)
    assert asset["tag"] == "PMP-01"
    assert asset["status"] == "operational"
    assert asset["rated_power_kw"] == 15
    assert (await db_client.get(f"{URL}/{asset['id']}")).json() == asset


async def test_create_requires_existing_site(db_client: AsyncClient) -> None:
    body = {"site_id": str(uuid.uuid4()), "tag": "P", "name": "p", "asset_type": "pump"}
    resp = await db_client.post(URL, json=body)
    assert resp.status_code == 422
    assert "site_id" in resp.json()["detail"]


async def test_rejects_invalid_values(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    base = {"site_id": site["id"], "tag": "P", "name": "p", "asset_type": "pump"}
    for extra in ({"asset_type": "robot"}, {"status": "broken"}, {"rated_power_kw": 0}):
        assert (await db_client.post(URL, json={**base, **extra})).status_code == 422, extra


async def test_tag_unique_per_site_only(db_client: AsyncClient) -> None:
    s1 = await make_site(db_client, code="S1")
    s2 = await make_site(db_client, code="S2")
    await make_asset(db_client, s1["id"], tag="PMP-01")
    await make_asset(db_client, s2["id"], tag="PMP-01")  # same tag, other site: fine
    dup = {"site_id": s1["id"], "tag": "PMP-01", "name": "x", "asset_type": "pump"}
    assert (await db_client.post(URL, json=dup)).status_code == 409


async def test_filters(db_client: AsyncClient) -> None:
    s1 = await make_site(db_client, code="S1")
    s2 = await make_site(db_client, code="S2")
    await make_asset(db_client, s1["id"], tag="PMP-01", name="Cooling pump")
    await make_asset(db_client, s1["id"], tag="MTR-01", name="Motor", asset_type="motor")
    await make_asset(db_client, s2["id"], tag="PMP-02", status="maintenance")

    async def tags(**params: str) -> list[str]:
        resp = await db_client.get(URL, params=params)
        assert resp.status_code == 200
        return [a["tag"] for a in resp.json()["items"]]

    assert await tags() == ["MTR-01", "PMP-01", "PMP-02"]
    assert await tags(site_id=s1["id"]) == ["MTR-01", "PMP-01"]
    assert await tags(asset_type="motor") == ["MTR-01"]
    assert await tags(status="maintenance") == ["PMP-02"]
    assert await tags(q="cooling") == ["PMP-01"]


async def test_patch_status_and_clear_optional(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    asset = await make_asset(db_client, site["id"], manufacturer="Acme")
    resp = await db_client.patch(
        f"{URL}/{asset['id']}", json={"status": "maintenance", "manufacturer": None}
    )
    assert resp.status_code == 200
    assert (resp.json()["status"], resp.json()["manufacturer"]) == ("maintenance", None)


async def test_patch_cannot_move_asset_to_another_site(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    other = await make_site(db_client, code="OTHER")
    asset = await make_asset(db_client, site["id"])
    resp = await db_client.patch(f"{URL}/{asset['id']}", json={"site_id": other["id"]})
    assert resp.status_code == 422


async def test_delete_blocked_by_sensors_then_allowed(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    asset = await make_asset(db_client, site["id"])
    sensor = await make_sensor(db_client, asset["id"])

    assert (await db_client.delete(f"{URL}/{asset['id']}")).status_code == 409
    assert (await db_client.delete(f"/api/v1/sensors/{sensor['id']}")).status_code == 204
    assert (await db_client.delete(f"{URL}/{asset['id']}")).status_code == 204
    assert (await db_client.get(f"{URL}/{asset['id']}")).status_code == 404
