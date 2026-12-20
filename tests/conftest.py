from pathlib import Path
from zipfile import ZipFile

from fixtures import *  # noqa F403

from gtfs_station_stop.proto import transit_realtime
from gtfs_station_stop.schedule import ScheduleRelationship


def create_static_data():
    """
    Create data for tests, it is provided as .txt files and zipped to make for easier
    inspection.
    """
    with ZipFile(Path("tests/data/gtfs_static_nostops.zip"), "w") as zp:
        for gtfs_file in Path.iterdir(Path("tests/data/gtfs_static")):
            if gtfs_file.name != "stops.txt":
                zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_static_notrips.zip"), "w") as zp:
        for gtfs_file in Path.iterdir(Path("tests/data/gtfs_static")):
            if gtfs_file.name != "trips.txt":
                zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_static_nocalendar.zip"), "w") as zp:
        for gtfs_file in Path.iterdir(Path("tests/data/gtfs_static")):
            if gtfs_file.name in ["calendar.txt", "calendar_dates.txt"]:
                pass
            else:
                zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_static_noroutes.zip"), "w") as zp:
        for gtfs_file in Path.iterdir(Path("tests/data/gtfs_static")):
            if gtfs_file.name != "routes.txt":
                zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_static.zip"), "w") as zp:
        for gtfs_file in Path.iterdir(Path("tests/data/gtfs_static")):
            zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_static_supl.zip"), "w") as zp:
        for gtfs_file in Path.iterdir(Path("tests/data/gtfs_static_supl")):
            zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_nested.zip"), "w") as zp:
        for gtfs_file in [
            Path("tests/data/gtfs_static.zip"),
            Path("tests/data/gtfs_static_supl.zip"),
        ]:
            zp.write(gtfs_file, gtfs_file.name)

    with ZipFile(Path("tests/data/gtfs_calendar_with_spaces.zip"), "w") as zp:
        zp.write("tests/data/gtfs_some_lead_spaces/calendar.txt", "calendar.txt")


def create_realtime_data():
    """Create Realtime Data."""
    feed = transit_realtime.FeedMessage(
        header=transit_realtime.FeedHeader(gtfs_realtime_version="2.0")
    )

    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "trip_update:1",
                "trip_update": {
                    "trip": {"trip_id": "1", "route_id": "X"},
                    "stop_time_update": [
                        {"arrival": {"time": 30}, "stop_id": "102N"},
                        {"arrival": {"time": 45}, "stop_id": "103N"},
                    ],
                },
            }
        )
    )

    # vehicle position updates can occur before or after the target
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "vehicle_position:1",
                "vehicle": {
                    "trip": {"trip_id": "1", "route_id": "X"},
                    "position": {
                        "latitude": 40.8,
                        "longitude": -73.9,
                        "bearing": 10.0,
                    },
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "vehicle_position:2",
                "vehicle": {
                    "trip": {"trip_id": "2", "route_id": "Y"},
                    "position": {
                        "latitude": 42.0,
                        "longitude": -71.0,
                        "bearing": 20.0,
                    },
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "vehicle_position:3",
                "vehicle": {
                    "trip": {"trip_id": "3", "route_id": "Y"},
                },
            }
        )
    )

    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "trip_update:2",
                "trip_update": {
                    "trip": {"trip_id": "2", "route_id": "Y"},
                    "stop_time_update": [
                        {"arrival": {"time": 35}, "stop_id": "101N"},
                        {"arrival": {"time": 51}, "stop_id": "102N"},
                        {"arrival": {"time": 68}, "stop_id": "103N"},
                    ],
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "trip_update:3",
                "trip_update": {
                    "trip": {"trip_id": "3", "route_id": "Z"},
                    "stop_time_update": [
                        {"arrival": {"time": 10}, "stop_id": "103S"},
                        {"arrival": {"time": 0}, "stop_id": "102S"},
                        {"arrival": {"time": 8}, "stop_id": "101S"},
                    ],
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "trip_update:4",
                "trip_update": {
                    "trip": {"trip_id": "4", "route_id": "X"},
                    "stop_time_update": [
                        {"arrival": {"time": 31}, "stop_id": "101N"},
                        {"arrival": {"time": 50}, "stop_id": "102N"},
                        {"arrival": {"time": 60}, "stop_id": "103N"},
                    ],
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "alert:Z",
                "alert": {
                    "informed_entity": [{"route_id": "Z"}],
                    "active_period": [{"start": 1}],
                    "header_text": {
                        "translation": [
                            {
                                "text": "Southbound Z is not ok.",
                                "language": "en",
                            }
                        ]
                    },
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "trip_update:5",
                "trip_update": {
                    "trip": {"trip_id": "5", "route_id": "A"},
                    "stop_time_update": [
                        {
                            "arrival": {"delay": 8},
                            "departure": {"delay": 8},
                            "stop_id": "101N",
                            "stop_sequence": 1,
                        },
                        {
                            "arrival": {"delay": -8},
                            "departure": {"delay": -8},
                            "stop_id": "102N",
                            "stop_sequence": 2,
                        },
                        {
                            "arrival": {"delay": 10},
                            "departure": {"delay": 10},
                            "stop_id": "103N",
                            "stop_sequence": 3,
                        },
                    ],
                },
            }
        )
    )
    feed.entity.append(
        transit_realtime.FeedEntity.from_dict(
            {
                "id": "trip_update:6",
                "trip_update": {
                    "trip": {"trip_id": "6", "route_id": "B"},
                    "stop_time_update": [
                        {"arrival": {"time": 35}, "stop_id": "101N"},
                        {"arrival": {"time": 55}, "stop_id": "102N"},
                        {"arrival": {"time": 65}, "stop_id": "104N"},
                        {
                            "stop_id": "103N",
                            "schedule_relationship": (
                                ScheduleRelationship.SKIPPED.value
                            ),
                        },
                    ],
                },
            }
        )
    )

    print("Using Realtime Feed Stop Time Updates:")
    print(feed)

    with open("tests/data/realtime.pb", "wb") as fd:
        fd.write(bytes(feed))


create_static_data()
create_realtime_data()
