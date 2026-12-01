import subprocess
import sys

import pytest


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "gtfs_station_stop", *args],
        capture_output=True,
        check=False,
        text=True,
    )


def test_static_trips_require_static_feed():
    result = _run_cli("--static-trips-included", "1")

    assert result.returncode == 2
    assert (
        "--static-trips-included requires at least one --info-zip file" in result.stderr
    )


def test_static_trips_limit_cannot_be_negative():
    result = _run_cli("--static-trips-included", "-1")

    assert result.returncode == 2
    assert "--static-trips-included cannot be negative" in result.stderr


def test_static_trips_limit_defaults_to_zero():
    result = _run_cli()

    assert result.returncode == 0
    assert "Processed 0 feeds and 0 static info zipfiles" in result.stdout


@pytest.mark.parametrize("async_flag", [[], ["--do-async"]])
def test_static_trips_builds_and_loads_schedule(test_directory, async_flag):
    static_feed = str(test_directory / "data" / "gtfs_static.zip")
    result = _run_cli(
        "--info-zip",
        static_feed,
        "--static-trips-included",
        "1",
        "--stops",
        "102S",
        *async_flag,
    )

    assert result.returncode == 0, result.stderr
    assert "Processed 0 feeds and 1 static info zipfiles" in result.stdout
