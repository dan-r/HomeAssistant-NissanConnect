import base64
import hashlib
import re
import socket
import struct
import threading
import time
from urllib.parse import parse_qs, urlparse
from oauthlib.oauth2 import TokenExpiredError
from unittest.mock import patch

import pytest
import requests

from custom_components.nissan_connect.kamereon import Feature, HVACAction, NCISession, NissanAuthError
from custom_components.nissan_connect.kamereon.kamereon import REQUEST_TIMEOUT


AUTH_BASE_URL = "https://login.mynissan-account.com/"
BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"
REDIRECT_URI = "com://wso2.service.nci"


def login_form():
    return """
        <html><body>
        <form action="../commonauth" method="post" id="loginForm">
            <input type="hidden" name="regionCode" value="NG">
            <input type="hidden" name="username" value="">
            <input type="hidden" name="sessionDataKey" value="test-session">
            <input type="text" name="userName">
            <input type="password" name="password">
        </form>
        </body></html>
    """


def register_successful_login(requests_mock):
    requests_mock.get(
        f"{AUTH_BASE_URL}oauth2/authorize",
        status_code=302,
        headers={
            "Location": (
                f"{AUTH_BASE_URL}authenticationendpoint/login.do"
                "?sessionDataKey=test-session"
            )
        },
    )
    requests_mock.get(
        f"{AUTH_BASE_URL}authenticationendpoint/login.do",
        text=login_form(),
    )
    requests_mock.post(
        f"{AUTH_BASE_URL}commonauth",
        status_code=302,
        headers={"Location": f"{REDIRECT_URI}?code=test-code&state=test-state"},
    )
    requests_mock.post(
        f"{AUTH_BASE_URL}oauth2/token",
        json={
            "access_token": "wso2-access-token",
            "refresh_token": "wso2-refresh-token",
            "id_token": "wso2-id-token",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )
    requests_mock.post(
        f"{BFF_BASE_URL}v1/oauth2/access_token",
        json={
            "access_token": "kamereon-access-token",
            "refresh_token": "kamereon-refresh-token",
            "id_token": "kamereon-id-token",
            "token_type": "Bearer",
            "expires_in": 1800,
        },
    )


def test_login_exchanges_oneid_for_kamereon_token(requests_mock):
    register_successful_login(requests_mock)
    session = NCISession(region="EU")

    with patch(
        "custom_components.nissan_connect.kamereon.kamereon.secrets.token_urlsafe",
        side_effect=["v" * 64, "test-state"],
    ):
        session.login("test@example.com", "test-password")

    authorize_request = requests_mock.request_history[0]
    authorize_query = parse_qs(urlparse(authorize_request.url).query)
    expected_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(("v" * 64).encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    assert authorize_query["code_challenge"] == [expected_challenge]
    assert authorize_query["code_challenge_method"] == ["S256"]
    assert authorize_query["locale"] == ["en_GB"]

    login_request = next(
        request for request in requests_mock.request_history
        if request.path == "/commonauth"
    )
    login_data = parse_qs(login_request.text)
    assert login_data["userName"] == ["test@example.com"]
    assert login_data["username"] == ["NG/test@example.com"]
    assert login_data["regionCode"] == ["NG"]

    wso2_request = next(
        request for request in requests_mock.request_history
        if request.path == "/oauth2/token"
    )
    wso2_data = parse_qs(wso2_request.text)
    assert wso2_data["code_verifier"] == ["v" * 64]
    assert wso2_data["code"] == ["test-code"]

    kamereon_request = next(
        request for request in requests_mock.request_history
        if request.path == "/bff-web/v1/oauth2/access_token"
    )
    assert kamereon_request.headers["Authorization"] == "wso2-id-token"
    assert parse_qs(urlparse(kamereon_request.url).query)["platform"] == ["Android"]
    assert session.oauth.token["access_token"] == "kamereon-access-token"
    assert session.oauth.token["refresh_token"] == "kamereon-refresh-token"


def test_login_rejects_invalid_credentials(requests_mock):
    requests_mock.get(
        f"{AUTH_BASE_URL}oauth2/authorize",
        status_code=302,
        headers={
            "Location": f"{AUTH_BASE_URL}authenticationendpoint/login.do"
        },
    )
    requests_mock.get(
        f"{AUTH_BASE_URL}authenticationendpoint/login.do",
        text=login_form(),
    )
    requests_mock.post(
        f"{AUTH_BASE_URL}commonauth",
        status_code=302,
        headers={
            "Location": (
                f"{AUTH_BASE_URL}authenticationendpoint/login.do"
                "?authFailure=true"
            )
        },
    )

    session = NCISession(region="EU")
    with patch(
        "custom_components.nissan_connect.kamereon.kamereon.secrets.token_urlsafe",
        side_effect=["v" * 64, "test-state"],
    ), pytest.raises(NissanAuthError, match="Invalid credentials"):
        session.login("test@example.com", "wrong-password")


def test_login_rejects_callback_without_code(requests_mock):
    requests_mock.get(
        f"{AUTH_BASE_URL}oauth2/authorize",
        status_code=302,
        headers={
            "Location": f"{AUTH_BASE_URL}authenticationendpoint/login.do"
        },
    )
    requests_mock.get(
        f"{AUTH_BASE_URL}authenticationendpoint/login.do",
        text=login_form(),
    )
    requests_mock.post(
        f"{AUTH_BASE_URL}commonauth",
        status_code=302,
        headers={"Location": f"{REDIRECT_URI}?error=access_denied&state=test-state"},
    )

    session = NCISession(region="EU")
    with patch(
        "custom_components.nissan_connect.kamereon.kamereon.secrets.token_urlsafe",
        side_effect=["v" * 64, "test-state"],
    ), pytest.raises(NissanAuthError, match="Invalid credentials"):
        session.login("test@example.com", "wrong-password")


def test_login_transport_error_is_not_auth_error(requests_mock):
    requests_mock.get(
        f"{AUTH_BASE_URL}oauth2/authorize",
        exc=requests.ConnectionError,
    )
    session = NCISession(region="EU")

    with pytest.raises(
        RuntimeError, match="Unable to contact Nissan login"
    ) as error_info:
        session.login("test@example.com", "test-password")

    assert not isinstance(error_info.value, NissanAuthError)


def test_login_rejects_external_form_target(requests_mock):
    external_url = "https://example.invalid/collect"
    requests_mock.get(
        f"{AUTH_BASE_URL}oauth2/authorize",
        text=login_form().replace("../commonauth", external_url),
    )
    session = NCISession(region="EU")

    with patch(
        "custom_components.nissan_connect.kamereon.kamereon.secrets.token_urlsafe",
        side_effect=["v" * 64, "test-state"],
    ), pytest.raises(RuntimeError, match="Unexpected Nissan login form target"):
        session.login("test@example.com", "test-password")

    assert all(request.url != external_url for request in requests_mock.request_history)


def test_login_rejects_external_authorization_redirect(requests_mock):
    register_successful_login(requests_mock)
    external_url = "https://example.invalid/callback"
    requests_mock.post(
        f"{AUTH_BASE_URL}commonauth",
        status_code=302,
        headers={"Location": external_url},
    )
    session = NCISession(region="EU")

    with patch(
        "custom_components.nissan_connect.kamereon.kamereon.secrets.token_urlsafe",
        side_effect=["v" * 64, "test-state"],
    ), pytest.raises(RuntimeError, match="Unexpected Nissan authorization redirect"):
        session.login("test@example.com", "test-password")

    assert all(request.url != external_url for request in requests_mock.request_history)


def test_token_exchange_rejects_external_redirect(requests_mock):
    register_successful_login(requests_mock)
    external_url = "https://example.invalid/token"
    requests_mock.post(
        f"{AUTH_BASE_URL}oauth2/token",
        status_code=307,
        headers={"Location": external_url},
    )
    session = NCISession(region="EU")

    with patch(
        "custom_components.nissan_connect.kamereon.kamereon.secrets.token_urlsafe",
        side_effect=["v" * 64, "test-state"],
    ), pytest.raises(RuntimeError, match="Nissan OneID token"):
        session.login("test@example.com", "test-password")

    assert all(request.url != external_url for request in requests_mock.request_history)


def test_refreshes_kamereon_token_and_preserves_refresh_token(requests_mock):
    requests_mock.post(
        f"{BFF_BASE_URL}v1/oauth2/refresh-token",
        json={
            "access_token": "new-access-token",
            "token_type": "Bearer",
            "expires_in": 1800,
        },
    )
    session = NCISession(region="EU")
    session._kamereon_refresh_token = "existing-refresh-token"

    session._refresh_kamereon_token()

    request = requests_mock.last_request
    assert request.headers["Authorization"] == "existing-refresh-token"
    assert request.json() == {"scope": "openid profile vehicles"}
    assert session.oauth.token["access_token"] == "new-access-token"
    assert session.oauth.token["refresh_token"] == "existing-refresh-token"


def test_request_retries_with_refreshed_kamereon_token(requests_mock):
    user_url = (
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current"
    )
    requests_mock.get(
        user_url,
        [
            {"status_code": 401},
            {"json": {"userId": "test-user"}},
        ],
    )
    requests_mock.post(
        f"{BFF_BASE_URL}v1/oauth2/refresh-token",
        json={
            "access_token": "new-access-token",
            "token_type": "Bearer",
            "expires_in": 1800,
        },
    )
    session = NCISession(region="EU")
    session._kamereon_refresh_token = "existing-refresh-token"
    session._install_kamereon_token({
        "access_token": "old-access-token",
        "refresh_token": "existing-refresh-token",
        "token_type": "Bearer",
        "expires_in": 1800,
    })

    response = session.request("GET", user_url)

    assert response.json() == {"userId": "test-user"}
    user_requests = [
        request for request in requests_mock.request_history
        if request.url == user_url
    ]
    assert [request.headers["Authorization"] for request in user_requests] == [
        "Bearer old-access-token",
        "Bearer new-access-token",
    ]


def test_fetch_vehicles_uses_kamereon_bearer_token(requests_mock):
    user_url = (
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current"
    )
    vehicles_url = f"{BFF_BASE_URL}v5/users/test-user/cars"
    requests_mock.get(user_url, json={"userId": "test-user"})
    requests_mock.get(vehicles_url, json={"data": [{"vin": "test-vin"}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "refresh_token": "kamereon-refresh-token",
        "token_type": "Bearer",
        "expires_in": 1800,
    })

    vehicles = session.fetch_vehicles()

    assert [vehicle.vin for vehicle in vehicles] == ["TEST-VIN"]
    assert [request.headers["Authorization"] for request in requests_mock.request_history] == [
        "Bearer kamereon-access-token",
        "Bearer kamereon-access-token",
    ]


def test_login_requires_credentials():
    session = NCISession(region="EU")

    with pytest.raises(RuntimeError, match="Credentials are required"):
        session.login()


def test_vehicle_request_does_not_retry_auth_failures(requests_mock):
    """A bad password must surface at once, not drive repeated logins."""
    user_url = (
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current"
    )
    vehicles_url = f"{BFF_BASE_URL}v5/users/test-user/cars"
    requests_mock.get(user_url, json={"userId": "test-user"})
    requests_mock.get(vehicles_url, json={"data": [{"vin": "test-vin"}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer",
        "expires_in": 1800,
    })
    vehicle = session.fetch_vehicles()[0]

    with patch.object(
        session, "request", side_effect=NissanAuthError("Invalid credentials")
    ) as mock_request:
        with pytest.raises(NissanAuthError):
            vehicle._get("https://example.invalid/anything")

    assert mock_request.call_count == 1


def _vehicle(requests_mock, model="TOWNSTAR"):
    """A vehicle whose session is already authenticated."""
    user_url = (
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current"
    )
    requests_mock.get(user_url, json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [
        {"vin": "test-vin", "modelName": model}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer",
        "expires_in": 1800,
    })
    return session.fetch_vehicles()[0]


CAR_BASE_URL = (
    "https://alliance-platform-caradapter-prod.apps.eu2.kamereon.io/car-adapter/"
)
# Verbatim from a Townstar (dan-r/HomeAssistant-NissanConnect#109)
GATEWAY_NOT_IMPLEMENTED = {"errors": [{
    "status": "Not Implemented", "code": "501", "title": "Not supported Feature",
    "detail": "This feature is not technically supported by this gateway"}]}


def _cockpit_requests(requests_mock):
    return [r.path for r in requests_mock.request_history if "cockpit" in r.path]


def test_cockpit_still_uses_v1_when_it_works(requests_mock):
    """Cars that work today must not gain an extra request."""
    vehicle = _vehicle(requests_mock, model="LEAF")
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {"totalMileage": 1000.0, "fuelLevel": 50}}})

    vehicle.fetch_cockpit()

    assert vehicle.total_mileage == 1000.0
    assert _cockpit_requests(requests_mock) == ["/car-adapter/v1/cars/test-vin/cockpit"]


def test_cockpit_falls_back_to_v2_when_gateway_does_not_implement_v1(requests_mock):
    """The Townstar's RVG gateway answers v1 with 501 but serves v2."""
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit",
                      json=GATEWAY_NOT_IMPLEMENTED, status_code=501)
    requests_mock.get(f"{CAR_BASE_URL}v2/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {"fuelAutonomy": 671.0, "fuelQuantity": 52.0,
                       "totalMileage": 2580.0}}})

    vehicle.fetch_cockpit()

    assert vehicle.total_mileage == 2580.0
    assert vehicle.fuel_autonomy == 671.0
    assert vehicle.fuel_quantity == 52.0
    assert _cockpit_requests(requests_mock) == [
        "/car-adapter/v1/cars/test-vin/cockpit",
        "/car-adapter/v2/cars/test-vin/cockpit",
    ]


