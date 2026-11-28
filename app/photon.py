"""Flask-managed Photon geocoder subprocess and HTTP proxy."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PHOTON_JAVA = os.environ.get("PHOTON_JAVA", "java")
PHOTON_JAR = os.environ.get("PHOTON_JAR", "/opt/photon/photon.jar")
PHOTON_DATA_DIR = os.environ.get("PHOTON_DATA_DIR", str(PROJECT_ROOT / "photon_data"))
PHOTON_HOST = os.environ.get("PHOTON_HOST", "127.0.0.1")
PHOTON_PORT = int(os.environ.get("PHOTON_PORT", "2322"))
PHOTON_START_TIMEOUT = float(os.environ.get("PHOTON_START_TIMEOUT", "15"))
PHOTON_REQUEST_TIMEOUT = float(os.environ.get("PHOTON_REQUEST_TIMEOUT", "10"))

ALLOWED_ENDPOINTS = {"api", "structured", "reverse", "status"}


class PhotonError(Exception):
    """A user-facing Photon lifecycle or proxy failure."""


def _read_json(url: str, timeout: float) -> dict[str, object]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = response.read()
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise PhotonError(f"Photon request failed: {exc}") from exc
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PhotonError("Photon returned invalid JSON.") from exc


class PhotonManager:
    """Manage a single embedded Photon process bound to localhost.

    A lock guards against duplicate processes. ``start`` checks ``/status`` after
    spawning and cleans up a failed process; ``stop`` terminates then kills if
    needed. Manual overrides and unlocated entries remain app-side concerns.
    """

    def __init__(
        self,
        jar_path: str | None = None,
        data_dir: str | None = None,
        host: str | None = None,
        port: int | None = None,
        java_bin: str | None = None,
        start_timeout: float | None = None,
        request_timeout: float | None = None,
    ) -> None:
        self.jar_path = jar_path or PHOTON_JAR
        self.data_dir = data_dir or PHOTON_DATA_DIR
        self.host = host or PHOTON_HOST
        self.port = port or PHOTON_PORT
        self.java_bin = java_bin or PHOTON_JAVA
        self.start_timeout = start_timeout or PHOTON_START_TIMEOUT
        self.request_timeout = request_timeout or PHOTON_REQUEST_TIMEOUT
        self._lock = threading.Lock()
        self._process = None
        self._last_error = None

    def _base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _health_unlocked(self) -> bool:
        if self._process is None or self._process.poll() is not None:
            return False
        try:
            _read_json(f"{self._base_url()}/status", self.request_timeout)
            return True
        except PhotonError:
            return False

    def _status_unlocked(self, message: str | None = None) -> dict[str, object]:
        running = self._process is not None and self._process.poll() is None
        healthy = self._health_unlocked() if running else False
        pid = self._process.pid if self._process is not None and running else None
        return {
            "running": running,
            "healthy": healthy,
            "pid": pid,
            "host": self.host,
            "port": self.port,
            "message": message,
            "error": self._last_error,
        }

    def status(self) -> dict[str, object]:
        with self._lock:
            return self._status_unlocked()

    def start(self) -> dict[str, object]:
        """Start Photon if needed; guard duplicate processes and verify health."""
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                if self._health_unlocked():
                    return self._status_unlocked("Photon is already running.")
                self._terminate_unlocked()
                self._process = None

            jar = Path(self.jar_path)
            if not jar.exists():
                self._last_error = f"Photon jar not found at {jar}."
                return self._status_unlocked(self._last_error)
            data_dir = Path(self.data_dir)
            database = data_dir / "photon_data"
            if not database.is_dir():
                self._last_error = f"Photon database not found at {database}."
                return self._status_unlocked(self._last_error)

            command = [
                self.java_bin,
                "-jar",
                str(jar),
                "serve",
                "-data-dir",
                str(data_dir),
                "-listen-port",
                str(self.port),
                "-listen-ip",
                self.host,
            ]
            try:
                self._process = subprocess.Popen(
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, ValueError) as exc:
                self._last_error = f"Could not start Photon: {exc}"
                return self._status_unlocked(self._last_error)

            deadline = time.monotonic() + self.start_timeout
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    self._last_error = "Photon exited during startup."
                    self._process = None
                    return self._status_unlocked(self._last_error)
                if self._health_unlocked():
                    self._last_error = None
                    return self._status_unlocked("Photon started.")
                time.sleep(0.25)

            self._last_error = "Photon health check failed after startup."
            self._terminate_unlocked()
            self._process = None
            return self._status_unlocked(self._last_error)

    def _terminate_unlocked(self) -> None:
        if self._process is None:
            return
        try:
            self._process.terminate()
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait(timeout=5)
        except (OSError, ValueError):
            try:
                self._process.kill()
            except (OSError, ValueError):
                pass
        self._process = None

    def stop(self) -> dict[str, object]:
        """Stop Photon with terminate(), then kill() if it does not exit."""
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                self._process = None
                return self._status_unlocked("Photon is not running.")
            self._terminate_unlocked()
            self._last_error = None
            return self._status_unlocked("Photon stopped.")

    def cleanup(self) -> dict[str, object]:
        """App-exit cleanup; same behavior as stop()."""
        return self.stop()

    def proxy(self, endpoint: str, params: dict[str, object] | None = None) -> dict[str, object]:
        """Proxy Photon API endpoints through localhost only."""
        if endpoint not in ALLOWED_ENDPOINTS:
            raise PhotonError(f"Unsupported Photon endpoint '{endpoint}'.")
        query = urllib.parse.urlencode(
            {key: value for key, value in (params or {}).items() if value is not None}
        )
        url = f"{self._base_url()}/{endpoint}"
        if query:
            url += f"?{query}"
        return _read_json(url, self.request_timeout)
