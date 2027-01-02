"""Tests for the simple app's offline open-geocode adapter (no real og binary)."""

from __future__ import annotations

import hashlib
import json
import urllib.error
from pathlib import Path

import pytest

from app import cities, open_geocode
from app.photon import PhotonError


class FakeProcess:
    def __init__(self, pid=9001, returncode=None):
        self.pid = pid
        self.returncode = returncode
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class FakeFallback:
    def __init__(self, response=None):
        self.calls = []
        self.started = False
        self.stopped = False
        self.response = response or {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [-87.6, 41.9]},
                    "properties": {"name": "fallback"},
                }
            ],
        }

    def proxy(self, endpoint, params=None):
        self.calls.append((endpoint, dict(params or {})))
        return self.response

    def start(self):
        self.started = True
        return {"running": True, "healthy": True, "message": "fallback started"}

    def stop(self):
        self.stopped = True
        return {"running": True, "healthy": True, "message": "fallback stopped"}

    def status(self):
        return {
            "running": True,
            "healthy": True,
            "pid": None,
            "host": "remote",
            "port": 0,
            "message": "fallback status",
            "error": None,
        }


def make_geocoder(tmp_path, fallback=None, packs=("chicago",), **kwargs):
    binary = tmp_path / "bin" / ("og.exe" if open_geocode.os.name == "nt" else "og")
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"#!/bin/sh\n")
    pack_dir = tmp_path / "packs"
    pack_dir.mkdir(parents=True, exist_ok=True)
    for key in packs:
        (pack_dir / f"{key}.ogp").write_bytes(b"pack")
    return open_geocode.OpenGeocodeGeocoder(
        bin_path=binary,
        pack_dir=pack_dir,
        port=2350,
        start_timeout=0.05,
        request_timeout=0.2,
        fallback=fallback,
        **kwargs,
    )


def feature(lon, lat, properties):
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": properties,
    }


def test_normalize_response_copies_address_fields_and_postcode():
    payload = {
        "features": [
            feature(
                -87.6652252,
                41.9664366,
                {
                    "name": "4637 N Dover St",
                    "address": {
                        "postcode": "60640",
                        "street": "N Dover St",
                        "locality": "Chicago",
                        "region": "IL",
                        "housenumber": "4637",
                    },
                },
            )
        ]
    }
    result = open_geocode._normalize_response(payload)
    assert result["type"] == "FeatureCollection"
    props = result["features"][0]["properties"]
    assert props["postcode"] == "60640"
    assert props["street"] == "N Dover St"
    assert props["city"] == "Chicago"
    assert props["state"] == "IL"
    assert props["housenumber"] == "4637"
    assert props["countrycode"] == "US"
    assert result["features"][0]["geometry"]["coordinates"] == [-87.6652252, 41.9664366]


def test_normalize_response_keeps_top_level_postcode_and_context_locality():
    payload = {
        "features": [
            feature(
                -74.0,
                40.7,
                {"postcode": "10001", "context": {"locality": {"name": "New York"}}},
            )
        ]
    }
    props = open_geocode._normalize_response(payload)["features"][0]["properties"]
    assert props["postcode"] == "10001"
    assert props["city"] == "New York"


def test_normalize_response_skips_malformed_features():
    result = open_geocode._normalize_response(
        {"features": [None, "bad", {"geometry": None, "properties": {}}]}
    )
    assert len(result["features"]) == 1
    assert result["features"][0]["properties"]["countrycode"] == "US"


def test_station_poi_filter_accepts_similar_bike_rental_only():
    payload = {
        "features": [
            feature(-87.63, 41.88, {"name": "State Street", "category": "highway:residential"}),
            feature(
                -87.628,
                41.89,
                {
                    "name": "Divvy - State St & Pearson St",
                    "layer": "poi",
                    "category": "amenity:bicycle_rental",
                },
            ),
        ]
    }
    matched = open_geocode._station_poi_payload(payload, "State Street & Pearson Street")
    assert matched is not None
    assert len(matched["features"]) == 1
    assert matched["features"][0]["properties"]["name"].startswith("Divvy")

    # A different station on the same street (Damen & 59th vs Damen & Lake)
    # must not be accepted as an offline hit.
    wrong = {
        "features": [
            feature(
                -87.65,
                41.9,
                {
                    "name": "Divvy - Damen Ave & 59th St",
                    "category": "amenity:bicycle_rental",
                },
            )
        ]
    }
    assert open_geocode._station_poi_payload(wrong, "Damen Ave & Lake St") is None
    assert open_geocode._names_similar(
        "W 21 St & 6 Ave", "Citi Bike - W 21 St & 6 Ave"
    )
    assert not open_geocode._names_similar("State St & Pearson St", "State Street")