@pytest.mark.parametrize("cockpit, expected", [
    # A 2021 Qashqai (petrol) answers 0 litres with range left
    ({"fuelAutonomy": 300, "fuelQuantity": 0.0}, None),
    ({"fuelAutonomy": 300.0, "fuelQuantity": 21.5}, 21.5),
    # No range left, or no range at all: 0 may be true, so it is kept
    ({"fuelAutonomy": 0, "fuelQuantity": 0.0}, 0.0),
    ({"fuelQuantity": 0.0}, 0.0),
])
def test_zero_fuel_quantity_with_range_left_is_unknown(requests_mock, cockpit, expected):
    vehicle = _vehicle(requests_mock, model="QASHQAI")
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {**cockpit, "totalMileage": 1000}}})

    vehicle.fetch_cockpit()

    assert vehicle.fuel_quantity == expected
    assert vehicle.fuel_autonomy == cockpit.get("fuelAutonomy")


def test_cockpit_version_is_resolved_only_once(requests_mock):
    """After the first fetch we must stop calling the unsupported version."""
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit",
                      json=GATEWAY_NOT_IMPLEMENTED, status_code=501)
    requests_mock.get(f"{CAR_BASE_URL}v2/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {"totalMileage": 2580.0}}})

    vehicle.fetch_cockpit()
    vehicle.fetch_cockpit()
    vehicle.fetch_cockpit()

    assert _cockpit_requests(requests_mock) == [
        "/car-adapter/v1/cars/test-vin/cockpit",
        "/car-adapter/v2/cars/test-vin/cockpit",
        "/car-adapter/v2/cars/test-vin/cockpit",
        "/car-adapter/v2/cars/test-vin/cockpit",
    ]


def test_cockpit_does_not_probe_other_versions_on_a_real_error(requests_mock):
    """A 403 is a real failure, not 'try another version'."""
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit", status_code=403, json={
        "errors": [{"status": "Forbidden", "code": "403", "title": "security.access"}]})

    with pytest.raises(ValueError):
        vehicle.fetch_cockpit()

    assert _cockpit_requests(requests_mock) == ["/car-adapter/v1/cars/test-vin/cockpit"]


