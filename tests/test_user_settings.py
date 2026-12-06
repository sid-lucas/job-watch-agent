"""user_config.toml: loading, and a clear message for each problem."""
import pytest

from job_watch import paths, user_settings
from job_watch.user_settings import load_user_config, parse

EXAMPLE = user_settings.EXAMPLE_PATH.read_text(encoding="utf-8")


def test_the_example_is_valid_and_shipped_with_the_package():
    user, settings = parse(EXAMPLE)
    assert user.letter.language == "fr" and user.tools.typst == "typst" and settings.criteria
    assert user_settings.EXAMPLE_PATH.is_relative_to(paths.EXAMPLES_DIR)


SECTION = '[local_models]\ndefault = "gemma4:12b"\n'


def test_one_local_model_does_every_task_unless_a_task_has_its_own():
    def models(section):
        found = parse(EXAMPLE.replace(SECTION, section))[0].local_models
        return found.model("match"), found.model("letter")
    assert SECTION in EXAMPLE
    assert models(SECTION) == models("") == ("gemma4:12b", "gemma4:12b")                # optional, the same default
    assert models('[local_models]\ndefault = "qwen3:8b"\n') == ("qwen3:8b", "qwen3:8b")     # one setting is enough
    assert models('[local_models]\ndefault = "a:1b"\nletter = "b:1b"\n') == ("a:1b", "b:1b")
    assert models('[local_models]\nmatch = "qwen3:8b"\nletter = "gemma4:12b"\n') == ("qwen3:8b", "gemma4:12b")


LABELS = "[match_labels]\napply_min = 70\nunknown_max = 0.25\n"
LEVELS = EXAMPLE[EXAMPLE.index("[match_levels]"):EXAMPLE.index('"léger" = 0.6\n') + len('"léger" = 0.6\n')]


def test_the_thresholds_of_the_labels_are_optional_and_checked():
    assert LABELS in EXAMPLE
    labels = parse(EXAMPLE.replace(LABELS, ""))[0].match_labels
    assert (labels.apply_min, labels.unknown_max) == (70, 0.25)
    assert parse(EXAMPLE.replace(LABELS, "[match_labels]\napply_min = 62.5\n"))[0].match_labels.apply_min == 62.5
    with pytest.raises(SystemExit, match="match_labels.apply_min"):
        parse(EXAMPLE.replace(LABELS, "[match_labels]\napply_min = 120\n"))
    with pytest.raises(SystemExit, match="match_labels.unknown_max"):
        parse(EXAMPLE.replace(LABELS, "[match_labels]\nunknown_max = 2\n"))


def test_the_values_of_the_level_tags_are_optional_and_checked():
    defaults = parse(EXAMPLE)[0].match_levels
    assert defaults == user_settings.LEVEL_VALUES and parse(EXAMPLE.replace(LEVELS, ""))[0].match_levels == defaults
    changed = parse(EXAMPLE.replace(LEVELS, "[match_levels]\nProjet = 1\n"))[0].match_levels
    assert changed == {**defaults, "Projet": 1.0}                                 # the others by default
    with pytest.raises(SystemExit, match="unknown level Projets"):
        parse(EXAMPLE.replace(LEVELS, "[match_levels]\nProjets = 1\n"))
    with pytest.raises(SystemExit, match="Pro: a number from 0 to 1"):
        parse(EXAMPLE.replace(LEVELS, "[match_levels]\nPro = 2\n"))


def test_the_level_tags_of_the_settings_are_those_of_the_profile_format():
    from job_watch.matching.profile import LEVELS as TAGS
    assert list(user_settings.LEVEL_VALUES) == [*TAGS, "ancien", "léger"]


@pytest.mark.parametrize("change, expected", [
    (lambda t: t.replace(SECTION, '[local_models]\ndefault = ""\n'), "- local_models.default: "),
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
