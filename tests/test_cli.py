"""The job-watch command: the app by default, each step as a subcommand with its own options."""
import pytest

from job_watch import cli


def test_version_and_help_read_no_settings(capsys):
    from importlib.metadata import version
    cli.main(["--version"])
    assert capsys.readouterr().out == f"job-watch {version('job-watch')}\n"     # the installed package
    cli.main(["--help"])
    out = capsys.readouterr().out
    assert "With no command: the terminal app." in out
    assert [line.split()[0] for line in out.splitlines() if line.startswith("  ")] == list(cli.COMMANDS)
    assert "check-model" not in out                                     # development tools apart


def test_a_subcommand_gets_its_own_options(monkeypatch):
    from job_watch.cli import rescore
    seen = []
    monkeypatch.setattr(rescore, "main", lambda argv: seen.append(argv))
    cli.main(["rescore", "--dry-run"])
    assert seen == [["--dry-run"]]


def test_an_unknown_command_and_the_development_tools_are_said(capsys):
    with pytest.raises(SystemExit, match="(?s)unknown command 'apply'.*generate"):
        cli.main(["apply"])
    with pytest.raises(SystemExit, match="(?s)check-model.*collect-site"):
        cli.main(["dev"])
    with pytest.raises(SystemExit) as raised:
        cli.main(["collect", "--help"])                                  # argparse: the options, then exit 0
    assert raised.value.code == 0 and "usage: job-watch collect" in capsys.readouterr().out
