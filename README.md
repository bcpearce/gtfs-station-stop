# GTFS Station Stop

A project for organizing GTFS Real-Time data for use as a homeassistant sensor.

[![Coverage Status](https://coveralls.io/repos/github/bcpearce/gtfs-station-stop/badge.svg?branch=code-coverage)](https://coveralls.io/github/bcpearce/gtfs-station-stop?branch=code-coverage)

## Usage

This is designed for use with [Home Assistant GTFS Realtime Custom Component](https://github.com/bcpearce/homeassistant-gtfs-realtime).

It can also be used for general GTFS update purposes.

### Feed Subjects and Station Stops

All updates go through the Feed Subject which is setup to call updates from one or more feed URLS.

Create a feed subject like so, then pass it in the constructor for a Station Stop

```python
from gtfs_station_stop.feed_subject import FeedSubject
from gtfs_station_stop.station_stop import StationStop

# Obtain the API keep from your GTFS provider if needed, otherwise leave blank.
api_key = "YOUR_API_KEY_HERE"
urls = ["https://gtfs.example.com/feed1", "https://gtfs.example.com/feed2"]
feed_subject = FeedSubject(urls, api_key)

# Obtain the Stop ID from GTFS static data from your provider.
# This must match those provided by the realtime feed.
station_stop_nb = StationStop("STOP_ID_NORTHBOUND", feed_subject)
station_stop_sb = StationStop("STOP_ID_SOUTHBOUND", feed_subject)
```

Calling `feed_subject.update()` will update all registered listeners.

```python
feed_subject.update()

for arrival in station_stop_nb.arrivals:
    minutes_to = (arrival.time - time.time()) / 60.0
    print(f"{arrival.route} in {minutes_to}")
```

Static scheduled arrivals can be added to the same feed by passing a built
`GtfsSchedule` to `FeedSubject`. Load its stop times before using it. The limit defaults
to `0` (disabled); a positive integer caps scheduled arrivals across all subscribed
stops, while a mapping sets independent limits by stop ID. Stops omitted from the
mapping, and stops with a limit of `0`, receive no scheduled arrivals. Scheduled
arrivals cover the next 24 hours, and realtime trip updates take precedence for matching
trip IDs. Negative values and non-integer limits are rejected.

```python
from gtfs_station_stop.schedule import async_build_schedule

schedule = await async_build_schedule("gtfs_static.zip")
await schedule.async_load_stop_times({"STOP_ID_NORTHBOUND", "STOP_ID_SOUTHBOUND"})

feed_subject = FeedSubject(
    urls,
    schedule=schedule,
    max_scheduled_arrivals={"STOP_ID_NORTHBOUND": 3, "STOP_ID_SOUTHBOUND": 2},
)
```

Active service alerts are also supported for station stops and for routes.

```python
route_status = RouteStatus("Line 1", feed_subject)

feed_subject.update()

for alert in route_status.alerts:
    print(f"{route_status.id} alert {alert.header_text['en']}")

for alert in station_stop_nb.alerts:
    print(f"{station_stop_nb.id} alert {alert.header_text['en']}")
```

As the update will make one or more http requests, this may improve performance or integrate better with an asynchronous project.

### GTFS Static Info

Static data can be loaded into a Dataset for convenient lookup to use alongside GTFS Realtime data. GTFS data can be read from a file or a URL from your service provider. The GTFS file must be provided as a .zip containing the requisite .txt files as defined by [GTFS Static Reference](https://developers.google.com/transit/gtfs/reference).

```python
from gtfs_station_stop.station_stop_info import StationStopInfoDataset

station_stop_infods = StationStopInfoDataset("gtfs_static.zip")
print(f"{station_stop_infods['STOP_ID']}")
```

Static info can be queried through the `station_stop_info`, `route_info`, `calendar`, and `trip_info` submodules.

GTFS providers will regularly update their static feeds. In order to account for this, the library will attempt to cache zip file downloads for static info.

### Delay Based Feeds

Some providers, such as TriMet, report a delay against the static schedule instead of
an absolute arrival time, and identify a stop by `stop_sequence` instead of `stop_id`.
Both are permitted by the
[GTFS Realtime Reference](https://gtfs.org/documentation/realtime/reference/#message-stoptimeupdate).

To support these feeds, load the stop times for the stops being monitored and give
them to the feed subject, which uses them to match a stop time update to a stop.

```python
from gtfs_station_stop.schedule import async_build_schedule

schedule = await async_build_schedule("https://gtfsprovider.example.com/static.zip")
await schedule.async_load_stop_times({"STOP_ID_NORTHBOUND", "STOP_ID_SOUTHBOUND"})

feed_subject.stop_times_ds = schedule.stop_times_ds
```

Pass the same dataset to `get_time_to_arrivals` to resolve a reported delay into a
time relative to now. An arrival that cannot be resolved has a `time` of `None`.

```python
feed_subject.update()

for arrival in station_stop_nb.get_time_to_arrivals(
    stop_times_dataset=schedule.stop_times_ds
):
    if arrival.time is not None:
        print(f"{arrival.route} in {arrival.time / 60.0}")
```

`async_load_stop_times` only keeps the stops passed to it, as `stop_times.txt` is by
far the largest file in a static feed.

### Umo IQ Feeds

Some agencies publish realtime predictions only through the Umo IQ (formerly NextBus)
public feed and have no GTFS Realtime endpoint at all. Portland Streetcar is one of
them; its stops are in TriMet's static data but never in TriMet's realtime feed.

`UmoFeedSubject` translates that feed into GTFS Realtime, so these stops behave like
any other. It needs no API key, only the agency tag.

```python
from gtfs_station_stop.umo_feed import UmoFeedSubject
from gtfs_station_stop.station_stop import StationStop

feed_subject = UmoFeedSubject("portland-sc", max_api_calls_per_second=2)
station_stop = StationStop("11011", feed_subject)

await feed_subject.async_update()
```

A prediction is requested for each subscribed stop, as the feed cannot report a whole
agency at once, so set `max_api_calls_per_second` for an agency with many stops.

The feed reports absolute arrival times, so no stop times dataset is needed. Its
`stopTag` and `routeTag` are the GTFS `stop_id` and `route_id`, but its `tripTag` is
not a GTFS `trip_id`, so arrivals carry a `trip` prefixed with `umo:` and static trip
lookups will not find them.

The feed also names the destination of a trip, which an arrival carries as
`destination_name`, such as `"NS Line to South Waterfront"`. GTFS Realtime has no
headsign field, so `destination_name` is `None` for arrivals from a GTFS Realtime
feed, where `destination` holds the stop id of the last stop instead.

### Async Updates

Asynchronous updates are also supported through the `async_update()` method.

```python
await feed_subject.async_update()
```

Static data can also be obtained similarly with `gtfs_station_stop.static_Dataset.async_factory`.

```python
station_stop_info_Dataset = await async_get_gtfs_Dataset(
    StationStopInfoDataset, "https://gtfsprovider.example.com/static.zip"
)
```

### Command Line Interface

This can be run as a Python module on the command line using

```bash
python -m gtfs_station_stop
```

Use `--static-trips-included N` to include at most `N` scheduled arrivals across the
requested stops (default `0`, disabled). A positive value requires at least one static
GTFS zip passed with `--info-zip`.

```bash
python -m gtfs_station_stop --info-zip gtfs_static.zip --stops STOP_ID --static-trips-included 3
```

This must be installed with the optional group `[cli]`.

```bash
pip install gtfs_station_stop[cli]
```

Use `python -m gtfs_station_stop --help` for details.

## Development Setup

It is recommended to use [uv](https://docs.astral.sh/uv/) to develop in this project.

```bash
uv pip install --group dev
```

Run tests with:

```bash
uv run pytest
```
