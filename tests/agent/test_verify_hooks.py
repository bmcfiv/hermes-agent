"""Unit tests for the verification-loop policy (agent/verify_hooks.py).

The `pre_verify` user-hook aggregation lives in `hermes_cli.plugins`
(`get_pre_verify_continue_message`) and is tested in
`tests/hermes_cli/test_plugins.py`, alongside `get_pre_tool_call_block_message`.
"""

from __future__ import annotations

from agent import verify_hooks


class TestMaxVerifyNudges:
    def test_default_when_unset(self):
        assert (
            verify_hooks.max_verify_nudges({})
            == verify_hooks.DEFAULT_MAX_VERIFY_NUDGES
        )
        assert (
            verify_hooks.max_verify_nudges({"agent": {}})
            == verify_hooks.DEFAULT_MAX_VERIFY_NUDGES
        )

    def test_reads_and_coerces(self):
        assert verify_hooks.max_verify_nudges({"agent": {"max_verify_nudges": 5}}) == 5
        assert verify_hooks.max_verify_nudges({"agent": {"max_verify_nudges": "2"}}) == 2
        assert verify_hooks.max_verify_nudges({"agent": {"max_verify_nudges": -1}}) == 0

    def test_bad_value_falls_back(self):
        assert (
            verify_hooks.max_verify_nudges({"agent": {"max_verify_nudges": "x"}})
            == verify_hooks.DEFAULT_MAX_VERIFY_NUDGES
        )


class TestCodingVerifyGuidance:
    def test_enabled_by_default(self):
        assert (
            verify_hooks.coding_verify_guidance({})
            == verify_hooks.CODING_VERIFY_GUIDANCE
        )
        assert (
            verify_hooks.coding_verify_guidance({"agent": {}})
            == verify_hooks.CODING_VERIFY_GUIDANCE
        )

    def test_reads_truthy_config(self):
        cfg = {"agent": {"verify_guidance": "yes"}}
        assert verify_hooks.coding_verify_guidance(cfg) == verify_hooks.CODING_VERIFY_GUIDANCE

    def test_opt_out_via_config(self):
        off = {"agent": {"verify_guidance": False}}
        assert verify_hooks.coding_verify_guidance(off) is None


class TestPreVerifyAlways:
    """``agent.pre_verify_always`` lets a hook hold a final answer on a turn that edited nothing."""

    @staticmethod
    def _nudge(monkeypatch, *, edited, always, attempt=0):
        from types import SimpleNamespace

        from agent import turn_stop_gates

        seen = []
        monkeypatch.setattr("hermes_cli.lifecycle.has_hook", lambda name: name == "pre_verify")
        monkeypatch.setattr(
            "hermes_cli.config.load_config", lambda: {"agent": {"pre_verify_always": always}})
        monkeypatch.setattr(
            "hermes_cli.plugins.get_pre_verify_continue_message",
            lambda **kw: seen.append(kw["changed_paths"]) or "keep going")
        agent = SimpleNamespace(
            _turn_file_mutation_paths=set(edited), _resolved_is_coding=False,
            session_id="s", platform="cli", model="m")
        return turn_stop_gates._pre_verify_nudge(agent, "answer", attempt), seen

    def test_off_by_default(self):
        assert verify_hooks.pre_verify_always({}) is False
        assert verify_hooks.pre_verify_always({"agent": {"pre_verify_always": "true"}}) is True

    def test_no_edits_stays_quiet_by_default(self, monkeypatch):
        assert self._nudge(monkeypatch, edited=[], always=False) == (None, [])

    def test_no_edits_fires_when_enabled(self, monkeypatch):
        assert self._nudge(monkeypatch, edited=[], always=True) == ("keep going", [[]])

    def test_edits_fire_either_way(self, monkeypatch):
        assert self._nudge(monkeypatch, edited=["a.py"], always=False) == ("keep going", [["a.py"]])

    def test_still_bounded(self, monkeypatch):
        limit = verify_hooks.DEFAULT_MAX_VERIFY_NUDGES
        assert self._nudge(monkeypatch, edited=[], always=True, attempt=limit) == (None, [])
