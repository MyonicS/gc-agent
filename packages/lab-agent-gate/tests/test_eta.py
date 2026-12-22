"""When a run should end (instrument/eta.py): the run card's estimate."""

from __future__ import annotations

from lab_agent_gate.instrument.eta import EndEstimate
from lab_agent_gate.instrument.gc import run_seconds

MIN = 60.0


def test_before_the_first_injection_it_guesses_the_gap_from_the_setup():
    # three 5 min runs, a 10 min cycle in the setup: a 5 min gap guessed
    e = EndEstimate([5 * MIN] * 3, [0.0] * 3, expected_injection_s=10 * MIN)
    assert e.rough
    assert e.ends_at(0.0) == 5 * MIN + 2 * (5 * MIN + 5 * MIN)


def test_within_an_injection_the_end_stays_put():
    e = EndEstimate([5 * MIN] * 3, [0.0] * 3, expected_injection_s=10 * MIN)
    e.started(0, 0.0)
    e.done(0, 6 * MIN)            # a 1 min lead
    e.started(1, 9 * MIN)         # a 3 min gap
    assert not e.rough
    # injection 1: 9 + 1 + 5 = 15; injection 2: 15 + 3 + 1 + 5 = 24
    assert e.ends_at(10 * MIN) == e.ends_at(14 * MIN) == 24 * MIN


def test_the_last_injection_ends_when_its_run_does():
    e = EndEstimate([5 * MIN, 5 * MIN], [0.0, 0.0], expected_injection_s=10 * MIN)
    e.started(0, 0.0)
    e.done(0, 5 * MIN)
    e.started(1, 8 * MIN)
    assert e.ends_at(9 * MIN) == 13 * MIN      # no gap after it
    e.done(1, 13.5 * MIN)
    assert e.ends_at(13.5 * MIN) == 13.5 * MIN


def test_mixed_lengths_and_settles_add_up_one_by_one():
    e = EndEstimate([5 * MIN, 30 * MIN, 5 * MIN], [0.0, 2 * MIN, 0.0], expected_injection_s=10 * MIN)
    e.started(0, 0.0)
    e.done(0, 5 * MIN)
    e.started(1, 10 * MIN)        # 5 min: a 3 min gap and the 2 min settle
    # injection 1 ends at 40; injection 2: 40 + 3 + 0 + 5 = 48
    assert e.ends_at(10 * MIN) == 48 * MIN


def test_a_length_it_cannot_read_counts_as_the_mean_and_is_rough():
    e = EndEstimate([4 * MIN, None, 6 * MIN], [0.0] * 3, expected_injection_s=8 * MIN)
    assert e.run_s == [4 * MIN, 5 * MIN, 6 * MIN] and e.rough
    assert EndEstimate([None], [0.0], expected_injection_s=8 * MIN).ends_at(0.0) == 8 * MIN


def test_an_injection_past_the_schedule_does_not_break_the_run():
    e = EndEstimate([5 * MIN], [0.0], expected_injection_s=10 * MIN)
    e.started(0, 0.0)
    e.done(0, 5 * MIN)
    e.started(1, 8 * MIN)         # the plan injects more often than it named methods
    e.done(1, 13 * MIN)
    assert e.rough and e.ends_at(13 * MIN) == 13 * MIN


def test_fields_are_iso_and_rough():
    e = EndEstimate([MIN], [0.0], expected_injection_s=MIN)
    assert e.fields(0.0) == {"ends_at": "1970-01-01T00:01:00+00:00", "ends_rough": True}


def test_run_seconds_from_the_oven_program():
    method = {"oven": {"initial_temp": 40.0, "initial_hold": 2.0,
                       "ramps": [{"rate": 10.0, "final_temp": 140.0, "hold_time": 3.0}]}}
    assert run_seconds(method) == 15 * MIN
    assert run_seconds({"oven": {"initial_temp": 40.0}}) is None
    assert run_seconds({}) is None
