"""AUX pressure programs.

On Bran, AUX 3 drives the molsieve while V3 is ON (after the window). Each
``<AuxPressure>`` under ``<GC>`` holds one ``<Pressure>`` program, bar x 1e6
in the XML like the inlets'. Which AUX a method may edit, and in what range,
is the limits file's ``aux_pressure_range`` (one entry per AUX, null: not
editable).
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gc_automation import ChemStationBridge, GCController
from gc_automation.methods import (
    GCMethod,
    LimitViolation,
    MethodError,
    ProgramRamp,
    RampedProgram,
    load_limits,
)
from gc_automation.server import create_app

FIXTURES = Path(__file__).parent / "method_files"
REFERENCE_M = FIXTURES / "old_method_format.M"  # AUX 1 1.5 bar ON, AUX 2 OFF, AUX 3 0.8 bar ON
LIQUID_M = FIXTURES / "LIQUID_ALS.M"  # AUX 1-3 OFF, AUX 1 and 2 with ramps
LIMITS_DIR = Path(__file__).parent / "limits"
# Bran's limits without the molsieve block: the reference method has a V3
# window, refused until a table is signed (test_molsieve_rule.py).
BRAN_LIMITS = replace(load_limits(LIMITS_DIR / "bran_gc.json"), molsieve=None)
PACKAGED = load_limits()


def test_read_the_aux_pressures() -> None:
    method = GCMethod.load(REFERENCE_M)
    assert method.aux_numbers == [1, 2, 3]
    assert method.aux_pressure(1) == RampedProgram(1.5, 0, [])
    aux3 = method.aux_pressure(3)
    assert aux3.initial_value == pytest.approx(0.8)
    assert (aux3.initial_hold, aux3.ramps) == (0, [])
    assert GCMethod.load(LIQUID_M).aux_pressure(1) == RampedProgram(
        5.2, 8, [ProgramRamp(rate=5.0, final_value=6.12, hold_time=3)]
    )


def test_set_aux3_and_save(tmp_path: Path) -> None:
    method = GCMethod.load(REFERENCE_M)
    method.set_aux_pressure(3, RampedProgram(1.2, 0, []))
    method.save_as(tmp_path / "aux.M", BRAN_LIMITS)
    saved = GCMethod.load(tmp_path / "aux.M")
    assert saved.aux_pressure(3) == RampedProgram(1.2, 0, [])
    assert saved.aux_pressure(1) == RampedProgram(1.5, 0, [])
    xml = next((tmp_path / "aux.M" / "Agilent").glob("*MethodXML.xml")).read_text("utf-16")
    assert 'InitialValue="1200000"' in xml


def test_aux3_outside_its_range_is_refused(tmp_path: Path) -> None:
    method = GCMethod.load(REFERENCE_M)
    method.set_aux_pressure(3, RampedProgram(1.6, 0, []))
    with pytest.raises(LimitViolation, match=r"AUX 3 pressure initial_value=1.6 bar outside \[0.5, 1.5\]"):
        method.save_as(tmp_path / "high.M", BRAN_LIMITS)
    assert not (tmp_path / "high.M").exists()


def test_an_aux_without_a_range_is_refused(tmp_path: Path) -> None:
    # Bran: AUX 1 (V1's backflush) is ON but has no range.
    method = GCMethod.load(REFERENCE_M)
    method.set_aux_pressure(1, RampedProgram(1.5, 0, []))
    with pytest.raises(LimitViolation, match="AUX 1 pressure cannot be edited"):
        method.save_as(tmp_path / "aux1.M", BRAN_LIMITS)
    # The packaged limits allow no AUX edit at all.
    method = GCMethod.load(REFERENCE_M)
    method.set_aux_pressure(3, RampedProgram(0.8, 0, []))
    with pytest.raises(LimitViolation, match="AUX 3 pressure cannot be edited"):
        method.save_as(tmp_path / "packaged.M", PACKAGED)


def test_structural_refusals() -> None:
    method = GCMethod.load(REFERENCE_M)
    with pytest.raises(MethodError, match="switched off"):
        method.set_aux_pressure(2, RampedProgram(1.0, 0, []))
    with pytest.raises(MethodError, match="self-closing"):
        method.set_aux_pressure(3, RampedProgram(0.8, 1, [ProgramRamp(0.5, 1.2, 0)]))
    with pytest.raises(MethodError, match="expected exactly one <Pressure>"):
        method.set_aux_pressure(4, RampedProgram(0.8, 0, []))
    with pytest.raises(MethodError, match="out of range"):
        method.aux_pressure(10)


def make_client(tmp_path: Path, limits) -> TestClient:
    library = tmp_path / "methods"
    library.mkdir()
    shutil.copytree(REFERENCE_M, library / "REF.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    return TestClient(create_app(GCController(bridge), limits=limits, method_dir=str(library)))


def test_parameters_read_back_the_aux_pressures(tmp_path: Path) -> None:
    params = make_client(tmp_path, BRAN_LIMITS).get("/methods/REF/parameters").json()["parameters"]
    assert [a["aux"] for a in params["aux_pressures"]] == [1, 2, 3]
    assert params["aux_pressures"][2]["pressure_bar"]["initial_value"] == pytest.approx(0.8)


def test_post_methods_edits_aux3(tmp_path: Path) -> None:
    client = make_client(tmp_path, BRAN_LIMITS)
    body = {
        "source": "REF",
        "new_name": "AUX12",
        "aux_pressures": [{"aux": 3, "program": {"initial_value": 1.2, "initial_hold": 0}}],
    }
    resp = client.post("/methods", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["parameters"]["aux_pressures"][2]["pressure_bar"]["initial_value"] == 1.2
    resp = client.post("/methods", json={**body, "new_name": "AUX1",
                                         "aux_pressures": [{"aux": 1, "program": {"initial_value": 1.4, "initial_hold": 0}}]})
    assert resp.status_code == 422
    assert any("AUX 1 pressure cannot be edited" in v for v in resp.json()["detail"]["limit_violations"])