def test_cockpit_raises_when_no_version_is_served(requests_mock):
    vehicle = _vehicle(requests_mock)
    for version in ("v1", "v2"):
        requests_mock.get(f"{CAR_BASE_URL}{version}/cars/TEST-VIN/cockpit",
                          json=GATEWAY_NOT_IMPLEMENTED, status_code=501)

    with pytest.raises(ValueError):
        vehicle.fetch_cockpit()


def test_api_requests_time_out(requests_mock):
    """A stalled connection must not block the executor thread forever."""
    vehicle = _vehicle(requests_mock, model="LEAF")
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {"totalMileage": 1000.0}}})

    vehicle.fetch_cockpit()

    assert requests_mock.request_history
    assert all(r.timeout == REQUEST_TIMEOUT for r in requests_mock.request_history)


def test_get_is_retried_after_a_transport_error(requests_mock):
    vehicle = _vehicle(requests_mock, model="LEAF")
    url = f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit"
    requests_mock.get(url, [
        {"exc": requests.ConnectionError("reset")},
        {"json": {"data": {"attributes": {"totalMileage": 1000.0}}}},
    ])

    with patch("custom_components.nissan_connect.kamereon.kamereon.time.sleep"):
        vehicle.fetch_cockpit()

    assert vehicle.total_mileage == 1000.0
    assert _cockpit_requests(requests_mock) == [
        "/car-adapter/v1/cars/test-vin/cockpit",
        "/car-adapter/v1/cars/test-vin/cockpit",
    ]


