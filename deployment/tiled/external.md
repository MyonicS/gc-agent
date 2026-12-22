# A setup on an external Tiled: what the Tiled's owner makes by hand

A setup can write its runs to a Tiled that isn't its own, such as the lab's
running server, beneath one node:

```yaml
# setups/<setup>/setup.yaml
tiled:
  external:
    url: https://tiled.example:8443     # the server's root, nothing more
    node: gc-agent/bran                 # where this setup's runs go
```

GC-agent never holds an admin login. Whoever runs that Tiled makes the node
and two keys, by hand, once; you put the keys in the lab folder. Checked
against Tiled 0.2.14's command line (`tiled admin --help`) and the routes
`make_keys.py` uses for a setup's own Tiled.

## 1. Two service principals and their keys (the Tiled's owner)

Logged in to the server as an admin (`tiled login --profile <the server>`):

```bash
tiled admin create-service-principal --role user          # prints the writer's uuid
tiled admin api-key create <writer uuid> --expires-in 31536000 --note bluesky-writer \
  --scopes read:metadata --scopes read:data --scopes create:node \
  --scopes write:metadata --scopes write:data

tiled admin create-service-principal --role user          # prints the reader's uuid
tiled admin api-key create <reader uuid> --expires-in 31536000 --note agent-ro \
  --scopes read:metadata --scopes read:data
```

These are the scopes of a setup's own keys (`make_keys.py`): the writer may
create and write but never delete; the reader only reads. A key expires
after a year (31536000 seconds: Tiled 0.2.14 refuses "1y"). Each command
prints a key once: pass it straight on, don't keep a copy.

Tiled 0.2.14's keys carry scopes, not a place. GC-agent keeps to the node
itself: the runner writes only beneath it, and the agent's read-only way in
(tiled-ro) forwards nothing outside it. If the server has an access policy,
its owner can narrow the keys to the node there as well.

## 2. The node

With the writer key (or the owner's own login), once:

```python
from tiled.client import from_uri
client = from_uri("https://tiled.example:8443", api_key="<writer key>")
client.create_container("gc-agent").create_container("bran")   # the node gc-agent/bran
```

## 3. The keys into the lab folder (you)

```bash
gc-agent secret set tiled/<setup>/writer     # paste the writer's key; nothing is echoed
gc-agent secret set tiled/<setup>/ro         # the reader's
```

or by hand, one line each (the key alone, or `TILED_API_KEY=<key>`), in
`secrets/tiled/<setup>/writer/key` and `secrets/tiled/<setup>/ro/key`, mode 0600.

## 4. Check, then start

```bash
git -C /srv/gc-agent commit -am "<setup> on the lab's Tiled"
gc-agent up <setup>
gc-agent doctor <setup>
```

`doctor`'s Tiled lines: the writer key writes beneath the node (it keeps one
empty container there, `_key_check`, for this check), and the read-only key
reads it from the setup's gateway. A setup on an external Tiled has no
`tiled` or `tiled-keys` service, and `gc-agent fresh-start` refuses it: a
blind campaign needs the setup's own Tiled.
