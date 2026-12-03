"""user_config.toml: loading, and a clear message for each problem."""
import pytest

from job_watch import paths, user_settings
from job_watch.user_settings import load_user_config, parse

EXAMPLE = user_settings.EXAMPLE_PATH.read_text(encoding="utf-8")


def test_the_example_is_valid_and_shipped_with_the_package():
    user, settings = parse(EXAMPLE)
    assert user.letter.language == "fr" and user.tools.typst == "typst" and settings.criteria
    assert user_settings.EXAMPLE_PATH.is_relative_to(paths.EXAMPLES_DIR)


def test_the_local_models_are_optional_and_the_example_shows_the_defaults():
    section = '[local_models]\nmatch = "qwen3:8b"\nletter = "gemma4:12b"\n'
    assert section in EXAMPLE
    default = parse(EXAMPLE.replace(section, ""))[0].local_models
    assert default == parse(EXAMPLE)[0].local_models == user_settings.LocalModelSettings()
    changed = parse(EXAMPLE.replace('match = "qwen3:8b"', 'match = "qwen3:14b"'))[0].local_models
    assert (changed.match, changed.letter) == ("qwen3:14b", "gemma4:12b")


@pytest.mark.parametrize("change, expected", [
    (lambda t: t.replace('match = "qwen3:8b"', 'match = ""'), "- local_models.match: "),
    (lambda t: t.replace("min_score = 20", "min_scor = 20"), "- min_score: missing key"),
    (lambda t: t.replace('language = "fr"', 'langage = "fr"'), "- letter.langage: unknown key (typo?)"),
    (lambda t: t.replace("min_score = 20", "min_score = "), "Invalid user_config.toml: "),
    (lambda t: t.replace('label = "abroad"', 'label = "' + "x" * 51 + '"'), "- criteria[0] ("),
])
def test_a_problem_in_the_file_is_named(change, expected):
    with pytest.raises(SystemExit) as raised:
        parse(change(EXAMPLE))
    assert str(raised.value).startswith("Invalid user_config.toml") and expected in str(raised.value)


def test_a_missing_folder_or_file_says_to_run_init(tmp_path):
    home = tmp_path / "job-watch"
    with pytest.raises(SystemExit, match="No job-watch folder yet .*: run `job-watch init` to create it"):
        load_user_config(home)
    home.mkdir()
    with pytest.raises(SystemExit, match="Missing .*user_config.toml: run `job-watch init` .*never overwrites"):
        load_user_config(home)
    (home / "user_config.toml").write_text(EXAMPLE.replace("min_score = 20", "min_score = 25"), encoding="utf-8")
    assert load_user_config(home)[0].min_score == 25