def test_car_command_is_not_resent_after_a_timeout(requests_mock):
    """The horn may already be sounding; a retry would sound it again."""
    vehicle = _vehicle(requests_mock, model="LEAF")
    vehicle.features.append(Feature.HORN_AND_LIGHTS)
    requests_mock.post(f"{CAR_BASE_URL}v1/cars/TEST-VIN/actions/horn-lights",
                       exc=requests.Timeout("read timed out"))

    with patch("custom_components.nissan_connect.kamereon.kamereon.time.sleep"):
        with pytest.raises(requests.Timeout):
            vehicle.control_horn_lights("start", "horn_lights")

    assert [r.path for r in requests_mock.request_history if "horn-lights" in r.path] == [
        "/car-adapter/v1/cars/test-vin/actions/horn-lights",
    ]


class _ResettingGateway:
    """A local server that resets a connection the second time it is used.

    The real gateway does this to a keep-alive connection that has sat idle
    for about five minutes: it does not close it, it resets it when the next
    request arrives.
    """

    def __init__(self):
        self.requests = []
        self.resets = 0
        self._connections = []
        self._threads = []
        self._server = socket.socket()
        self._server.bind(("127.0.0.1", 0))
        self._server.listen()
        self.base_url = "http://127.0.0.1:%d/" % self._server.getsockname()[1]
        self._start(self._accept)

    def _start(self, target, *args):
        thread = threading.Thread(target=target, args=args)
        self._threads.append(thread)
        thread.start()

    def _accept(self):
        while True:
            try:
                connection, _ = self._server.accept()
            except OSError:
                return
            self._connections.append(connection)
            self._start(self._serve, connection)

    def _serve(self, connection):
        received = b""
        while b"\r\n\r\n" not in received:
            chunk = connection.recv(65536)
            if not chunk:
                return
            received += chunk
        head, _, body = received.partition(b"\r\n\r\n")
        length = re.search(rb"(?i)\r\ncontent-length: *(\d+)", head)
        while length and len(body) < int(length.group(1)):
            body += connection.recv(65536)
        method, path, _ = head.split(b"\r\n", 1)[0].decode().split(" ")
        self.requests.append((method, path))
        connection.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Content-Length: 2\r\n\r\n{}")
        if connection.recv(1, socket.MSG_PEEK):
            self.resets += 1
            time.sleep(0.2)  # let the whole request arrive before the reset
            connection.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            connection.close()

    def close(self):
        for open_socket in [self._server, *self._connections]:
            try:
                open_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for thread in self._threads:
            thread.join()
        for open_socket in [self._server, *self._connections]:
            open_socket.close()