def test_free_text_station_query_accepts_offline_poi_and_normalizes():
    # Use a unique scratch folder under tests/tmp so cleanup is deterministic.
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_proxy_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        geocoder = make_geocoder(scratch)
        calls = []
        payload = {
            "features": [
                feature(
                    -87.628,
                    41.89,
                    {
                        "name": "Divvy - State St & Pearson St",
                        "layer": "poi",
                        "category": "amenity:bicycle_rental",
                        "address": {"postcode": "60611", "locality": "Chicago"},
                    },
                )
            ]
        }

        def fake_get(city, path, params):
            calls.append((city, path, dict(params)))
            return payload

        geocoder._ensure_city_started = lambda city: None
        geocoder._get = fake_get
        response = geocoder.proxy(
            "api",
            {
                "q": "State St & Pearson St",
                "bbox": cities.CHICAGO.bbox_text,
                "lat": "41.88",
                "lon": "-87.63",
                "limit": "1",
            },
        )
        assert calls[0][1] == "autocomplete"
        assert calls[0][2]["q"] == "State St & Pearson St"
        assert calls[0][2]["limit"] == 5
        assert response["features"][0]["geometry"]["coordinates"] == [-87.628, 41.89]
        props = response["features"][0]["properties"]
        assert props["postcode"] == "60611"
        assert props["city"] == "Chicago"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_station_query_without_poi_match_uses_fallback():
    fallback = FakeFallback()
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_fallback_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        geocoder = make_geocoder(scratch, fallback=fallback)
        geocoder._ensure_city_started = lambda city: None
        geocoder._get = lambda city, path, params: {
            "features": [feature(-87.63, 41.88, {"name": "State Street", "category": "highway:residential"})]
        }
        params = {"q": "State St & Pearson St", "bbox": cities.CHICAGO.bbox_text, "limit": "1"}
        result = geocoder.proxy("api", params)
        assert result["features"][0]["properties"]["name"] == "fallback"
        assert fallback.calls == [("api", params)]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_station_query_without_match_or_fallback_returns_empty():
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_empty_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        geocoder = make_geocoder(scratch)
        geocoder._ensure_city_started = lambda city: None
        geocoder._get = lambda city, path, params: {"features": []}
        result = geocoder.proxy(
            "api",
            {"q": "Unknown & Somewhere", "bbox": cities.CHICAGO.bbox_text},
        )
        assert result == {"type": "FeatureCollection", "features": []}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_address_free_text_uses_geocode_and_fallback():
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_address_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        calls = []
        payload = {
            "features": [
                feature(
                    -87.6652252,
                    41.9664366,
                    {
                        "name": "4637 N Dover St",
                        "address": {"postcode": "60640", "locality": "Chicago", "region": "IL"},
                    },
                )
            ]
        }
        geocoder = make_geocoder(scratch)
        geocoder._ensure_city_started = lambda city: None
        geocoder._get = lambda city, path, params: calls.append((path, dict(params))) or payload
        response = geocoder.proxy(
            "api",
            {"q": "4637 N Dover St", "bbox": cities.CHICAGO.bbox_text, "limit": "1"},
        )
        assert calls[0][0] == "geocode"
        assert calls[0][1]["q"] == "4637 N Dover St Chicago IL"
        assert response["features"][0]["properties"]["postcode"] == "60640"

        fallback = FakeFallback()
        geocoder2 = make_geocoder(scratch / "b", fallback=fallback)
        geocoder2._ensure_city_started = lambda city: None
        geocoder2._get = lambda city, path, params: {"features": []}
        original = {"q": "4637 N Dover St", "bbox": cities.CHICAGO.bbox_text, "limit": "1"}
        assert geocoder2.proxy("api", original)["features"][0]["properties"]["name"] == "fallback"
        assert fallback.calls == [("api", original)]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_structured_search_composes_query_and_falls_back():
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_structured_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        calls = []
        geocoder = make_geocoder(scratch)
        geocoder._ensure_city_started = lambda city: None
        geocoder._get = lambda city, path, params: calls.append((path, dict(params))) or {
            "features": []
        }
        params = {
            "street": "N Dover St",
            "housenumber": "4637",
            "city": "Chicago",
            "state": "IL",
            "postcode": "60640",
            "bbox": cities.CHICAGO.bbox_text,
        }
        result = geocoder.proxy("structured", params)
        assert result == {"type": "FeatureCollection", "features": []}
        assert calls[0][0] == "geocode"
        assert calls[0][1]["q"] == "4637 N Dover St Chicago IL 60640"

        fallback = FakeFallback()
        geocoder2 = make_geocoder(scratch / "b", fallback=fallback)
        geocoder2._ensure_city_started = lambda city: None
        geocoder2._get = lambda city, path, params: {"features": []}
        assert geocoder2.proxy("structured", params)["features"][0]["properties"]["name"] == "fallback"
        assert fallback.calls == [("structured", params)]

        with pytest.raises(PhotonError, match="requires a street"):
            geocoder2.proxy("structured", {"housenumber": "4637"})
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_reverse_and_status_endpoints_and_unsupported_endpoint():
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_reverse_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        calls = []
        geocoder = make_geocoder(scratch)
        geocoder._ensure_city_started = lambda city: None
        geocoder._get = lambda city, path, params: calls.append((path, dict(params))) or {
            "features": [feature(-87.63, 41.88, {"name": "Chicago"})]
        }
        reverse = geocoder.proxy(
            "reverse",
            {"lat": "41.88", "lon": "-87.63", "bbox": cities.CHICAGO.bbox_text},
        )
        assert calls[-1][0] == "reverse"
        assert reverse["features"][0]["properties"]["name"] == "Chicago"

        geocoder.proxy("status", {"bbox": cities.CHICAGO.bbox_text})
        assert calls[-1][0] == "version"

        with pytest.raises(PhotonError, match="Reverse search requires"):
            geocoder.proxy("reverse", {"bbox": cities.CHICAGO.bbox_text})
        with pytest.raises(PhotonError, match="Unsupported geocoder endpoint"):
            geocoder.proxy("delete-everything")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_city_routing_uses_bbox_and_lat_lon():
    geocoder = open_geocode.OpenGeocodeGeocoder()
    assert geocoder._city_for_params({"bbox": cities.CHICAGO.bbox_text}) == "chicago"
    assert geocoder._city_for_params({"bbox": cities.NYC.bbox_text}) == "nyc"
    assert geocoder._city_for_params({"bbox": cities.DC.bbox_text}) == "dc"
    assert geocoder._city_for_params(
        {"lat": str(cities.NYC.center[0]), "lon": str(cities.NYC.center[1])}
    ) == "nyc"
    assert geocoder._city_for_params({"lat": "10", "lon": "10"}) == "chicago"
    assert geocoder._city_for_params({"lat": "bad", "lon": "bad"}) == "chicago"
    assert geocoder._port_for("chicago") == geocoder.base_port
    assert geocoder._port_for("nyc") == geocoder.base_port + 1
    assert geocoder._port_for("dc") == geocoder.base_port + 2


