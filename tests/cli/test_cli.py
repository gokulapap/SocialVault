from __future__ import annotations

import json

from typer.testing import CliRunner

from socialvault.cli import app

runner = CliRunner()


def test_doctor_reports_healthy_local_setup(vault_root):
    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["ok"] is True
    assert any(check["name"] == "storage" for check in report["checks"])


def test_quickstart_ingest_list_and_stats(vault_root):
    ingested = runner.invoke(
        app,
        ["ingest", "--provider", "demo", "--user", "quickstart"],
    )
    assert ingested.exit_code == 0, ingested.output

    listed = runner.invoke(app, ["list", "--user", "quickstart", "--json"])
    assert listed.exit_code == 0, listed.output
    assert len(json.loads(listed.stdout)) == 5

    stats = runner.invoke(app, ["stats", "--user", "quickstart", "--json"])
    assert stats.exit_code == 0, stats.output
    assert json.loads(stats.stdout)["total"] == 5

    verified = runner.invoke(app, ["verify", "--user", "quickstart", "--json"])
    assert verified.exit_code == 0, verified.output
    assert json.loads(verified.stdout)["records"] == 5
