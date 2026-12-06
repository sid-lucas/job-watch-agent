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