def test_missing_pack_uses_fallback_or_errors():
    fallback = FakeFallback()
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_missing_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        geocoder = make_geocoder(scratch, fallback=fallback)
        params = {"q": "x", "bbox": cities.NYC.bbox_text}
        assert geocoder.proxy("api", params)["features"][0]["properties"]["name"] == "fallback"
        assert fallback.calls == [("api", params)]

        no_fallback = make_geocoder(scratch / "b")
        with pytest.raises(PhotonError, match="No offline location pack is available"):
            no_fallback.proxy("api", params)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_fallback_lifecycle_when_no_packs_present():
    fallback = FakeFallback()
    geocoder = open_geocode.OpenGeocodeGeocoder(
        bin_path=None, pack_dir=Path.cwd() / "tests" / "tmp" / "no_packs", fallback=fallback
    )
    assert geocoder.status()["message"] == "fallback status"
    assert geocoder.start()["message"] == "fallback started"
    assert fallback.started is True
    assert geocoder.stop()["message"] == "fallback stopped"
    assert fallback.stopped is True
    assert geocoder.cleanup()["message"] == "fallback stopped"
    with pytest.raises(PhotonError, match="No offline location pack"):
        open_geocode.OpenGeocodeGeocoder(
            bin_path=None, pack_dir=Path.cwd() / "tests" / "tmp" / "no_packs"
        ).proxy("api", {"q": "x"})


