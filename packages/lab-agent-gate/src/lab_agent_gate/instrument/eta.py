"""When a run should end: ``ends_at`` in ``plan.json``, the run card's "about
1 h 50 left, ends about 16:40".

One injection is its **lead** (from the runner's check to the GC's RUN:
the method loading, the autosampler), then its method's **run length**
(the oven program, read in step 7). Its data is out when the run length
is over. Then comes the **gap** (the oven cooling, the GC ready again),
then the next injection's **settle** (its gas), then the next injection.

The run lengths and the settles are known before the run starts. The lead
and the gap are measured as the run goes, each the mean of what this run
has seen so far. Until a gap has been measured the gap is a guess from the
setup's ``expected_injection_s`` (one whole injection), and the estimate
is ``rough``. A method whose run length could not be read counts as the
mean of those that could; that is rough too. So is an injection past the
schedule (a plan whose ``methods`` names each method once): it counts as
that mean, with no settle. The estimate never raises: it only informs.

Times are epoch seconds. The run writes the estimate when the plan starts,
when an injection starts and when its data is out; the page counts down to
it in between.
"""

from __future__ import annotations

from datetime import datetime, timezone


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


class EndEstimate:
    def __init__(self, run_s: list[float | None], settle_s: list[float],
                 expected_injection_s: float):
        known = [s for s in run_s if s is not None]
        self.fill = _mean(known) if known else expected_injection_s
        self.run_s = [self.fill if s is None else s for s in run_s]
        self.settle_s = settle_s
        self.lengths_guessed = len(known) < len(run_s)
        # One whole injection, less what is known of it: the gap until one is measured.
        self.gap_guess = max(0.0, expected_injection_s - self.fill)
        self.starts: dict[int, float] = {}
        self.dones: dict[int, float] = {}
        self.leads: list[float] = []
        self.gaps: list[float] = []

    def started(self, i: int, t: float) -> None:
        """Injection ``i`` (0-based) passed the runner's check at ``t``."""
        self.starts[i] = t
        if i - 1 in self.dones:
            self.gaps.append(max(0.0, t - self.dones[i - 1] - self._settle(i)))

    def done(self, i: int, t: float) -> None:
        """Injection ``i``'s data was out at ``t``."""
        self.dones[i] = t
        if i in self.starts:
            self.leads.append(max(0.0, t - self.starts[i] - self._run(i)))

    def _run(self, k: int) -> float:
        return self.run_s[k] if k < len(self.run_s) else self.fill

    def _settle(self, k: int) -> float:
        return self.settle_s[k] if k < len(self.settle_s) else 0.0

    @property
    def rough(self) -> bool:
        past = bool(self.starts) and max(self.starts) >= len(self.run_s)
        return self.lengths_guessed or past or not self.gaps

    def ends_at(self, now: float) -> float:
        """When the last injection's data should be out."""
        lead = _mean(self.leads) if self.leads else 0.0
        gap = _mean(self.gaps) if self.gaps else self.gap_guess
        if not self.starts:                    # the first one is still to come
            t = now + self._settle(0) + lead + self._run(0)
            nxt = 1
        else:
            i = max(self.starts)
            t = self.dones[i] if i in self.dones else self.starts[i] + lead + self._run(i)
            nxt = i + 1
        for k in range(nxt, len(self.run_s)):
            t += gap + self._settle(k) + lead + self._run(k)
        return t

    def fields(self, now: float) -> dict:
        """What ``plan.json`` gets: ``ends_at`` (ISO, UTC) and ``ends_rough``."""
        at = datetime.fromtimestamp(self.ends_at(now), timezone.utc)
        return {"ends_at": at.isoformat(timespec="seconds"), "ends_rough": self.rough}
