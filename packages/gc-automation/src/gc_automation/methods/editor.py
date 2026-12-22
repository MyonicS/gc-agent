"""Create new GC methods from existing ones with a modified oven program.

A :class:`GCMethod` is a *facade over an opaque template*, not a data model of
the method: the source file's bytes are held verbatim, typed accessors parse
just the editable parameter group out of the method XML, and setters apply
minimal string-level edits in place. Everything not explicitly edited stays
byte-identical to the source — that is what keeps generated methods valid
(the approach is instrument-validated; see ``method_formats.md``).

Two formats, same XML schema (``<GCContextualMethod>``):

- ``.amx`` — Agilent OpenLab OPC zip package. Method XML is the single part
  under ``DeviceMethodSettings/`` without a ``.chk`` suffix (UTF-8, CRLF).
  ``MethodProperties/MethodProperties`` holds ``<MethodRuntimeInSeconds>``,
  kept consistent with the oven program on save. Repacking (with fresh SHA-1
  ``.chk`` parts) is delegated to :mod:`gc_automation.methods.amx`.
- ``.M`` — ChemStation-era method directory. Method XML is
  ``Agilent/*.RapidControl.MethodXML.xml``, UTF-16 LE with BOM — never re-save
  as UTF-8. No checksums, no runtime field.

Every write is guarded: :meth:`GCMethod.save_as` requires
:class:`~gc_automation.methods.limits.MethodLimits` and refuses out-of-bounds
programs, never mutates the source, and never overwrites an existing
destination (create-only).
"""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Optional, Union

from . import amx
from .flows import VISCOSITY, column_flow
from .limits import (
    LimitViolation,
    MethodLimits,
    inlet_total_flow_max,
    validate_aux_pressure,
    validate_gas_sampling_valve,
    validate_injection_volume,
    validate_inlet_temperature,
    validate_inlet_total_flow,
    validate_molsieve_window,
    validate_oven,
    validate_program,
    validate_split_ratio,
    validate_valve_events,
)
from .model import GasSamplingValve, OvenProgram, ProgramRamp, RampedProgram, TempRamp, ValveEvent


class MethodError(Exception):
    """A method file/directory does not have the expected structure."""


def _fmt(value: float) -> str:
    """Format a number the way the instrument software writes it.

    Integers without a trailing ``.0`` (``Rate="35"``), everything else as the
    Python float repr (``229.71428571428569``).
    """
    return str(int(value)) if value == int(value) else repr(value)


# -- oven program <-> method XML text (format-independent) --------------------

# The XML also contains <Ramp> elements under <Pressure>; only ramps inside the
# single <Oven> temperature section are in scope, so all searches are anchored
# to the <Oven> span first.
_OVEN_RE = re.compile(r"<Oven\b.*?</Oven>", re.S)
_TEMP_RE = re.compile(r"<Temperature\b[^>]*>.*?</Temperature>", re.S)
_RAMP_RE = re.compile(r"<Ramp\b[^>]*/>")


def _oven_temperature_span(xml: str, context: str) -> tuple[int, int]:
    """Locate the single ``<Temperature>`` element inside the single ``<Oven>``."""
    ovens = list(_OVEN_RE.finditer(xml))
    if len(ovens) != 1:
        raise MethodError(f"{context}: expected exactly one <Oven> section, found {len(ovens)}")
    temps = list(_TEMP_RE.finditer(xml, ovens[0].start(), ovens[0].end()))
    if len(temps) != 1:
        raise MethodError(
            f"{context}: expected exactly one <Temperature> element in <Oven>, "
            f"found {len(temps)}"
        )
    return temps[0].start(), temps[0].end()


def _get_text(tag: str, name: str, context: str) -> str:
    m = re.search(rf'\b{name}="([^"]*)"', tag)
    if m is None:
        raise MethodError(f"{context}: attribute {name} not found in {tag!r}")
    return m.group(1)


def _get_attr(tag: str, name: str, context: str) -> float:
    return float(_get_text(tag, name, context))


# Values closer than this are the same number: the float noise of the bar <->
# bar x 1e6 conversion stays far below it, and nothing in a method is set to a
# millionth (of a degC, minute, mL/min or 1e-12 bar).
_SAME_VALUE = 1e-6


def _set_attr(tag: str, name: str, value: float, context: str) -> str:
    """Replace one attribute's value in a tag, leaving all other bytes alone.

    A no-op when the attribute already holds the same number — even if written
    with different digits than :func:`_fmt` would emit. The instrument sometimes
    stores non-shortest-repr floats (e.g. ``Rate="100000.00000000002"``, whose
    ``repr`` is ``100000.00000000001``), and such a value does not survive the
    trip through bar exactly; rewriting only genuinely-changed values keeps
    every unedited attribute byte-identical to the template.
    """
    matches = list(re.finditer(rf'(\b{name}=")([^"]*)(")', tag))
    if len(matches) != 1:
        raise MethodError(f"{context}: attribute {name} matched {len(matches)} times in {tag!r}")
    m = matches[0]
    if abs(float(m.group(2)) - value) <= _SAME_VALUE:
        return tag
    return tag[: m.start()] + m.group(1) + _fmt(value) + m.group(3) + tag[m.end() :]


# The method XML stores pressure as bar x 1e6 (method_formats.md). This module
# is the only place that knows: every pressure above it (GCMethod, limits, the
# GC server's API, read-backs, Tiled records) is in bar, pressure ramps in bar/min.
PRESSURE_XML_PER_BAR = 1_000_000


def _to_xml(value: float, scale: float) -> float:
    """A program value in the XML's unit. Pressures are rounded to 1e-12 bar so
    the multiplication's float noise (1.00009 * 1e6 = 1000089.9999999999) does
    not end up in the file."""
    return value if scale == 1 else round(value * scale, 6)


def _parse_ramped(element: str, context: str, scale: float = 1) -> RampedProgram:
    """Parse any Setpoints program element (Temperature/Flow/Pressure).

    ``scale`` is the XML's unit per program unit (:data:`PRESSURE_XML_PER_BAR`
    for pressures); values and rates are divided by it, times are not.
    """
    open_tag = element[: element.index(">") + 1]
    ramps = [
        ProgramRamp(
            rate=_get_attr(tag, "Rate", context) / scale,
            final_value=_get_attr(tag, "Next", context) / scale,
            hold_time=_get_attr(tag, "HoldTime", context),
        )
        for tag in _RAMP_RE.findall(element)
    ]
    return RampedProgram(
        initial_value=_get_attr(open_tag, "InitialValue", context) / scale,
        initial_hold=_get_attr(open_tag, "InitialHoldTime", context),
        ramps=ramps,
    )