def test_start_spawns_og_and_checks_readyz(monkeypatch):
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_start_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        spawned = []
        processes = []

        def fake_popen(command, stdout=None, stderr=None):
            spawned.append(command)
            process = FakeProcess()
            processes.append(process)
            return process

        monkeypatch.setattr(open_geocode.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(open_geocode, "_http_ok", lambda url, timeout: True)
        geocoder = make_geocoder(scratch)
        status = geocoder.start()
        assert status["running"] is True
        assert status["healthy"] is True
        assert status["pid"] == 9001
        assert status["message"] == "Offline location service started."
        assert spawned == [
            [
                str(geocoder.bin_path),
                "serve",
                str(geocoder.pack_dir / "chicago.ogp"),
                "--bind",
                "127.0.0.1:2350",
            ]
        ]

        # A second start does not spawn a duplicate process.
        second = geocoder.start()
        assert second["running"] is True
        assert len(spawned) == 1

        stopped = geocoder.stop()
        assert stopped["running"] is False
        assert stopped["message"] == "Offline location service stopped."
        assert processes[0].terminated is True
        assert geocoder.status()["running"] is False
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_start_multiple_city_packs_on_consecutive_ports(monkeypatch):
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_multi_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        spawned = []
        processes = []

        def fake_popen(command, stdout=None, stderr=None):
            spawned.append(command)
            process = FakeProcess(pid=9000 + len(processes))
            processes.append(process)
            return process

        monkeypatch.setattr(open_geocode.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(open_geocode, "_http_ok", lambda url, timeout: True)
        geocoder = make_geocoder(scratch, packs=("chicago", "nyc", "dc"))
        status = geocoder.start()
        assert len(spawned) == 3
        assert [cmd[-1] for cmd in spawned] == [
            "127.0.0.1:2350",
            "127.0.0.1:2351",
            "127.0.0.1:2352",
        ]
        assert status["running"] is True
        assert status["healthy"] is True
        assert status["port"] == 2350
        geocoder.stop()
        assert all(process.terminated for process in processes)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_unhealthy_start_cleans_up_process(monkeypatch):
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_unhealthy_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        processes = []

        def fake_popen(command, stdout=None, stderr=None):
            process = FakeProcess()
            processes.append(process)
            return process

        monkeypatch.setattr(open_geocode.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(open_geocode, "_http_ok", lambda url, timeout: False)
        monkeypatch.setattr(open_geocode.time, "sleep", lambda seconds: None)
        geocoder = make_geocoder(scratch)
        geocoder.start_timeout = 0.01
        status = geocoder.start()
        assert status["running"] is False
        assert status["healthy"] is False
        assert status["error"] == "Offline location service health check failed after startup."
        assert status["message"] == status["error"]
        assert processes[0].terminated is True
        assert geocoder._processes == {}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_process_exiting_during_startup_reports_error(monkeypatch):
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_exit_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        spawned = []

        def fake_popen(command, stdout=None, stderr=None):
            spawned.append(command)
            return FakeProcess(returncode=1)

        monkeypatch.setattr(open_geocode.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(open_geocode, "_http_ok", lambda url, timeout: False)
        geocoder = make_geocoder(scratch)
        status = geocoder.start()
        assert len(spawned) == 1
        assert status["running"] is False
        assert status["error"] == "Offline location service exited during startup."
        assert status["message"] == status["error"]
        assert geocoder._processes == {}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_start_reports_popen_failure_and_missing_binary(monkeypatch):
    import shutil

    scratch = Path.cwd() / "tests" / "tmp" / "og_popen_test"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        def broken_popen(command, stdout=None, stderr=None):
            raise OSError("boom")

        monkeypatch.setattr(open_geocode.subprocess, "Popen", broken_popen)
        monkeypatch.setattr(open_geocode, "_http_ok", lambda url, timeout: False)
        geocoder = make_geocoder(scratch)
        status = geocoder.start()
        assert status["running"] is False
        assert "Could not start the offline location service: boom" in status["error"]

        missing = open_geocode.OpenGeocodeGeocoder(
            bin_path=scratch / "missing-og",
            pack_dir=geocoder.pack_dir,
            port=2350,
        )
        missing_status = missing.start()
        assert missing_status["running"] is False
        assert "No offline location pack is downloaded." in missing_status["message"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class FakeDownloadResponse:
    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.status = 200

    def read(self, size=-1):
        if not self._chunks:
            return b""
        return self._chunks.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


def test_download_pack_verifies_hash_size_and_progress(monkeypatch, tmp_path):
    payload = b"offline pack bytes"
    digest = hashlib.sha256(payload).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "packs": {
                    "chicago": {
                        "asset": "chicago.ogp",
                        "url": "https://example.test/chicago.ogp",
                        "sha256": digest,
                        "size": len(payload),
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    requests = []

    def fake_urlopen(request, timeout=None, context=None):
        requests.append((request, timeout, context))
        return FakeDownloadResponse([payload[:4], payload[4:]])

    monkeypatch.setattr(open_geocode.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(open_geocode, "_build_ssl_context", lambda: "ctx")
    progress = []
    destination = open_geocode.download_pack(
        "chicago",
        pack_dir=tmp_path / "geocode",
        manifest_path=manifest,
        progress=lambda received, total: progress.append((received, total)),
    )
    assert destination.read_bytes() == payload
    assert not (tmp_path / "geocode" / ".chicago.ogp.part").exists()
    assert progress == [(4, len(payload)), (len(payload), len(payload))]
    request, timeout, context = requests[0]
    assert request.full_url == "https://example.test/chicago.ogp"
    assert timeout == 30
    assert context == "ctx"
    headers = {key.lower(): value for key, value in request.header_items()}
    assert "bikeshare-history" in headers["user-agent"]


def test_download_pack_rejects_bad_hash_size_and_http_errors(monkeypatch, tmp_path):
    payload = b"bytes"
    manifest = tmp_path / "manifest.json"

    def write_manifest(sha, size, url="https://example.test/chicago.ogp"):
        manifest.write_text(
            json.dumps(
                {
                    "packs": {
                        "chicago": {
                            "asset": "chicago.ogp",
                            "url": url,
                            "sha256": sha,
                            "size": size,
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

    monkeypatch.setattr(open_geocode, "_build_ssl_context", lambda: None)
    monkeypatch.setattr(
        open_geocode.urllib.request,
        "urlopen",
        lambda request, timeout=None, context=None: FakeDownloadResponse([payload]),
    )
    write_manifest("0" * 64, len(payload))
    with pytest.raises(PhotonError, match="failed the SHA-256 check"):
        open_geocode.download_pack(
            "chicago", pack_dir=tmp_path / "p1", manifest_path=manifest
        )
    assert not (tmp_path / "p1" / "chicago.ogp").exists()
    assert not (tmp_path / "p1" / ".chicago.ogp.part").exists()

    write_manifest(hashlib.sha256(payload).hexdigest(), len(payload) + 1)
    with pytest.raises(PhotonError, match="expected"):
        open_geocode.download_pack(
            "chicago", pack_dir=tmp_path / "p2", manifest_path=manifest
        )
    assert not (tmp_path / "p2" / "chicago.ogp").exists()

    write_manifest(hashlib.sha256(payload).hexdigest(), len(payload))
    monkeypatch.setattr(
        open_geocode.urllib.request,
        "urlopen",
        lambda request, timeout=None, context=None: (_ for _ in ()).throw(
            urllib.error.URLError("offline")
        ),
    )
    with pytest.raises(PhotonError, match="Could not download offline locations for chicago"):
        open_geocode.download_pack(
            "chicago", pack_dir=tmp_path / "p3", manifest_path=manifest
        )
    assert not (tmp_path / "p3" / "chicago.ogp").exists()

    manifest.write_text(json.dumps({"packs": {}}), encoding="utf-8")
    with pytest.raises(PhotonError, match="No offline location pack is published"):
        open_geocode.download_pack(
            "chicago", pack_dir=tmp_path / "p4", manifest_path=manifest
        )


def test_committed_manifest_lists_all_city_packs():
    manifest = open_geocode.pack_manifest()
    assert manifest["release_tag"] == "geocode-data-v1"
    assert manifest["og_version"] == open_geocode.OG_VERSION
    assert manifest["schema_version"] == 12
    packs = manifest["packs"]
    assert set(packs) == {"chicago", "nyc", "dc"}
    for city_key, entry in packs.items():
        assert entry["asset"] == f"{city_key}.ogp"
        assert entry["url"].endswith(f"/geocode-data-v1/{city_key}.ogp")
        assert len(entry["sha256"]) == 64
        assert entry["size"] > 0
        assert open_geocode.pack_info(city_key) == entry


def test_env_overrides_for_pack_dir_and_binary(monkeypatch, tmp_path):
    monkeypatch.setenv("BIKESHARE_GEOCODE_DIR", str(tmp_path / "packs"))
    monkeypatch.setenv("OG_BIN", str(tmp_path / "bin" / "og"))
    assert open_geocode.default_pack_dir() == tmp_path / "packs"
    assert open_geocode.default_bin_path() == tmp_path / "bin" / "og"
