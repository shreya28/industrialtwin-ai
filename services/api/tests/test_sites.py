import uuid

from httpx import AsyncClient

from tests.conftest import make_asset, make_site

URL = "/api/v1/sites"


async def test_create_normalises_and_reads_back(db_client: AsyncClient) -> None:
    site = await make_site(db_client, code=" chn-01 ", name="  Chennai plant ", location="  ")
    assert site["code"] == "CHN-01"
    assert site["name"] == "Chennai plant"
    assert site["location"] is None
    assert site["timezone"] == "UTC"

    resp = await db_client.get(f"{URL}/{site['id']}")
    assert resp.status_code == 200
    assert resp.json() == site


async def test_duplicate_code_conflicts_case_insensitively(db_client: AsyncClient) -> None:
    await make_site(db_client, code="CHN-01")
    resp = await db_client.post(URL, json={"code": "chn-01", "name": "Other"})
    assert resp.status_code == 409


async def test_rejects_invalid_input(db_client: AsyncClient) -> None:
    for body in (
        {"code": "has space", "name": "x"},
        {"code": "A", "name": ""},
        {"code": "A", "name": "x", "timezone": "Mars/Olympus"},
    ):
        assert (await db_client.post(URL, json=body)).status_code == 422, body


async def test_list_search_and_pagination(db_client: AsyncClient) -> None:
    for code in ("C", "A", "B"):
        await make_site(db_client, code=code, name=f"Plant {code}")

    page = (await db_client.get(URL, params={"limit": 2})).json()
    assert [s["code"] for s in page["items"]] == ["A", "B"]
    assert (page["total"], page["limit"], page["offset"]) == (3, 2, 0)

    page2 = (await db_client.get(URL, params={"limit": 2, "offset": 2})).json()
    assert [s["code"] for s in page2["items"]] == ["C"]

    found = (await db_client.get(URL, params={"q": "plant b"})).json()
    assert [s["code"] for s in found["items"]] == ["B"]

    assert (await db_client.get(URL, params={"limit": 101})).status_code == 422


async def test_patch(db_client: AsyncClient) -> None:
    site = await make_site(db_client, location="Old")
    resp = await db_client.patch(
        f"{URL}/{site['id']}",
        json={"name": "Renamed", "timezone": "Asia/Kolkata", "location": None},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert (body["name"], body["timezone"], body["location"]) == ("Renamed", "Asia/Kolkata", None)
    assert body["code"] == site["code"]
    assert body["updated_at"] >= site["updated_at"]


async def test_patch_rejects_null_required_and_unknown_fields(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    assert (await db_client.patch(f"{URL}/{site['id']}", json={"name": None})).status_code == 422
    assert (await db_client.patch(f"{URL}/{site['id']}", json={"bogus": 1})).status_code == 422


async def test_patch_code_conflict(db_client: AsyncClient) -> None:
    await make_site(db_client, code="A")
    b = await make_site(db_client, code="B")
    assert (await db_client.patch(f"{URL}/{b['id']}", json={"code": "A"})).status_code == 409


async def test_delete(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    assert (await db_client.delete(f"{URL}/{site['id']}")).status_code == 204
    assert (await db_client.get(f"{URL}/{site['id']}")).status_code == 404


async def test_delete_with_assets_is_blocked(db_client: AsyncClient) -> None:
    site = await make_site(db_client)
    await make_asset(db_client, site["id"])
    resp = await db_client.delete(f"{URL}/{site['id']}")
    assert resp.status_code == 409
    assert (await db_client.get(f"{URL}/{site['id']}")).status_code == 200


async def test_unknown_and_malformed_ids(db_client: AsyncClient) -> None:
    assert (await db_client.get(f"{URL}/{uuid.uuid4()}")).status_code == 404
    assert (await db_client.get(f"{URL}/not-a-uuid")).status_code == 422
