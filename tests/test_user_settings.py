"""settings.toml and criteria.toml (and the former user_config.toml alone): loading, and a clear message for
each problem, under the name of its file."""
from pathlib import Path

import pytest

from job_watch import paths, user_settings
from job_watch.offers.criteria import Roles, Signals
from job_watch.user_settings import config_files, load_user_config, parse, parse_files

SETTINGS = user_settings.SETTINGS_EXAMPLE.read_text(encoding="utf-8")
CRITERIA = user_settings.CRITERIA_EXAMPLE.read_text(encoding="utf-8")
# The example of the former single file (v3.4), as users copied it
OLD = (Path(__file__).parent / "fixtures" / "user_config_v3.4.toml").read_text(encoding="utf-8")


def settings(text: str = SETTINGS, criteria: str = CRITERIA):
    return parse_files(text, criteria)[0]


def test_the_examples_are_valid_and_shipped_with_the_package():
    user, found = parse_files(SETTINGS, CRITERIA)
    assert user.letter.language == "fr" and user.tools.typst == "typst" and found.criteria
    assert user_settings.SETTINGS_EXAMPLE.is_relative_to(paths.EXAMPLES_DIR)
    assert user_settings.CRITERIA_EXAMPLE.is_relative_to(paths.EXAMPLES_DIR)


# Not in the former file (exclude_title_words: 3.6.2, ad_languages: 3.7.0)
NEW_IN_3_5_2 = ("countries", "seniority_words", "exclude_title_words", "ad_languages", "max_pages")


def test_the_two_examples_hold_the_same_values_as_the_former_one():
    old_user, old_found = parse(OLD)
    new_user, new_found = parse_files(SETTINGS, CRITERIA)
    old_dump, new_dump = old_user.model_dump(), new_user.model_dump()
    for key in NEW_IN_3_5_2:                       # not in the former file: no filter, 10 pages
        assert old_dump["collect"].pop(key) == user_settings.CollectSettings().model_dump()[key]
        new_dump["collect"].pop(key)
    assert old_dump.pop("kie") == {"daily_budget_usd": 0}      # not in the former file (3.6.0): Kie off
    assert new_dump.pop("kie") == {"daily_budget_usd": 1.0}
    assert new_found.signals.positive and new_found.roles.target          # not in the former file (3.7.0)
    new_found = new_found.model_copy(update={"signals": Signals(), "roles": Roles()})
    assert (old_dump.pop("signals"), old_dump.pop("roles")) == ({}, {})
    new_dump.pop("signals"), new_dump.pop("roles")
    assert new_dump == old_dump and new_found == old_found


def test_the_simple_settings_come_first_in_settings_toml():
    keys = [line.split()[0] for line in SETTINGS.splitlines() if line and not line.startswith(("#", " "))]
    assert keys[:13] == ["min_score", "max_display", "[collect]", "reread_hours", "continue_local", *NEW_IN_3_5_2,
                         "[kie]", "daily_budget_usd", "[local_models]"]
    assert "[[criteria]]" not in SETTINGS and "min_score" not in CRITERIA


SECTION = '[local_models]\ndefault = "gemma4:12b"\n'


def test_one_local_model_does_every_task_unless_a_task_has_its_own():
    def models(section):
        found = settings(SETTINGS.replace(SECTION, section)).local_models
        return found.model("match"), found.model("letter")
    assert SECTION in SETTINGS
    assert models(SECTION) == models("") == ("gemma4:12b", "gemma4:12b")                # optional, the same default
    assert models('[local_models]\ndefault = "qwen3:8b"\n') == ("qwen3:8b", "qwen3:8b")     # one setting is enough
    assert models('[local_models]\ndefault = "a:1b"\nletter = "b:1b"\n') == ("a:1b", "b:1b")
    assert models('[local_models]\nmatch = "qwen3:8b"\nletter = "gemma4:12b"\n') == ("qwen3:8b", "gemma4:12b")


LABELS = SETTINGS[SETTINGS.index("[match_labels]"):SETTINGS.index("vague_years = 3\n") + len("vague_years = 3\n")]
LEVELS = SETTINGS[SETTINGS.index("[match_levels]"):SETTINGS.index('"léger" = 0.6\n') + len('"léger" = 0.6\n')]


COLLECT = "[collect]\n"


