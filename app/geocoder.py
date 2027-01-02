"""Remote Photon geocoder client for the simple (packaged) app.

Implements the same proxy/status interface as ``app.photon.PhotonManager``
against the public ``photon.komoot.io`` instance, so the simple app needs no
local Java subprocess. Errors surface as ``PhotonError`` exactly like the
self-hosted backend, which keeps ``app/server.py`` call sites shared.
"""

from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from app.photon import ALLOWED_ENDPOINTS, PhotonError

REMOTE_BASE_URL = "https://photon.komoot.io"
REMOTE_USER_AGENT = "bikeshare-history-simple/1.0 (local ride-history app)"
REMOTE_REQUEST_TIMEOUT = 10.0
MIN_REQUEST_INTERVAL = 1.0
MAX_ATTEMPTS = 3
RETRY_BASE_DELAY = 0.5
BUSY_MESSAGE = "The location service is busy — try again in a minute."


def _attempts_text(attempts: int) -> str:
    return f"gave up after {attempts} attempt" + ("" if attempts == 1 else "s")


def _failure_reason(exc: BaseException, timeout: float) -> str:
    """Describe why the remote service could not be reached, for users."""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return "the hostname could not be resolved — check your DNS or internet connection"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return f"it did not respond within {timeout:g} seconds"
    if isinstance(reason, (ConnectionRefusedError, ConnectionResetError)):
        return "it refused the connection"
    if isinstance(reason, ssl.SSLError):
        return "the secure connection failed (certificate error)"
    if reason is None:
        return "the connection failed"
    return str(reason).strip() or "the connection failed"


def _build_ssl_context():
    """SSL context with a working CA bundle, or None for the OpenSSL default.

    Bundled Python installs (python.org framework builds, PyInstaller
    bundles) often ship without CA certificates, so every HTTPS call fails
    with CERTIFICATE_VERIFY_FAILED even though browsers and curl work via
    the system trust store. Prefer certifi's curated bundle, then the macOS
    system bundle, then whatever the interpreter provides by default.
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    except OSError:
        pass
    if sys.platform == "darwin":
        try:
            return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
        except OSError:
            pass
    return None


class RemoteGeocoder:
    """Stateless HTTPS geocoder with the full PhotonManager interface.

    ``start``/``stop``/``cleanup`` are no-ops that still return the same
    status dict shape, so callers that manage the backend lifecycle behave
    identically with or without a local Photon process. Requests are
    throttled to roughly one per second to respect the public instance's
    fair-use expectations.
    """

    def __init__(
        self,
        base_url: str | None = None,
        request_timeout: float | None = None,
        min_interval: float | None = None,
        user_agent: str | None = None,
        max_attempts: int | None = None,
        retry_base_delay: float | None = None,
    ) -> None:
        self.base_url = (base_url or REMOTE_BASE_URL).rstrip("/")
        self.request_timeout = request_timeout or REMOTE_REQUEST_TIMEOUT
        self.min_interval = min_interval if min_interval is not None else MIN_REQUEST_INTERVAL
        self.user_agent = user_agent or REMOTE_USER_AGENT
        self.max_attempts = max(1, max_attempts or MAX_ATTEMPTS)
        self.retry_base_delay = (
            retry_base_delay if retry_base_delay is not None else RETRY_BASE_DELAY
        )
        self._host = urllib.parse.urlsplit(self.base_url).hostname or self.base_url
        self._lock = threading.Lock()
        self._last_request_at = 0.0
        # Built once: a missing CA bundle is a property of the environment,
        # not of a single request. None means "use the OpenSSL default".
        self.ssl_context = _build_ssl_context()

    def _status(self, message: str | None = None) -> dict[str, object]:
        return {
            "running": True,
            "healthy": True,
            "pid": None,
            "host": self._host,
            "port": None,
            "message": message,
            "error": None,
        }

    def status(self) -> dict[str, object]:
        return self._status("Remote Photon geocoder available.")

    def start(self) -> dict[str, object]:
        return self._status("Remote Photon geocoder needs no startup.")

    def stop(self) -> dict[str, object]:
        return self._status("Remote Photon geocoder keeps no process.")

    def cleanup(self) -> dict[str, object]:
        return self.stop()

    def _throttle(self) -> None:
        """Space outbound requests at least ``min_interval`` seconds apart."""
        with self._lock:
            now = time.monotonic()
            wait = self.min_interval - (now - self._last_request_at)
            if wait > 0:
                time.sleep(wait)
            self._last_request_at = time.monotonic()

    def _retry_delay(self, attempts: int) -> None:
        """Back off before retrying a transient failure."""
        if self.retry_base_delay > 0:
            time.sleep(self.retry_base_delay * attempts)

    def proxy(self, endpoint: str, params: dict[str, object] | None = None) -> dict[str, object]:
        """Issue a GET against the remote Photon instance; mirror PhotonError.

        Transient network failures and HTTP 5xx responses are retried up to
        ``max_attempts`` times with a short linear backoff. Rate limits (429)
        and other 4xx responses fail immediately: retrying cannot help them.
        """
        if endpoint not in ALLOWED_ENDPOINTS:
            raise PhotonError(f"Unsupported geocoder endpoint '{endpoint}'.")
        query = urllib.parse.urlencode(
            {key: value for key, value in (params or {}).items() if value is not None}
        )
        url = f"{self.base_url}/{endpoint}"
        if query:
            url += f"?{query}"
        request = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        attempts = 0
        while attempts < self.max_attempts:
            attempts += 1
            self._throttle()
            try:
                with urllib.request.urlopen(
                    request, timeout=self.request_timeout, context=self.ssl_context
                ) as response:
                    payload = response.read()
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    raise PhotonError(BUSY_MESSAGE) from exc
                if exc.code >= 500 and attempts < self.max_attempts:
                    self._retry_delay(attempts)
                    continue
                raise PhotonError(
                    f"Location lookup failed: HTTP {exc.code} from the location "
                    f"service ({_attempts_text(attempts)})."
                ) from exc
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                if attempts < self.max_attempts:
                    self._retry_delay(attempts)
                    continue
                raise PhotonError(
                    "Location lookup needs an internet connection: the location "
                    f"service is unreachable ({self._host}: "
                    f"{_failure_reason(exc, self.request_timeout)}; "
                    f"{_attempts_text(attempts)})."
                ) from exc
            try:
                return json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PhotonError("The location service returned invalid JSON.") from exc
        raise PhotonError("The location service could not be reached.")  # pragma: no cover
