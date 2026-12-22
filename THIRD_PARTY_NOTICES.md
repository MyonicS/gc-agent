# Third-party notices

GC-agent is MIT licensed (`LICENSE`). Parts of it are adapted from other
projects, listed here with their licences. Libraries GC-agent only depends
on (installed by uv or npm, not copied into this repository) keep their own
licences and are not listed.

## The ChemStation bridge macro (Cronin Group, via pychemstation)

**`packages/gc-automation/macros/gc_talk.mac` is not under the MIT
licence.** It is licensed under the **Creative Commons
Attribution-NonCommercial 4.0 International** licence (CC BY-NC 4.0,
https://creativecommons.org/licenses/by-nc/4.0/): it may be shared and
adapted for non-commercial purposes only, with attribution.

It is adapted from `AnalyticalLabware/devices/Agilent/hplctalk.mac` in
AnalyticalLabware by the Cronin Group, University of Glasgow
(https://github.com/croningp/analyticallabware), licensed under CC BY-NC
4.0 (`License.md` in that repository). It reached GC-agent through
pychemstation by the Hein Group (https://gitlab.com/heingroup/device-api/pychemstation,
`tests/hplc_talk.mac`), which added the numeric response to the reply.

Changes made here: the macros are renamed (`HPLCTalk_*` to `GCTalk_*`),
the command and reply folder is changed, and comments describing the
setup and the protocol are added. The protocol and the logic are
unchanged.

The rest of GC-agent, including the Python client that speaks this
protocol (`packages/gc-automation/src/gc_automation/backend.py`, written
for GC-agent), is under the MIT licence.

## Lucide (the logo)

The robot in GC-agent's logo (`docs/assets/logo.svg`,
`docs/assets/logo-white.svg`), also on the arrow in
`docs/assets/paper/fig3a-campaign.svg`, is the "bot" icon of Lucide,
https://lucide.dev, under the ISC License:

> ISC License
>
> Copyright (c) 2026 Lucide Icons and Contributors
>
> Permission to use, copy, modify, and/or distribute this software for any
> purpose with or without fee is hereby granted, provided that the above
> copyright notice and this permission notice appear in all copies.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
> WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
> MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
> ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
> WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
> ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
> OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

The speech bubble and the chromatogram beside it are GC-agent's own.
