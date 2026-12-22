from pathlib import Path
import pytest
from lab_agent_gate.manifest import load_setup
from lab_agent_gate.plans import registry

from gc_dash.mfcs import Mfc, MfcReader, Reading, setup_mfcs

TEST_SETUPS = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups"


class FakeSignal:
    """Stands in for OpcSignalRO: records what is made, reads from VALUES, never writes."""

    VALUES: dict[str, float] = {}
    made: list[tuple[str, dict]] = []

    def __init__(self, tag, *, name, **gateway):
        self.tag = tag
        FakeSignal.made.append((tag, gateway))

    def get(self):
        return FakeSignal.VALUES[self.tag]

    def put(self, *a, **k):
        raise AssertionError("the dashboard must never write")

    set = put


def mfc(name="N2_mfc", limit=200.0, rtol=0.05):
    return Mfc(name=name, gateway_host="gw", gateway_port=7766, opc_server="srv",
               setpoint_tag=f"{name}_SP", readback_tag=f"{name}_PV", limits=(0.0, limit),
               rtol=rtol, egu="ml/min")


@pytest.fixture(autouse=True)
def fresh_fake():
    FakeSignal.VALUES, FakeSignal.made = {}, []


def test_bran_has_its_four_mfcs_with_their_tags_and_limits():
    setup = load_setup(TEST_SETUPS / "bran", registry())
    mfcs = {m.name: m for m in setup_mfcs(setup)}
    assert set(mfcs) == {"N2_mfc", "CO2_mfc", "CH4_mfc", "calib_mfc"}
    n2 = mfcs["N2_mfc"]
    assert (n2.setpoint_tag, n2.readback_tag) == ("PLS_05FIC130_Setpoint_SP", "PLS_05FIC130_PV_PV")
    assert n2.limits == (0, 200) and n2.rtol == 0.05


def test_the_liquid_gc_has_no_mfcs():
    assert setup_mfcs(load_setup(TEST_SETUPS / "liquid-gc", registry())) == []


def test_reads_setpoint_and_readback_through_read_only_signals():
    FakeSignal.VALUES = {"N2_mfc_SP": 10.0, "N2_mfc_PV": 9.9}
    reader = MfcReader([mfc()], signal_class=FakeSignal)
    [r] = reader.read()
    assert (r.setpoint, r.readback) == (10.0, 9.9)
    assert FakeSignal.made == [
        ("N2_mfc_SP", {"gateway_host": "gw", "gateway_port": 7766, "opc_server": "srv"}),
        ("N2_mfc_PV", {"gateway_host": "gw", "gateway_port": 7766, "opc_server": "srv"}),
    ]
    reader.read()
    assert len(FakeSignal.made) == 2          # the signals are made once


def test_a_gateway_that_was_down_is_tried_again():
    class Down(FakeSignal):
        up = False

        def __init__(self, tag, **kw):
            if not Down.up:
                raise ConnectionRefusedError("down")
            super().__init__(tag, **kw)

    FakeSignal.VALUES = {"N2_mfc_SP": 0.0, "N2_mfc_PV": 0.0}
    reader = MfcReader([mfc()], signal_class=Down)
    with pytest.raises(ConnectionRefusedError):
        reader.read()
    Down.up = True
    assert reader.read()[0].readback == 0.0


@pytest.mark.parametrize("setpoint, readback, off", [
    (10.0, 9.6, False), (10.0, 9.4, True), (10.0, 10.6, True), (0.0, 0.3, False),
])
def test_off_is_beyond_the_devices_rtol(setpoint, readback, off):
    assert Reading(mfc(rtol=0.05), setpoint, readback).off is off