def _replace_ramped(
    xml: str, start: int, end: int, program: RampedProgram, context: str, scale: float = 1
) -> str:
    """Replace the program element at ``xml[start:end]`` by minimal in-place edits.

    Attributes the program does not cover (``State``, ``PostRunValue``, ...)
    keep their existing values; bytes outside the edited attribute values are
    untouched. If the ramp count differs from the template's, new ramp lines
    are modelled on the template's first ramp line. A self-closing element
    (constant-mode program) only accepts a ramp-less program. ``scale`` as in
    :func:`_parse_ramped`.
    """
    element = xml[start:end]
    if element.endswith("/>"):
        if program.ramps:
            raise MethodError(
                f"{context}: element {element[:40]!r}... is self-closing (constant mode); "
                "cannot add ramps to it"
            )
        new_element = _set_attr(
            element, "InitialValue", _to_xml(program.initial_value, scale), context
        )
        new_element = _set_attr(new_element, "InitialHoldTime", program.initial_hold, context)
        return xml[:start] + new_element + xml[end:]
    tag_end = element.index(">") + 1
    open_tag, rest = element[:tag_end], element[tag_end:]
    open_tag = _set_attr(open_tag, "InitialValue", _to_xml(program.initial_value, scale), context)
    open_tag = _set_attr(open_tag, "InitialHoldTime", program.initial_hold, context)

    def fill(tag: str, ramp: ProgramRamp) -> str:
        tag = _set_attr(tag, "Rate", _to_xml(ramp.rate, scale), context)
        tag = _set_attr(tag, "Next", _to_xml(ramp.final_value, scale), context)
        return _set_attr(tag, "HoldTime", ramp.hold_time, context)

    matches = list(_RAMP_RE.finditer(rest))
    if len(matches) == len(program.ramps):
        pieces: list[str] = []
        pos = 0
        for m, ramp in zip(matches, program.ramps):
            pieces.append(rest[pos : m.start()])
            pieces.append(fill(m.group(0), ramp))
            pos = m.end()
        pieces.append(rest[pos:])
        new_rest = "".join(pieces)
    else:
        if not matches:
            raise MethodError(f"{context}: template has no <Ramp> to model new ramps on")
        if not program.ramps:
            raise MethodError(
                f"{context}: cannot remove all ramps from a program whose template has ramps"
            )
        first, last = matches[0], matches[-1]
        line_start = rest.rfind("\n", 0, first.start()) + 1
        indent = rest[line_start : first.start()]
        if indent.strip():
            raise MethodError(f"{context}: cannot infer <Ramp> line layout to change ramp count")
        ramp_texts = [fill(first.group(0), ramp) for ramp in program.ramps]
        new_rest = (
            rest[: first.start()] + ("\r\n" + indent).join(ramp_texts) + rest[last.end() :]
        )
    return xml[:start] + open_tag + new_rest + xml[end:]


def parse_oven_program(xml: str, context: str) -> OvenProgram:
    start, end = _oven_temperature_span(xml, context)
    p = _parse_ramped(xml[start:end], context)
    return OvenProgram(
        initial_temp=p.initial_value,
        initial_hold=p.initial_hold,
        ramps=[TempRamp(rate=r.rate, final_temp=r.final_value, hold_time=r.hold_time) for r in p.ramps],
    )


def replace_oven_program(xml: str, program: OvenProgram, context: str) -> str:
    """Return ``xml`` with the oven program replaced by minimal in-place edits."""
    start, end = _oven_temperature_span(xml, context)
    generic = RampedProgram(
        initial_value=program.initial_temp,
        initial_hold=program.initial_hold,
        ramps=[
            ProgramRamp(rate=r.rate, final_value=r.final_temp, hold_time=r.hold_time)
            for r in program.ramps
        ],
    )
    return _replace_ramped(xml, start, end, generic, context)


# -- locating columns, inlets, and valve events under <GC> ---------------------

# The <GC> instrument-setpoints section is unique; <Column>/<Inlet> tags also
# appear in the <configuration> hardware list, so every search anchors here.
_GC_RE = re.compile(r"<GC .*?</GC>", re.S)
_COLUMN_RE = re.compile(r"<Column DeterminesReadiness[^>]*>")
_INLET_RE = re.compile(r"<Inlet\b[^>]*>")
_RTE_RE = re.compile(r"<PersistentRuntimeEvents\b[^>]*/>")
_VALVE_RE = re.compile(r"<Valve\b[^>]*>")
_AUX_PRESSURE_RE = re.compile(r"<AuxPressure\b[^>]*>")
_MODE_RE = re.compile(r'<Setpoints Mode="([^"]*)"')

FLOW_MODES = ("CONSTANT_FLOW", "RAMPED_FLOW")


def _gc_span(xml: str, context: str) -> tuple[int, int]:
    matches = list(_GC_RE.finditer(xml))
    if len(matches) != 1:
        raise MethodError(f"{context}: expected exactly one <GC> section, found {len(matches)}")
    return matches[0].start(), matches[0].end()


def _sibling_spans(
    xml: str, lo: int, hi: int, open_re: re.Pattern[str], tag: str, context: str
) -> list[tuple[int, int]]:
    """Spans of all non-nested ``<tag>`` elements between ``lo`` and ``hi``."""
    spans = []
    for m in open_re.finditer(xml, lo, hi):
        if m.group(0).endswith("/>"):
            spans.append((m.start(), m.end()))
        else:
            close = xml.find(f"</{tag}>", m.end(), hi)
            if close < 0:
                raise MethodError(f"{context}: unclosed <{tag}> element")
            spans.append((m.start(), close + len(tag) + 3))
    return spans


def _single_element_span(xml: str, lo: int, hi: int, tag: str, context: str) -> tuple[int, int]:
    spans = _sibling_spans(xml, lo, hi, re.compile(rf"<{tag}\b[^>]*>"), tag, context)
    if len(spans) != 1:
        raise MethodError(f"{context}: expected exactly one <{tag}> element, found {len(spans)}")
    return spans[0]


