# Windows (WSL)

GC-agent runs on Linux, but you don't need a Linux PC to try it: on
Windows 10 or 11, the **Windows Subsystem for Linux (WSL 2)** runs a real
Linux next to Windows, and the [quickstart](quickstart.md) works inside it
as written. This page is what to do first, and what is different.

!!! warning "Not tried yet"
    This page is written from WSL's and Docker's documentation. GC-agent has
    not been run in WSL yet; tell us what differed.

!!! info "For trying it, not for an instrument"
    WSL is a good way to try GC-agent on the simulator. For a real GC, use a
    Linux PC that stays on: [Install on the lab PC](../lab/install.md).

## 1. Install WSL and a Linux distribution

In a PowerShell window **as administrator**:

```powershell
wsl --install -d Ubuntu-24.04
```

Restart Windows if it asks. Ubuntu then opens a terminal and asks for a
user name and password: that account is the one you work as. It is the
first account of the distribution, so it has **uid 1000**, which GC-agent
needs.

Check that it is WSL 2, not WSL 1 (in PowerShell):

```powershell
wsl -l -v          # VERSION must be 2; if not: wsl --set-version Ubuntu-24.04 2
```

## 2. Turn on systemd

Docker Engine runs as a service, so the distribution needs systemd. New
Ubuntu installs have it on already. Check in the Ubuntu terminal:

```bash
cat /etc/wsl.conf
```

It should contain:

```ini
[boot]
systemd=true
```

If it doesn't, add those two lines (`sudo nano /etc/wsl.conf`), then in
PowerShell `wsl --shutdown` and open Ubuntu again.

## 3. Install Docker Engine inside Ubuntu

Install Docker Engine **inside the Linux distribution**, with Docker's own
packages, exactly as on a Linux PC:
[docs.docker.com/engine/install/ubuntu](https://docs.docker.com/engine/install/ubuntu/).
Then check:

```bash
sudo docker version            # Engine 28.0 or later
sudo docker compose version
```

??? note "Docker Desktop instead?"
    Docker Desktop for Windows, with its WSL integration turned on for your
    distribution, also gives you a `docker` command inside Ubuntu. It is
    untested with GC-agent: GC-agent binds folders and Unix sockets from the
    lab folder into its containers and gives the agent's network a gateway
    mode (`isolated`) that needs Engine 28.0. Docker Engine inside the
    distribution behaves exactly like on a Linux PC, so start with that.

## 4. Follow the quickstart

In the Ubuntu terminal, follow [the quickstart](quickstart.md) from
"What you need" on. Two things to keep in mind:

- **Keep everything in the Linux file system.** Clone into your Linux home
  (`~/gc-agent`), and keep the lab folder at `/srv/gc-agent`. Not under
  `/mnt/c/...`: Windows' drives are slow from WSL, and they don't keep
  Linux file owners and permissions, which GC-agent checks on its secrets.
- **Use `gc-agent init --local-page`**, as the quickstart does.

## 5. Open the page in Windows

WSL 2 forwards a port that listens on `localhost` inside Linux to
`localhost` in Windows. So once `gc-agent up sim-gc` says
`open http://localhost:8420`, open
[http://localhost:8420](http://localhost:8420) in your usual Windows
browser.

If the browser can't connect, check that WSL's localhost forwarding is on:
in `%UserProfile%\.wslconfig` on the Windows side, `localhostForwarding`
must not be `false` (it is on when the file or the line is missing). After
any change to `.wslconfig`, `wsl --shutdown` in PowerShell, then open
Ubuntu and `gc-agent up sim-gc` again.

## Stopping and starting

- Closing the Ubuntu terminal doesn't stop GC-agent: WSL keeps running
  while services run in it, for a while at least. Windows may stop the WSL
  virtual machine when it is idle, or at a restart.
- `wsl --shutdown` (PowerShell) stops everything. When you open Ubuntu
  again, systemd starts Docker, and Docker restarts GC-agent's services by
  itself (unless you stopped them with `gc-agent down`).
- WSL gives Linux at most half of the PC's memory by default. A simulated
  campaign needs little; if builds run out of memory, raise `memory=` in
  `.wslconfig`.

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| `id -u` doesn't print `1000` | you made a second account in the distribution and work as it | work as the first account, or make a new distribution |
| `sudo docker version`: `Cannot connect to the Docker daemon` | systemd is off, so Docker didn't start | step 2, then `wsl --shutdown` |
| `doctor`: a secret `can be read by others` | the lab folder or the checkout is under `/mnt/c` | keep both in the Linux file system |
| Windows' browser can't reach `localhost:8420`, but `curl -sI http://localhost:8420` in Ubuntu answers | localhost forwarding is off | step 5 |
