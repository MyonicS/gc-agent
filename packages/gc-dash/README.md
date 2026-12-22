# gc-dash

The operator's dashboard in the terminal: one setup at a time, its kill
switch, its MFCs (setpoint and readback), the journal of its current
campaign and its last chromatogram. Read-only: no key changes anything on a
setup.

## Use it

On the lab PC, from the repo:

    uv run gc-dash

From the PC, one entry in its `~/.ssh/config` opens it in one step
(`ssh lab-tui`); quitting it closes the connection:

    Host lab-tui
        HostName <lab-pc>
        RequestTTY yes
        RemoteCommand cd ~/gc-agent && uv run gc-dash

Colours: only the terminal's own 16 (Textual's `ansi-dark` theme), so the
dashboard wears the terminal's theme (an Omarchy theme, say) and needs no
24-bit colour. Textual's fixed themes were tried and dropped: over SSH they
fell back to 16 colours and clashed with the terminal's palette.

Keys: `1`-`9` (or the tabs) choose the setup, `c` hides or shows the
chromatogram, `q` quits. The setups are the lab folder's
(`/srv/gc-agent/setups/`, or `$GC_AGENT_LAB`). A setup's own Tiled has no
host port, so on the host the chromatogram panel reaches only an external
Tiled.

## What it reads

| Panel | From | Every |
|---|---|---|
| Kill switch | `<state>/KILL` (from the setup's name alone) | 1 s |
| MFCs | the OPC gateway: two `OpcSignalRO` per MFC, from its device file's tags | 2 s, the setup shown only |
| Journal | `<state>/journal/<campaign>.jsonl`, the setup's active campaign (set on the page) | 2 s |
| Last chromatogram | Tiled with the setup's `agent-ro` key: the setup's newest run, its last injection | 30 s |

A source that does not answer is shown as such (the kill switch as
"unknown", never as "off"); the dashboard keeps going. The chromatogram's
time is the GC's own clock, as stored.

## Code

- `state.py`: the setups, the kill switch, the campaign, the journal.
- `mfcs.py`: the read-only MFC reader. All OPC reads run on one thread (a
  Pyro5 connection belongs to its thread), with a 5 s timeout.
- `chromatogram.py`: the last chromatogram (through `gc_ophyd.reading`).
- `app.py`: the Textual app: layout and timers.

Tests: `uv run pytest` from this directory.