def _column_spans(xml: str, context: str) -> list[tuple[int, int]]:
    lo, hi = _gc_span(xml, context)
    return _sibling_spans(xml, lo, hi, _COLUMN_RE, "Column", context)


def _inlet_spans(xml: str, context: str) -> list[tuple[int, int]]:
    lo, hi = _gc_span(xml, context)
    return _sibling_spans(xml, lo, hi, _INLET_RE, "Inlet", context)


def _nth(spans: list[tuple[int, int]], n: int, what: str, context: str) -> tuple[int, int]:
    if not 1 <= n <= len(spans):
        raise MethodError(f"{context}: {what} {n} out of range 1..{len(spans)}")
    return spans[n - 1]


def _column_flow_span(xml: str, n: int, context: str) -> tuple[tuple[int, int], str]:
    """The n-th column's ``<Flow>`` element span and the column's mode."""
    lo, hi = _nth(_column_spans(xml, context), n, "column", context)
    mode = _MODE_RE.search(xml, lo, hi)
    if mode is None:
        raise MethodError(f"{context}: column {n} has no <Setpoints Mode=...>")
    return _single_element_span(xml, lo, hi, "Flow", context), mode.group(1)


def _inlet_pressure_span(xml: str, n: int, context: str) -> tuple[int, int]:
    lo, hi = _nth(_inlet_spans(xml, context), n, "inlet", context)
    return _single_element_span(xml, lo, hi, "Pressure", context)


def _aux_spans(xml: str, context: str) -> list[tuple[int, int]]:
    lo, hi = _gc_span(xml, context)
    return _sibling_spans(xml, lo, hi, _AUX_PRESSURE_RE, "AuxPressure", context)


def _aux_pressure_span(xml: str, n: int, context: str) -> tuple[int, int]:
    """The n-th ``<AuxPressure>``'s ``<Pressure>`` program (AUX n)."""
    lo, hi = _nth(_aux_spans(xml, context), n, "AUX", context)
    return _single_element_span(xml, lo, hi, "Pressure", context)


def _inlet_operation_span(xml: str, n: int, context: str) -> tuple[int, int]:
    """The n-th inlet's ``<Operation Mode=... SplitRatio=...>`` element."""
    lo, hi = _nth(_inlet_spans(xml, context), n, "inlet", context)
    return _single_element_span(xml, lo, hi, "Operation", context)


def _inlet_temperature_span(xml: str, n: int, context: str) -> tuple[int, int]:
    """The n-th inlet's ``<Temperature>`` element (the inlet heater)."""
    lo, hi = _nth(_inlet_spans(xml, context), n, "inlet", context)
    return _single_element_span(xml, lo, hi, "Temperature", context)


def _require_on(element: str, what: str, context: str) -> None:
    """Refuse to edit a program the method switches off: the GC ignores it, so
    the edit would read back as accepted and change nothing."""
    state = _get_text(element[: element.index(">") + 1], "State", context)
    if state != "ON":
        raise MethodError(f"{context}: {what} is switched off (State={state}); it cannot be edited")


def _inlet_setpoints_tag(xml: str, n: int, context: str) -> str:
    """The n-th inlet's ``<Setpoints ...>`` open tag (septum purge, total flow)."""
    lo, hi = _nth(_inlet_spans(xml, context), n, "inlet", context)
    m = re.compile(r"<Setpoints\b[^>]*>").search(xml, lo, hi)
    if m is None:
        raise MethodError(f"{context}: inlet {n} has no <Setpoints>")
    return m.group(0)


# The hardware configuration (<Variable>, under <configuration>) lists the
# configured columns and each inlet's carrier gas, in the same order as the
# setpoint <Column>/<Inlet> elements under <GC> (checked against the stored
# total flows of both fixture formats).
_VARIABLE_RE = re.compile(r"<Variable\b.*?</Variable>", re.S)
_CONFIG_COLUMN_RE = re.compile(r"<Column Present=[^>]*>")
_CONFIG_INLET_RE = re.compile(r"<Inlet Gas=[^>]*>")
_INLET_CONNECTION = {1: "FRONT_INLET", 2: "BACK_INLET"}


def _variable_section(xml: str, context: str) -> str:
    matches = _VARIABLE_RE.findall(xml)
    if len(matches) != 1:
        raise MethodError(f"{context}: expected exactly one <Variable> section, found {len(matches)}")
    return matches[0]


def _program_values(program: RampedProgram) -> list[float]:
    return [program.initial_value] + [r.final_value for r in program.ramps]


def _valve_event_spans(xml: str, context: str) -> list[tuple[int, int]]:
    lo, hi = _gc_span(xml, context)
    return [
        (m.start(), m.end())
        for m in _RTE_RE.finditer(xml, lo, hi)
        if 'Type="RTE_VALVE"' in m.group(0)
    ]


def _parse_valve_events(xml: str, context: str) -> list[ValveEvent]:
    events = []
    for start, end in _valve_event_spans(xml, context):
        tag = xml[start:end]
        events.append(
            ValveEvent(
                time=_get_attr(tag, "RunTime", context),
                position=int(_get_attr(tag, "Position", context)),
                value=int(_get_attr(tag, "Value", context)),
            )
        )
    return events


def _fill_valve_event(tag: str, event: ValveEvent, context: str) -> str:
    tag = _set_attr(tag, "RunTime", event.time, context)
    tag = _set_attr(tag, "Position", event.position, context)
    return _set_attr(tag, "Value", event.value, context)


def _rewrite_valve_events(xml: str, events: list[ValveEvent], context: str) -> str:
    """Replace the run-time valve lines with one line per event.

    Used when the event count changes. The new lines are modelled on the
    first existing line (as the GUI writes an added event: same attributes,
    one line each), so the existing lines must sit on consecutive lines. With
    no events left, the lines are removed whole.
    """
    spans = _valve_event_spans(xml, context)
    if not spans:
        raise MethodError(f"{context}: no valve event line to model new events on")
    for (_, prev_end), (next_start, _) in zip(spans, spans[1:]):
        if xml[prev_end:next_start].strip():
            raise MethodError(
                f"{context}: the valve events are not on consecutive lines; "
                "cannot add or remove events"
            )
    first_start, first_end = spans[0]
    last_end = spans[-1][1]
    line_start = xml.rfind("\n", 0, first_start) + 1
    indent = xml[line_start:first_start]
    if indent.strip():
        raise MethodError(f"{context}: cannot infer the valve event line layout")
    if not events:
        if not xml.startswith("\r\n", last_end):
            raise MethodError(f"{context}: cannot infer the valve event line layout")
        return xml[:line_start] + xml[last_end + 2 :]
    model = xml[first_start:first_end]
    lines = [_fill_valve_event(model, event, context) for event in events]
    return xml[:first_start] + ("\r\n" + indent).join(lines) + xml[last_end:]


