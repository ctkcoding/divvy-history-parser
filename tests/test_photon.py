from pathlib import Path
import shutil

import pytest

from app import photon


class FakeProcess:
    def __init__(self, pid=4321):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.returncode = -9

    def wait_timeout(self):
        return self.returncode


@pytest.fixture
def photon_paths():
    scratch = Path(__file__).resolve().parent / "tmp" / "photon_test"
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    jar = scratch / "photon.jar"
    jar.write_bytes(b"test jar")
    data_dir = scratch / "photon_data"
    (data_dir / "photon_data").mkdir(parents=True)
    yield {"jar": jar, "data_dir": data_dir, "scratch": scratch}
    shutil.rmtree(scratch)


def make_manager(paths, **kwargs):
    return photon.PhotonManager(
        jar_path=str(paths["jar"]),
        data_dir=str(paths["data_dir"]),
        host="127.0.0.1",
        port=2322,
        java_bin="java",
        start_timeout=0.2,
        request_timeout=1,
        **kwargs,
    )


def test_start_spawns_and_health_checks(monkeypatch, photon_paths):
    spawned = []

    def fake_popen(command, stdout=None, stderr=None):
        spawned.append(command)
        return FakeProcess()

    monkeypatch.setattr(photon.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(photon, "_read_json", lambda url, timeout: {"status": "ok"})

    manager = make_manager(photon_paths)
    status = manager.start()
    assert status["running"] is True
    assert status["healthy"] is True
    assert status["pid"] == 4321
    assert status["message"] == "Photon started."
    assert len(spawned) == 1
    assert spawned[0][-3] == "2322"
    assert spawned[0][-1] == "127.0.0.1"


def test_duplicate_start_is_guarded(monkeypatch, photon_paths):
    spawned = []

    def fake_popen(command, stdout=None, stderr=None):
        spawned.append(command)
        return FakeProcess()

    monkeypatch.setattr(photon.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(photon, "_read_json", lambda url, timeout: {"status": "ok"})

    manager = make_manager(photon_paths)
    first = manager.start()
    second = manager.start()
    assert first["running"] is True
    assert second["running"] is True
    assert second["message"] == "Photon is already running."
    assert len(spawned) == 1


def test_unhealthy_start_cleans_up_process(monkeypatch, photon_paths):
    spawned = []
    processes = []

    def fake_popen(command, stdout=None, stderr=None):
        spawned.append(command)
        process = FakeProcess()
        processes.append(process)
        return process

    monkeypatch.setattr(photon.subprocess, "Popen", fake_popen)

    def unhealthy(url, timeout):
        raise photon.PhotonError("Photon request failed: no status")

    monkeypatch.setattr(photon, "_read_json", unhealthy)

    manager = make_manager(photon_paths)
    status = manager.start()
    assert status["running"] is False
    assert status["error"] == "Photon health check failed after startup."
    assert len(spawned) == 1
    assert processes[0].returncode is not None


def test_start_rejects_missing_jar(monkeypatch, photon_paths):
    spawned = []
    monkeypatch.setattr(
        photon.subprocess,
        "Popen",
        lambda command, stdout=None, stderr=None: spawned.append(command),
    )
    monkeypatch.setattr(photon, "_read_json", lambda url, timeout: {"status": "ok"})

    manager = photon.PhotonManager(
        jar_path=str(photon_paths["scratch"] / "missing.jar"),
        data_dir=str(photon_paths["data_dir"]),
        start_timeout=0.2,
    )
    status = manager.start()
    assert status["running"] is False
    assert "jar not found" in status["error"]
    assert spawned == []


def test_start_rejects_missing_database(monkeypatch, photon_paths):
    spawned = []
    monkeypatch.setattr(
        photon.subprocess,
        "Popen",
        lambda command, stdout=None, stderr=None: spawned.append(command),
    )
    manager = photon.PhotonManager(
        jar_path=str(photon_paths["jar"]),
        data_dir=str(photon_paths["scratch"] / "missing_data"),
        start_timeout=0.2,
    )
    status = manager.start()
    assert status["running"] is False
    assert "database not found" in status["error"]
    assert spawned == []


def test_stop_terminates_and_clears_state(monkeypatch, photon_paths):
    monkeypatch.setattr(
        photon.subprocess,
        "Popen",
        lambda command, stdout=None, stderr=None: FakeProcess(),
    )
    monkeypatch.setattr(photon, "_read_json", lambda url, timeout: {"status": "ok"})

    manager = make_manager(photon_paths)
    manager.start()
    stopped = manager.stop()
    assert stopped["running"] is False
    assert stopped["message"] == "Photon stopped."
    assert manager.status()["running"] is False


def test_proxy_builds_localhost_url_with_encoded_params(monkeypatch):
    urls = []
    monkeypatch.setattr(
        photon,
        "_read_json",
        lambda url, timeout: urls.append(url) or {"features": []},
    )

    manager = photon.PhotonManager(host="127.0.0.1", port=2322, request_timeout=2)
    result = manager.proxy("api", {"q": "Chicago & North Ave", "limit": 1})
    assert result == {"features": []}
    assert len(urls) == 1
    assert urls[0].startswith("http://127.0.0.1:2322/api?")
    assert "q=Chicago+%26+North+Ave" in urls[0]
    assert "limit=1" in urls[0]

    with pytest.raises(photon.PhotonError):
        manager.proxy("unsupported", {})


def test_proxy_rejects_unsupported_endpoint():
    manager = photon.PhotonManager()
    with pytest.raises(photon.PhotonError):
        manager.proxy("search", {"q": "x"})


def test_cleanup_matches_stop(monkeypatch, photon_paths):
    monkeypatch.setattr(
        photon.subprocess,
        "Popen",
        lambda command, stdout=None, stderr=None: FakeProcess(),
    )
    monkeypatch.setattr(photon, "_read_json", lambda url, timeout: {"status": "ok"})

    manager = make_manager(photon_paths)
    manager.start()
    cleanup = manager.cleanup()
    assert cleanup["running"] is False