@pytest.fixture
def resetting_gateway(socket_enabled):
    gateway = _ResettingGateway()
    yield gateway
    gateway.close()


def test_car_command_is_sent_on_a_new_connection(
        requests_mock, resetting_gateway, monkeypatch):
    """A command is sent once, so it must not meet a connection the gateway dropped."""
    monkeypatch.setenv("OAUTHLIB_INSECURE_TRANSPORT", "1")
    vehicle = _vehicle(requests_mock, model="LEAF")
    vehicle.features.append(Feature.CLIMATE_ON_OFF)
    base_url = resetting_gateway.base_url
    monkeypatch.setitem(vehicle.session.settings, "car_adapter_base_url", base_url)
    requests_mock.register_uri(
        "GET", re.compile(re.escape(base_url)), real_http=True)
    requests_mock.register_uri(
        "POST", re.compile(re.escape(base_url)), real_http=True)

    # A fetch leaves a kept-alive connection in the pool.
    vehicle._get(f"{base_url}v1/cars/{vehicle.vin}/hvac-status")
    vehicle.set_hvac_status(HVACAction.START, 20)

    assert resetting_gateway.requests == [
        ("GET", f"/v1/cars/{vehicle.vin}/hvac-status"),
        ("POST", f"/v1/cars/{vehicle.vin}/actions/hvac-start"),
    ]
    assert resetting_gateway.resets == 0