_GSV_RE = re.compile(r"<GasSamplingValve\b[^>]*/>")


def _gas_sampling_valve_span(xml: str, context: str) -> tuple[int, int]:
    """Locate the single ``<GasSamplingValve>`` element (nested inside the first
    ``<Valve>``, but the search doesn't need to walk down to it: the tag itself
    is unique inside ``<GC>``)."""
    lo, hi = _gc_span(xml, context)
    matches = list(_GSV_RE.finditer(xml, lo, hi))
    if len(matches) != 1:
        raise MethodError(
            f"{context}: expected exactly one <GasSamplingValve> element, found {len(matches)}"
        )
    return matches[0].start(), matches[0].end()


# The autosampler's front injector, under <method><Sampler>: its first <Sample
# Volume="..."> line holds the injection volume, read as % of the syringe,
# whose size in µL is in the configuration, <ALS><FrontInjector
# SyringeVolume="10">. A 2 µL method saved in ChemStation changes that line
# alone, 10 -> 20, and leaves the other two (method_formats.md, 2026-11-26).
_SAMPLER_RE = re.compile(r"<Sampler>.*?</Sampler>", re.S)
_FRONT_INJECTOR_RE = re.compile(r"<FrontInjector\b[^>]*>.*?</FrontInjector>", re.S)
_SAMPLE_RE = re.compile(r"<Sample\b[^>]*/>")
_SYRINGE_RE = re.compile(r'<FrontInjector\b[^>]*\bSyringeVolume="([^"]*)"')
LIQUID_INJECTION_SOURCE = "GC Injector"


def _front_injector_span(xml: str, context: str) -> tuple[int, int]:
    """Locate the front injector's settings inside the single ``<Sampler>``."""
    samplers = list(_SAMPLER_RE.finditer(xml))
    if len(samplers) != 1:
        raise MethodError(f"{context}: expected exactly one <Sampler> section, found {len(samplers)}")
    injectors = list(_FRONT_INJECTOR_RE.finditer(xml, samplers[0].start(), samplers[0].end()))
    if len(injectors) != 1:
        raise MethodError(
            f"{context}: expected exactly one <FrontInjector> in <Sampler>, found {len(injectors)}"
        )
    return injectors[0].start(), injectors[0].end()


def _sample_spans(xml: str, context: str) -> list[tuple[int, int]]:
    """The front injector's ``<Sample>`` lines."""
    start, end = _front_injector_span(xml, context)
    spans = [(m.start(), m.end()) for m in _SAMPLE_RE.finditer(xml, start, end)]
    if not spans:
        raise MethodError(f"{context}: the front injector has no <Sample> line")
    return spans


def _syringe_volume(xml: str, context: str) -> float:
    """The front syringe's size in µL. Every ``SyringeVolume`` the method gives
    its front injector (the hardware seen and the configuration) must agree."""
    sizes = {float(m.group(1)) for m in _SYRINGE_RE.finditer(xml)}
    if len(sizes) != 1 or next(iter(sizes)) <= 0:
        raise MethodError(
            f"{context}: cannot tell the front syringe's size (SyringeVolume: {sorted(sizes)})"
        )
    return sizes.pop()


# -- per-format stores: source bytes <-> method XML text ----------------------

# INJECTOR.MTH in a .M directory is a small INI-style text file:
# "_InjectionSource$=GC Valve" (gas-sampling valve, on-line GC) or
# "_InjectionSource$=GC Injector" (liquid autosampler).
_INJECTION_SOURCE_RE = re.compile(r"^_InjectionSource\$=(.*?)\s*$", re.M)
GSV_INJECTION_SOURCE = "GC Valve"


def _read_injection_source(path: Path) -> Optional[str]:
    """The method's ``_InjectionSource$``, or None when the file or key is absent."""
    if not path.is_file():
        return None
    m = _INJECTION_SOURCE_RE.search(path.read_bytes().decode("latin-1"))
    return m.group(1) if m else None


_DEVICE_PREFIX = "DeviceMethodSettings/"
_PROPS_PART = "MethodProperties/MethodProperties"
_RUNTIME_RE = re.compile(r"(<MethodRuntimeInSeconds>)[^<]*(</MethodRuntimeInSeconds>)")
_UTF16_LE_BOM = b"\xff\xfe"


class _AmxStore:
    """An ``.amx`` package held in memory as its parts (methods are ~16 KB)."""

    suffix = ".amx"
    format = "amx"
    # Where an .amx records its injection source is not known yet (method_formats.md).
    injection_source: Optional[str] = None

    def __init__(self, path: Path) -> None:
        self.source = path
        with zipfile.ZipFile(path) as z:
            self.parts = {name: z.read(name) for name in z.namelist()}
        method_parts = [
            name
            for name in self.parts
            if name.startswith(_DEVICE_PREFIX) and not name.endswith(".chk")
        ]
        if len(method_parts) != 1:
            raise MethodError(
                f"{path}: expected exactly one method part under {_DEVICE_PREFIX}, "
                f"found {method_parts or 'none'}"
            )
        self._method_part = method_parts[0]
        self.xml = self.parts[self._method_part].decode("utf-8")
        if _PROPS_PART not in self.parts:
            raise MethodError(f"{path}: missing part {_PROPS_PART}")
        if _RUNTIME_RE.search(self.parts[_PROPS_PART].decode("utf-8")) is None:
            raise MethodError(f"{path}: no <MethodRuntimeInSeconds> in {_PROPS_PART}")

    def save(self, dst: Path, xml: str, runtime_s: Optional[float]) -> None:
        parts = dict(self.parts)
        parts[self._method_part] = xml.encode("utf-8")
        if runtime_s is not None:
            props = parts[_PROPS_PART].decode("utf-8")
            props = _RUNTIME_RE.sub(lambda m: m.group(1) + repr(runtime_s) + m.group(2), props)
            parts[_PROPS_PART] = props.encode("utf-8")
        tmp = dst.with_name(f".{dst.name}.tmp")
        try:
            with tempfile.TemporaryDirectory() as tempdir:
                for name, data in parts.items():
                    part_path = Path(tempdir, name)
                    part_path.parent.mkdir(parents=True, exist_ok=True)
                    part_path.write_bytes(data)
                # pack() recomputes every .chk from its sibling part.
                amx.pack(Path(tempdir), tmp)
            tmp.rename(dst)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


