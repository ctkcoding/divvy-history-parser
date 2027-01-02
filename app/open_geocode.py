"""Java-free local geocoder adapter for open-geocode packs (simple app).

Implements the same ``proxy``/``status``/``start``/``stop``/``cleanup``
interface as ``PhotonManager`` and ``RemoteGeocoder``. Each city's pack is
served by a Flask-managed ``og serve`` subprocess on localhost; when a city
pack is not present (or the ``og`` binary is missing) the optional
``RemoteGeocoder`` fallback handles that city, so the simple app keeps
working before packs are downloaded.

The adapter translates the Photon endpoints ``app/geo.py`` uses into
open-geocode's HTTP API and reshapes open-geocode's GeoJSON responses into the
Photon FeatureCollection contract (``geometry.coordinates`` +
``properties.postcode``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app import branding, cities
from app.geocoder import _build_ssl_context
from app.photon import ALLOWED_ENDPOINTS, PhotonError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = Path(__file__).resolve().parent / "data" / "geocode_manifest.json"

OG_VERSION = "1.1.1"
OG_HOST = os.environ.get("OG_HOST", "127.0.0.1")
OG_PORT = int(os.environ.get("OG_PORT", "2323"))
OG_START_TIMEOUT = float(os.environ.get("OG_START_TIMEOUT", "8"))
OG_REQUEST_TIMEOUT = float(os.environ.get("OG_REQUEST_TIMEOUT", "10"))
OG_DOWNLOAD_CHUNK = 1024 * 1024
OG_USER_AGENT = "bikeshare-history-simple/1.0 (local ride-history app)"

HOUSE_NUMBER_RE = re.compile(r"^\d+[A-Za-z]?\s+")
STREET_WORD_MAP = {
    "street": "st",
    "st": "st",
    "avenue": "ave",
    "ave": "ave",
    "road": "rd",
    "rd": "rd",
    "drive": "dr",
    "dr": "dr",
    "boulevard": "blvd",
    "blvd": "blvd",
    "place": "pl",
    "pl": "pl",
    "court": "ct",
    "ct": "ct",
    "parkway": "pkwy",
    "pkwy": "pkwy",
    "terrace": "ter",
    "ter": "ter",
    "circle": "cir",
    "cir": "cir",
    "highway": "hwy",
    "hwy": "hwy",
    "lane": "ln",
    "ln": "ln",
    "square": "sq",
    "sq": "sq",
}
STATION_POI_SIMILARITY = 0.85
BRAND_TOKENS = {
    "divvy",
    "citi",
    "bike",
    "bikeshare",
    "capital",
    "lyft",
    "station",
    "dock",
}


def default_pack_dir() -> Path:
    override = branding.env_value("GEOCODE_DIR") or os.environ.get("OG_PACK_DIR")
    if override:
        return Path(override).expanduser()
    return PROJECT_ROOT / "app" / "data" / "geocode"


def pack_path(city: str, pack_dir: Path | str | None = None) -> Path:
    directory = Path(pack_dir) if pack_dir is not None else default_pack_dir()
    return directory / f"{cities.get_city(city).key}.ogp"


def default_bin_path() -> Path | None:
    override = os.environ.get("OG_BIN") or os.environ.get("OPEN_GEOCODE_BIN")
    if override:
        return Path(override).expanduser()
    executable = "og.exe" if os.name == "nt" else "og"
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / executable)
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / executable)
    candidates.append(PROJECT_ROOT / "build" / "tmp" / "og-bin" / executable)
    found = shutil.which("og")
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def pack_manifest(manifest_path: Path | str | None = None) -> dict[str, object]:
    path = Path(manifest_path) if manifest_path is not None else MANIFEST_PATH
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"packs": {}}


def pack_info(city: str, manifest_path: Path | str | None = None) -> dict[str, object] | None:
    packs = pack_manifest(manifest_path).get("packs") or {}
    entry = packs.get(cities.get_city(city).key) if isinstance(packs, dict) else None
    return entry if isinstance(entry, dict) else None


def download_pack(
    city: str,
    pack_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
    progress=None,
) -> Path:
    """Download and SHA-256 verify one city pack from the release manifest."""
    key = cities.get_city(city).key
    info = pack_info(key, manifest_path)
    if not info or not info.get("url"):
        raise PhotonError(f"No offline location pack is published for {key}.")
    directory = Path(pack_dir) if pack_dir is not None else default_pack_dir()
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{key}.ogp"
    partial = directory / f".{key}.ogp.part"
    request = urllib.request.Request(str(info["url"]), headers={"User-Agent": OG_USER_AGENT})
    digest = hashlib.sha256()
    received = 0
    expected_size = int(info.get("size") or 0)
    try:
        with urllib.request.urlopen(
            request, timeout=30, context=_build_ssl_context()
        ) as response:
            with open(partial, "wb") as handle:
                while True:
                    chunk = response.read(OG_DOWNLOAD_CHUNK)
                    if not chunk:
                        break
                    handle.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    if progress is not None:
                        progress(received, expected_size)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        partial.unlink(missing_ok=True)
        raise PhotonError(
            f"Could not download offline locations for {key}: {exc}"
        ) from exc
    expected_hash = str(info.get("sha256") or "").lower()
    if expected_hash and digest.hexdigest().lower() != expected_hash:
        partial.unlink(missing_ok=True)
        raise PhotonError(
            f"Downloaded offline locations for {key} failed the SHA-256 check."
        )
    if expected_size and received != expected_size:
        partial.unlink(missing_ok=True)
        raise PhotonError(
            f"Downloaded offline locations for {key} had {received} bytes, "
            f"expected {expected_size}."
        )
    partial.replace(destination)
    return destination


def _http_ok(url: str, timeout: float) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def _read_json(url: str, timeout: float) -> dict[str, object]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except OSError:
            pass
        raise PhotonError(
            f"Location lookup failed: HTTP {exc.code} from the local location "
            f"service{': ' + detail.strip() if detail.strip() else ''}."
        ) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise PhotonError(f"Location lookup failed: {exc}") from exc
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PhotonError("The local location service returned invalid JSON.") from exc
    return data if isinstance(data, dict) else {}


def _feature_postcode(properties: dict[str, object]) -> str | None:
    postcode = properties.get("postcode")
    if postcode is None:
        address = properties.get("address")
        if isinstance(address, dict):
            postcode = address.get("postcode")
    if postcode is None:
        return None
    text = str(postcode).strip()
    return text or None


def _name_tokens(text: str) -> set[str]:
    cleaned = str(text or "").lower()
    cleaned = cleaned.replace("&", " and ").replace("/", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    tokens: set[str] = set()
    for token in cleaned.split():
        if not token:
            continue
        tokens.add(STREET_WORD_MAP.get(token, token))
    return tokens


def _names_similar(query: str, candidate: str) -> bool:
    query_tokens = _name_tokens(query)
    candidate_tokens = _name_tokens(candidate) - BRAND_TOKENS
    if not query_tokens or not candidate_tokens:
        return False
    overlap = len(query_tokens & candidate_tokens)
    larger = max(len(query_tokens), len(candidate_tokens))
    return larger > 0 and overlap / larger >= STATION_POI_SIMILARITY


def _station_poi_payload(
    payload: dict[str, object], query: str
) -> dict[str, object] | None:
    """Keep only a high-confidence bike-share station POI match.

    open-geocode's autocomplete returns street centroids for many
    intersection-like station names; committing those would place stations
    miles from their real intersection. Only an ``amenity:bicycle_rental``
    POI whose name closely matches the query is safe to accept offline.
    """
    features = payload.get("features")
    if not isinstance(features, list):
        return None
    for feature in features:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            continue
        if properties.get("category") != "amenity:bicycle_rental":
            continue
        candidate_name = str(properties.get("name") or properties.get("label") or "")
        if _names_similar(query, candidate_name):
            return {"type": "FeatureCollection", "features": [feature]}
    return None


def _normalize_response(payload: dict[str, object]) -> dict[str, object]:
    """Reshape open-geocode GeoJSON into the Photon contract geo.py reads."""
    features = payload.get("features")
    normalized: list[dict[str, object]] = []
    if isinstance(features, list):
        for feature in features:
            if not isinstance(feature, dict):
                continue
            properties = feature.get("properties")
            props = dict(properties) if isinstance(properties, dict) else {}
            postcode = _feature_postcode(props)
            if postcode:
                props["postcode"] = postcode
            address = props.get("address")
            context = props.get("context")
            locality = ""
            if isinstance(context, dict):
                locality_entry = context.get("locality")
                if isinstance(locality_entry, dict):
                    locality = str(locality_entry.get("name") or "")
            if isinstance(address, dict):
                if not props.get("street") and address.get("street"):
                    props["street"] = address["street"]
                if not props.get("city"):
                    props["city"] = address.get("locality") or locality
                if not props.get("state") and address.get("region"):
                    props["state"] = address["region"]
                if not props.get("housenumber") and address.get("housenumber"):
                    props["housenumber"] = address["housenumber"]
            elif locality and not props.get("city"):
                props["city"] = locality
            props.setdefault("countrycode", "US")
            normalized.append(
                {
                    "type": "Feature",
                    "geometry": feature.get("geometry"),
                    "properties": props,
                }
            )
    return {"type": "FeatureCollection", "features": normalized}


class OpenGeocodeGeocoder:
    """Serve downloaded open-geocode city packs on localhost, no Java needed.

    One ``og serve`` process per available city pack, bound to localhost on
    consecutive ports starting at ``OG_PORT`` (Chicago 2323, NYC 2324, DC
    2325). ``fallback`` handles any city whose pack or binary is unavailable.
    """

    def __init__(
        self,
        bin_path: str | Path | None = None,
        pack_dir: str | Path | None = None,
        host: str | None = None,
        port: int | None = None,
        start_timeout: float | None = None,
        request_timeout: float | None = None,
        fallback=None,
        manifest_path: str | Path | None = None,
    ) -> None:
        self.bin_path = Path(bin_path) if bin_path is not None else default_bin_path()
        self.pack_dir = Path(pack_dir) if pack_dir is not None else default_pack_dir()
        self.host = host or OG_HOST
        self.base_port = port if port is not None else OG_PORT
        self.start_timeout = start_timeout or OG_START_TIMEOUT
        self.request_timeout = request_timeout or OG_REQUEST_TIMEOUT
        self.fallback = fallback
        self.manifest_path = manifest_path
        self._lock = threading.Lock()
        self._processes: dict[str, subprocess.Popen] = {}
        self._last_error: str | None = None

    def _port_for(self, city: str) -> int:
        key = cities.get_city(city).key
        try:
            offset = cities.CITY_ORDER.index(key)
        except ValueError:
            offset = 0
        return self.base_port + offset

    def _base_url(self, city: str) -> str:
        return f"http://{self.host}:{self._port_for(city)}"

    def _pack_for(self, city: str) -> Path:
        return self.pack_dir / f"{cities.get_city(city).key}.ogp"

    def local_available(self, city: str) -> bool:
        return bool(
            self.bin_path is not None
            and self.bin_path.is_file()
            and self._pack_for(city).is_file()
        )

    def available_cities(self) -> list[str]:
        return [key for key in cities.CITY_ORDER if self.local_available(key)]

    def _health_unlocked(self, city: str) -> bool:
        process = self._processes.get(city)
        if process is None or process.poll() is not None:
            return False
        return _http_ok(f"{self._base_url(city)}/readyz", self.request_timeout)

    def _aggregate_unlocked(self, message: str | None = None) -> dict[str, object]:
        available = self.available_cities()
        if not available:
            if self.fallback is not None:
                status = dict(self.fallback.status())
                if message:
                    status["message"] = message
                return status
            return {
                "running": False,
                "healthy": False,
                "pid": None,
                "host": self.host,
                "port": self.base_port,
                "message": message or "No offline location pack is downloaded.",
                "error": self._last_error,
            }
        running_cities = [
            key
            for key in available
            if key in self._processes and self._processes[key].poll() is None
        ]
        healthy_cities = [key for key in running_cities if self._health_unlocked(key)]
        first = healthy_cities[0] if healthy_cities else (running_cities[0] if running_cities else available[0])
        process = self._processes.get(first)
        return {
            "running": bool(running_cities),
            "healthy": bool(healthy_cities),
            "pid": process.pid if process is not None and process.poll() is None else None,
            "host": self.host,
            "port": self._port_for(first),
            "message": message,
            "error": self._last_error if not healthy_cities else None,
        }

    def status(self) -> dict[str, object]:
        with self._lock:
            return self._aggregate_unlocked()

    def _start_city_unlocked(self, city: str) -> dict[str, object]:
        if self._health_unlocked(city):
            return self._aggregate_unlocked("Offline location service is already running.")
        existing = self._processes.get(city)
        if existing is not None:
            if existing.poll() is None:
                self._terminate_unlocked(city)
            else:
                self._processes.pop(city, None)
        if self.bin_path is None or not self.bin_path.is_file():
            self._last_error = f"og binary not found at {self.bin_path}."
            return self._aggregate_unlocked(self._last_error)
        pack = self._pack_for(city)
        if not pack.is_file():
            self._last_error = f"Offline location pack not found at {pack}."
            return self._aggregate_unlocked(self._last_error)
        command = [
            str(self.bin_path),
            "serve",
            str(pack),
            "--bind",
            f"{self.host}:{self._port_for(city)}",
        ]
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError) as exc:
            self._last_error = f"Could not start the offline location service: {exc}"
            return self._aggregate_unlocked(self._last_error)
        self._processes[city] = process
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self._processes.pop(city, None)
                self._last_error = "Offline location service exited during startup."
                return self._aggregate_unlocked(self._last_error)
            if _http_ok(f"{self._base_url(city)}/readyz", self.request_timeout):
                self._last_error = None
                return self._aggregate_unlocked("Offline location service started.")
            time.sleep(0.1)
        self._last_error = "Offline location service health check failed after startup."
        self._terminate_unlocked(city)
        return self._aggregate_unlocked(self._last_error)

    def _terminate_unlocked(self, city: str) -> None:
        process = self._processes.pop(city, None)
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        except (OSError, ValueError):
            try:
                process.kill()
            except (OSError, ValueError):
                pass

    def start(self) -> dict[str, object]:
        with self._lock:
            available = self.available_cities()
            if not available:
                if self.fallback is not None:
                    return dict(self.fallback.start())
                return self._aggregate_unlocked(
                    "No offline location pack is downloaded."
                )
            for city in available:
                process = self._processes.get(city)
                if (
                    process is None
                    or process.poll() is not None
                    or not self._health_unlocked(city)
                ):
                    self._start_city_unlocked(city)
                    if self._last_error and not self._health_unlocked(city):
                        break
            result = self._aggregate_unlocked("Offline location service started.")
            if not result.get("healthy") and self._last_error:
                result["message"] = self._last_error
            return result

    def stop(self) -> dict[str, object]:
        with self._lock:
            for city in list(self._processes):
                self._terminate_unlocked(city)
            self._last_error = None
            if not self.available_cities() and self.fallback is not None:
                return dict(self.fallback.stop())
            return self._aggregate_unlocked("Offline location service stopped.")

    def cleanup(self) -> dict[str, object]:
        return self.stop()

    def download_pack(self, city: str, progress=None) -> Path:
        return download_pack(
            city,
            pack_dir=self.pack_dir,
            manifest_path=self.manifest_path,
            progress=progress,
        )

    def _city_for_params(self, params: dict[str, object]) -> str:
        bbox = params.get("bbox")
        if bbox is not None:
            text = str(bbox).strip()
            for config in cities.city_list():
                if text == config.bbox_text:
                    return config.key
        lat = params.get("lat")
        lon = params.get("lon")
        if lat is not None and lon is not None:
            try:
                latitude = float(lat)
                longitude = float(lon)
            except (TypeError, ValueError):
                return cities.DEFAULT_CITY
            for config in cities.city_list():
                min_lon, min_lat, max_lon, max_lat = config.bbox
                if min_lon <= longitude <= max_lon and min_lat <= latitude <= max_lat:
                    return config.key
        return cities.DEFAULT_CITY

    def _ensure_city_started(self, city: str) -> None:
        with self._lock:
            process = self._processes.get(city)
            if (
                process is not None
                and process.poll() is None
                and self._health_unlocked(city)
            ):
                return
            status = self._start_city_unlocked(city)
            if not self._health_unlocked(city):
                raise PhotonError(
                    status.get("error")
                    or "The offline location service could not be started."
                )

    def _get(self, city: str, path: str, params: dict[str, object]) -> dict[str, object]:
        query = urllib.parse.urlencode(
            {key: value for key, value in params.items() if value not in (None, "")}
        )
        url = f"{self._base_url(city)}/{path}"
        if query:
            url += f"?{query}"
        return _read_json(url, self.request_timeout)

    def _search(
        self, city: str, path: str, params: dict[str, object]
    ) -> dict[str, object]:
        payload = self._get(city, path, params)
        if payload.get("features"):
            return payload
        return payload

    def proxy(self, endpoint: str, params: dict[str, object] | None = None) -> dict[str, object]:
        if endpoint not in ALLOWED_ENDPOINTS:
            raise PhotonError(f"Unsupported geocoder endpoint '{endpoint}'.")
        values = dict(params or {})
        city = self._city_for_params(values)
        if not self.local_available(city):
            if self.fallback is not None:
                return self.fallback.proxy(endpoint, values)
            raise PhotonError(
                f"No offline location pack is available for {cities.get_city(city).label}."
            )
        self._ensure_city_started(city)
        config = cities.get_city(city)
        limit = values.get("limit") or "1"
        focus = ""
        if values.get("lat") is not None and values.get("lon") is not None:
            focus = f"{values['lat']},{values['lon']}"
        elif config.center:
            focus = f"{config.center[0]},{config.center[1]}"
        bbox = values.get("bbox") or config.bbox_text

        if endpoint == "status":
            payload = self._get(city, "version", {})
        elif endpoint == "reverse":
            if values.get("lat") is None or values.get("lon") is None:
                raise PhotonError("Reverse search requires lat and lon.")
            payload = self._get(
                city,
                "reverse",
                {
                    "lat": values["lat"],
                    "lon": values["lon"],
                    "limit": limit,
                    "radius": values.get("radius"),
                },
            )
        elif endpoint == "structured":
            street = str(values.get("street") or "").strip()
            if not street:
                raise PhotonError("Structured search requires a street.")
            housenumber = str(values.get("housenumber") or "").strip()
            query_parts = [
                housenumber,
                street,
                str(values.get("city") or config.city),
                str(values.get("state") or config.state),
                str(values.get("postcode") or ""),
            ]
            query = " ".join(part for part in query_parts if part)
            payload = self._search(
                city,
                "geocode",
                {"q": query, "focus": focus, "bbox": bbox, "limit": limit},
            )
            if not payload.get("features"):
                if self.fallback is not None:
                    return self.fallback.proxy(endpoint, values)
                payload = {"features": []}
        else:
            query = str(values.get("q") or "").strip()
            if not query:
                raise PhotonError("Free-text search requires q.")
            search_query = f"{query} {config.city} {config.state}"
            if HOUSE_NUMBER_RE.match(query) and "&" not in query:
                # Address-style manual overrides resolve well offline with
                # og's TIGER-backed structured geocoder.
                payload = self._search(
                    city,
                    "geocode",
                    {"q": search_query, "focus": focus, "bbox": bbox, "limit": limit},
                )
                if not payload.get("features"):
                    if self.fallback is not None:
                        return self.fallback.proxy(endpoint, values)
                    payload = {"features": []}
            else:
                # Station-name/intersection queries are the Phase 0 weak spot:
                # accept only high-confidence bike-share POI hits offline, and
                # let the online fallback handle the rest (hybrid mode).
                try:
                    candidate_limit = max(int(limit), 5)
                except (TypeError, ValueError):
                    candidate_limit = 5
                raw_payload = self._get(
                    city,
                    "autocomplete",
                    {
                        "q": query,
                        "focus": focus,
                        "bbox": bbox,
                        "limit": candidate_limit,
                    },
                )
                matched = _station_poi_payload(raw_payload, query)
                if matched is not None:
                    payload = matched
                elif self.fallback is not None:
                    return self.fallback.proxy(endpoint, values)
                else:
                    payload = {"features": []}
        return _normalize_response(payload)
