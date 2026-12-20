import datetime

import pytest

from gtfs_station_stop import helpers
from gtfs_station_stop.proto import transit_realtime


@pytest.fixture
def active_period_alert():
    return transit_realtime.Alert(
        active_period=[
            transit_realtime.TimeRange(start=100, end=120),
            transit_realtime.TimeRange(start=150, end=200),
            transit_realtime.TimeRange(start=400),
            transit_realtime.TimeRange(end=50),
        ]
    )


def test_return_none_if_not_active(active_period_alert):
    assert helpers.is_none_or_ends_at(active_period_alert, 130.0) is None
    assert helpers.is_none_or_ends_at(active_period_alert, 60.0) is None


def test_return_end_if_active(active_period_alert):
    assert helpers.is_none_or_ends_at(
        active_period_alert, 110.0
    ) == datetime.datetime.fromtimestamp(120)
    assert helpers.is_none_or_ends_at(
        active_period_alert, 160.0
    ) == datetime.datetime.fromtimestamp(200)
    assert (
        helpers.is_none_or_ends_at(active_period_alert, 500.0) == datetime.datetime.max
    )
    assert helpers.is_none_or_ends_at(
        active_period_alert, 20.0
    ) == datetime.datetime.fromtimestamp(50)
