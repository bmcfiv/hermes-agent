"""cron.mount_gate: hold dispatch until required mounts are present, bounded per episode."""

from cron import mount_gate
from cron.mount_gate import MountGate, wrap_can_dispatch


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_present_mount_dispatches():
    g = MountGate(["/x"], 600, ismount=lambda p: True, clock=Clock())
    assert g() is True


def test_missing_mount_holds_then_resumes_when_mounted():
    state = {"m": False}
    clk = Clock()
    g = MountGate(["/x"], 600, ismount=lambda p: state["m"], clock=clk)
    assert g() is False
    clk.t = 120
    assert g() is False
    state["m"] = True
    clk.t = 130
    assert g() is True


def test_hold_is_bounded_and_episode_resets():
    state = {"m": False}
    clk = Clock()
    g = MountGate(["/x"], 600, ismount=lambda p: state["m"], clock=clk)
    assert g() is False
    clk.t = 599
    assert g() is False
    clk.t = 600
    assert g() is True  # cap reached: release
    clk.t = 900
    assert g() is True  # stays released for this episode
    state["m"] = True
    clk.t = 960
    assert g() is True  # episode over
    state["m"] = False
    clk.t = 1000
    assert g() is False  # a new episode holds again


def test_any_missing_path_holds():
    g = MountGate(["/a", "/b"], 600, ismount=lambda p: p == "/a", clock=Clock())
    assert g.missing() == ["/b"]
    assert g() is False


def test_oserror_counts_as_missing():
    def boom(p):
        raise OSError("gone")

    assert MountGate(["/a"], 600, ismount=boom, clock=Clock())() is False


def test_wrap_is_identity_when_unconfigured(monkeypatch):
    monkeypatch.setattr(mount_gate, "_config", lambda: ([], 600.0))

    def sentinel():
        return True

    assert wrap_can_dispatch(sentinel) is sentinel
    assert wrap_can_dispatch(None) is None


def test_wrap_combines_with_drain_gate(monkeypatch, tmp_path):
    monkeypatch.setattr(mount_gate, "_config", lambda: ([str(tmp_path / "nomount")], 600.0))
    drain = {"ok": True}
    combined = wrap_can_dispatch(lambda: drain["ok"])
    assert combined() is False  # mount missing
    combined.mount_gate.paths = []  # nothing required -> mount gate passes
    assert combined() is True
    drain["ok"] = False
    assert combined() is False  # drain gate still wins


def test_config_reads_cron_keys(monkeypatch):
    from hermes_cli import config as hc

    monkeypatch.setattr(hc, "load_config", lambda: {"cron": {"wait_for_mounts": "~/Ext", "wait_for_mounts_max_seconds": "90"}})
    paths, cap = mount_gate._config()
    assert paths and paths[0].endswith("/Ext") and not paths[0].startswith("~")
    assert cap == 90.0


def test_in_process_ticker_holds_dispatch_while_mount_missing(monkeypatch, tmp_path):
    """End to end: the built-in ticker skips the tick (drain-style hold) instead of firing jobs."""
    import threading

    from cron import dispatch_hold, jobs, scheduler
    from hermes_cli import config as hc
    from cron.scheduler_provider import InProcessCronScheduler

    monkeypatch.setattr(jobs, "CRON_DIR", tmp_path / "cron")
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "cron" / "jobs.json")
    monkeypatch.setattr(jobs, "OUTPUT_DIR", tmp_path / "cron" / "output")
    (tmp_path / "cron").mkdir()
    monkeypatch.setattr(hc, "load_config", lambda: {"cron": {"wait_for_mounts": [str(tmp_path / "nomount")]}})
    stop = threading.Event()
    seen = []
    monkeypatch.setattr(dispatch_hold, "note_held", lambda *a, **k: (seen.append("held"), stop.set()))
    monkeypatch.setattr(dispatch_hold, "note_dispatching", lambda *a, **k: seen.append("dispatching"))
    monkeypatch.setattr(scheduler, "tick", lambda *a, **k: (seen.append("tick"), stop.set()))

    InProcessCronScheduler().start(stop, interval=1)

    assert seen == ["held"]
