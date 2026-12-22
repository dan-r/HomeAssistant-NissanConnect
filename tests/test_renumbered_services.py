import pytest

from custom_components.nissan_connect.kamereon import Feature, NCISession

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"


def _features(requests_mock, services):
    """The features of a vehicle that declares these services."""
    requests_mock.get(
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current",
        json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "QASHQAI",
        "services": [{"id": i, "activationState": state} for i, state in services]}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0].features


def _active(*ids):
    return [(i, "ACTIVATED") for i in ids]


def test_a_renumbered_catalog_enables_the_features(requests_mock):
    features = _features(requests_mock, _active(874, 886, 883, 891))

    assert set(features) == {
        Feature.MY_CAR_FINDER, Feature.LOCK_STATUS_CHECK, Feature.HORN_AND_LIGHTS,
        Feature.TEMPERATURE, Feature.DRIVING_JOURNEY_HISTORY}


def test_the_declared_list_of_a_real_qashqai_is_enough(requests_mock):
    """The 33 services a Qashqai J12 2025 e-POWER declares."""
    declared = [1, 420, 5001, 730, 827, 835, 836, 851, 866, 871, 872, 873, 874, 875,
                876, 877, 878, 879, 880, 881, 883, 884, 885, 886, 888, 889, 891, 893,
                894, 909, 913, 915, 916]

    features = _features(requests_mock, _active(*declared))

    assert Feature.MY_CAR_FINDER in features
    assert Feature.LOCK_STATUS_CHECK in features
    assert Feature.HORN_AND_LIGHTS in features
    assert Feature.DRIVING_JOURNEY_HISTORY in features
    assert Feature.BREAKDOWN_ASSISTANCE_CALL in features


def test_each_feature_follows_its_own_number(requests_mock):
    assert Feature.MY_CAR_FINDER in _features(requests_mock, _active(874))
    assert Feature.HORN_AND_LIGHTS in _features(requests_mock, _active(883))
    assert Feature.LOCK_STATUS_CHECK in _features(requests_mock, _active(886))


def test_driving_history_needs_the_remote_status_check(requests_mock):
    """The app asks for both 891 and 886."""
    assert Feature.DRIVING_JOURNEY_HISTORY not in _features(requests_mock, _active(874, 891))
    assert Feature.DRIVING_JOURNEY_HISTORY in _features(requests_mock, _active(886, 891))


def test_the_temperature_follows_the_remote_status_check(requests_mock):
    assert Feature.TEMPERATURE in _features(requests_mock, _active(886))
    assert Feature.TEMPERATURE not in _features(requests_mock, _active(874, 883))


@pytest.mark.parametrize("wrong", [866, 871, 875])
def test_numbers_that_are_not_the_features_enable_nothing(requests_mock, wrong):
    """866 is customer identification, 871 theft notification, 875 MIL on."""
    features = _features(requests_mock, _active(wrong))

    assert Feature.MY_CAR_FINDER not in features
    assert Feature.LOCK_STATUS_CHECK not in features
    assert Feature.HORN_AND_LIGHTS not in features


def test_services_that_are_not_activated_are_ignored(requests_mock):
    features = _features(requests_mock, [
        (874, "DEACTIVATED"), (886, "ACTIVATED"), (883, "PENDING")])

    assert Feature.MY_CAR_FINDER not in features
    assert Feature.HORN_AND_LIGHTS not in features
    assert Feature.LOCK_STATUS_CHECK in features


def test_a_car_with_the_old_numbers_is_left_alone(requests_mock):
    """12 is the car finder of the old catalog: nothing is added to it."""
    features = _features(requests_mock, _active(12, 2021, 886, 883))

    assert Feature.MY_CAR_FINDER in features
    assert Feature.LOCK_STATUS_CHECK in features
    assert Feature.HORN_AND_LIGHTS not in features
    assert len(features) == len(set(features))


def test_no_service_gives_no_feature(requests_mock):
    assert _features(requests_mock, []) == []


def test_unknown_numbers_do_not_fail(requests_mock):
    assert _features(requests_mock, _active(4242, 9999)) == []


CAR_ADAPTER = "https://alliance-platform-caradapter-prod.apps.eu2.kamereon.io/car-adapter/"
PATROL_Y63 = [835, 851, 866, 871, 874, 875, 876, 878, 879, 880, 882, 883, 884, 885,
              886, 888, 891, 893, 894, 909, 915, 916, 922]


def _vehicle(requests_mock, ids):
    requests_mock.get(
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current",
        json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "PATROL",
        "services": [{"id": i, "activationState": "ACTIVATED"} for i in ids]}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0]


def test_the_declared_list_of_a_patrol_y63_enables_climate_and_locking(requests_mock):
    """The 23 services a Patrol Y63 2024 (GCC) declares."""
    features = _vehicle(requests_mock, PATROL_Y63).features

    assert Feature.CLIMATE_ON_OFF in features
    assert Feature.APP_DOOR_LOCKING in features
    assert Feature.MY_CAR_FINDER in features
    assert Feature.HORN_AND_LIGHTS in features


def test_climate_starts_the_engine_with_the_app_headers(requests_mock):
    from custom_components.nissan_connect.kamereon import HVACAction
    vehicle = _vehicle(requests_mock, PATROL_Y63)
    action = requests_mock.post(
        f"{CAR_ADAPTER}v1/cars/test-vin/actions/engine-start", json={"data": {}})

    vehicle.set_hvac_status(HVACAction.START, 22)
    vehicle.set_hvac_status(HVACAction.STOP)

    start, stop = action.request_history
    assert start.json() == {"data": {"type": "EngineStart", "attributes": {
        "action": "start", "srp": "", "temperatureSetting": "22.0",
        "temperatureUnit": 0, "hvacFunctionRequest": 1}}}
    assert stop.json() == {"data": {"type": "EngineStart", "attributes": {
        "action": "stop", "srp": ""}}}
    assert start.headers["App-Version"] == "3.16.2(1804)"
    assert start.headers["Content-Type"] == "application/vnd.api+json"


def test_lock_unlock_sends_the_app_body_without_srp(requests_mock):
    vehicle = _vehicle(requests_mock, PATROL_Y63)
    action = requests_mock.post(
        f"{CAR_ADAPTER}v1/cars/test-vin/actions/lock-unlock", json={"data": {}})

    vehicle.lock_unlock(None, "unlock")

    assert action.last_request.json() == {"data": {"type": "LockUnlock", "attributes": {
        "action": "unlock", "target": "doors_hatch"}}}


def test_a_running_engine_is_climate_on_and_zero_degrees_is_unknown(requests_mock):
    vehicle = _vehicle(requests_mock, PATROL_Y63)
    requests_mock.get(f"{CAR_ADAPTER}v1/cars/test-vin/hvac-status", json={"data": {"attributes": {
        "hvacStatus": "off", "remoteEngineStatus": 12,
        "externalTemperature": 0.0, "internalTemperature": 31.5}}})

    vehicle.fetch_hvac_status()

    assert vehicle.hvac_status is True
    assert vehicle.external_temperature is None
    assert vehicle.internal_temperature == 31.5


def test_older_cars_keep_the_old_requests(requests_mock):
    vehicle = _vehicle(requests_mock, [])
    assert vehicle._renumbered_catalog is False
