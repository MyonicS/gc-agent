"""`gc-dash`: the operator's dashboard in the terminal, one setup at a time.

The kill switch, the MFCs, the journal of the current campaign and the last
chromatogram. Reads only: no key here
changes anything on a setup. Layout and timers only; the reading is in
``state``, ``mfcs`` and ``chromatogram``.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

from lab_agent_gate.config import GatewayConfig
from lab_agent_gate.lab import Lab
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, RichLog, Static, Tab, Tabs
from textual_plotext import PlotextPlot

from . import state
from .chromatogram import Chromatogram, ChromatogramReader
from .mfcs import Mfc, MfcReader, Reading, setup_mfcs

KILL_EVERY_S = 1.0
JOURNAL_EVERY_S = 2.0
MFCS_EVERY_S = 2.0
CHROMATOGRAM_EVERY_S = 30.0

# Only the terminal's own 16 colours (Textual's ansi-dark theme), by their
# ANSI names: the dashboard wears the terminal's theme (an Omarchy theme, say).
THEME = "ansi-dark"
MUTED = "bright_black"

# A journal entry that starts with one of these gets it as a label in this colour.
LABELS = {
    "DECISION": "yellow",
    "CORRECTION": "red",
    "PHASE": "blue",
    "OPERATOR TASK": "cyan",
    "WRAP-UP": "green",
}
TRACE_COLORS = ["blue", "green", "yellow", "red"]   # plotext knows the same names


def on(color: str) -> str:
    """A label: bold black text on ``color``."""
    return f"bold black on {color}"


@dataclass
class SetupSources:
    """What the dashboard reads for one setup. ``error``: the setup did not load;
    then only its kill switch and journal are shown (they need only its name)."""

    name: str
    mfcs: MfcReader | None = None
    chromatograms: ChromatogramReader | None = None
    error: str | None = None


def load_sources(name: str) -> SetupSources:
    try:
        cfg = GatewayConfig.for_setup(name)
    except Exception as e:  # noqa: BLE001 -- shown in the panels; the kill switch still shows
        return SetupSources(name, error=f"{type(e).__name__}: {e}")
    return SetupSources(name, MfcReader(setup_mfcs(cfg.setup)),
                        ChromatogramReader(name, cfg.tiled_uri, cfg.tiled_ro_key_file))


def _time(iso: str | None) -> str:
    return datetime.fromisoformat(iso).astimezone().strftime("%d.%m %H:%M") if iso else "?"


# ---- panels ----------------------------------------------------------------


class KillSwitch(Static):
    # Coloured by CSS, not by the text's style: a Rich "bold green" came out as
    # a fixed RGB green instead of the terminal's own.
    DEFAULT_CSS = """
    KillSwitch { height: 3; margin: 0 1; content-align: center middle; text-style: bold; }
    KillSwitch.off { color: ansi_green; border: round ansi_green; }
    KillSwitch.engaged { color: ansi_black; background: ansi_red; border: heavy ansi_red; }
    KillSwitch.unknown { color: ansi_black; background: ansi_yellow; border: heavy ansi_yellow; }
    """

    def show(self, status: dict | None, error: str | None = None) -> None:
        if error or status is None:
            # Not knowing is not "off": shown as a warning, never as off.
            self.set_classes("unknown")
            self.update(Text(f"?  kill switch unknown: {error}"))
        elif status["engaged"]:
            self.set_classes("engaged")
            self.update(Text(f"■  KILL SWITCH ENGAGED  since {_time(status['since'])}"))
        else:
            self.set_classes("off")
            self.update(Text("●  kill switch off — runs allowed"))


def gauge(readback: float, setpoint: float, limit: float, width: int = 20) -> Text:
    """A bar for the readback, with a marker at the setpoint."""
    filled = round(width * min(max(readback, 0) / limit, 1))
    mark = min(round(width * setpoint / limit), width - 1)
    bar = Text()
    for i in range(width):
        if i == mark and setpoint > 0:
            bar.append("┃", style="bold")
        elif i < filled:
            bar.append("█", style="green")
        else:
            bar.append("░", style=MUTED)
    return bar


class Mfcs(Static):
    def show(self, mfcs: list[Mfc], readings: list[Reading] | None, read_at: datetime | None,
             error: str | None = None) -> None:
        """Every MFC; its values once read. With ``error``, the last values read stay, dimmed."""
        t = Text()
        if not mfcs:
            self.update(Text("no MFCs on this setup", style=f"italic {MUTED}"))
            return
        by_name = {r.mfc.name: r for r in readings or []}
        value = MUTED if error else ""
        t.append(f"{'':10} {'set':>6} {'read':>6}  {mfcs[0].egu}\n", style=MUTED)
        for mfc in mfcs:
            r = by_name.get(mfc.name)
            t.append(f"{mfc.name:10} ", style=f"bold {value}")
            if r is None:
                t.append(f"{'–':>6} {'–':>6}  ", style=MUTED)
                t.append(gauge(0, 0, mfc.limits[1]))
            else:
                t.append(f"{r.setpoint:6.1f} ", style=value)
                t.append(f"{r.readback:6.2f}  ", style="bold yellow" if r.off else value)
                t.append(gauge(r.readback, r.setpoint, mfc.limits[1]))
            t.append(f" {mfc.limits[1]:>3g}\n", style=MUTED)
        if read_at:
            t.append(f"\nread {read_at:%H:%M:%S}", style=f"italic {MUTED}")
        elif not error:
            t.append("\nreading ...", style=f"italic {MUTED}")
        if error:
            t.append(f"\nno answer from the OPC gateway: {error}", style="bold red")
        self.update(t)


class ChromatogramPlot(PlotextPlot):
    def show(self, chrom: Chromatogram | None, error: str | None = None) -> None:
        """The chromatogram; with ``error``, the last one read stays and the title says why."""
        plt = self.plt
        plt.clear_figure()
        if error:
            self.border_title = "last chromatogram · Tiled: " + error[:80]
        elif chrom is None:
            self.border_title = "last chromatogram · none yet"
        else:
            when = f"{chrom.injected:%d.%m %H:%M}" if chrom.injected else "?"
            self.border_title = f"last chromatogram · {chrom.tag or chrom.run_uid[:8]} · {when}"
        self.border_subtitle = chrom.method if chrom is not None and chrom.method else ""
        if chrom is not None:
            n = len(chrom.traces)
            plt.subplots(n, 1)
            for row, (channel, (t, signal)) in enumerate(chrom.traces.items(), start=1):
                sub = plt.subplot(row, 1)
                sub.plot(t.tolist(), signal.tolist(), marker="braille",
                         color=TRACE_COLORS[(row - 1) % len(TRACE_COLORS)])
                unit = chrom.units.get(channel)
                sub.title(f"{channel} ({unit})" if unit else channel)
            plt.xlabel("min")
        self.refresh()


def journal_line(entry: dict) -> Text:
    line = Text()
    line.append(f"{entry['seq']:>3} ", style=MUTED)
    line.append(f"{_time(entry['ts'])} ", style=MUTED)
    who = entry.get("by") or entry["author"]     # a person's name, when the page wrote it
    line.append(f"{who:>8}  ", style="blue" if entry["author"] == "agent" else "green")
    text = entry["text"]
    for label, color in LABELS.items():
        if text.startswith(label):
            line.append(f" {label} ", style=on(color))
            text = text[len(label):]
            break
    line.append(text)
    return line


# ---- the app ---------------------------------------------------------------


class Dashboard(App):
    TITLE = "GC-agent"
    CSS = """
    #left { width: 62; }
    Mfcs { border: round $accent; border-title-color: $accent; padding: 0 1; margin: 0 1; height: auto; }
    RichLog { border: round $accent; border-title-color: $accent; }
    ChromatogramPlot { height: 1fr; min-height: 14; border: round $accent; border-title-color: $accent; margin: 0 1; }
    """
    BINDINGS = [
        *[Binding(str(i), f"setup({i - 1})", show=False) for i in range(1, 10)],
        Binding("c", "chromatogram", "chromatogram"),
        Binding("q", "quit", "quit"),
    ]
    ENABLE_COMMAND_PALETTE = False   # it would offer other themes

    def __init__(self, sources: list[SetupSources], *, lab: Lab | None = None):
        super().__init__()
        self.sources = {s.name: s for s in sources}
        self.lab = lab or Lab.here()
        self.current = sources[0].name if sources else None
        self.journal_shown: tuple[str, str | None] | None = None   # (setup, campaign)
        self.journal_seq = 0
        self.mfc_busy = False
        self.chromatogram_busy = False
        # One thread for every OPC read (a Pyro5 connection belongs to its
        # thread), one for Tiled: a slow answer never freezes the screen.
        self.opc_thread = ThreadPoolExecutor(1, thread_name_prefix="opc")
        self.tiled_thread = ThreadPoolExecutor(1, thread_name_prefix="tiled")
        self.chromatograms: dict[str, tuple[Chromatogram | None, str | None]] = {}
        self.mfc_last: dict[str, tuple[list[Reading], datetime]] = {}   # the last good read

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Tabs(*[Tab(name, id=name) for name in self.sources])
        with Horizontal():
            with Vertical(id="left"):
                yield KillSwitch()
                yield Mfcs()
                yield ChromatogramPlot()
            yield RichLog(wrap=True, markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(Mfcs).border_title = "MFCs  setpoint ┃  readback █"
        self.theme = THEME
        self.query_one(ChromatogramPlot).theme = "clear"   # no plot colours but the traces'
        self.set_interval(KILL_EVERY_S, self.refresh_kill_switch)
        self.set_interval(JOURNAL_EVERY_S, self.refresh_journal)
        self.set_interval(MFCS_EVERY_S, self.refresh_mfcs)
        self.set_interval(CHROMATOGRAM_EVERY_S, self.refresh_chromatogram)

    def on_unmount(self) -> None:
        self.opc_thread.shutdown(wait=False, cancel_futures=True)
        self.tiled_thread.shutdown(wait=False, cancel_futures=True)

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        self.current = event.tab.id
        self.show_mfcs(self.sources[self.current], *self.mfc_last.get(self.current, (None, None)))
        cached, error = self.chromatograms.get(self.current, (None, None))
        self.query_one(ChromatogramPlot).show(cached, error)
        self.refresh_kill_switch()
        self.refresh_journal()
        # As workers, so the app goes on handling keys while OPC and Tiled answer.
        self.run_worker(self.refresh_mfcs())
        self.run_worker(self.refresh_chromatogram())

    def action_setup(self, index: int) -> None:
        names = list(self.sources)
        if index < len(names):
            self.query_one(Tabs).active = names[index]

    def action_chromatogram(self) -> None:
        plot = self.query_one(ChromatogramPlot)
        plot.display = not plot.display

    # ---- refreshing ----------------------------------------------------

    def refresh_kill_switch(self) -> None:
        if self.current is None:
            return
        try:
            self.query_one(KillSwitch).show(state.kill_switch(self.current, self.lab))
        except Exception as e:  # noqa: BLE001 -- shown as unknown, never as off
            self.query_one(KillSwitch).show(None, f"{type(e).__name__}: {e}")

    def refresh_journal(self) -> None:
        if self.current is None:
            return
        log = self.query_one(RichLog)
        try:
            campaign = state.campaign(self.current, self.lab)
        except Exception as e:  # noqa: BLE001 -- a state folder that can't be read
            campaign, problem = None, f"{type(e).__name__}: {e}"
        else:
            problem = None if campaign else "no active campaign (make one active on the page)"
        self.sub_title = f"{self.current} · {campaign or 'no campaign'}"
        reloaded = self.journal_shown != (self.current, campaign)
        if reloaded:
            log.clear()
            log.border_title = f"journal · {campaign or '-'}"
            self.journal_shown, self.journal_seq = (self.current, campaign), 0
            if problem:
                log.write(Text(problem, style=f"italic {MUTED}"))
        if not campaign:
            return
        try:
            entries = state.journal(self.current, campaign, self.lab)
        except Exception as e:  # noqa: BLE001 -- an exception here would end the app
            self.sub_title += f" · journal unreadable: {type(e).__name__}: {e}"
            return
        new = [e for e in entries if e["seq"] > self.journal_seq]
        at_end = reloaded or log.is_vertical_scroll_end   # someone scrolled up: do not jump
        for entry in new:
            log.write(journal_line(entry), scroll_end=at_end)
            log.write("", scroll_end=at_end)
            self.journal_seq = entry["seq"]

    def show_mfcs(self, setup: SetupSources, readings, read_at, error: str | None = None) -> None:
        panel = self.query_one(Mfcs)
        if setup.error:
            panel.update(Text(f"{setup.name} does not load: {setup.error}", style="bold red"))
        else:
            panel.show(setup.mfcs.mfcs, readings, read_at, error)

    async def refresh_mfcs(self) -> None:
        setup = self.sources.get(self.current)
        if setup is None or setup.error or not setup.mfcs.mfcs or self.mfc_busy:
            return
        self.mfc_busy = True
        try:
            readings = await asyncio.get_running_loop().run_in_executor(self.opc_thread, setup.mfcs.read)
            error, read_at = None, datetime.now()
            self.mfc_last[setup.name] = (readings, read_at)
        except Exception as e:  # noqa: BLE001 -- the gateway is down or slow: say so, keep going
            error = f"{type(e).__name__}: {e}"
            readings, read_at = self.mfc_last.get(setup.name, (None, None))
        finally:
            self.mfc_busy = False
        if setup.name == self.current:
            self.show_mfcs(setup, readings, read_at, error)

    async def refresh_chromatogram(self) -> None:
        setup = self.sources.get(self.current)
        if setup is None or setup.chromatograms is None or self.chromatogram_busy:
            return
        self.chromatogram_busy = True
        shown, shown_error = self.chromatograms.get(setup.name, (None, None))
        try:
            chrom = await asyncio.get_running_loop().run_in_executor(self.tiled_thread,
                                                                     setup.chromatograms.latest)
            error = None
        except Exception as e:  # noqa: BLE001 -- Tiled is down: say so, keep going
            chrom, error = shown, f"{type(e).__name__}: {e}"
        finally:
            self.chromatogram_busy = False
        # `latest` returns the same object while there is no newer injection.
        if chrom is not shown or error != shown_error or setup.name not in self.chromatograms:
            self.chromatograms[setup.name] = (chrom, error)
            if setup.name == self.current:
                self.query_one(ChromatogramPlot).show(chrom, error)


def main() -> int:
    names = state.setups()
    if not names:
        raise SystemExit(f"no setups: nothing in {Lab.here().setups_dir}")
    Dashboard([load_sources(name) for name in names]).run()
    return 0
