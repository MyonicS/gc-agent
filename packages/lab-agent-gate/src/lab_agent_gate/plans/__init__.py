"""The plans the agent can choose: one module each, found here by the registry.

Every module in this package (but ``base`` and ``_``-prefixed ones) defines
exactly one ``Plan`` subclass; anything else is an error at import, so a
half-written plan cannot be silently missing. A setup offers the plans its
manifest lists (``setups/<setup>/setup.yaml``).

The run config the agent writes is the plan's ``Config``: ``campaign``,
``label`` and the plan's own keys, one strict model. ``plan describe`` shows
its JSON schema.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from functools import cache

from .base import Plan, PlanConfig, RunContext

__all__ = ["Plan", "PlanConfig", "RunContext", "registry", "plan_class", "config_model"]


class RegistryError(Exception):
    pass


# `lab-agent-gate plan <...>` subcommands that are not plans.
RESERVED_NAMES = {"list", "describe", "status", "stop", "wait"}


@cache
def registry() -> dict[str, type[Plan]]:
    """``{plan name: Plan subclass}``, from the modules of this package."""
    plans: dict[str, type[Plan]] = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name == "base" or info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        found = [obj for obj in vars(module).values()
                 if inspect.isclass(obj) and issubclass(obj, Plan) and obj is not Plan
                 and obj.__module__ == module.__name__]
        if len(found) != 1:
            raise RegistryError(f"{module.__name__} must define exactly one Plan subclass, "
                                f"found {[c.__name__ for c in found]}")
        cls = found[0]
        if cls.name in RESERVED_NAMES:
            raise RegistryError(f"{cls.name!r} is a `plan` subcommand, not a plan name")
        if cls.name in plans:
            raise RegistryError(f"two plans are named {cls.name!r}")
        plans[cls.name] = cls
    return plans


def plan_class(name: str) -> type[Plan]:
    from ..instrument.plan_configs import PlanError

    try:
        return registry()[name]
    except KeyError:
        raise PlanError("no_such_plan", f"plans: {sorted(registry())}") from None


def config_model(name: str, gcfg) -> type[PlanConfig]:
    """The model a run config of plan ``name`` must match; refused if this
    gateway's setup does not offer the plan."""
    from ..instrument.plan_configs import PlanError

    if gcfg.setup is None:
        raise PlanError("not_configured", "this gateway serves no setup; start it with "
                                          "`gc-agent serve <setup>`")
    cls = plan_class(name)
    if name not in gcfg.setup.plans:
        raise PlanError("no_such_plan", f"{gcfg.setup.name} offers {list(gcfg.setup.plans)}")
    return cls.Config
