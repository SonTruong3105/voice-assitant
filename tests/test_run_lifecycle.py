import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("run_server_module", _ROOT / "run.py")
run = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(run)


class _FakeProcess:
    def __init__(self):
        self.pid = 999999
        self.returncode = None
        self.terminated = False
        self.killed = False
        self._poll = None

    def poll(self):
        return self._poll

    def terminate(self):
        self.terminated = True
        self._poll = 0
        self.returncode = 0

    def kill(self):
        self.killed = True
        self._poll = -9
        self.returncode = -9

    def wait(self, timeout=None):
        return self._poll if self._poll is not None else 0


def test_stop_services_terminates_managed_processes(monkeypatch):
    proc = _FakeProcess()
    with run._managed_lock:
        run._managed_processes.clear()
        run._managed_processes.append(("fake TTS", proc))

    if sys.platform != "win32":
        monkeypatch.setattr(
            run.os,
            "killpg",
            lambda _pid, _sig: proc.terminate(),
        )

    run.stop_services()

    assert proc.poll() == 0
    assert proc.terminated or proc.killed
    with run._managed_lock:
        assert run._managed_processes == []
