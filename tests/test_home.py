"""The job-watch folder (paths.py) and job-watch init: created with the examples, never overwritten."""
import stat

from job_watch import paths
from job_watch.cli import init as init_command


def test_the_folder_is_job_watch_home_unless_job_watch_home_is_set(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.ENV_HOME)
    assert paths.home() == paths.DEFAULT_HOME == paths.Path.home() / "job-watch"
    monkeypatch.setenv(paths.ENV_HOME, str(tmp_path / "try"))
    assert paths.home() == tmp_path / "try"
    monkeypatch.setenv(paths.ENV_HOME, "~/elsewhere")
    assert paths.home() == paths.Path.home() / "elsewhere"
    assert paths.shown(paths.Path.home() / "job-watch" / ".env") == "~/job-watch/.env"


def test_init_creates_the_folder_with_every_example_then_keeps_them(tmp_path, monkeypatch, capsys):
    home = tmp_path / "job-watch"
    monkeypatch.setattr(paths, "HOME", home)
    init_command.main([])
    out = capsys.readouterr().out
    assert "(created)" in out and "Fill in .env, settings.toml and criteria.toml" in out
    steps = [line.split()[1:3] for line in out.split("Next steps:")[1].strip().splitlines()]
    assert steps == [["job-watch", "setup-browser"], ["job-watch", "doctor"], ["job-watch", "open"]]
    for name, example, _purpose in init_command.FILES:
        assert (home / name).read_bytes() == (paths.EXAMPLES_DIR / example).read_bytes(), name
    assert (home / "data/personal/applications").is_dir() and (home / "logs").is_dir()
    assert stat.S_IMODE((home / ".env").stat().st_mode) == 0o600
    (home / "criteria.toml").write_text("mine", encoding="utf-8")
    (home / "data/personal/profile.md").unlink()
    init_command.main([])
    out = capsys.readouterr().out
    assert (home / "criteria.toml").read_text(encoding="utf-8") == "mine"               # never overwritten
    assert "kept     criteria.toml" in out and "created  data/personal/profile.md" in out


def test_init_reads_no_setting(tmp_path, monkeypatch):
    """It runs before any setting exists: it never imports config."""
    import ast
    tree = ast.parse(paths.Path(init_command.__file__).read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names}
    assert not any("config" in name for name in imported) and imported >= {"job_watch"}


def test_a_missing_personal_file_says_where_it_goes_and_to_run_init(tmp_path, monkeypatch):
    """Never a path of the checkout: a user who installed the package only has the job-watch folder."""
    import pytest
    from job_watch import config
    from job_watch.application.catalog import read_catalog, read_cv_template
    from job_watch.matching.profile import read_profile
    for setting, read in (("PROFILE_PATH", read_profile), ("CATALOG_PATH", read_catalog),
                          ("CV_TEMPLATE_PATH", read_cv_template)):
        monkeypatch.setattr(config, setting, tmp_path / "missing.md")
        with pytest.raises(SystemExit, match="Missing .*missing.md. Run `job-watch init` to get an example") as raised:
            read()
        assert "tests/" not in str(raised.value)
