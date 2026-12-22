"""The parts of the configs the agent writes, and how they are loaded.

The agent writes one JSON file in its scratch directory per run and names it
on the command line. Each plan's ``Config`` is in its module (``plans/``),
gas in ``plans/_gas.py``. Everything here is validation: unknown fields are
refused, nothing that decides gas or instrument time has a default, and a
name that could become a path is kept plain.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)


# The kinds of method edit the agent may ask for, and the ``method_factory``
# class that performs each one. Any other kind is rejected. A new editable
# setting is one entry here plus its class. ``oven_initial_temp`` set the
# whole oven isothermal until 2026-10-08; that is ``oven_isothermal_temp`` now.
TARGET_KINDS = {
    "oven_isothermal_temp": "OvenIsothermalTemp",
    "oven_initial_temp": "OvenStartTemp",
    "oven_ramp_rate": "OvenRampRate",
    "oven_ramp_final_temp": "OvenRampFinalTemp",
    "oven_initial_hold": "OvenInitialHold",
    "inlet_pressure_initial": "InletPressureInitial",
    "inlet_pressure_start": "InletPressureStart",
    "inlet_pressure_ramp_rate": "InletPressureRampRate",
    "inlet_pressure_ramp_final": "InletPressureRampFinal",
    "aux_pressure_initial": "AuxPressureInitial",
    "valve_event_time": "ValveEventTime",
}


class PlanError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def plain_name(v: str) -> str:
    """Letters, digits and ``-_.``, not starting with ``.``.

    Used for anything that becomes part of a path, here or on the GC PC
    (campaign, tag, method and template names): rules out ``..`` and ``/``.
    """
    if not v or v.startswith(".") or any(c not in "-_." and not c.isalnum() for c in v):
        raise ValueError(f"{v!r}: use letters, digits and -_. only, not starting with '.'")
    return v


class _Strict(BaseModel):
    # JSON as Python reads it has Infinity and NaN: a wait without an end, a
    # value no limit refuses.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ---- method targets (shared with the method tool) ----------------------------


class TargetSpec(_Strict):
    """How a flat parameter is written into the ChemStation method."""

    kind: Literal["oven_isothermal_temp", "oven_initial_temp", "oven_ramp_rate",
                  "oven_ramp_final_temp", "oven_initial_hold", "inlet_pressure_initial",
                  "inlet_pressure_start", "inlet_pressure_ramp_rate",
                  "inlet_pressure_ramp_final", "aux_pressure_initial", "valve_event_time"]
    args: dict[str, Any] = Field(default_factory=dict)

    def build(self):
        from gc_ophyd import method_factory

        cls = getattr(method_factory, TARGET_KINDS[self.kind])
        try:
            return cls(**self.args)
        except TypeError as e:
            raise PlanError("bad_target_args", f"{self.kind}: {e}") from None

    @model_validator(mode="after")
    def _buildable(self):
        # Refuse bad args (e.g. a valve event without its index) when the
        # config is loaded, not halfway through setting up a run.
        try:
            self.build()
        except PlanError as e:
            raise ValueError(e.detail) from None
        return self


# ---- every run's keys --------------------------------------------------------


class _RunConfig(_Strict):
    """``label`` is the agent's name for the run. The gateway turns it into
    the run's ``tag``, ``<label>_<NNN>`` with the campaign's next run number,
    when the run starts: the agent never picks a tag, so none is ever used up.
    """

    campaign: str = Field(max_length=128)      # as campaigns.CAMPAIGN_NAME: it is a folder's name
    label: str = Field("run", max_length=24)   # tags end up in method names on the GC PC
    _tag: str | None = PrivateAttr(None)

    @field_validator("campaign", "label")
    @classmethod
    def _plain(cls, v):
        return plain_name(v)

    @property
    def tag(self) -> str:
        if self._tag is None:
            raise RuntimeError("no tag yet: the runner assigns it when the run starts")
        return self._tag

    def assign_tag(self, tag: str) -> None:
        self._tag = tag


# ---- loading -----------------------------------------------------------------


def resolve_config_path(raw: str, gcfg) -> Path:
    """Confine a config to the agent's own scratch directory.

    The agent names this path, so it is untrusted input: without this the
    gateway could be pointed at any file it can read, and a validation error
    would describe that file back to the agent.
    """
    if gcfg.scratch_dir is None:
        raise PlanError("not_configured",
                        "LAB_AGENT_GATE_SCRATCH_DIR must name the agent's scratch directory")
    root = Path(gcfg.scratch_dir).resolve()
    path = Path(raw)
    path = (path if path.is_absolute() else root / path).resolve()
    if not path.is_relative_to(root):
        raise PlanError("outside_scratch", f"configs must live under {root}")
    return path


# A run config is a few kilobytes. The bound keeps a huge file (or a FIFO,
# which would block the read) from taking the gateway down during a run.
MAX_CONFIG_BYTES = 1_000_000


def load_config(path: Path, model: type[BaseModel]):
    """Read and validate the JSON file the agent wrote. Refuses on any error."""
    path = Path(path)
    if not path.exists():
        raise PlanError("no_such_config", f"{path} does not exist")
    if not path.is_file():
        raise PlanError("unreadable_config", f"{path} is not a regular file")
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise PlanError("config_too_large", f"{path} is larger than {MAX_CONFIG_BYTES} bytes")
        raw = json.loads(data)
    except (OSError, ValueError) as e:
        raise PlanError("unreadable_config", f"{path}: {e}") from None
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        # include_input=False: the error must describe the schema, not echo
        # back the contents of whatever file was named.
        raise PlanError("invalid_config", e.json(include_url=False, include_input=False)) from None
