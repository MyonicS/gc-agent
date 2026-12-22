"""The registry test: what every plan must have (docs/agent/gateway.md, "Plans and the runner").

It runs for every plan in ``lab_agent_gate/plans/``, so a new plan is covered
here without a test of its own; one only needs its own test for logic of its
own. Plus the registry's refusals.
"""

from __future__ import annotations

import json

import pytest

from lab_agent_gate import plans
from lab_agent_gate.instrument.plan_configs import load_config, plain_name
from lab_agent_gate.instrument.runner import run_plan
from lab_agent_gate.plans import config_model, registry

PLANS = sorted(registry())


def test_the_registry_has_the_injections_plan():
    assert PLANS == ["injections"]


@pytest.mark.parametrize("name", PLANS)
def test_a_plan_says_what_it_is(name):
    plan = registry()[name]
    assert plan.name == name
    assert plan.__doc__ and plan.__doc__.strip().splitlines()[0].endswith(".")
    assert plan.examples


def _load(svc, tmp_path, name, example):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(example))
    return load_config(path, config_model(name, svc.cfg))


@pytest.mark.parametrize("name", PLANS)
def test_its_examples_validate_on_every_setup(tmp_path, svc, gc_svc, name):
    for example in registry()[name].examples:
        assert _load(svc, tmp_path, name, example).campaign
        assert _load(gc_svc, tmp_path, name, example).campaign


@pytest.mark.parametrize("name", PLANS)
def test_its_schema_exports(svc, name):
    schema = config_model(name, svc.cfg).model_json_schema()
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("name", PLANS)
def test_it_names_its_methods_and_vials(tmp_path, gc_svc, name):
    plan = registry()[name]()
    for example in plan.examples:
        cfg = _load(gc_svc, tmp_path, name, example)
        assert plan.methods(cfg) and all(plain_name(m) for m in plan.methods(cfg))
        assert all(v is None or v >= 1 for v in plan.vials(cfg))


@pytest.mark.parametrize("name", PLANS)
def test_it_runs_to_the_end_on_the_simulated_rig(tmp_path, svc, rig_factory, runners_up, name):
    example = registry()[name].examples[-1]
    result = run_plan(name, _load(svc, tmp_path, name, example), svc, rig_factory=rig_factory)
    assert result["n_injections"] >= 1 and result["uid"]


# ---- a new plan is a short module of plain Bluesky (README, "Adding a plan") -------


def test_the_readmes_example_plan_runs(tmp_path, svc, rig_factory, runners_up, monkeypatch):
    from dataclasses import replace

    import bluesky.plan_stubs as bps
    from pydantic import Field

    from lab_agent_gate.instrument.plan_configs import PlanError
    from lab_agent_gate.plans import Plan, PlanConfig

    class FlowSeries(Plan):
        """One injection per N2 flow, after a settle."""

        name = "flow-series"

        class Config(PlanConfig):
            method: str
            flows: list[float] = Field(min_length=1)
            settle_s: float = Field(ge=0)

        examples = [{"campaign": "C1", "method": "M_A", "flows": [10, 20], "settle_s": 0}]

        def methods(self, cfg): return [cfg.method]
        def vials(self, cfg): return [None]

        def check_rig(self, rig, cfg):
            for flow in cfg.flows:
                rig.devices["N2_mfc"].check_value(flow)

        def run(self, ctx, cfg):
            uid = yield from ctx.open_run({"plan_name": self.name})
            for flow in cfg.flows:
                yield from bps.mv(ctx.rig.devices["N2_mfc"], flow)
                yield from bps.sleep(cfg.settle_s)
                yield from ctx.inject(cfg.method)
            yield from ctx.close_run()
            return uid

    real = registry()
    monkeypatch.setattr(plans, "registry", lambda: {**real, "flow-series": FlowSeries})
    svc.cfg = replace(svc.cfg, setup=replace(svc.cfg.setup, plans=("flow-series",)))
    example = FlowSeries.examples[0]
    result = run_plan("flow-series", _load(svc, tmp_path, "flow-series", example), svc,
                      rig_factory=rig_factory)
    assert result["n_injections"] == 2
    assert rig_factory.made["rig"].devices["N2_mfc"].setpoints == [10, 20, 0]   # safe at the end
    events = [e["event"] for e in svc.audit.tail(20)]
    assert events.count("guard.allowed") == 3            # the run + one check per injection
    with pytest.raises(PlanError) as e:                  # a flow outside the device's limits
        run_plan("flow-series", _load(svc, tmp_path, "flow-series", example | {"flows": [500]}),
                 svc, rig_factory=rig_factory)
    assert e.value.code == "limit" and "N2_mfc: 500.0 outside [0, 200]" in e.value.detail


# ---- the registry's refusals ----------------------------------------------------


@pytest.fixture
def plan_package(tmp_path, monkeypatch):
    """The plans package reading its modules from an empty directory."""
    monkeypatch.setattr(plans, "__path__", [str(tmp_path)])
    registry.cache_clear()
    yield tmp_path
    registry.cache_clear()


PLAN_SOURCE = '''
from lab_agent_gate.plans.base import Plan

class {cls}(Plan):
    """{name}."""
    name = "{name}"
'''


def test_a_module_without_a_plan_is_an_error(plan_package):
    (plan_package / "half_written.py").write_text("x = 1\n")
    with pytest.raises(plans.RegistryError, match="exactly one Plan subclass"):
        registry()


def test_a_module_with_two_plans_is_an_error(plan_package):
    (plan_package / "two.py").write_text(PLAN_SOURCE.format(cls="A", name="a")
                                         + PLAN_SOURCE.format(cls="B", name="b"))
    with pytest.raises(plans.RegistryError, match="exactly one Plan subclass"):
        registry()


def test_two_plans_with_one_name_are_an_error(plan_package):
    (plan_package / "first.py").write_text(PLAN_SOURCE.format(cls="A", name="same"))
    (plan_package / "second.py").write_text(PLAN_SOURCE.format(cls="B", name="same"))
    with pytest.raises(plans.RegistryError, match="two plans are named 'same'"):
        registry()


def test_a_plan_cannot_be_named_like_a_plan_subcommand(plan_package):
    (plan_package / "lister.py").write_text(PLAN_SOURCE.format(cls="A", name="list"))
    with pytest.raises(plans.RegistryError, match="'list' is a `plan` subcommand"):
        registry()
