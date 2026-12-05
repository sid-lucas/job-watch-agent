"""Stopping a long task (a collection, a match, a generation, one action of the app) on request.

Two levels:
- after the current item: the loop of the task asks stop_requested() between two items;
- now: check() raises Cancelled at the next safe point: before a model call, a page or a pause, and at
  each piece of an answer of a local model (read as a stream: closing it stops Ollama). A cloud request
  or a page load already running is not cut: it ends first (at most its timeout, about 30 s).

Cancelled is a BaseException, like KeyboardInterrupt: the "except Exception" that keep one item from
stopping the others (or pass a call to the next model) never catch it. A task catches it where it can
drop the item in progress without writing any of it; what was finished before is kept.

The state is module-wide (one long task at a time in a process), set for the time of a task by watch()
(the app) or ctrl_c() (a command); outside of them, check() does nothing.
"""
import os
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager


class Cancelled(BaseException):
    """The user asked to stop now: the item in progress is dropped, nothing of it is written."""


_now: threading.Event | None = None             # stop now
_after: threading.Event | None = None           # stop after the current item


@contextmanager
def watch(now: threading.Event, after: threading.Event | None = None) -> Iterator[None]:
    """The events of the task running in this block (the previous ones come back at its end)."""
    global _now, _after
    previous = _now, _after
    _now, _after = now, after
    try:
        yield
    finally:
        _now, _after = previous


def cancelled() -> bool:
    return _now is not None and _now.is_set()


def stop_requested() -> bool:
    """Stop now, or after the current item."""
    return cancelled() or (_after is not None and _after.is_set())


def check() -> None:
    if cancelled():
        raise Cancelled()


def sleep(seconds: float) -> None:
    """time.sleep, ended at once by a request to stop now (Cancelled)."""
    if _now is None:
        time.sleep(seconds)
    elif _now.wait(seconds):
        raise Cancelled()


SECOND_CTRL_C = "\nStopping now... (Ctrl+C again quits at once: the step in progress is then not saved)\n"


@contextmanager
def ctrl_c() -> Iterator[threading.Event]:
    """A command in the terminal: the first Ctrl+C asks to stop now (watch), the second one quits at once
    (KeyboardInterrupt: the database rolls back what it was writing). Out of the main thread (a test),
    no signal handler: only the event."""
    now = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        with watch(now):
            yield now
        return

    def on_sigint(signum, frame) -> None:
        if now.is_set():
            signal.signal(signal.SIGINT, signal.default_int_handler)
            raise KeyboardInterrupt
        now.set()
        os.write(2, SECOND_CTRL_C.encode())     # safe in a signal handler, unlike print

    previous = signal.signal(signal.SIGINT, on_sigint)
    try:
        with watch(now):
            yield now
    finally:
        signal.signal(signal.SIGINT, previous)
