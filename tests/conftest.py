from pathlib import Path
from zipfile import ZipFile

from fixtures import *  # noqa F403
from google.transit import gtfs_realtime_pb2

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
    feed = gtfs_realtime_pb2.FeedMessage()

    feed.header.gtfs_realtime_version = "2.0"

    elem = feed.entity.add()
    elem.id = "trip_update:1"
    elem.trip_update.trip.trip_id = "1"
    elem.trip_update.trip.route_id = "X"
    for t, s in zip([30, 45], ["102N", "103N"], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.time = t
        stu.stop_id = s

    # vehicle position updates can occur before or after the target
    elem = feed.entity.add()
    elem.id = "vehicle_position:1"
    elem.vehicle.trip.trip_id = "1"
    elem.vehicle.trip.route_id = "X"
    elem.vehicle.position.latitude = 40.8
    elem.vehicle.position.longitude = -73.9
    elem.vehicle.position.bearing = 10.0

    elem = feed.entity.add()
    elem.id = "vehicle_position:2"
    elem.vehicle.trip.trip_id = "2"
    elem.vehicle.trip.route_id = "Y"
    elem.vehicle.position.latitude = 42.0
    elem.vehicle.position.longitude = -71.0
    elem.vehicle.position.bearing = 20.0

    elem = feed.entity.add()
    elem.id = "vehicle_position:3"
    elem.vehicle.trip.trip_id = "3"
    elem.vehicle.trip.route_id = "Y"

    elem = feed.entity.add()
    elem.id = "trip_update:2"
    elem.trip_update.trip.trip_id = "2"
    elem.trip_update.trip.route_id = "Y"
    for t, s in zip([35, 51, 68], ["101N", "102N", "103N"], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.time = t
        stu.stop_id = s

    elem = feed.entity.add()
    elem.id = "trip_update:3"
    elem.trip_update.trip.trip_id = "3"
    elem.trip_update.trip.route_id = "Z"
    for t, s in zip([10, 0, 8], ["103S", "102S", "101S"], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.time = t
        stu.stop_id = s

    elem = feed.entity.add()
    elem.id = "trip_update:4"
    elem.trip_update.trip.trip_id = "4"
    elem.trip_update.trip.route_id = "X"
    for t, s in zip([31, 50, 60], ["101N", "102N", "103N"], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.time = t
        stu.stop_id = s

    elem = feed.entity.add()
    elem.id = "alert:Z"
    ie = elem.alert.informed_entity.add()
    ie.route_id = "Z"
    ap = elem.alert.active_period.add()
    ap.start = 1
    hd0 = elem.alert.header_text.translation.add()
    hd0.text = "Southbound Z is not ok."
    hd0.language = "en"

    elem = feed.entity.add()
    elem.id = "trip_update:5"
    elem.trip_update.trip.trip_id = "5"
    elem.trip_update.trip.route_id = "A"
    for i, d, s in zip([1, 2, 3], [8, -8, 10], ["101N", "102N", "103N"], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.delay = d
        stu.departure.delay = d
        stu.stop_id = s
        stu.stop_sequence = i

    elem = feed.entity.add()
    elem.id = "trip_update:6"
    elem.trip_update.trip.trip_id = "6"
    elem.trip_update.trip.route_id = "B"
    for t, s in zip([35, 55, 65], ["101N", "102N", "104N"], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.time = t
        stu.stop_id = s
    # Insert a skipped stop for this trip
    stu = elem.trip_update.stop_time_update.add()
    stu.stop_id = "103N"
    stu.schedule_relationship = ScheduleRelationship.SKIPPED.value

    # Some feeds, such as TriMet, identify a stop by stop_sequence only and
    # report delays instead of absolute times.
    elem = feed.entity.add()
    elem.id = "trip_update:7"
    elem.trip_update.trip.trip_id = "STOP_TIME_TRIP"
    elem.trip_update.trip.route_id = "A"
    for i, d in zip([1, 2, 3], [60, 120, 180], strict=False):
        stu = elem.trip_update.stop_time_update.add()
        stu.arrival.delay = d
        stu.departure.delay = d
        stu.stop_sequence = i

    print("Using Realtime Feed Stop Time Updates:")
    print(feed)

    with open("tests/data/realtime.pb", "wb") as fd:
        fd.write(feed.SerializeToString())


create_static_data()
create_realtime_data()
