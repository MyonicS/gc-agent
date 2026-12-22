"""The app with fake readers: what each panel shows, headless."""

from lab_agent_gate.journal import Journal
from lab_agent_gate.safety.killswitch import KillSwitch
from textual.widgets import RichLog, Tabs

from gc_dash.app import ChromatogramPlot, Dashboard, KillSwitch as KillPanel, Mfcs, SetupSources
from gc_dash.chromatogram import Chromatogram
from gc_dash.mfcs import Mfc, Reading

from test_state import instance

N2 = Mfc(name="N2_mfc", gateway_host="gw", gateway_port=7766, opc_server="srv",
         setpoint_tag="SP", readback_tag="PV", limits=(0.0, 200.0), rtol=0.05, egu="ml/min")


class FakeMfcs:
    def __init__(self, mfcs, fail=False):
        self.mfcs, self.fail = mfcs, fail

    def read(self):
        if self.fail:
            raise ConnectionRefusedError("gateway down")
        return [Reading(m, 20.0, 19.9) for m in self.mfcs]


class FakeChromatograms:
    def latest(self):
        import numpy as np

        t = np.linspace(0, 10, 200)
        return Chromatogram(run_uid="uid-1", tag="run_001", row_key=1, method="M1", injected=None,
                            traces={"TCD2C": (t, np.exp(-((t - 3) ** 2) * 20))}, units={"TCD2C": "25 µV"})


def text(widget) -> str:
    return str(widget.render())


def sources():
    return [SetupSources("bran", FakeMfcs([N2]), FakeChromatograms()),
            SetupSources("liquid-gc", FakeMfcs([]), FakeChromatograms()),
            SetupSources("broken", error="ManifestError: no setup.yaml")]


async def test_each_panel_of_a_setup(tmp_path):
    lab = instance(tmp_path, bran="c1", **{"liquid-gc": "c2", "broken": None})
    root = lab.data_dir
    Journal(root / "bran" / "state" / "journal").append("c1", "agent", "DECISION: go on")
    KillSwitch(root / "bran" / "state" / "KILL").engage(by="test")
    app = Dashboard(sources(), lab=lab)
    async with app.run_test(size=(160, 46)) as pilot:
        await pilot.pause(0.5)
        assert "KILL SWITCH ENGAGED" in text(app.query_one(KillPanel))
        mfcs = text(app.query_one(Mfcs))
        assert "N2_mfc" in mfcs and "20.0" in mfcs and "19.90" in mfcs
        log = app.query_one(RichLog)
        assert log.border_title == "journal · c1"
        assert any("go on" in line.text for line in log.lines)
        assert app.query_one(ChromatogramPlot).border_title.startswith("last chromatogram · run_001")
        assert app.sub_title == "bran · c1"

        await pilot.press("2")
        await pilot.pause(0.5)
        assert app.query_one(Tabs).active == "liquid-gc"
        assert "kill switch off" in text(app.query_one(KillPanel))
        assert "no MFCs on this setup" in text(app.query_one(Mfcs))
        assert app.query_one(RichLog).border_title == "journal · c2"

        await pilot.press("3")
        await pilot.pause(0.5)
        assert "broken does not load" in text(app.query_one(Mfcs))
        assert "kill switch off" in text(app.query_one(KillPanel))   # from the name alone
        assert app.sub_title == "broken · no campaign"


async def test_a_gateway_that_does_not_answer_is_shown_not_fatal(tmp_path):
    lab = instance(tmp_path, bran="c1")
    app = Dashboard([SetupSources("bran", FakeMfcs([N2], fail=True), FakeChromatograms())], lab=lab)
    async with app.run_test(size=(160, 46)) as pilot:
        await pilot.pause(0.5)
        shown = text(app.query_one(Mfcs))
        assert "N2_mfc" in shown and "no answer from the OPC gateway" in shown


async def test_c_hides_the_chromatogram(tmp_path):
    lab = instance(tmp_path, bran="c1")
    app = Dashboard(sources()[:1], lab=lab)
    async with app.run_test(size=(160, 46)) as pilot:
        await pilot.press("c")
        assert not app.query_one(ChromatogramPlot).display
