"""A missing or unclear charging status is unknown, see issue #187."""
import pytest

from custom_components.nissan_connect.kamereon import ChargingStatus, PluggedStatus
from tests.test_micra import BFF_BASE_URL, CAR_BASE_URL, _micra

# Which battery-status each model is read from, and its name for the field
CARS = [("MICRA", f"{BFF_BASE_URL}v3", "chargingStatus"),
        ("LEAF", f"{CAR_BASE_URL}v1", "chargeStatus")]


def _fetch(requests_mock, vehicle, base, attributes):
    requests_mock.get(f"{base}/cars/TEST-VIN/battery-status", json={"data": {
        "attributes": {"batteryLevel": 80, "rangeHvacOn": 200, **attributes}}})
    vehicle.fetch_battery_status()


@pytest.mark.parametrize("model, base, key", CARS)
@pytest.mark.parametrize("charge, plug, charging, plugged", [
    (1.0, 1, ChargingStatus.CHARGING, PluggedStatus.PLUGGED),
    (0.0, 0, ChargingStatus.NOT_CHARGING, PluggedStatus.NOT_PLUGGED),
    (-1.0, -1, ChargingStatus.ERROR, PluggedStatus.ERROR)])
def test_known_codes(requests_mock, model, base, key, charge, plug, charging, plugged):
    vehicle = _micra(requests_mock, model=model)

    _fetch(requests_mock, vehicle, base, {key: charge, "plugStatus": plug})

    assert vehicle.charging is charging
    assert vehicle.plugged_in is plugged


@pytest.mark.parametrize("model, base, key", CARS)
@pytest.mark.parametrize("unclear", [True, False])
def test_the_previous_status_is_not_kept(requests_mock, model, base, key, unclear):
    vehicle = _micra(requests_mock, model=model)
    assert vehicle.charging is None
    _fetch(requests_mock, vehicle, base, {key: 1.0, "plugStatus": 1})
    assert vehicle.charging is ChargingStatus.CHARGING

    _fetch(requests_mock, vehicle, base, {key: 0.3, "plugStatus": 0.5} if unclear else {})

    assert vehicle.charging is None
    assert vehicle.plugged_in is None
    assert vehicle.battery_level == 80
