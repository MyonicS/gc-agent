# gc-ophyd (`gc_ophyd`)

The GC's data path in Bluesky: an ophyd detector that drives a GC through
its `gc-automation` server and stores each injection's raw traces in Tiled,
and the method factory that `method create` uses.

| Module | What |
|---|---|
| `gc_device.py` | `GCDetector`: `trigger()` starts one injection; the raw traces go to Tiled, scalars into the event |
| `gc_client.py` | `HTTPGCClient` (the real GC server) and `ReplayGCClient` (replays a `.D`, instant) |
| `store.py`, `reading.py` | the raw stores in Tiled, stacked or per injection (ADR-0002, ADR-0004), and the one way to read them back |
| `method_factory.py` | the mapping from flat named parameters to method edits, then `POST /methods` and the read-back check |
| `parsing.py` | ChromStream HDF5 parsing |
| `config.py` | builds a device from a YAML file (`setups/<setup>/devices/gc.yaml`) |

```bash
uv run pytest                    # from this directory; an in-process Tiled server, ~20 s
```

The working map and the rules for changing this package (ADR-0002/0004,
the suite stays green): [`AGENTS.md`](AGENTS.md).
