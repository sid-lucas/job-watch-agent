"""The former user_config.toml split into settings.toml and criteria.toml (settings_split.py, job-watch init):
the text kept with its comments, the values unchanged, a copy kept, nothing overwritten. Temporary folders only."""
import tomllib
from pathlib import Path

import pytest

from job_watch import paths
from job_watch.cli import doctor, init as init_command
from job_watch.settings_split import SplitError, split_old_config, split_text
from job_watch.user_settings import config_files, load_user_config, parse

OLD = (Path(__file__).parent / "fixtures" / "user_config_v3.4.toml").read_text(encoding="utf-8")


def test_the_former_example_is_split_with_its_comments_and_the_same_values():
    settings, criteria = split_text(OLD)
    read_settings, read_criteria = tomllib.loads(settings), tomllib.loads(criteria)
    assert set(read_criteria) == {"profile", "kept_domains", "rss_feeds", "criteria", "code_criteria", "companies"}
    assert {**read_settings, **read_criteria} == tomllib.loads(OLD) and not set(read_settings) & set(read_criteria)
    assert "# Display: the offers shown" in settings and "# RSS feeds of job offers." in criteria
    assert criteria.index("# Criteria checked by code") < criteria.index("[[code_criteria]]")       # above its table
    assert "# Local model (Ollama)" in settings and "Copy this file to user_config.toml" not in settings + criteria


def test_multi_line_values_and_comments_go_with_their_key():
    text = ('# a free comment\n\n# about the score\nmin_score = 20\nprofile = """Two lines,\n# not a comment\n"""\n'
            '# the domains\nkept_domains = [\n    "Other",   # kept\n\n    "Technology/IT",\n]\nmax_display = 5\n'
            '[tools]\ntypst = "typst"\n\n# the feeds\n[[rss_feeds]]\nname = "a"\n[letter]\nlanguage = "fr"\n')
    settings, criteria = split_text(text)
    assert settings.startswith("# a free comment\n\n# about the score\nmin_score = 20\n")
    assert '# the domains\nkept_domains = [\n    "Other",   # kept\n\n    "Technology/IT",\n]\n' in criteria
    assert 'profile = """Two lines,\n# not a comment\n"""' in criteria and "# not a comment" not in settings
    assert "max_display = 5\n[tools]" in settings and "[letter]" in settings and '# the feeds\n[[rss_feeds]]' in criteria


@pytest.mark.parametrize("text, why", [("min_score = [", "not valid TOML"), ("", "")])
def test_a_file_that_is_not_toml_is_not_split(text, why):
    if why:
        with pytest.raises(SplitError, match=why):
            split_text(text)
    else:
        assert split_text(text) == ("\n", "\n")


def test_the_split_writes_both_files_and_keeps_a_copy(tmp_path):
    (tmp_path / "user_config.toml").write_text(OLD.replace("min_score = 20", "min_score = 33"), encoding="utf-8")
    (tmp_path / "user_config.toml.bak").write_text("an older copy", encoding="utf-8")
    said = split_old_config(tmp_path)
    assert said == "user_config.toml split into settings.toml and criteria.toml (copy kept: user_config.toml.bak2)"
    assert not (tmp_path / "user_config.toml").exists()
    assert (tmp_path / "user_config.toml.bak").read_text(encoding="utf-8") == "an older copy"          # never overwritten
    assert "min_score = 33" in (tmp_path / "user_config.toml.bak2").read_text(encoding="utf-8")
    assert "(a copy of it: user_config.toml.bak2)" in (tmp_path / "settings.toml").read_text(encoding="utf-8")
    assert config_files(tmp_path) == [tmp_path / "settings.toml", tmp_path / "criteria.toml"]
    user, found = load_user_config(tmp_path)
    old_user, old_found = parse(OLD.replace("min_score = 20", "min_score = 33"))
    assert user.model_dump() == old_user.model_dump() and found == old_found
    assert split_old_config(tmp_path) == ""                                     # done once


def test_nothing_is_split_next_to_a_new_file_or_from_a_broken_one(tmp_path):
    (tmp_path / "user_config.toml").write_text(OLD, encoding="utf-8")
    (tmp_path / "criteria.toml").write_text("mine", encoding="utf-8")
    assert split_old_config(tmp_path) == "" and (tmp_path / "criteria.toml").read_text(encoding="utf-8") == "mine"
    (tmp_path / "criteria.toml").unlink()
    (tmp_path / "user_config.toml").write_text("min_score = [", encoding="utf-8")
    with pytest.raises(SplitError):
        split_old_config(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["user_config.toml"]


def test_init_splits_a_former_file_instead_of_adding_the_examples(tmp_path, monkeypatch, capsys):
    home = tmp_path / "job-watch"
    home.mkdir()
    (home / "user_config.toml").write_text(OLD, encoding="utf-8")
    monkeypatch.setattr(paths, "HOME", home)
    init_command.main([])
    out = capsys.readouterr().out
    assert "user_config.toml split into settings.toml and criteria.toml (copy kept: user_config.toml.bak)" in out
    assert "kept     settings.toml" in out and "kept     criteria.toml" in out
    assert (home / "settings.toml").read_text(encoding="utf-8") != (paths.EXAMPLES_DIR / "settings.example.toml").read_text(
        encoding="utf-8")


def test_init_keeps_a_former_file_it_cannot_split_and_adds_no_example_next_to_it(tmp_path, monkeypatch, capsys):
    home = tmp_path / "job-watch"
    home.mkdir()
    (home / "user_config.toml").write_text("min_score = [", encoding="utf-8")
    monkeypatch.setattr(paths, "HOME", home)
    init_command.main([])
    out = capsys.readouterr().out
    assert "user_config.toml kept as it is, still in use: it could not be split (it is not valid TOML" in out
    assert not (home / "settings.toml").exists() and not (home / "criteria.toml").exists()
    assert (home / "user_config.toml").read_text(encoding="utf-8") == "min_score = ["


def test_doctor_warns_about_the_former_file_without_blocking_for_it(tmp_path, monkeypatch, capsys):
    home = tmp_path / "job-watch"
    home.mkdir()
    (home / "user_config.toml").write_text(OLD, encoding="utf-8")
    monkeypatch.setattr(paths, "HOME", home)
    doctor.main([])
    out = capsys.readouterr().out
    assert "! Settings" in out and "user_config.toml (former single file, read until the next version)" in out
    assert "→ run: job-watch init (splits it into settings.toml and criteria.toml, keeps a copy)" in out
