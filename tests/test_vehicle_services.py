"""Capabilities advertised by Nissan's legacy and renumbered service catalogues."""
from unittest.mock import Mock

import pytest

from custom_components.nissan_connect.kamereon import Feature, Vehicle


def vehicle_with_services(*codes, **metadata):
    return Vehicle({
        "vin": "TEST", "modelName": "QASHQAI",
        "services": [{"id": code, "activationState": "ACTIVATED"} for code in codes],
        **metadata,
    }, "owner")


def test_remote_status_does_not_grant_controls():
    vehicle = vehicle_with_services(874, "886", 891)
    assert vehicle.can_read_location
    assert vehicle.can_read_hvac
    assert Feature.LOCK_STATUS_CHECK in vehicle.features
    assert Feature.DRIVING_JOURNEY_HISTORY in vehicle.features
    assert not set(vehicle.features).intersection({
        Feature.APP_DOOR_LOCKING, Feature.HORN_AND_LIGHTS,
        Feature.CLIMATE_ON_OFF, Feature.TEMPERATURE,
    })
    vehicle._post = Mock()
    vehicle.refresh_location()
    vehicle._post.assert_not_called()


def test_mixed_catalogue_resolves_each_feature_once():
    vehicle = vehicle_with_services(12, 874, 97, "883", 886, 2021, 235, 891)
    assert vehicle.can_read_location
    for feature in (Feature.LOCK_STATUS_CHECK, Feature.HORN_AND_LIGHTS, Feature.DRIVING_JOURNEY_HISTORY):
        assert vehicle.features.count(feature) == 1
    assert not vehicle.unknown_service_ids


@pytest.mark.parametrize("code", [97, 883])
def test_only_explicit_horn_services_enable_horn(code):
    assert Feature.HORN_AND_LIGHTS in vehicle_with_services(code).features


def test_inactive_and_unrecognised_services():
    vehicle = vehicle_with_services(services=[
        {"id": 886, "activationState": "EXPIRED"},
        {"id": "874", "activationState": "INACTIVE"},
        {"id": "private", "activationState": "ACTIVATED"},
        {"id": 420, "activationState": "ACTIVATED"},
        {"id": 891, "activationState": "ACTIVATED"},
    ])
    assert not vehicle.can_read_location
    assert not vehicle.can_read_hvac
    assert not vehicle.features
    assert vehicle.unknown_service_ids == ["420"]