def test_persistent_401_is_not_retried(requests_mock):
    """Each retry would cost another full login, so give up after one."""
    vehicle = _vehicle(requests_mock, model="LEAF")

    with patch.object(
        vehicle.session, "request", side_effect=TokenExpiredError()
    ) as mock_request:
        with pytest.raises(TokenExpiredError):
            vehicle._get("https://example.invalid/anything")

    assert mock_request.call_count == 1


# Verbatim from a petrol Townstar (dan-r/HomeAssistant-NissanConnect#109)
BATTERY_ADAPTER_500 = {"errors": [{
    "code": "500", "status": "Internal Server Error",
    "title": "BatteryAdapter.getBatteryStatus()"}]}


def _ice_vehicle(requests_mock):
    """A vehicle that does not advertise BATTERY_STATUS."""
    user_url = (
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current"
    )
    requests_mock.get(user_url, json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "TOWNSTAR",
        "services": [{"id": "12", "activationState": "ACTIVATED"}]}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0]


def _battery_requests(requests_mock):
    return [r.path for r in requests_mock.request_history if "battery-status" in r.path]


def test_battery_status_is_probed_then_abandoned(requests_mock):
    """A car whose gateway 500s here must not be asked forever."""
    vehicle = _ice_vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/battery-status",
                      json=BATTERY_ADAPTER_500, status_code=500)

    for _ in range(10):
        vehicle.fetch_battery_status()

    assert len(_battery_requests(requests_mock)) == 3
    assert vehicle._battery_status_supported is False


def test_a_transient_error_does_not_abandon_the_endpoint(requests_mock):
    """An ICE vehicle that does publish its range here must keep it."""
    vehicle = _ice_vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/battery-status", [
        {"json": BATTERY_ADAPTER_500, "status_code": 500},
        {"json": BATTERY_ADAPTER_500, "status_code": 500},
        {"json": {"data": {"attributes": {"rangeHvacOn": 480}}}, "status_code": 200},
        {"json": BATTERY_ADAPTER_500, "status_code": 500},
    ])

    for _ in range(4):
        vehicle.fetch_battery_status()

    assert vehicle.range_hvac_on == 480
    assert vehicle._battery_status_supported is True
    assert len(_battery_requests(requests_mock)) == 4


def test_an_ev_still_raises_immediately(requests_mock):
    """With BATTERY_STATUS active an error is a real failure, not a probe."""
    user_url = (
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current"
    )
    requests_mock.get(user_url, json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "LEAF",
        "services": [{"id": "319", "activationState": "ACTIVATED"}]}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    vehicle = session.fetch_vehicles()[0]
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/battery-status",
                      json=BATTERY_ADAPTER_500, status_code=500)

    with pytest.raises(ValueError):
        vehicle.fetch_battery_status()
    assert vehicle._battery_status_supported is True


def test_optional_fetch_warning_does_not_log_the_full_vin(requests_mock, caplog):
    """Request errors carry the URL, and the URL carries the VIN."""
    vehicle = _vehicle(requests_mock, model="LEAF")
    vehicle.battery_status_last_updated = None
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/battery-status", json={})
    requests_mock.get(
        f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit",
        exc=requests.ConnectionError(
            "Max retries exceeded with url: /car-adapter/v1/cars/TEST-VIN/cockpit"))

    with patch("custom_components.nissan_connect.kamereon.kamereon.time.sleep"):
        vehicle.fetch_all()

    ours = "\n".join(r.getMessage() for r in caplog.records
                     if r.name.startswith("custom_components.nissan_connect"))
    assert "fetch_cockpit failed for #VIN" in ours
    assert "/cars/***VIN/cockpit" in ours
    assert "TEST-VIN" not in ours


def _refresh_requests(requests_mock):
    return [r.path.rsplit("/", 1)[-1] for r in requests_mock.request_history
            if "/actions/refresh-" in r.path]


