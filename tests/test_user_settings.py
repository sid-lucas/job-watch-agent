"""user_config.toml: loading, clear messages, and the one-time conversion of the former user_config.py."""
import pytest

from job_watch import user_settings
from job_watch.user_settings import convert_python_config, load_user_config, parse

OLD = '''
MIN_SCORE = 25
MAX_DISPLAY = 5
COMPANIES = {
    "Banque \\"Fictive\\" SA": {"tier": "top", "aliases": ["BF"], "domains": ["bf.ch"],
                               "address": ["Rue 1", "1204 Genève"], "employer_phrase": {"fr": "votre banque"}},
    "Labo": {},
}
KEPT_DOMAINS = ["Technology/IT", "Other"]
RSS_FEEDS = [{"name": "jobs", "url": "https://rss.example/feed", "triage": True}]
PROFILE = "Junior développeur, C:\\\\ et 100 % motivé."
CRITERIA = [{"ask": "Is it in Geneva?", "points": 15, "label": "Geneva"},
            {"ask": "Is it senior?", "reject": True}]
CODE_CRITERIA = [{"type": "company_tier", "tier": "top", "points": 20}]
EXTRA_SETTING = 3
'''


def test_a_former_config_is_converted_with_the_same_settings(tmp_path):
    old = tmp_path / "user_config.py"
    old.write_text(OLD, encoding="utf-8")
    text, notes = convert_python_config(old)
    user, settings = parse(text)
    assert (user.min_score, user.max_display) == (25, 5)
    assert settings.profile == "Junior développeur, C:\\ et 100 % motivé."
    bank = settings.company('Banque "Fictive" SA')
    assert bank.aliases == ["BF"] and bank.address == ["Rue 1", "1204 Genève"] and bank.employer_phrase == {"fr": "votre banque"}
    assert settings.company("Labo").tier is None and [c.ask for c in settings.criteria] == ["Is it in Geneva?", "Is it senior?"]
    assert settings.rss_feeds[0].triage is True and settings.tier_names("top") == ['Banque "Fictive" SA', "BF"]
    example, _ = parse((user_settings.BASE_DIR / user_settings.EXAMPLE_NAME).read_text(encoding="utf-8"))
    assert (user.letter, user.match_sections, user.tools) == (example.letter, example.match_sections, example.tools)
    assert 'companies["Banque "Fictive" SA"]: "domains" left out (no longer used)' in notes
    assert "not converted (unknown settings): EXTRA_SETTING" in notes
    assert "\ndomains =" not in text


@pytest.mark.parametrize("change, expected", [
    (lambda t: t.replace("min_score = 20", "min_scor = 20"), "- min_score: missing key"),
    (lambda t: t.replace('language = "fr"', 'langage = "fr"'), "- letter.langage: unknown key (typo?)"),
    (lambda t: t.replace("min_score = 20", "min_score = "), "Invalid user_config.toml: "),
    (lambda t: t.replace('label = "abroad"', 'label = "' + "x" * 51 + '"'), "- criteria[0] ("),
])
def test_a_problem_in_the_file_is_named(change, expected):
    text = (user_settings.BASE_DIR / user_settings.EXAMPLE_NAME).read_text(encoding="utf-8")
    with pytest.raises(SystemExit) as raised:
        parse(change(text))
    assert str(raised.value).startswith("Invalid user_config.toml") and expected in str(raised.value)


def test_a_missing_file_or_the_former_one_is_said(tmp_path, monkeypatch):
    example = (user_settings.BASE_DIR / user_settings.EXAMPLE_NAME).read_text(encoding="utf-8")
    (tmp_path / user_settings.EXAMPLE_NAME).write_text(example, encoding="utf-8")
    monkeypatch.setattr(user_settings, "BASE_DIR", tmp_path)
    monkeypatch.delenv(user_settings.ENV_PATH)
    with pytest.raises(SystemExit, match="Missing user_config.toml: copy user_config.example.toml"):
        load_user_config()
    (tmp_path / "user_config.py").write_text(OLD, encoding="utf-8")
    with pytest.raises(SystemExit, match="former format .* python -m scripts.convert_user_config"):
        load_user_config()
    text, _ = convert_python_config(tmp_path / "user_config.py")
    (tmp_path / "user_config.toml").write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit, match="user_config.py is no longer read: your settings are in user_config.toml"):
        load_user_config()
    (tmp_path / "user_config.py").unlink()
    assert load_user_config()[0].min_score == 25


def test_the_conversion_script_never_overwrites_without_force(tmp_path, monkeypatch, capsys):
    from scripts import convert_user_config
    monkeypatch.setattr(convert_user_config, "BASE_DIR", tmp_path)
    with pytest.raises(SystemExit, match="No user_config.py to convert"):
        convert_user_config.main([])
    (tmp_path / "user_config.py").write_text(OLD, encoding="utf-8")
    convert_user_config.main(["--dry-run"])
    assert "min_score = 25" in capsys.readouterr().out and not (tmp_path / "user_config.toml").exists()
    convert_user_config.main([])
    assert "min_score = 25" in (tmp_path / "user_config.toml").read_text(encoding="utf-8")
    assert "then delete user_config.py" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="already exists"):
        convert_user_config.main([])
    convert_user_config.main(["--force"])
    assert (tmp_path / "user_config.py").read_text(encoding="utf-8") == OLD      # never changed