def test_the_collect_settings_are_optional_and_checked():
    collect = settings().collect
    assert (collect.reread_hours, collect.continue_local) == (20, False)
    section = SETTINGS[SETTINGS.index(COLLECT):SETTINGS.index("max_pages = 10\n") + len("max_pages = 10\n")]
    assert settings(SETTINGS.replace(section, "")).collect == user_settings.CollectSettings()   # optional: no filter
    assert collect.countries == ["Switzerland"] and "Manager" in collect.seniority_words and collect.max_pages == 10
    with pytest.raises(SystemExit, match="- collect.countries: "):
        settings(SETTINGS.replace('countries = ["Switzerland"]', 'countries = ["Narnia"]'))
    assert settings(SETTINGS.replace("reread_hours = 20", "reread_hours = 0")).collect.reread_hours == 0
    assert settings(SETTINGS.replace("continue_local = false", "continue_local = true")).collect.continue_local
    with pytest.raises(SystemExit, match="Invalid settings.toml:\n- collect.reread_hours: "):
        settings(SETTINGS.replace("reread_hours = 20", "reread_hours = -1"))
    with pytest.raises(SystemExit, match="- collect.continue_local: "):
        settings(SETTINGS.replace("continue_local = false", 'continue_local = "yes"'))


def test_the_thresholds_of_the_labels_are_optional_and_checked():
    assert LABELS in SETTINGS
    labels = settings(SETTINGS.replace(LABELS, "")).match_labels
    assert (labels.apply_min, labels.unknown_max) == (70, 0.25)
    assert (labels.coverage_weight, labels.role_weight, labels.years_asked_not_eligible,
            labels.years_asked_long_shot) == (0.5, 0.5, 3, 2)
    assert settings().match_labels == labels                                    # the example: the defaults
    with pytest.raises(SystemExit, match="match_labels"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\ncoverage_weight = 0\nrole_weight = 0\n"))
    with pytest.raises(SystemExit, match="match_labels"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\nyears_asked_not_eligible = 2\nyears_asked_long_shot = 3\n"))
    with pytest.raises(SystemExit, match="match_labels.role_weight"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\nrole_weight = -1\n"))
    assert settings(SETTINGS.replace(LABELS, "[match_labels]\napply_min = 62.5\n")).match_labels.apply_min == 62.5
    with pytest.raises(SystemExit, match="match_labels.apply_min"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\napply_min = 120\n"))
    with pytest.raises(SystemExit, match="match_labels.unknown_max"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\nunknown_max = 2\n"))


def test_the_role_fit_seniority_and_soft_blocker_settings_have_defaults_and_are_checked():
    labels = settings(SETTINGS.replace(LABELS, "")).match_labels
    assert (labels.role_fit_targeted, labels.role_fit_adjacent, labels.role_fit_unknown) == (80, 50, 50)
    assert labels.excluded_seniority == ["senior", "lead"]
    assert (labels.long_shot_min, labels.vague_years) == (40, 3)
    assert settings(SETTINGS.replace(LABELS, '[match_labels]\nexcluded_seniority = ["lead"]\n')
                    ).match_labels.excluded_seniority == ["lead"]
    with pytest.raises(SystemExit, match="match_labels.excluded_seniority"):
        settings(SETTINGS.replace(LABELS, '[match_labels]\nexcluded_seniority = ["boss"]\n'))
    with pytest.raises(SystemExit, match="long_shot_min cannot be above apply_min"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\napply_min = 50\nlong_shot_min = 60\n"))
    with pytest.raises(SystemExit, match="match_labels.role_fit_targeted"):
        settings(SETTINGS.replace(LABELS, "[match_labels]\nrole_fit_targeted = 120\n"))


def test_the_values_of_the_level_tags_are_optional_and_checked():
    defaults = settings().match_levels
    assert defaults == user_settings.LEVEL_VALUES and settings(SETTINGS.replace(LEVELS, "")).match_levels == defaults
    changed = settings(SETTINGS.replace(LEVELS, "[match_levels]\nProjet = 1\n")).match_levels
    assert changed == {**defaults, "Projet": 1.0}                                 # the others by default
    with pytest.raises(SystemExit, match="unknown level Projets"):
        settings(SETTINGS.replace(LEVELS, "[match_levels]\nProjets = 1\n"))
    with pytest.raises(SystemExit, match="Pro: a number from 0 to 1"):
        settings(SETTINGS.replace(LEVELS, "[match_levels]\nPro = 2\n"))


def test_the_level_tags_of_the_settings_are_those_of_the_profile_format():
    from job_watch.matching.profile import LEVELS as TAGS
    assert list(user_settings.LEVEL_VALUES) == [*TAGS, "ancien", "léger"]


@pytest.mark.parametrize("change_settings, change_criteria, expected", [
    (lambda t: t.replace(SECTION, '[local_models]\ndefault = ""\n'), None, "Invalid settings.toml:\n- local_models.default: "),
    (lambda t: t.replace("min_score = 20", "min_scor = 20"), None, "- min_score: missing key"),
    (lambda t: t.replace('language = "fr"', 'langage = "fr"'), None, "- letter.langage: unknown key (typo?)"),
    (lambda t: t.replace("min_score = 20", "min_score = "), None, "Invalid settings.toml: "),
    (None, lambda t: t.replace('label = "abroad"', 'label = "' + "x" * 51 + '"'), "Invalid criteria.toml:\n- criteria[0] ("),
    (None, lambda t: t.replace("[[rss_feeds]]", "[[rss_feed]]"), "Invalid criteria.toml:\n- rss_feed: unknown key"),
    (None, lambda t: t.replace("kept_domains =", "kept_domain ="), "- kept_domains: missing key"),
])
def test_a_problem_is_named_under_its_file(change_settings, change_criteria, expected):
    with pytest.raises(SystemExit) as raised:
        parse_files((change_settings or str)(SETTINGS), (change_criteria or str)(CRITERIA))
    assert expected in str(raised.value)


def test_a_problem_in_each_file_is_named_under_each_one():
    with pytest.raises(SystemExit) as raised:
        parse_files(SETTINGS.replace("min_score = 20", 'min_score = "high"'), CRITERIA.replace("profile =", "profil ="))
    message = str(raised.value)
    assert "Invalid settings.toml:\n- min_score: " in message and "Invalid criteria.toml:\n- profile: missing key\n- profil: unknown key" in message


def test_a_key_in_the_other_file_says_where_it_belongs():
    with pytest.raises(SystemExit, match="Invalid settings.toml:\n- kept_domains: belongs in criteria.toml"):
        parse_files('kept_domains = ["Other"]\n' + SETTINGS, CRITERIA.replace('kept_domains = ["Technology/IT", "Other"]', ""))
    with pytest.raises(SystemExit, match="Invalid criteria.toml:\n- tools: belongs in settings.toml"):
        parse_files(SETTINGS.replace('[tools]\ntypst = "typst"\n', ""), CRITERIA + '\n[tools]\ntypst = "typst"\n')


def test_the_former_single_file_is_named_in_its_problems():
    with pytest.raises(SystemExit, match="Invalid user_config.toml:\n- min_score: missing key"):
        parse(OLD.replace("min_score = 20", ""))


def write(home: Path, **files: str) -> None:
    home.mkdir(exist_ok=True)
    for name, text in files.items():
        (home / f"{name}.toml").write_text(text, encoding="utf-8")


def test_a_missing_folder_or_file_says_to_run_init(tmp_path):
    home = tmp_path / "job-watch"
    with pytest.raises(SystemExit, match="No job-watch folder yet .*: run `job-watch init` to create it"):
        load_user_config(home)
    home.mkdir()
    with pytest.raises(SystemExit, match="Missing .*settings.toml and .*criteria.toml: run `job-watch init` .*never overwrites"):
        load_user_config(home)
    write(home, settings=SETTINGS.replace("min_score = 20", "min_score = 25"))
    with pytest.raises(SystemExit, match="Missing [^ ]*criteria.toml: run `job-watch init`"):
        load_user_config(home)
    write(home, criteria=CRITERIA)
    assert load_user_config(home)[0].min_score == 25


def test_the_former_file_is_read_while_it_is_alone(tmp_path):
    home = tmp_path / "job-watch"
    write(home, user_config=OLD.replace("min_score = 20", "min_score = 30"))
    assert config_files(home) == [home / "user_config.toml"]
    assert load_user_config(home)[0].min_score == 30
    write(home, settings=SETTINGS)                                      # the new files win, even one of them
    assert config_files(home) == [home / "settings.toml", home / "criteria.toml"]
    with pytest.raises(SystemExit, match="Missing [^ ]*criteria.toml"):
        load_user_config(home)


def test_the_years_keys_before_3_8_0_are_still_read():
    old = settings(SETTINGS.replace(LABELS, "[match_labels]\nyears_gap_ok = 1\nyears_gap_not_eligible = 4\n"
                                            "soft_years_gap = 1.5\n")).match_labels
    assert (old.years_asked_not_eligible, old.years_asked_long_shot) == (4, 1.5)
    both = settings(SETTINGS.replace(LABELS, "[match_labels]\nyears_gap_not_eligible = 4\n"
                                             "years_asked_not_eligible = 5\n")).match_labels
    assert both.years_asked_not_eligible == 5                                   # the new key first
    assert not hasattr(old, "years_gap_ok")
