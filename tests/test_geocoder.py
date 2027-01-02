"""Tests for the simple app's RemoteGeocoder (mocked HTTP only)."""

import json
import socket
import sys
import types
import urllib.error
import urllib.request

import pytest

from app.geocoder import BUSY_MESSAGE, RemoteGeocoder, _build_ssl_context
from app.photon import PhotonError


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args) -> None:
        return None


@pytest.fixture
def captured_requests(monkeypatch):
    """Record urlopen calls; return them after each test's request."""
    captured = []

    def fake_urlopen(request, timeout=None, context=None):
        captured.append(request)
        return _FakeResponse(json.dumps({"type": "FeatureCollection", "features": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return captured


def test_proxy_sends_user_agent_query_and_skips_none_params(captured_requests):
    geocoder = RemoteGeocoder(min_interval=0)
    result = geocoder.proxy("api", {"q": "State & Demo", "limit": 1, "missing": None})

    assert result["features"] == []
    assert len(captured_requests) == 1
    request = captured_requests[0]
    assert request.full_url.startswith("https://photon.komoot.io/api?")
    assert "q=State+%26+Demo" in request.full_url
    assert "missing" not in request.full_url
    headers = {key.lower(): value for key, value in request.header_items()}
    assert "bikeshare-history" in headers["user-agent"]


def test_proxy_rejects_unsupported_endpoint(captured_requests):
    geocoder = RemoteGeocoder(min_interval=0)
    with pytest.raises(PhotonError):
        geocoder.proxy("delete-everything")
    assert captured_requests == []


def test_proxy_429_raises_friendly_busy_message(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None, context=None):
        calls.append(request)
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert str(excinfo.value) == BUSY_MESSAGE
    # Rate limits are not retried: one request only.
    assert len(calls) == 1


def test_proxy_other_http_error_is_friendly(monkeypatch):
    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.HTTPError(request.full_url, 500, "Boom", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert "HTTP 500" in str(excinfo.value)


def test_proxy_unreachable_mentions_internet(monkeypatch):
    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.URLError("no network")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert "internet connection" in str(excinfo.value)
    assert "unreachable" in str(excinfo.value)


def test_proxy_retries_transient_network_failure_then_succeeds(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None, context=None):
        calls.append(request)
        if len(calls) < 3:
            raise urllib.error.URLError("temporary blip")
        return _FakeResponse(json.dumps({"type": "FeatureCollection", "features": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert result["features"] == []
    assert len(calls) == 3


def test_proxy_backoff_delays_between_retries(monkeypatch):
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)

    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.URLError("down")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError):
        RemoteGeocoder(min_interval=0).proxy("api", {"q": "x"})
    # Default RETRY_BASE_DELAY of 0.5s with linear backoff per attempt.
    assert sleeps == [0.5, 1.0]


def test_proxy_dns_failure_names_host_and_reason(monkeypatch):
    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.URLError(socket.gaierror(-2, "Name or service not known"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    message = str(excinfo.value)
    assert "photon.komoot.io" in message
    assert "hostname could not be resolved" in message
    assert "internet connection" in message


def test_proxy_timeout_message_mentions_timeout_duration(monkeypatch):
    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0, request_timeout=2.5, retry_base_delay=0).proxy(
            "api", {"q": "x"}
        )
    assert "did not respond within 2.5 seconds" in str(excinfo.value)


def test_proxy_http_5xx_is_retried(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None, context=None):
        calls.append(request)
        if len(calls) < 3:
            raise urllib.error.HTTPError(request.full_url, 503, "Unavailable", {}, None)
        return _FakeResponse(json.dumps({"features": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert result["features"] == []
    assert len(calls) == 3


def test_proxy_http_4xx_is_not_retried(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None, context=None):
        calls.append(request)
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert len(calls) == 1
    assert "HTTP 404" in str(excinfo.value)


def test_proxy_invalid_json_raises(monkeypatch):
    def fake_urlopen(request, timeout=None, context=None):
        return _FakeResponse(b"not json")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0).proxy("api", {"q": "x"})
    assert "invalid JSON" in str(excinfo.value)


def test_lifecycle_methods_mirror_photon_manager_shape():
    geocoder = RemoteGeocoder()
    for status in (geocoder.status(), geocoder.start(), geocoder.stop(), geocoder.cleanup()):
        assert status["running"] is True
        assert status["healthy"] is True
        assert status["pid"] is None
        assert status["error"] is None
        assert {"host", "port", "message"} <= set(status)


def test_throttle_sleeps_between_requests(monkeypatch):
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    ticks = iter([0.0, 0.2, 0.2, 0.2])
    monkeypatch.setattr("app.geocoder.time.monotonic", lambda: next(ticks))
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda request, timeout=None, context=None: _FakeResponse(b"{}"),
    )

    geocoder = RemoteGeocoder(min_interval=1.0)
    geocoder.proxy("api", {"q": "one"})
    geocoder.proxy("api", {"q": "two"})

    # Both calls land within the same instant of simulated time, so each
    # request waits out the full one-second interval.
    assert sleeps == [1.0, 1.0]


def test_proxy_passes_ssl_context_to_urlopen(monkeypatch):
    sentinel = object()
    monkeypatch.setattr("app.geocoder._build_ssl_context", lambda: sentinel)
    seen = {}

    def fake_urlopen(request, timeout=None, context=None):
        seen["context"] = context
        return _FakeResponse(json.dumps({"features": []}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    RemoteGeocoder(min_interval=0, retry_base_delay=0).proxy("api", {"q": "x"})
    assert seen["context"] is sentinel


def test_build_ssl_context_prefers_certifi(monkeypatch):
    fake_certifi = types.ModuleType("certifi")
    fake_certifi.where = lambda: "/fake/certifi/cacert.pem"
    monkeypatch.setitem(sys.modules, "certifi", fake_certifi)
    calls = []

    def fake_create(cafile=None, **kwargs):
        calls.append(cafile)
        return "certifi-context"

    monkeypatch.setattr("app.geocoder.ssl.create_default_context", fake_create)
    assert _build_ssl_context() == "certifi-context"
    assert calls == ["/fake/certifi/cacert.pem"]


def test_build_ssl_context_falls_back_to_macos_system_bundle(monkeypatch):
    # A None entry in sys.modules makes "import certifi" raise ImportError.
    monkeypatch.setitem(sys.modules, "certifi", None)
    monkeypatch.setattr(sys, "platform", "darwin")
    calls = []

    def fake_create(cafile=None, **kwargs):
        calls.append(cafile)
        return "system-context"

    monkeypatch.setattr("app.geocoder.ssl.create_default_context", fake_create)
    assert _build_ssl_context() == "system-context"
    assert calls == ["/etc/ssl/cert.pem"]


def test_build_ssl_context_falls_back_when_certifi_bundle_missing(monkeypatch):
    fake_certifi = types.ModuleType("certifi")
    fake_certifi.where = lambda: "/nonexistent/cacert.pem"
    monkeypatch.setitem(sys.modules, "certifi", fake_certifi)
    monkeypatch.setattr(sys, "platform", "darwin")
    calls = []

    def fake_create(cafile=None, **kwargs):
        calls.append(cafile)
        if cafile == "/nonexistent/cacert.pem":
            raise FileNotFoundError(cafile)
        return "system-context"

    monkeypatch.setattr("app.geocoder.ssl.create_default_context", fake_create)
    assert _build_ssl_context() == "system-context"
    assert calls == ["/nonexistent/cacert.pem", "/etc/ssl/cert.pem"]


def test_build_ssl_context_returns_none_without_certifi_or_system_bundle(monkeypatch):
    monkeypatch.setitem(sys.modules, "certifi", None)
    monkeypatch.setattr(sys, "platform", "linux")

    def unexpected(cafile=None, **kwargs):
        raise AssertionError("create_default_context should not be called")

    monkeypatch.setattr("app.geocoder.ssl.create_default_context", unexpected)
    assert _build_ssl_context() is None