class _MDirStore:
    """A ``.M`` method directory; only the method XML is held decoded."""

    suffix = ".M"
    format = "M"

    def __init__(self, path: Path) -> None:
        self.source = path
        xml_files = sorted((path / "Agilent").glob("*.RapidControl.MethodXML.xml"))
        if len(xml_files) != 1:
            raise MethodError(
                f"{path}: expected exactly one Agilent/*.RapidControl.MethodXML.xml, "
                f"found {len(xml_files)}"
            )
        self._xml_rel = xml_files[0].relative_to(path)
        raw = xml_files[0].read_bytes()
        if not raw.startswith(_UTF16_LE_BOM):
            raise MethodError(f"{xml_files[0]}: method XML does not start with a UTF-16 LE BOM")
        self.xml = raw.decode("utf-16")
        self.injection_source = _read_injection_source(path / "INJECTOR.MTH")

    def save(self, dst: Path, xml: str, runtime_s: Optional[float]) -> None:
        # .M methods have no runtime field; runtime_s is ignored by design.
        tmp = dst.with_name(f".{dst.name}.tmp")
        try:
            shutil.copytree(self.source, tmp)
            (tmp / self._xml_rel).write_bytes(_UTF16_LE_BOM + xml.encode("utf-16-le"))
            tmp.rename(dst)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise


_Store = Union[_AmxStore, _MDirStore]


# -- public API ----------------------------------------------------------------


