from app.core.timeutil import vn_today
from app.services.lunar import anniversary_date, solar_to_lunar
from tests.test_people import add, home


async def test_anniversaries_sorted_and_rules(client, session):
    _, h = await home(client, session)
    # mất 10/4 nhuận năm 2020 -> năm 2027 cúng 10/4 thường
    leap = await add(
        client, h, "Leap", is_deceased=True, death_lunar_day=10, death_lunar_month=4,
        death_is_leap_month=True, death_lunar_year=2020,
    )
    early = await add(client, h, "Early", is_deceased=True, death_lunar_day=2, death_lunar_month=1)
    late = await add(
        client, h, "Late", is_deceased=True, death_lunar_day=20, death_lunar_month=12, death_lunar_year=1990
    )
    r = await client.get("/api/v1/anniversaries?year=2027", headers=h)
    assert r.status_code == 200, r.text
    items = r.json()
    assert [i["person_id"] for i in items] == [early["id"], leap["id"], late["id"]]
    by = {i["person_id"]: i for i in items}
    assert by[leap["id"]]["date"] == anniversary_date(10, 4, True, 2027).isoformat()
    assert by[leap["id"]]["lunar_day"] == 10 and by[leap["id"]]["lunar_month"] == 4
    assert by[leap["id"]]["full_name"] == "Leap"
    assert [i["date"] for i in items] == sorted(i["date"] for i in items)


async def test_day_30_follows_lunar_rule(client, session):
    _, h = await home(client, session)
    p = await add(client, h, "Ba Mươi", is_deceased=True, death_lunar_day=30, death_lunar_month=2)
    for year in range(2020, 2030):
        r = await client.get(f"/api/v1/anniversaries?year={year}", headers=h)
        assert r.json()[0]["date"] == anniversary_date(30, 2, False, year).isoformat()
        assert r.json()[0]["person_id"] == p["id"]


async def test_living_people_not_in_anniversaries(client, session):
    _, h = await home(client, session)
    await add(client, h, "Sống")
    await add(client, h, "Mất không rõ ngày", is_deceased=True)
    assert (await client.get("/api/v1/anniversaries?year=2027", headers=h)).json() == []


async def test_default_year_and_validation(client, session):
    _, h = await home(client, session)
    await add(client, h, "A", is_deceased=True, death_lunar_day=1, death_lunar_month=1)
    items = (await client.get("/api/v1/anniversaries", headers=h)).json()
    year = solar_to_lunar(vn_today()).year
    assert items[0]["date"] == anniversary_date(1, 1, False, year).isoformat()
    assert (await client.get("/api/v1/anniversaries?year=abc", headers=h)).status_code == 422
    assert (await client.get("/api/v1/anniversaries?year=1500", headers=h)).status_code == 422


async def test_no_anniversary_in_or_before_death_year(client, session):
    _, h = await home(client, session)
    await add(client, h, "A", is_deceased=True, death_lunar_day=5, death_lunar_month=5, death_lunar_year=2026)
    for year in (2025, 2026):
        assert (await client.get(f"/api/v1/anniversaries?year={year}", headers=h)).json() == []
    assert len((await client.get("/api/v1/anniversaries?year=2027", headers=h)).json()) == 1


async def test_other_household_not_listed(client, session):
    _, h1 = await home(client, session)
    _, h2 = await home(client, session)
    await add(client, h2, "B", is_deceased=True, death_lunar_day=5, death_lunar_month=5)
    assert (await client.get("/api/v1/anniversaries?year=2027", headers=h1)).json() == []
