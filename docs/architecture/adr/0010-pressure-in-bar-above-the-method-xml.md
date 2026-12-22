# ADR-0010: Pressure in bar everywhere above the method XML

Accepted 2026-09-25.

## Decision

1. **The factor lives in one place.** Agilent's method XML stores pressure
   as bar × 10⁶. Only `gc_automation.methods.editor`, where the `<Pressure>`
   attributes are read and written, knows that (`PRESSURE_XML_PER_BAR`).
   Everything above it uses bar, and bar/min for pressure ramps:
   `GCMethod`, the limits check, the GC server's API, the read-backs, the
   records in Tiled, the gateway, the agent and every other client. No
   client converts.
2. **Clean numbers, unchanged bytes.** A written pressure is rounded to
   10⁻¹² bar (1.00009 bar × 10⁶ is `1000089.9999999999` in floating point).
   The editor rewrites an attribute only when its value changes by more than
   10⁻⁶ in the XML's unit. So a program read in bar and sent back leaves the
   untouched values byte-identical, including the GUI's own
   `Rate="100000.00000000002"`, which doesn't survive ÷10⁶ ×10⁶ exactly. The
   GUI byte-regression fixtures prove it.
3. **The unit is in the key's name.** An inlet's program reads back under
   `pressure_bar`. Code written for the XML's unit gets a `KeyError`, not a
   value 10⁶ off; a writer still sending bar × 10⁶ is refused by the limits.

## Why

- **One factor in one place** means nobody above the editor thinks about it.
  When every client converted with its own copy, one request could mix
  units: send `2450000`, get refused about "2.45 bar".
- **The two mistakes weren't equally safe.** Forgetting ×10⁶ on a write is
  safe: 2.5 becomes 2.5 × 10⁻⁶ bar, and the limits refuse it. Forgetting
  ÷10⁶ on a read is silent: an analysis gets pressures 10⁶ off. A key named
  for its unit turns the silent mistake into a loud one.
- **No scale factor a client could set.** A configurable scale let a nominal
  2.5 bar write 3.0 bar while 2.5 was recorded.

## Costs

- A breaking change of the GC server's API when it was made: the server and
  its clients had to be deployed together. Every mismatch failed loudly.
- About 17 % of the instrument's stored floats don't round-trip exactly
  through bar, so the "rewrite only what changed" rule is needed; plain
  rounding is the simplest way to keep it.

## Not chosen

- **Converting at the GC server's HTTP boundary only:** `GCMethod` and the
  limits would stay in bar × 10⁶, so library users and tests still think
  about it.
- **Keeping the key `pressure`, now in bar:** an old reader would silently
  get values 10⁶ too small.
- **A shared conversion helper for clients:** every client still has to
  remember to call it, and the dangerous mistake stays silent.
- **Exact conversion by shifting decimals**
  (`Decimal(repr(x)).scaleb(6)`): clean for typed values, but the
  instrument's own floats still need the "rewrite only what changed" rule,
  and plain rounding is easier to read.
