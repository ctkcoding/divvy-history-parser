"""Tests for the simple app's RemoteGeocoder (mocked HTTP only)."""

import json
import urllib.error
import urllib.request

import pytest

from app.geocoder import BUSY_MESSAGE, RemoteGeocoder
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

    def fake_urlopen(request, timeout=None):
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
    assert "divvy-history" in headers["user-agent"]


def test_proxy_rejects_unsupported_endpoint(captured_requests):
    geocoder = RemoteGeocoder(min_interval=0)
    with pytest.raises(PhotonError):
        geocoder.proxy("delete-everything")
    assert captured_requests == []


def test_proxy_429_raises_friendly_busy_message(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0).proxy("api", {"q": "x"})
    assert str(excinfo.value) == BUSY_MESSAGE


def test_proxy_other_http_error_is_friendly(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 500, "Boom", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0).proxy("api", {"q": "x"})
    assert "HTTP 500" in str(excinfo.value)


def test_proxy_unreachable_mentions_internet(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.URLError("no network")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(PhotonError) as excinfo:
        RemoteGeocoder(min_interval=0).proxy("api", {"q": "x"})
    assert "internet connection" in str(excinfo.value)


def test_proxy_invalid_json_raises(monkeypatch):
    def fake_urlopen(request, timeout=None):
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
        lambda request, timeout=None: _FakeResponse(b"{}"),
    )

    geocoder = RemoteGeocoder(min_interval=1.0)
    geocoder.proxy("api", {"q": "one"})
    geocoder.proxy("api", {"q": "two"})

    # Both calls land within the same instant of simulated time, so each
    # request waits out the full one-second interval.
    assert sleeps == [1.0, 1.0]