class GCMethod:
    """A GC method loaded from disk, editable through typed parameter groups.

    Usage::

        method = GCMethod.load(library / "TEMPLATE.M")
        program = method.oven_program
        program.ramps[0].final_temp = 170
        method.set_oven_program(program)
        method.save_as(library / "NEW.M", limits)

    Future editable parameter groups get their own accessor pairs; the rest of
    the method always stays byte-identical to the source template.
    """

    def __init__(self, store: _Store) -> None:
        self._store = store
        self._context = str(store.source)
        self._xml = store.xml
        # Parsed eagerly: structural problems surface at load, and save_as
        # compares against this to decide whether the runtime changed.
        self._original_program = parse_oven_program(store.xml, self._context)
        # Which flow/pressure programs this session edited — only those are
        # validated at save (derived programs hold software-computed values
        # that must not be judged against the setpoint limits).
        self._edited_programs: set[tuple[str, int]] = set()
        self._edited_splits: set[int] = set()
        self._edited_inlet_temps: set[int] = set()
        self._edited_aux: set[int] = set()
        self._valve_events_edited = False
        self._gsv_edited = False
        self._injection_volume_edited = False

    @classmethod
    def load(cls, path: Union[str, Path]) -> "GCMethod":
        """Load an ``.amx`` file or ``.M`` directory (dispatch on suffix)."""
        p = Path(path)
        suffix = p.suffix.lower()
        if suffix == ".amx" and p.is_file():
            return cls(_AmxStore(p))
        if suffix == ".m" and p.is_dir():
            return cls(_MDirStore(p))
        raise MethodError(f"{p}: not an existing .amx file or .M directory")

    @property
    def source(self) -> Path:
        return self._store.source

    @property
    def format(self) -> str:
        """``"amx"`` or ``"M"``."""
        return self._store.format

    @property
    def oven_program(self) -> OvenProgram:
        return parse_oven_program(self._xml, self._context)

    def set_oven_program(self, program: OvenProgram) -> None:
        self._xml = replace_oven_program(self._xml, program, self._context)

    @property
    def injection_source(self) -> Optional[str]:
        """``_InjectionSource$`` from a ``.M`` method's ``INJECTOR.MTH``:
        ``"GC Valve"`` (gas-sampling valve) or ``"GC Injector"`` (liquid
        autosampler). None when unknown (``.amx``, or no such file)."""
        return self._store.injection_source

    # -- carrier: column flow / inlet pressure --------------------------------
    #
    # Each column stores a <Flow> program and each inlet a <Pressure> program,
    # but only one of the pair is the real setpoint — the other is recomputed
    # by the instrument software. Which one depends on the column's mode
    # (see method_formats.md). Flow edits are gated on a *_FLOW mode. Pressure
    # edits are refused only in the clear case: the inlet's column is
    # flow-controlled and the template's pressure is a constant (a derived
    # value). Old .M methods exist where the column mode flag is stale but a
    # *ramped* inlet pressure program is clearly the live setpoint, so a ramped
    # pressure stays editable. Programs the method switches off (State not ON)
    # cannot be edited at all.

    @property
    def n_columns(self) -> int:
        return len(_column_spans(self._xml, self._context))

    @property
    def n_inlets(self) -> int:
        return len(_inlet_spans(self._xml, self._context))

    def column_mode(self, n: int) -> str:
        """The n-th column's control mode (e.g. ``CONSTANT_FLOW``, ``RAMPED_PRESSURE``)."""
        _, mode = _column_flow_span(self._xml, n, self._context)
        return mode

    def column_flow(self, n: int) -> RampedProgram:
        """The n-th column's flow program (a derived value in ``*_PRESSURE`` modes)."""
        (start, end), _ = _column_flow_span(self._xml, n, self._context)
        return _parse_ramped(self._xml[start:end], self._context)

    def set_column_flow(self, n: int, program: RampedProgram) -> None:
        (start, end), mode = _column_flow_span(self._xml, n, self._context)
        if mode not in FLOW_MODES:
            raise MethodError(
                f"{self._context}: column {n} is in mode {mode} — its flow is a derived "
                "value; edit the connected inlet's pressure program instead"
            )
        if mode == "CONSTANT_FLOW" and program.ramps:
            raise MethodError(
                f"{self._context}: column {n} is in CONSTANT_FLOW mode; the program "
                "cannot have ramps"
            )
        _require_on(self._xml[start:end], f"column {n} flow", self._context)
        self._xml = _replace_ramped(self._xml, start, end, program, self._context)
        self._edited_programs.add(("flow", n))

    def inlet_pressure(self, n: int) -> RampedProgram:
        """The n-th inlet's pressure program in bar, ramps in bar/min (derived
        when its column is flow-controlled)."""
        start, end = _inlet_pressure_span(self._xml, n, self._context)
        return _parse_ramped(self._xml[start:end], self._context, PRESSURE_XML_PER_BAR)

    def set_inlet_pressure(self, n: int, program: RampedProgram) -> None:
        """Set the n-th inlet's pressure program, in bar and bar/min.

        Refused when the pressure is switched off, or when it is a value the GC
        derives: the inlet's configured column is flow-controlled and the
        template's pressure is a constant (see the section comment above).
        """
        start, end = _inlet_pressure_span(self._xml, n, self._context)
        _require_on(self._xml[start:end], f"inlet {n} pressure", self._context)
        k = self._configured_column(n)
        t_start, t_end = _inlet_pressure_span(self._store.xml, n, self._context)
        template_constant = self._store.xml[t_start:t_end].endswith("/>")
        mode = self.column_mode(k) if k is not None else None
        if template_constant and mode in FLOW_MODES:
            raise MethodError(
                f"{self._context}: inlet {n}'s column (column {k}) is in mode {mode}, so the "
                f"inlet pressure is a value the GC derives from the column flow; edit "
                f"column {k}'s flow instead"
            )
        self._xml = _replace_ramped(
            self._xml, start, end, program, self._context, PRESSURE_XML_PER_BAR
        )
        self._edited_programs.add(("pressure", n))

    # -- AUX pressures -----------------------------------------------------------
    #
    # Each <AuxPressure> under <GC> is one AUX EPC channel; the ones the GC
    # has hold a <Pressure> program (bar x 1e6 in the XML, like the inlets').
    # On Bran, AUX 3 drives the molsieve while V3 is ON. Which AUX may be
    # edited, and in what range, is the limits' aux_pressure_range.

    @property
    def aux_numbers(self) -> list[int]:
        """The AUX channels (1-based) that hold a pressure program."""
        return [
            n
            for n, (lo, hi) in enumerate(_aux_spans(self._xml, self._context), 1)
            if "<Pressure" in self._xml[lo:hi]
        ]

    def aux_pressure(self, n: int) -> RampedProgram:
        """AUX n's pressure program in bar, ramps in bar/min."""
        start, end = _aux_pressure_span(self._xml, n, self._context)
        return _parse_ramped(self._xml[start:end], self._context, PRESSURE_XML_PER_BAR)

    def set_aux_pressure(self, n: int, program: RampedProgram) -> None:
        """Set AUX n's pressure program, in bar and bar/min. Refused when it is
        switched off; ramps only where the template has a ramped program."""
        start, end = _aux_pressure_span(self._xml, n, self._context)
        _require_on(self._xml[start:end], f"AUX {n} pressure", self._context)
        self._xml = _replace_ramped(
            self._xml, start, end, program, self._context, PRESSURE_XML_PER_BAR
        )
        self._edited_aux.add(n)

    # -- split ratio ------------------------------------------------------------
    #
    # The GC asks a split-mode inlet for (split_ratio + 1) x column flow
    # (+ septum purge), so an inlet's usable split ratio depends on its
    # column's flow. save_as checks that total flow after every edit that can
    # change it (_total_flow_edited; flows.py; method_formats.md, "Split
    # ratio"). The stored TotalFlow is a derived value and stays as in the
    # template.

    def split_ratio(self, n: int) -> Optional[float]:
        """The n-th inlet's split ratio, or None if the inlet is not in split mode."""
        start, end = _inlet_operation_span(self._xml, n, self._context)
        tag = self._xml[start:end]
        if _get_text(tag, "Mode", self._context) != "SPLIT":
            return None
        return _get_attr(tag, "SplitRatio", self._context)

    def set_split_ratio(self, n: int, value: float) -> None:
        """Set the n-th inlet's split ratio (split vent flow / column flow)."""
        start, end = _inlet_operation_span(self._xml, n, self._context)
        tag = self._xml[start:end]
        mode = _get_text(tag, "Mode", self._context)
        if mode != "SPLIT":
            raise MethodError(
                f"{self._context}: inlet {n} is in {mode} mode; only a split-mode inlet "
                "has a split ratio"
            )
        tag = _set_attr(tag, "SplitRatio", value, self._context)
        self._xml = self._xml[:start] + tag + self._xml[end:]
        self._edited_splits.add(n)

    def _columns_on(self, n: int) -> list[int]:
        """The columns (1-based) the hardware configuration connects to inlet n."""
        variable = _variable_section(self._xml, self._context)
        columns = _CONFIG_COLUMN_RE.findall(variable)
        connection = _INLET_CONNECTION.get(n)
        return [k for k, tag in enumerate(columns, 1) if f'InletConnection="{connection}"' in tag]

    def _configured_column(self, n: int) -> Optional[int]:
        """The column on inlet n, or None unless there is exactly one."""
        on_inlet = self._columns_on(n)
        return on_inlet[0] if len(on_inlet) == 1 else None

    def _total_flow_edited(self) -> list[int]:
        """The inlets whose total flow this method's edits can have changed: the
        split ratio, the pressure or the column flow was edited, or the oven,
        when the column is pressure-controlled (its flow falls as it warms)."""
        oven_edited = self.oven_program != self._original_program
        inlets = set(self._edited_splits)
        for n in range(1, self.n_inlets + 1):
            columns = self._columns_on(n)
            if ("pressure", n) in self._edited_programs:
                inlets.add(n)
            elif any(("flow", k) in self._edited_programs for k in columns):
                inlets.add(n)
            elif oven_edited and any(self.column_mode(k) not in FLOW_MODES for k in columns):
                inlets.add(n)
        return sorted(inlets)

    def _column_flow_range(self, n: int) -> tuple[float, float]:
        """Highest and lowest flow of inlet n's configured column over the
        method, in mL/min, as the GC computes it.

        Flow-controlled column: its flow program. Pressure-controlled: the
        flow at the highest pressure in the coldest oven, and at the lowest
        pressure in the hottest oven (conservative corners, flows.py).

        :raises LimitViolation: when the flow cannot be computed.
        """
        k = self._configured_column(n)
        if k is None:
            raise LimitViolation(
                [f"inlet {n}: expected one configured column on it; cannot check its total flow"]
            )
        variable = _variable_section(self._xml, self._context)
        columns = _CONFIG_COLUMN_RE.findall(variable)
        if self.column_mode(k) in FLOW_MODES:
            flows = _program_values(self.column_flow(k))
            return max(flows), min(flows)
        gases = _CONFIG_INLET_RE.findall(variable)
        gas = _get_text(gases[n - 1], "Gas", self._context) if n <= len(gases) else "?"
        if gas not in VISCOSITY:
            raise LimitViolation(
                [f"inlet {n}: no viscosity data for carrier gas {gas!r}; cannot check its total "
                 "flow. Add the gas to VISCOSITY in gc_automation/methods/flows.py, checked "
                 "against a flow the GC computed"]
            )
        # The GC uses the calculated dimensions (equal to the nominal ones
        # until the column is calibrated).
        length = _get_attr(columns[k - 1], "CalculatedLength", self._context)
        diameter = _get_attr(columns[k - 1], "CalculatedDiameter", self._context)
        pressures = _program_values(self.inlet_pressure(n))
        oven = self.oven_program
        temps = [oven.initial_temp] + [r.final_temp for r in oven.ramps]
        return (
            column_flow(gas, length, diameter, max(pressures), min(temps)),
            column_flow(gas, length, diameter, min(pressures), max(temps)),
        )

    def _validate_split(self, n: int, limits: MethodLimits) -> None:
        split_ratio = self.split_ratio(n)
        if split_ratio is None:
            return  # another edit on an inlet that does not split
        if n in self._edited_splits:
            validate_split_ratio(n, split_ratio, limits)
        elif inlet_total_flow_max(n, limits) is None:
            return  # another edit on an inlet whose limits are unknown
        setpoints = _inlet_setpoints_tag(self._xml, n, self._context)
        purge_on = _get_text(setpoints, "SeptumPurgeState", self._context) == "ON"
        purge = _get_attr(setpoints, "SeptumPurgeFlow", self._context) if purge_on else 0.0
        flow_max, flow_min = self._column_flow_range(n)
        validate_inlet_total_flow(n, split_ratio, purge, flow_max, flow_min, limits)

    # -- inlet temperature -------------------------------------------------------
    #
    # A split/splitless inlet holds one constant temperature (a self-closing
    # <Temperature> under the inlet's <Setpoints>). Programmed inlet
    # temperatures (ramps) are out of scope.

    def inlet_temperature(self, n: int) -> float:
        """The n-th inlet's temperature in degC."""
        start, end = _inlet_temperature_span(self._xml, n, self._context)
        return _get_attr(self._xml[start:end], "InitialValue", self._context)

    def set_inlet_temperature(self, n: int, value: float) -> None:
        """Set the n-th inlet's temperature (degC). Refused for an inlet whose
        heater is off or whose temperature is programmed."""
        start, end = _inlet_temperature_span(self._xml, n, self._context)
        element = self._xml[start:end]
        _require_on(element, f"inlet {n} temperature", self._context)
        if not element.endswith("/>"):
            raise MethodError(
                f"{self._context}: inlet {n} has a programmed temperature; only a constant "
                "inlet temperature can be edited"
            )
        element = _set_attr(element, "InitialValue", value, self._context)
        self._xml = self._xml[:start] + element + self._xml[end:]
        self._edited_inlet_temps.add(n)

    # -- run-time valve events ------------------------------------------------

    @property
    def n_valves(self) -> int:
        """How many ``<Valve>`` elements the method's GC section has."""
        lo, hi = _gc_span(self._xml, self._context)
        return len(_sibling_spans(self._xml, lo, hi, _VALVE_RE, "Valve", self._context))

    def valve_initial_state(self, n: int) -> str:
        """The n-th valve's ``InitialState`` (``ON``, ``OFF`` or ``UNKNOWN``):
        its position when the run starts, before any run-time event."""
        lo, hi = _gc_span(self._xml, self._context)
        spans = _sibling_spans(self._xml, lo, hi, _VALVE_RE, "Valve", self._context)
        start, end = _nth(spans, n, "valve", self._context)
        element = self._xml[start:end]
        return _get_text(element[: element.index(">") + 1], "InitialState", self._context)

    @property
    def valve_events(self) -> list[ValveEvent]:
        """All RTE_VALVE run-time events, in document order."""
        return _parse_valve_events(self._xml, self._context)

    def set_valve_events(self, events: list[ValveEvent]) -> None:
        """Replace the run-time valve table with ``events``, in time order.

        Events can be moved, switched on/off (``value`` 0 or 1), added and
        removed, but only on valves the source template already switches:
        which valves are plumbed for run-time switching is the template's
        decision (so a template without valve events cannot gain any). With
        the template's event count each line is edited in place; otherwise
        the lines are rewritten, modelled on the first one.
        """
        template = _parse_valve_events(self._store.xml, self._context)
        template_valves = sorted({e.position for e in template})
        for i, event in enumerate(events):
            if event.value not in (0, 1):
                raise MethodError(
                    f"{self._context}: valve_events[{i}].value must be 0 or 1, got {event.value}"
                )
            if event.position not in template_valves:
                raise MethodError(
                    f"{self._context}: valve_events[{i}].position={event.position}: the template "
                    f"only switches valve(s) {template_valves}"
                )
            if i > 0 and event.time < events[i - 1].time:
                raise MethodError(
                    f"{self._context}: valve_events[{i}].time={event.time} is before the "
                    f"previous event's {events[i - 1].time}: events must be in time order"
                )
        spans = _valve_event_spans(self._xml, self._context)
        if len(events) == len(spans):
            xml = self._xml
            for (start, end), event in reversed(list(zip(spans, events))):
                tag = _fill_valve_event(xml[start:end], event, self._context)
                xml = xml[:start] + tag + xml[end:]
            self._xml = xml
        else:
            self._xml = _rewrite_valve_events(self._xml, events, self._context)
        self._valve_events_edited = True

    # -- gas-sampling valve (GSV) LOAD/INJECT cycle ---------------------------

    @property
    def gas_sampling_valve(self) -> GasSamplingValve:
        """The gas-sampling valve's LOAD/INJECT cycle timing."""
        start, end = _gas_sampling_valve_span(self._xml, self._context)
        tag = self._xml[start:end]
        return GasSamplingValve(
            load_time=_get_attr(tag, "LoadTime", self._context),
            inject_time=_get_attr(tag, "InjectTime", self._context),
        )

    def set_gas_sampling_valve(self, load_time: float, inject_time: float) -> None:
        """Change the GSV's LOAD/INJECT cycle timing.

        The data ends with the oven program, even when ``load_time +
        inject_time`` is longer, but the GC is not ready for the next run
        until this cycle has ended too (on Bran, run_length_test, 2026-11-26).

        Refused when the method injects with something else (``INJECTOR.MTH``
        names e.g. the liquid autosampler): the valve does not inject then, so
        the edit would change nothing the run depends on.
        """
        source = self.injection_source
        if source is not None and source != GSV_INJECTION_SOURCE:
            raise MethodError(
                f"{self._context}: the method injects with {source!r}, not the gas-sampling "
                "valve; its LOAD/INJECT timing cannot be edited"
            )
        start, end = _gas_sampling_valve_span(self._xml, self._context)
        tag = _set_attr(self._xml[start:end], "LoadTime", load_time, self._context)
        tag = _set_attr(tag, "InjectTime", inject_time, self._context)
        self._xml = self._xml[:start] + tag + self._xml[end:]
        self._gsv_edited = True

    # -- autosampler injection volume -----------------------------------------

    @property
    def injection_volume(self) -> Optional[float]:
        """The autosampler's injection volume in µL (the front injector's first
        ``<Sample>`` line), or None when the method does not inject with the
        autosampler (``injection_source`` is not ``"GC Injector"``)."""
        if self.injection_source != LIQUID_INJECTION_SOURCE:
            return None
        start, end = _sample_spans(self._xml, self._context)[0]
        percent = _get_attr(self._xml[start:end], "Volume", self._context)
        return percent * _syringe_volume(self._xml, self._context) / 100

    def set_injection_volume(self, volume_ul: float) -> None:
        """Set the autosampler's injection volume (µL): the front injector's
        first ``<Sample>`` line, the one ChemStation changes.

        Refused when the method does not inject with the autosampler, when
        the front injector is not in NORMAL mode (a sandwich injection uses
        the lines differently), and for a volume that is not a whole percent
        of the syringe (0.1 µL with a 10 µL syringe): the method stores whole
        percents.
        """
        source = self.injection_source
        if source != LIQUID_INJECTION_SOURCE:
            raise MethodError(
                f"{self._context}: the method injects with {source!r}, not the autosampler; "
                "its injection volume cannot be edited"
            )
        start, end = _front_injector_span(self._xml, self._context)
        head = self._xml[start : self._xml.index(">", start) + 1]
        mode = _get_text(head, "injmode", self._context)
        if mode != "NORMAL":
            raise MethodError(
                f"{self._context}: the front injector is in {mode} mode; the injection volume "
                "can only be edited in NORMAL mode"
            )
        syringe = _syringe_volume(self._xml, self._context)
        percent = volume_ul / syringe * 100
        if abs(percent - round(percent)) > _SAME_VALUE:
            raise MethodError(
                f"{self._context}: injection_volume={volume_ul} µL is not a whole percent of the "
                f"{_fmt(syringe)} µL syringe (steps of {_fmt(syringe / 100)} µL)"
            )
        s_start, s_end = _sample_spans(self._xml, self._context)[0]
        tag = _set_attr(self._xml[s_start:s_end], "Volume", round(percent), self._context)
        self._xml = self._xml[:s_start] + tag + self._xml[s_end:]
        self._injection_volume_edited = True

    def save_as(self, dst: Union[str, Path], limits: MethodLimits) -> None:
        """Write the method to ``dst`` (same format as the source).

        Validates the oven program against ``limits`` before any I/O, refuses
        an existing ``dst`` (create-only), and leaves no partial ``dst`` behind
        on failure. The source is never mutated. With a molsieve rule in the
        limits, the whole method is checked against it, edited or not: an oven
        edit alone changes the bound for the template's window (ADR-0014).

        :raises LimitViolation: if the program is outside the hard limits.
        :raises MethodError: on format/structure problems or an existing dst.
        """
        program = self.oven_program
        validate_oven(program, limits)
        for kind, n in sorted(self._edited_programs):
            edited = self.column_flow(n) if kind == "flow" else self.inlet_pressure(n)
            validate_program(edited, kind, limits)
        for n in self._total_flow_edited():
            self._validate_split(n, limits)
        for n in sorted(self._edited_inlet_temps):
            validate_inlet_temperature(n, self.inlet_temperature(n), limits)
        for n in sorted(self._edited_aux):
            validate_aux_pressure(n, self.aux_pressure(n), limits)
        if self._valve_events_edited:
            validate_valve_events(self.valve_events, limits, runtime=program.runtime_minutes())
        if self._gsv_edited:
            validate_gas_sampling_valve(self.gas_sampling_valve, limits)
        if self._injection_volume_edited:
            validate_injection_volume(self.injection_volume, limits)
        if limits.molsieve is not None:
            rule = limits.molsieve
            validate_molsieve_window(
                rule,
                self.valve_initial_state(rule.valve),
                self.valve_events,
                program,
                self.inlet_pressure(rule.inlet),
                self.split_ratio(rule.inlet),
                self.gas_sampling_valve,
            )
        dst_path = Path(dst)
        if dst_path.suffix.lower() != self._store.suffix.lower():
            raise MethodError(
                f"{dst_path}: destination must keep the source format ({self._store.suffix})"
            )
        if dst_path.exists():
            raise MethodError(f"{dst_path}: destination already exists (methods are create-only)")
        new_runtime = program.runtime_minutes() * 60
        # The instrument's own stored runtime can differ from our formula in
        # the last float ulp, so only rewrite it when the program actually
        # changes it — an unchanged method must round-trip byte-identically.
        original_runtime = self._original_program.runtime_minutes() * 60
        runtime_s = new_runtime if new_runtime != original_runtime else None
        self._store.save(dst_path, self._xml, runtime_s)


def read_oven_program(method_path: Union[str, Path]) -> OvenProgram:
    """Read the oven program from an ``.amx`` file or ``.M`` directory."""
    return GCMethod.load(method_path).oven_program


def write_method(
    src: Union[str, Path],
    dst: Union[str, Path],
    program: OvenProgram,
    limits: MethodLimits,
) -> None:
    """Create ``dst`` from ``src`` with ``program`` as its oven program."""
    method = GCMethod.load(src)
    method.set_oven_program(program)
    method.save_as(dst, limits)
