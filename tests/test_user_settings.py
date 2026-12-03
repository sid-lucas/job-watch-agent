"""user_config.toml: loading, and a clear message for each problem."""
import pytest

from job_watch import user_settings
from job_watch.user_settings import load_user_config, parse

EXAMPLE = user_settings.EXAMPLE_PATH.read_text(encoding="utf-8")


def test_the_example_is_valid_and_shipped_with_the_package():
    user, settings = parse(EXAMPLE)
    assert user.letter.language == "fr" and user.tools.typst == "typst" and settings.criteria
    assert user_settings.EXAMPLE_PATH.is_relative_to(user_settings.EXAMPLES_DIR)


@pytest.mark.parametrize("change, expected", [
    (lambda t: t.replace("min_score = 20", "min_scor = 20"), "- min_score: missing key"),
    (lambda t: t.replace('language = "fr"', 'langage = "fr"'), "- letter.langage: unknown key (typo?)"),
    (lambda t: t.replace("min_score = 20", "min_score = "), "Invalid user_config.toml: "),
    (lambda t: t.replace('label = "abroad"', 'label = "' + "x" * 51 + '"'), "- criteria[0] ("),
])
def test_a_problem_in_the_file_is_named(change, expected):
    with pytest.raises(SystemExit) as raised:
        parse(change(EXAMPLE))
    assert str(raised.value).startswith("Invalid user_config.toml") and expected in str(raised.value)


def test_a_missing_file_is_said_with_the_example_to_copy(tmp_path, monkeypatch):
    monkeypatch.setenv(user_settings.ENV_PATH, str(tmp_path / "user_config.toml"))
    with pytest.raises(SystemExit, match="Missing .*user_config.toml: copy .*user_config.example.toml"):
        load_user_config()
    (tmp_path / "user_config.toml").write_text(EXAMPLE.replace("min_score = 20", "min_score = 25"), encoding="utf-8")
    assert load_user_config()[0].min_score == 25
