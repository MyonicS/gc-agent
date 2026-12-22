"""GC chromatograms -> Tiled (two-door split, reference passing).

See AGENTS.md and ADR-0002 + ADR-0004 for the design.

- ``parsing``    -- ChromStream HDF5 wire format -> per-channel arrays +
                    split metadata
- ``store``      -- door 2, two layouts (ADR-0004): StackedChromatogramStore
                    (fixed-method campaigns) | PerInjectionChromatogramStore
                    (method-optimization campaigns)
- ``reading``    -- THE read path for raw traces: get_trace / get_window,
                    dispatching on the campaign's layout tag
- ``gc_client``  -- swappable transport: HTTPGCClient (real GC server) or
                    ReplayGCClient (instant, for testing)
- ``gc_device``  -- GCDetector: trigger -> run -> parse HDF5 -> raw traces to
                    Tiled; read() -> scalars + data_ref (door 1); set_method()
                    selects the GC method per cycle
- ``method_factory`` -- named method parameters -> ChemStation method:
                    MethodSpace.create_method -> POST /methods (+ read-back verify)
"""

from .parsing import ChannelData, load_experiment_hdf5
from .store import (
    ChromatogramStore,
    PerInjectionChromatogramStore,
    StackedChromatogramStore,
)
from .reading import get_layout, get_trace, get_trace_metadata, get_window
from .gc_client import (
    HTTPGCClient,
    MethodCreateRejected,
    MethodExists,
    ReplayGCClient,
)
from .gc_device import GCDetector, MethodNotFoundError
from .method_factory import (
    InletPressureInitial,
    MethodParameter,
    MethodSpace,
    MethodVerifyError,
    OvenIsothermalTemp,
    OvenRampFinalTemp,
    OvenRampRate,
    OvenStartTemp,
    ValveEventTime,
)

__all__ = [
    "ChannelData",
    "load_experiment_hdf5",
    "ChromatogramStore",
    "StackedChromatogramStore",
    "PerInjectionChromatogramStore",
    "get_layout",
    "get_trace",
    "get_trace_metadata",
    "get_window",
    "HTTPGCClient",
    "ReplayGCClient",
    "MethodExists",
    "MethodCreateRejected",
    "GCDetector",
    "MethodNotFoundError",
    # method space
    "MethodSpace",
    "MethodParameter",
    "OvenIsothermalTemp",
    "OvenStartTemp",
    "OvenRampRate",
    "OvenRampFinalTemp",
    "InletPressureInitial",
    "ValveEventTime",
    "MethodVerifyError",
]
