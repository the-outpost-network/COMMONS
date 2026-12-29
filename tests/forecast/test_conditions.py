"""The weather and the people kept with every forecast run, and read back per day."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from tests.conftest import SERVER

from app.base import features, members
from app.base.models import ConfigKV, Property, Space
from app.base.weather import Forecast, Hour, WeatherService, by_day, parse_smhi
from app.bookings.models import Booking, BookingPlace
from app.forecast import conditions, feature, forecast
from app.resources import categories

TZ = ZoneInfo("Europe/Stockholm")
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 20)


def day(n: int) -> date:
    return TODAY + timedelta(days=n)


def weather(at: datetime = NOW, temperature: float = -3.0, hours: int = 72) -> Forecast:
    return Forecast(
        at,
        tuple(
            Hour(
                time=at + timedelta(hours=i + 1),
                temperature=temperature,
                wind=2.0,
                gust=4.0,
                precipitation=0.5,
                precipitation_probability=50,
                symbol=6,
                start=at + timedelta(hours=i),
                cloud=4,
            )
            for i in range(hours)
        ),
    )


@pytest.fixture
def water(db):
    c = categories.create(
        db, categories.CategorySpec(slug="water", name="Water", unit="l", kind="stock")
    )
    db.commit()
    return c


def _meadow(db) -> Space:
    if (space := db.scalar(select(Space))) is not None:
        return space
    where = db.scalar(select(Property)) or Property(slug="main", name="Main", timezone=TZ.key)
    db.add(where)
    db.flush()
    return Space(property_id=where.id, slug="meadow", name="Meadow")


def stay(db, member, arrives: date, leaves: date, people: int, confirmed: bool = True) -> Booking:
    b = Booking(
        user_id=member.id,
        arrives_on=arrives,
        leaves_on=leaves,
        confirmed_at=NOW - timedelta(days=20) if confirmed else None,
        places=[BookingPlace(people=people, space=_meadow(db))],
    )
    db.add(b)
    db.commit()
    return b


# --- the weather per day -----------------------------------------------------------


def test_only_whole_days_are_summed_up():
    days = by_day(weather(), TZ)  # from 13:00 on the 20th to 13:00 on the 23rd
    assert set(days) == {day(1), day(2)}
    assert days[day(1)] == {
        "low": -3.0, "high": -3.0, "mean": -3.0, "rain": 12.0, "wind": 2.0, "cloud": 50,
    }  # fmt: skip


def test_a_step_across_midnight_counts_for_both_days():
    midnight = datetime(2026, 11, 20, 23, 0, tzinfo=UTC)  # 00:00 on the 21st in Stockholm

    def step(start: int, end: int, temperature: float, rain: float) -> Hour:
        at = [midnight + timedelta(hours=h) for h in (start, end)]
        return Hour(at[1], temperature, 1.0, 2.0, rain, 10, 1, start=at[0], cloud=None)

    f = Forecast(NOW, (step(-1, 5, 0.0, 1.0), step(5, 23, 10.0, 0.0), step(23, 29, 4.0, 2.0)))
    found = by_day(f, TZ)
    assert set(found) == {day(1)}
    assert found[day(1)]["rain"] == 7.0  # 5 hours of 1 mm and 1 hour of 2 mm
    assert found[day(1)]["mean"] == 7.7  # (5*0 + 18*10 + 1*4) / 24
    assert found[day(1)]["cloud"] is None  # not sent: unknown, not a clear sky


@pytest.mark.parametrize(
    ("changes_on", "hours"), [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)]
)
def test_the_days_the_clocks_change_are_whole_too(changes_on, hours):
    start = datetime.combine(changes_on, datetime.min.time(), TZ).astimezone(UTC)
    assert set(by_day(weather(start, hours=hours), TZ)) == {changes_on}
    assert by_day(weather(start, hours=hours - 1), TZ) == {}


def test_start_and_clouds_are_read_from_smhi():
    values = {
        "air_temperature": -1.0, "wind_speed": 3.1, "wind_speed_of_gust": 7.8,
        "precipitation_amount_mean": 0.0, "probability_of_precipitation": 0, "symbol_code": 3,
    }  # fmt: skip
    times = {"time": "2026-11-20T13:00:00Z", "intervalParametersStartTime": "2026-11-20T12:00:00Z"}
    entries = [{**times, "data": {**values, "cloud_area_fraction": c}} for c in (7, 9, "x")]
    hours = parse_smhi({"timeSeries": entries}, NOW).hours
    assert [h.start for h in hours] == [NOW] * 3
    assert [h.cloud for h in hours] == [7, 8, None]  # a bad cloud value costs only itself


# --- kept with the run ---------------------------------------------------------------


def test_a_run_keeps_the_weather_and_the_people(db, nora, water):
    stay(db, nora, day(-1), day(2), 3)
    ben, ana = (members.add_member(db, f"@{name}:{SERVER}") for name in ("ben", "ana"))
    stay(db, ben, day(1), day(3), 2)
    stay(db, ana, day(0), day(5), 9, confirmed=False)  # only asked
    kept = forecast.run(db, water, NOW, TZ, weather()).inputs["conditions"]
    assert kept["weather_as_of"] == NOW.isoformat()
    assert list(kept["weather"]) == ["2026-11-21", "2026-11-22"]
    assert [kept["people"][day(n).isoformat()] for n in range(-1, 4)] == [3, 3, 5, 2, 0]
    assert len(kept["people"]) == water.forecast_horizon_days + 2
    assert "nora" not in str(kept)


def test_unknown_is_empty_not_zero(db, nora, water):
    stay(db, nora, day(0), day(2), 1, confirmed=False)
    kept = forecast.run(db, water, NOW, TZ).inputs["conditions"]
    assert kept == {"weather_as_of": None, "weather": None, "people": None}


def test_people_are_unknown_while_bookings_is_off(db, nora, water):
    stay(db, nora, day(0), day(2), 1)
    db.add(ConfigKV(key=features.key("bookings"), value_json=False))
    db.commit()
    assert forecast.run(db, water, NOW, TZ).inputs["conditions"]["people"] is None


# --- read back -------------------------------------------------------------------------


def test_past_days_take_the_latest_run_that_knew(db, nora, water):
    b = stay(db, nora, day(0), day(3), 2)
    forecast.run(db, water, NOW, TZ, weather(temperature=-3.0))
    # A day later: colder than thought, and one more person since last night.
    b.places[0].people = 3
    db.flush()
    later = NOW + timedelta(days=1)
    forecast.run(db, water, later, TZ, weather(later, temperature=-8.0))
    # Another day later the weather service can't be reached.
    forecast.run(db, water, NOW + timedelta(days=2), TZ, None)
    db.commit()

    found = conditions.past_days(db, day(-1), day(2), TZ)
    assert list(found) == [day(-1), day(0), day(1), day(2)]
    assert found[day(-1)].people == 0
    assert found[day(0)].weather is None  # it had begun when the first run came
    assert found[day(0)].people == 3
    assert found[day(1)].weather["low"] == -3.0
    assert found[day(2)].weather["low"] == -8.0
    assert found[day(2)].people == 3


def test_days_without_any_run_are_there_and_empty(db, water):
    row = forecast.run(db, water, NOW, TZ)
    row.inputs = {"kind": "stock"}  # a run from before this was collected
    db.commit()
    found = conditions.past_days(db, day(0), day(1), TZ)
    assert found == {day(0): conditions.Conditions(), day(1): conditions.Conditions()}


# --- after a start ----------------------------------------------------------------------


@pytest.mark.parametrize("reachable", [True, False])
def test_the_first_run_waits_for_the_weather(settings, monkeypatch, reachable):
    known = weather()
    service = WeatherService(settings, http=None)
    seen = []

    async def run_forever(sm, every, tz, source):
        seen.append(source())

    async def start():
        monkeypatch.setattr(feature.forecast, "run_forever", run_forever)
        app = SimpleNamespace(
            state=SimpleNamespace(settings=settings, weather=service, sessionmaker=None)
        )
        task = asyncio.create_task(feature._run(app))
        await asyncio.sleep(0)
        assert seen == []
        service.forecast = known if reachable else None
        service.tried.set()
        await task

    asyncio.run(start())
    assert seen == [known if reachable else None]


def test_the_first_attempt_is_over_even_when_it_failed(settings, monkeypatch):
    service = WeatherService(settings, http=None)

    async def refresh():
        return False

    async def start():
        monkeypatch.setattr(service, "refresh", refresh)
        task = asyncio.create_task(service.run_forever())
        await asyncio.wait_for(service.tried.wait(), 5)
        task.cancel()

    asyncio.run(start())
    assert service.forecast is None
