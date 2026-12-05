"""Stopping a long task now (stopping.py): the safe points, what is dropped and what is kept, Ctrl+C in a
command. No network, no model."""
import os
import signal
import threading

import pytest
from langchain_core.messages import AIMessageChunk
from langchain_core.runnables import RunnableLambda

from job_watch import cli, config, llm, stopping
from job_watch.application.document import PARTIAL, generated_for, staged


def test_check_does_nothing_outside_a_task_and_raises_once_stop_now_is_asked():
    stopping.check()
    assert not stopping.stop_requested() and not stopping.cancelled()
    now, after = threading.Event(), threading.Event()
    with stopping.watch(now, after):
        stopping.check()
        after.set()
        assert stopping.stop_requested() and not stopping.cancelled()
        stopping.check()                                    # after the current item: no exception
        now.set()
        with pytest.raises(stopping.Cancelled):
            stopping.check()
        with pytest.raises(stopping.Cancelled):
            stopping.sleep(60)                              # a pause ends at once
    stopping.check()                                        # the task ended: nothing watched any more
    assert not issubclass(stopping.Cancelled, Exception)    # never caught by "except Exception"


def test_no_model_is_called_once_stop_now_is_asked_and_no_fallback_takes_the_call():
    called = []
    chain = llm._chain([("gemini:a", RunnableLambda(lambda x: called.append("a") or "a")),
                        ("ollama:b", RunnableLambda(lambda x: called.append("b") or "b"))])
    now = threading.Event()
    with stopping.watch(now):
        assert chain.invoke("x") == "a"
        now.set()
        with pytest.raises(stopping.Cancelled):
            chain.invoke("x")
    assert called == ["a"]


def test_an_answer_of_the_local_model_is_cut_at_its_next_piece_and_its_stream_closed(monkeypatch):
    now, closed, pieces = threading.Event(), [], []

    class Client:
        def stream(self, messages, **options):
            try:
                for text in ("a", "b", "c"):
                    pieces.append(text)
                    if text == "b":
                        now.set()                           # the user stops while the model answers
                    yield AIMessageChunk(content=text)
            finally:
                closed.append(True)
    monkeypatch.setattr(llm, "_client", lambda *a, **k: Client())
    with stopping.watch(now), pytest.raises(stopping.Cancelled):
        llm.local_call([("user", "x")], 10, 60, chain=[("ollama", "qwen3:8b", True), ("ollama", "other", True)])
    assert pieces == ["a", "b"] and closed == [True]        # no next piece, no next model


def test_each_piece_of_a_streamed_answer_in_the_public_chain_can_stop_it():
    counter = llm._CallCounter("ollama:gemma4:12b")
    counter.on_llm_new_token("a")
    before = llm.model_calls().get("ollama:gemma4:12b failed", 0)
    now = threading.Event()
    now.set()
    with stopping.watch(now), pytest.raises(stopping.Cancelled):
        counter.on_llm_new_token("b")
    counter.on_llm_error(stopping.Cancelled())
    assert llm.model_calls().get("ollama:gemma4:12b failed", 0) == before        # not a failure of the model


# ---------- documents: written in a copy of their folder ----------

def test_a_document_stopped_now_leaves_its_folder_as_it_was(tmp_path):
    folder = tmp_path / "2026-12-05_bank_engineer_1"
    folder.mkdir()
    (folder / "CV.pdf").write_text("the CV of yesterday")
    now = threading.Event()
    with stopping.watch(now), pytest.raises(stopping.Cancelled):
        with staged(folder) as work:
            assert (work / "CV.pdf").read_text() == "the CV of yesterday"     # the other document is there
            (work / "LETTER.pdf").write_text("half")
            now.set()
            stopping.check()
    assert sorted(p.name for p in tmp_path.iterdir()) == [folder.name]       # no copy left
    assert sorted(p.name for p in folder.iterdir()) == ["CV.pdf"]


