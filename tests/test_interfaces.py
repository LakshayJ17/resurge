"""Command-line smoke tests (no network)."""

from __future__ import annotations


def test_resume_refuses_a_run_with_nothing_saved(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from resurge import cli
    from resurge.config import Settings

    monkeypatch.setattr(cli, "_settings", lambda *a, **k: Settings(home=tmp_path))
    res = CliRunner().invoke(cli.app, ["resume", "no-such-run"])
    assert res.exit_code == 1 and "No stopped run no-such-run" in res.output
