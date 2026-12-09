"""The label of a matched offer (matching/labels.py), decided in code from the score and the settings."""
from job_watch import config
from job_watch.matching import labels


def test_apply_from_the_threshold_of_the_settings_long_shot_under_it(monkeypatch):
    monkeypatch.setattr(config, "MATCH_APPLY_MIN", 70)
    assert labels.label(70.0, [], 5) == labels.APPLY and labels.label(69.9, [], 5) == labels.LONG_SHOT
    assert labels.label(80.0, [], None) == labels.APPLY                  # must requirements unknown
    monkeypatch.setattr(config, "MATCH_APPLY_MIN", 85)
    assert labels.label(80.0, [], 5) == labels.LONG_SHOT


def test_check_when_the_percent_alone_cannot_be_trusted(monkeypatch):
    monkeypatch.setattr(config, "MATCH_MIN_REQUIREMENTS", 3)
    assert labels.label(95.0, ["German B2: missing"], 5) == labels.CHECK     # a blocking gap
    assert labels.label(100.0, [], 2) == labels.CHECK                        # too few must requirements
    assert labels.label(100.0, [], 3) == labels.APPLY


def test_the_labels_best_first_each_with_a_color_of_the_theme():
    assert [labels.rank(name) for name in labels.LABELS] == [0, 1, 2, 3]
    assert labels.LABELS[0] == labels.APPLY and labels.LABELS[-1] == labels.NOT_ELIGIBLE
    assert set(labels.TONES) == set(labels.LABELS) and labels.TONES[labels.NOT_ELIGIBLE] == "error"


def test_a_gap_of_years_caps_the_label_at_long_shot(monkeypatch):
    monkeypatch.setattr(config, "MATCH_APPLY_MIN", 70)
    gap = ['4 years asked, 2 of total experience in the profile (gap 2): at most Long shot: "4 years"']
    assert labels.label(95.0, [], 5, [], gap) == labels.LONG_SHOT
    assert labels.label(95.0, ["German B2: missing"], 5, [], gap) == labels.CHECK        # Check first
    assert labels.label(95.0, [], 5, ["senior position"], gap) == labels.NOT_ELIGIBLE
    assert labels.label(95.0, [], 5, [], []) == labels.APPLY