def _mock_refresh_actions(requests_mock, hvac=None):
    for action in ("refresh-location", "refresh-battery-status"):
        requests_mock.post(f"{CAR_BASE_URL}v1/cars/TEST-VIN/actions/{action}", json={"data": {}})
    requests_mock.post(f"{CAR_BASE_URL}v1/cars/TEST-VIN/actions/refresh-hvac-status",
                       **(hvac or {"json": {"data": {}}}))


def test_refresh_also_asks_for_hvac_status(requests_mock):
    """Without it, a climate session that ends on its own is never seen."""
    vehicle = _vehicle(requests_mock, model="LEAF")
    vehicle.features.append(Feature.CLIMATE_ON_OFF)
    _mock_refresh_actions(requests_mock)

    vehicle.refresh()

    assert "refresh-hvac-status" in _refresh_requests(requests_mock)


def test_refresh_does_not_ask_for_hvac_status_without_climate(requests_mock):
    vehicle = _vehicle(requests_mock, model="LEAF")
    _mock_refresh_actions(requests_mock)

    vehicle.refresh()

    assert "refresh-hvac-status" not in _refresh_requests(requests_mock)


def test_refresh_survives_a_gateway_that_rejects_hvac_refresh(requests_mock):
    """The location and battery refreshes must still count."""
    vehicle = _vehicle(requests_mock, model="LEAF")
    vehicle.features.append(Feature.CLIMATE_ON_OFF)
    _mock_refresh_actions(requests_mock, hvac={
        "json": GATEWAY_NOT_IMPLEMENTED, "status_code": 501})

    vehicle.refresh()

    assert "refresh-hvac-status" in _refresh_requests(requests_mock)


def test_refresh_still_raises_auth_errors_from_hvac_refresh(requests_mock):
    vehicle = _vehicle(requests_mock, model="LEAF")
    vehicle.features.append(Feature.CLIMATE_ON_OFF)
    _mock_refresh_actions(requests_mock)

    with patch.object(vehicle, "refresh_hvac_status",
                      side_effect=NissanAuthError("Invalid credentials")):
        with pytest.raises(NissanAuthError):
            vehicle.refresh()


def test_refresh_survives_a_rejected_location_refresh(requests_mock):
    vehicle = _ice_vehicle(requests_mock)
    vehicle.features.append(Feature.MY_CAR_FINDER)

    with patch.object(vehicle, "refresh_location", side_effect=ValueError("forbidden")), \
            patch.object(vehicle, "refresh_battery_status") as battery:
        vehicle.refresh()

    battery.assert_called_once_with()


def test_refresh_still_raises_auth_errors_from_location_refresh(requests_mock):
    vehicle = _ice_vehicle(requests_mock)

    with patch.object(vehicle, "refresh_location", side_effect=NissanAuthError("expired")):
        with pytest.raises(NissanAuthError):
            vehicle.refresh()
def test_lock_status_missing_from_the_response_is_not_reported_as_locked(requests_mock):
    vehicle = _ice_vehicle(requests_mock)
    vehicle.features.append(Feature.LOCK_STATUS_CHECK)
    requests_mock.get(
        "{}v1/cars/{}/lock-status".format(vehicle.session.settings["car_adapter_base_url"], vehicle.vin),
        json={"data": {"attributes": {"lastUpdateTime": "2026-01-01T12:00:00Z"}}},
    )

    vehicle.fetch_lock_status()

    assert vehicle.lock_status is None


@pytest.mark.parametrize("status", [302, 403, 500])
def test_trip_history_rejects_http_errors_even_with_empty_summaries(requests_mock, status):
    vehicle = _vehicle(requests_mock)
    history = requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/trip-history",
                                status_code=status, json={"data": {"attributes": {"summaries": []}}})

    with pytest.raises(ValueError, match=f"HTTP {status}"):
        vehicle.fetch_trip_histories()
    assert history.call_count == 1


@pytest.mark.parametrize("summaries", [None, {}, ""])
def test_trip_history_rejects_non_list_summaries(requests_mock, summaries):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/trip-history",
                      json={"data": {"attributes": {"summaries": summaries}}})

    with pytest.raises(ValueError, match="summaries"):
        vehicle.fetch_trip_histories()


def test_trip_history_accepts_an_empty_list(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/trip-history",
                      json={"data": {"attributes": {"summaries": []}}})

    assert vehicle.fetch_trip_histories() == []
