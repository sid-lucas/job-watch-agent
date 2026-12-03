"""job-watch dev forget-company: every stored row of one company deleted (offers.db and matching.db),
the others kept; --dry-run changes nothing."""
import pytest

from job_watch.cli import forget_company
from job_watch.matching import store
from job_watch.offers import listed, storage


def test_one_company_is_forgotten_and_the_dry_run_changes_nothing(databases, capsys):
    conn = listed.connect()
    with conn:
        conn.execute("INSERT INTO listed_offers (company, key, title, location, link, verified, first_seen, last_seen)"
                     " VALUES ('Bank', 'a', 'Job [a]', 'Geneva', '', 0, 't', 't')")
        listed.save_reading(conn, "Bank", "2026-12-03", "last_page", None, 1, 0)
    conn.close()
    store.set_status("Bank", "a", "seen")
    before = {**storage.company_rows("Bank"), **store.company_rows("Bank")}
    assert before == {"offers": 4, "listed_offers": 1, "list_readings": 1, "matches": 1, "offer_status": 1}
    forget_company.main(["Bank", "--dry-run"])
    assert "Would delete for Bank: 4 in offers, 1 in listed_offers" in capsys.readouterr().out
    assert {**storage.company_rows("Bank"), **store.company_rows("Bank")} == before        # nothing changed
    forget_company.main(["Bank"])
    assert "Deleted for Bank" in capsys.readouterr().out
    assert not any({**storage.company_rows("Bank"), **store.company_rows("Bank")}.values())
    assert storage.company_rows("Watch")["offers"] == 1 and store.company_rows("Watch")["matches"] == 1   # kept
    with pytest.raises(SystemExit, match="Nothing stored for 'bank'"):
        forget_company.main(["bank"])                                       # the exact name only