def test_a_typst_stopped_by_ctrl_c_reads_as_a_failure_but_nothing_is_kept(tmp_path):
    folder = tmp_path / "2026-12-05_bank_engineer_1"
    now = threading.Event()
    with stopping.watch(now), pytest.raises(stopping.Cancelled):
        with staged(folder) as work:
            (work / "LETTER.typ").write_text("x")
            now.set()                                       # the compiler failed: the code goes on to the end
    assert not folder.exists() and not list(tmp_path.iterdir())


def test_a_document_finished_takes_the_place_of_its_folder_and_keeps_the_other_one(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path)
    folder = tmp_path / "2026-12-05_bank_engineer_1"
    folder.mkdir()
    (folder / "CV.pdf").write_text("cv")
    with staged(folder) as work:
        (work / "LETTER.pdf").write_text("letter")
        assert work.name == PARTIAL + folder.name and not work.name.startswith(".")    # snap Typst reads it
        assert generated_for([{"company": "Bank", "title": "Engineer", "id": 1}])[0].letter is False
    assert sorted(p.name for p in folder.iterdir()) == ["CV.pdf", "LETTER.pdf"]
    assert [p.name for p in tmp_path.iterdir()] == [folder.name]
    with staged(tmp_path / "2026-12-05_new_1") as work:     # a folder that did not exist yet
        (work / "CV.pdf").write_text("cv")
    assert (tmp_path / "2026-12-05_new_1" / "CV.pdf").is_file()


# ---------- matching, link checks ----------

def test_a_match_stopped_now_keeps_the_offers_finished_and_drops_the_one_in_progress(monkeypatch):
    from job_watch.matching import run as matching_run
    done = []

    def match_one(offer, profile, refresh, log, on_requirements):
        if offer["id"] == 2:
            raise stopping.Cancelled()
        return matching_run.OfferRun(offer=offer, status="no_text")
    monkeypatch.setattr(matching_run, "match_one", match_one)
    runs = matching_run.match_offers([{"id": 1}, {"id": 2}, {"id": 3}], None,
                                     on_done=lambda index, run: done.append(run.offer["id"]))
    assert [run.offer["id"] for run in runs] == [1] and done == [1]


def test_a_link_check_stopped_now_leaves_the_link_in_progress_unchecked(monkeypatch):
    from job_watch.matching import links
    recorded = []
    monkeypatch.setattr(links, "active_offers", lambda: [{"link": "https://a"}, {"link": "https://b"}])

    def check_link(url, renderer=None):
        if url == "https://b":
            raise stopping.Cancelled()
        return links.LinkCheck(result="ok", note="200")
    monkeypatch.setattr(links, "check_link", check_link)
    monkeypatch.setattr(links, "_record", lambda offer, check: recorded.append(offer["link"]))
    monkeypatch.setattr(links.store, "set_meta", lambda *a: pytest.fail("not a full check"))
    assert links.check_all() == (1, False) and recorded == ["https://a"]


# ---------- Ctrl+C in a command ----------

def test_the_first_ctrl_c_asks_to_stop_now_and_the_second_quits_at_once(capfd):
    if threading.current_thread() is not threading.main_thread():
        pytest.skip("signal handlers need the main thread")
    with stopping.ctrl_c() as now:
        os.kill(os.getpid(), signal.SIGINT)
        assert now.is_set() and stopping.cancelled()
        assert "Stopping now" in capfd.readouterr().err
        with pytest.raises(KeyboardInterrupt):
            os.kill(os.getpid(), signal.SIGINT)
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler     # the handler before is back


def test_a_command_stopped_by_ctrl_c_says_it_without_a_traceback(monkeypatch, capsys):
    from types import SimpleNamespace

    def main(argv):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli.importlib, "import_module", lambda name: SimpleNamespace(main=main))
    with pytest.raises(SystemExit) as stopped:
        cli.run({"rescore": ("x", "")}, ["rescore"], "job-watch")
    assert stopped.value.code == 130
    err = capsys.readouterr().err
    assert err.startswith("\nStopped at once (Ctrl+C): what was saved before is kept") and "Traceback" not in err
