# Reference

Detail that does not belong in the README: ports, tuning, permissions, TLS, fleet
configuration, databases and the CLI. Start with the [README](../README.md) if you
are installing for the first time.

**Contents**

- [How setup works](#how-setup-works)
- [Fleet mode](#fleet-mode)
- [Tailscale](#tailscale)
- [TLS (HTTPS)](#tls-https)
- [Ports and firewall](#firewall)
- [Kernel tuning](#kernel-tuning)
- [Permissions and sudoers](#permissions)
- [Security and fail2ban](#security)
- [Databases and retention](#data-management)
- [Autostart](#autostart)
- [CLI](#cli-terminal-dashboard)
- [Reinstalling](#re-install-on-existing-machine)
- [Compatibility](#compatibility)

---

## How setup works

There are no install types (v1.4.87). Setup looks at the node first and goes on from there:

| On this machine | What setup does |
|---|---|
| A node is running | Installs the toolkit for it. |
| A node is installed but stopped or restarting | Says so and offers to start it. It never installs a second node next to it. |
| No node | Asks: **1** install a node here now, **2** no node here — use this toolkit only to watch other nodes, **3** stop. |

**Choice 1** runs the node installer (`scripts/node_installer.py`, also available on its own and through `./start.sh` → N). It installs the official package and keeps the node as Mysterium ships it. apt's plan is simulated first. **The toolkit never installs a kernel, a boot loader or a kernel module (DKMS):** when apt's plan contains one, the install stops before anything changes, shows the packages and offers the Docker install of the node instead. This happens on systems whose running kernel is not the distribution's own (Parrot, a custom kernel): the node's `wireguard` dependency needs `wireguard-modules`, which on Debian only the kernel meta packages provide, and apt picks one — on Debian 13 the real-time kernel. The official install script runs the same `apt install wireguard myst`, so its path is checked the same way first. That script is offered on Ubuntu only: on Debian and its relatives it adds Debian unstable to the apt sources and leaves it there (`/etc/apt/sources.list.d/unstable.list`), while the .deb install gives the same node without that. On Fedora, Arch and Alpine, for which Mysterium publishes no package, the node is installed with Docker. A plan that removes packages is shown and needs a yes; Enter means no. The dashboard's node update checks the same and refuses a version that would need a kernel package. The package asks you to accept Mysterium's terms itself. Setup then shows NodeUI's address and waits while you finish the onboarding, asks for the NodeUI password and checks that the identity is registered.

![Step 0 when no node is found](images/setup-step0.png)

**Choice 2** installs the toolkit without the node steps — no UDP range in the firewall, no system settings for a node. `local_node: false` in `config/setup.json` makes the dashboard open in the fleet view, empty until you add nodes with ⊕ Add Node, and it stays there when the last node is removed.

**No usable Node.js (20.19+ or 22.12+) or npm** (ARMv6: Pi Zero, Pi 1) — setup installs everything except the web dashboard and says so. The toolkit collects everything, has the terminal dashboard, and a fleet master shows it in full.

### What setup does, in order

1. Detects the node (above) and stops a running toolkit.
2. Looks for previous installations and offers to carry their data across.
3. On a re-run: **Update this install** keeps the configuration and runs every step below with it; **Start over** deletes `config/setup.json`, `.env`, the venv and the frontend build (tracked data and the fleet list are kept).
4. Installs system tools after one `apt-get update`, then Node.js and npm (checked separately).
5. Builds the venv and the frontend as you, not as root.
6. Runs the setup wizard: the NodeUI password, the dashboard login (toolkit API key or admin + password), optional wallet and Polygonscan key. `toolkit_mode` is derived: a machine with a public address requires a login from every device; at home, devices on your own network do not need one.
7. Firewall rules: the dashboard port, and the node's UDP range (read from the node's config) when the node runs here. A firewall is never switched on.
8. Writes the `mysterium-toolkit` service and enables it, installs the privileged helper and the sudoers entry, and the hourly auto-update timer — on every install (one shared definition in `bin/system_units.sh`, also used by `update.sh` and `start.sh`).
9. Offers the recommended system settings — the same as System Health → Fix All: only what reports a problem is changed, and kept across reboots. Skipped in a container.
10. Optional fail2ban, TLS and Tailscale.
11. Hands the whole install to your user, starts the service, checks that it stays up, and prints the address it serves on (scheme, port, LAN and Tailscale address).

![The end of setup](images/setup-done.png)

![The dashboard after a new install](images/dashboard.png)

System tools it installs when missing: `vnstat`, `ethtool`, `curl`, `iputils-ping`,
`sqlite3`, `miniupnpc`, `conntrack`, and `lm-sensors` on hardware that
reports temperatures.

### Three secrets

![The setup wizard names each secret](images/setup-wizard.png)

| Name | Where it comes from | Used for |
|---|---|---|
| NodeUI password | You choose it in NodeUI's onboarding | The toolkit's login to the node (TequilAPI) |
| MMN API key | mystnodes.com | Entered in NodeUI only, to claim the node. The toolkit never needs it |
| Toolkit API key | Setup generates it (or you paste one) | Your dashboard login, and what a fleet master uses to read this toolkit. In `config/setup.json` → `dashboard_api_key` |

## Fleet Mode

Each node runs its own toolkit backend. The fleet master reads data from each node over HTTP using its API key. Data is never mixed between nodes.

Any toolkit can be the master: the one where you add nodes. A machine without a node of its own can be one too (setup, choice 2).

**Transport security:** the master polls each node at the address in `toolkit_url`. When that address is `http://` and the traffic crosses the internet, the node's data and its API key are sent in clear text. Either enable [TLS](#tls-https), or place the fleet on a private network such as WireGuard or Tailscale.

### Setup

1. Install the toolkit on every node machine (`sudo ./setup.sh`).
2. Open the dashboard of the machine you want as your control screen and use **⊕ Add Node**: the other machine's toolkit address (`http://IP:5000`; just the IP works) and its toolkit API key — or, for a toolkit set up with a username and password, that login. **⚡ Test Connection** checks them before you save.
3. Reach the other machines over your LAN or Tailscale — not through a router port forward.

A node answers the master's poll (`/peer/data`) only with its key or login, also on the local network (since v1.4.89; before, any device on the LAN got it without one). Only the machine itself reads it without credentials.

**One node per public IP.** Mysterium accepts one node per public IP address; the others on that address may show as offline and earn no rewards. Each node reports its own public IP (the node's `/connection/ip`, the address the internet sees). When two or more online nodes report the same one, the fleet page names them. Tailscale and LAN addresses do not count: machines behind one router have different ones and still share the router's public address.

The fleet list is stored in `config/nodes.json` on the master. Editing it by hand works too:

```json
{
  "nodes": [
    {
      "id": "home",
      "label": "Home Node",
      "toolkit_url": "http://192.168.1.20:5000",
      "toolkit_api_key": "HOME_TOOLKIT_API_KEY"
    }
  ]
}
```

Hot-reload: edit `nodes.json` while running — changes apply within 30 seconds.

`nodes.json` holds every node's API key or password. The toolkit writes it with mode 600 and restricts an existing one that other users can read when it loads it. Node ids must be unique; a save with two nodes of the same id is refused. A node that logs in with a username and password has `toolkit_username` and `toolkit_password` instead of `toolkit_api_key`; the password, like the key, is never sent to the browser.

Polling: the master asks all nodes at the same time — ten at once by default, four with `pi_mode`, or set `fleet_poll_workers` in `config/setup.json` — and starts a new round every 10 seconds (`FLEET_POLL_INTERVAL` in the environment, minimum 5). A node that does not answer only holds up its own slot, for the length of its timeout. The fleet cards keep the order of `nodes.json`. The dashboard poll (`/metrics`) carries only the fields the fleet cards show; `GET /fleet` returns every node's full record.

Session lists travel only for nodes someone is looking at (v1.4.67). Each round, a node whose page has been open in the last 30 seconds gets the full poll; every other node gets a summary without its session lists — about a tenth of the size, with the same status, counts and earnings, so the fleet overview and its totals update exactly as before. Opening a node's page fetches its lists straight away. A node running a toolkit older than v1.4.67 does not know the summary and keeps answering with the full poll.

Since v1.4.68 this goes one step further: the session lists are fetched only while the **Clients & Tunnels** panel is open, on a node's own dashboard and in the fleet. With the panel closed the dashboard asks `/metrics?lists=0` or `/fleet/node/<id>?lists=0`, and a fleet master no longer counts that node as being looked at, so it keeps polling it with the summary. Opening the panel fetches the lists at once. The dashboard also stops polling while its tab is hidden — a background tab, or a phone with the screen off — and polls at once when it is shown again. The CLI and any client that does not send `lists=0` get the full answer as before.

Each node reports its own update status — whether its branch has a newer version — so the **↑ Update** badge on a card always refers to that node's branch.

### Safety copy of the fleet

Every time the fleet is loaded or saved, the toolkit copies `config/nodes.json` to `~/.config/mysterium-toolkit/nodes.json` (mode 600), outside the install directory, together with the certificates pinned for https:// nodes (`~/.config/mysterium-toolkit/peers/`, since v1.4.66). After a reinstall or a fresh clone the dashboard offers **Restore fleet**, and `setup.sh` asks whether to restore it; both put the certificates back as well. A fleet emptied on purpose is copied empty and never offered back.

### Fleet Update Manager

The fleet dashboard shows a version badge per node and an **↑ Update** button when a newer version is available on GitHub. Clicking it triggers a remote update on that node. An **↑ Update All** button updates all nodes in parallel.

Every update is a full `update.sh` run — git, Python packages, the frontend build, the helper, sudoers, the timer and the restart:

| Install | What the button starts |
|---|---|
| Runs as your user (desktop, Pi) | `mysterium-toolkit-update.service` through the helper — the unit the hourly timer starts. It runs in its own cgroup, so stopping the toolkit service does not stop the update. Output: `journalctl -u mysterium-toolkit-update`. |
| Runs as root (VPS) | `update.sh` in a scope of its own (`systemd-run --scope`). Output: `logs/update.log`. |

Until v1.4.89 an install running as a user started the update with `systemd-run --user`, which needs a user session a system service does not have: the button said "Update started" and nothing ran. The hourly timer kept those installs current. If the helper cannot start the update, the dashboard now shows why.

Only a new version number starts an update — from the button and from the timer. A commit that keeps the number is installed with the next release, or by running `./update.sh` by hand.

**Note:** `./update.sh` handles everything — git pull, pip deps, frontend build, service restart. No outer sudo needed; it re-runs its system steps through sudo itself. On root installs (VPS) simply run `./update.sh` as root.

### Update branch: main or dev

Every install follows the branch it is checked out on: `main` for releases, `dev` for fixes that have not been through a release round yet. Since v1.4.68 the **⎇** button beside the version in the dashboard header chooses it. The choice is stored in `config/setup.json` (`update_branch`) and nothing else happens at that moment; the next update — the update button, or the hourly auto-update — fetches the branch, checks it out and installs it like any update, restart included. Without a choice an install never changes branch on its own.

- Only `main` and `dev` can be chosen, each on the install's own dashboard. A fleet master cannot change the branch of another node.
- A branch whose version is lower than what runs now is refused: older code is not installed over data a newer version may already have changed. Going from `dev` back to `main` can therefore be chosen once `main` has reached the same version — after the next release; until then the dashboard says why not. Should the chosen branch fall behind after it was chosen, the update leaves the install where it is and switches once the branch has caught up.
- Local changes to tracked files block the switch, and the dashboard names them.

### Updating with Ansible

The hourly timer and **Update** in the fleet view keep every install current; most fleets need nothing else. If you manage your machines with [Ansible](https://www.ansible.com) already, it can run the same update. It logs in over SSH and starts `update.sh`, so it also works while a toolkit is down.

> Credit: this approach was suggested by a Mysterium community member.

Install Ansible on the machine you work from (`sudo apt install ansible`) and make two files in one directory.

**`ansible.cfg`**
```ini
[defaults]
inventory = nodes.txt

[ssh_connection]
ssh_args = -o StrictHostKeyChecking=accept-new
```

**`nodes.txt`** — one line per machine: its address, the user the toolkit was installed as, and where it is installed. That is `root` and `/root/mysterium-toolkit` on many servers, your own user and home directory on a desktop or a Raspberry Pi.
```ini
203.0.113.10 ansible_user=root toolkit_path=/root/mysterium-toolkit
192.168.1.50 ansible_user=pi   toolkit_path=/home/pi/mysterium-toolkit
```

**Update them all:**
```bash
ansible all -m shell -a "bash {{ toolkit_path }}/update.sh"
```

This uses your SSH key. For machines that take a password instead, add `-k`; Ansible then needs `sshpass`, and most systems refuse a password login for `root`. A sudo password is not needed: `update.sh` has its own sudo rule. `accept-new` stores a machine's SSH key the first time and refuses it when it changes later.

### Mysterium Node in Docker — Reading Stats

If your **Mysterium node** runs in Docker (not the toolkit itself), the toolkit reads it through its API like any other node. This is the command the node installer uses, the way Mysterium documents it:

```bash
sudo docker run --cap-add NET_ADMIN --net host -d \
    --name myst --restart=unless-stopped \
    --log-opt max-size=10m --log-opt max-file=3 \
    -v myst-data:/var/lib/mysterium-node \
    mysteriumnetwork/myst:latest \
    service --agreed-terms-and-conditions
```

`--net host` is required: the node needs the host's network to work out the address it publishes for its VPN service. With it, the node's API (TequilAPI) is on `127.0.0.1:4050` and NodeUI on `http://localhost:4449`, exactly as with the package install, and nothing has to be mapped with `-p`. The log options cap the container's log at 3 × 10 MB.

**Setup:** run `sudo ./setup.sh`; it finds the running node on port 4050. The node password is the one you chose in NodeUI's onboarding at `http://localhost:4449` — not `mystberry`.

**What the toolkit reads from Docker nodes via TequilAPI (full support):**
- Earnings, sessions, session archive, node quality, services, settlement, MYST price
- Tunnels and VPN traffic: with `--net host` the node's `myst` interfaces are created on the host, so the toolkit sees them as with a package install.

**Differences with a package install:**
- System Health subsystems (conntrack, kernel tuning) apply to the host, as always.
- Node restart, start and stop in the dashboard act on the container when the toolkit's user may use Docker (member of the `docker` group); otherwise run `sudo docker restart myst`, `sudo docker start myst` or `sudo docker stop myst`.
- The node update button installs Mysterium's `.deb` package and does not apply to a Docker node. Update with `sudo docker pull mysteriumnetwork/myst:latest`, then remove and recreate the container with the command above; the `myst-data` volume keeps the identity.

---

## Permissions

The backend runs as the user the toolkit was installed as: your normal user, or root on a machine where you log in and install as root. Everything the dashboard changes as root goes through one helper, `bin/toolkit-helper.sh`, installed root-owned to `/usr/local/lib/mysterium-toolkit/toolkit-helper`. It has a closed list of actions, checks every argument and builds every file it writes itself; the dashboard passes names and numbers, never a command line, a path or file content. The copy in the repository is not the one sudo runs.

`setup.sh` and `update.sh` write `/etc/sudoers.d/mysterium-toolkit` with three passwordless entries and nothing else — setup on every install since v1.4.87, before that only when a service already existed:

| Command | Purpose |
|---------|---------|
| `/usr/local/lib/mysterium-toolkit/toolkit-helper` | Health fixes and persistence, firewall and fail2ban changes, node start, stop and restart, the auto-update timer and starting an update from the dashboard, and the reads that need root (firewall listings, fail2ban status, WireGuard handshakes) |
| `<install dir>/update.sh` | Unattended updates through the timer; a manual `./update.sh` re-runs itself through it |
| `<install dir>/bin/node_update.sh` | Installing a node release from the dashboard |

Earlier versions granted `bash`, `cat`, `tee` on wildcard paths, `systemctl … mysterium-*`, `fail2ban-client`, `iptables` and more without argument limits. A `*` in sudoers also matches `/`, `..` and spaces, so together that was passwordless root for the toolkit user. All of that is gone.

**Where this stops.** The two update scripts sit in the install directory, which your user can edit, and every update installs code from the repository as root — the helper, the systemd units, the update itself. So the toolkit user is trusted: anyone who can change files in the install directory can become root through the next update, root-owned copies or not. Closing that needs updates that install only verified code (signed releases), which is a separate piece of work. What the helper does close is the realistic attack on a dashboard: values typed into or sent to the web interface can no longer reach a root command line, a file path or file content.

To regenerate after an update: `./update.sh`

---

## Kernel Tuning

Offered during setup when the node runs on the same machine (not in a container): the same as System Health → Fix All, so only what reports a problem changes. Until v1.4.87 setup printed "applied" here without changing anything. Persisted to `/etc/sysctl.d/99-mysterium-node.conf`.

| Parameter | Value | Effect |
|-----------|-------|--------|
| `net.ipv4.ip_forward` | 1 | Required for VPN traffic forwarding |
| `net.core.rmem_max` | 134217728 | 128 MB receive buffer |
| `net.core.wmem_max` | 134217728 | 128 MB send buffer |
| `net.ipv4.tcp_rmem` | 4096 87380 134217728 | TCP receive buffer range |
| `net.ipv4.tcp_wmem` | 4096 65536 134217728 | TCP send buffer range |
| `net.netfilter.nf_conntrack_max` | 524288 | Connection tracking capacity |
| `vm.swappiness` | 60 | Balanced swap usage |

BBR (`tcp_congestion_control`, `default_qdisc`, `tcp_bbr`) is no longer set since v1.4.93: it changes only the machine's own TCP connections, not the traffic of a node's consumers. `update.sh` removes the lines and the module file an older version wrote; the active values stay until the next reboot.

### VPS / virtual machine detection

Detected via `systemd-detect-virt` and `hypervisor` flag in `/proc/cpuinfo`. All network tuning applies on both bare metal and VPS.

Apply later in the dashboard: System Health → Fix All.

---

## Firewall

Detection priority:

```
firewalld → iptables (with active rules) → ufw → nftables → iptables-legacy
```

Based on active rules, not binary presence.

### Ports opened

The dashboard port is always opened. The node's UDP range is opened when the node runs on this machine; a toolkit set up without a node of its own (setup, choice 2) opens only the dashboard port.

| Port | Protocol | Service |
|------|----------|---------|
| 5000 | TCP | Toolkit dashboard |
| 10000–60000 | UDP | Mysterium P2P / NAT hole punching. Setup reads `udp.ports` from the node's `config-mainnet.toml` and opens that exact range; `10000:60000` is the node default and the fallback when no config is found. If you change `udp.ports`, re-run setup so the firewall follows — a node listening on ports the firewall blocks fails inbound connections silently |

**Not opened, by design:**

- **4050/tcp (TequilAPI)** — used by the toolkit on localhost only; never exposed to the network.
- **4449/tcp (NodeUI)** — not opened. NodeUI is at `http://<machine>:4449` on your LAN; on a VPS use an SSH tunnel (`ssh -L 4449:127.0.0.1:4449 user@server`, then `http://localhost:4449`).
- **1194 (OpenVPN) / 51820 (WireGuard)** — not used; Mysterium runs WireGuard over the UDP range above via NAT hole punching. The toolkit can remove these if an older install left them open (Security tab).

**One port the toolkit does not control:** the Mysterium node runs an SSDP service for local network discovery, and it binds to a random high TCP port chosen by the operating system — a different number after every restart. It serves a small device description so a Mysterium app on the same LAN can find the node. On a VPS it has no purpose; disable it with `--local-service-discovery=false` in the node's startup options if you would rather not have it listening. It is unrelated to earnings either way.

Note also that the node's own Web UI binds to localhost **and the machine's LAN address** when `ui.address` is left empty, which is the default. On a VPS that LAN address is the public IP, so port 4449 is listening publicly even though the firewall keeps it closed. Set `--ui.address=127.0.0.1` if you want it bound to loopback only.

Rules are persisted automatically:

- `iptables` → `/etc/iptables/rules.v4`; `netfilter-persistent` enabled if available
- `nftables` → written back to `/etc/nftables.conf`
- `firewalld` → `--permanent` on all rules, then `--reload`
- `ufw` → `ufw allow`; enabled automatically if inactive

---

## TLS (HTTPS)

By default the dashboard is served over plain HTTP. On a LAN, or through an SSH tunnel, that is fine. If you reach the dashboard over the internet, or run a fleet where the master polls nodes across the internet, that traffic — including your API key — travels in clear text.

### Turning it on

Setup asks at step 12.55. It suggests yes on a machine with a public IPv4 address and no Tailscale (where the dashboard would otherwise cross the internet in clear text) and when HTTPS is already on; elsewhere it suggests no, and says why.

Afterwards, in a terminal in the toolkit folder, either of these runs only the TLS step:

```bash
./setup.sh --tls-only
./start.sh          # → Security & Upgrades → TLS
```

The menu item turns TLS on when it is off. When it is on it offers to regenerate the certificate, turn TLS off, or show the certificate's fingerprint. Regenerating sets the current certificate aside first and puts it back if the new one cannot be made, so TLS is never left on without a certificate.

The toolkit uses a new certificate or setting after it restarts:

```bash
sudo systemctl stop mysterium-toolkit && sudo systemctl start mysterium-toolkit
```

The TLS step writes these keys to `config/setup.json`:

```json
{
  "https_enabled": true,
  "tls_cert": "config/tls/cert.pem",
  "tls_key": "config/tls/key.pem"
}
```

The certificate is self-signed and generated locally. No domain name, no Let's Encrypt, no certbot and no port 80 are required. It covers every IPv4 address of the machine — LAN, Tailscale and public — plus an optional hostname. Your browser warns about each new certificate once; that is expected for a self-signed certificate, and you can accept it permanently.

The **Toolkit** card in System Health shows the certificate's SHA-256 fingerprint and names any current address of the machine the certificate does not cover. `./setup.sh --tls-only` then offers to generate a new one that includes it.

### Fleet over TLS

To pin a node's certificate on the master, use the fleet form: Fleet → ✎ on the node (or **Add Node**) → **Fetch certificate**. The master fetches the certificate the node presents and shows its fingerprint and the addresses it covers. Check the fingerprint matches the one on that node's Toolkit card, and save with **Pin this certificate** ticked. The master stores it as `config/tls/peers/<id>.pem` and points the node's entry at it:

```json
{
  "id": "laptop",
  "toolkit_url": "https://home.example.com:5000",
  "toolkit_api_key": "...",
  "tls_cert": "config/tls/peers/laptop.pem"
}
```

Pinning is only offered when the certificate covers the address the master uses; if it does not, regenerate it on the node first. Pinning ties the connection to that one certificate, which is stronger than validating against a public certificate authority.

Over **Tailscale** the connection is already encrypted and authenticated by Tailscale itself, so **Skip certificate verification** (`"tls_verify": false`) is a sound choice there; pinning adds a second layer.

When a node switches between http and https, the master detects it and the fleet form offers the matching address. A mixed fleet is supported: some nodes may use HTTPS while others stay on HTTP, and nothing needs to change for nodes you leave alone.

A regenerated certificate has a new fingerprint. A master that pinned the old one must fetch it again.

### Nodes whose IP address changes

A certificate is only valid for the names and addresses it was issued for. If a node sits behind a home connection and the provider changes the IP address — after an outage or a line reset, for example — the certificate no longer matches and a master that pinned it can no longer reach that node. Note that this second part is already true without TLS: `nodes.json` holds the old address either way.

Ways around it:

- Reach the node over Tailscale. Its Tailscale address does not change with your provider, and setup includes it in the certificate.
- Give the node a hostname that always points to it — a DNS record you control, or a dynamic DNS name — and enter it at the TLS step. A certificate issued for a name keeps working when the address changes.
- Set `"tls_verify": false` for that node in `nodes.json`. Traffic stays encrypted but the certificate is no longer checked, so a man-in-the-middle attack becomes possible outside a network you trust.

### Web server

From v1.4.0 the dashboard is served by [cheroot](https://cheroot.cherrypy.dev/), a small production WSGI server, instead of Flask's built-in development server. It is a single process with a thread pool, so memory use is essentially unchanged (about 1 MB more), and it keeps connections alive rather than closing them after every request. Without keep-alive, every request over HTTPS would pay for a fresh TLS handshake: opening the dashboard measured roughly 360 ms against 35 ms with keep-alive.

Thread count defaults to 30, or 10 when `pi_mode` is enabled. Override with `server_threads` in `config/setup.json` if you have reason to.

Cheroot is a production server in its own right; nothing needs to sit in front of it.

JSON answers of 1 KB or more are sent gzip-compressed when the client asks for it, which browsers, the fleet master and the CLI all do (v1.4.65). `/peer/data` shrinks from about 145 KB to about 19 KB. With `curl`, add `--compressed`.

---

## Adding Security After Install

Skipped fail2ban or Tailscale during setup? No need to reinstall. Run `./start.sh` and choose **Security & Upgrades** at any time (option 9; option 7 on an install without the web dashboard):

```bash
cd mysterium-toolkit
./start.sh
# → Security & Upgrades
```

| Option | What it does |
|--------|-------------|
| 1 | Install fail2ban and protect port 5000 against brute force |
| 2 | Install Tailscale — hides dashboard from internet |
| 3 | Reconfigure sudoers — fix sudo permission issues |
| 4 | TLS (HTTPS) — turn it on or off, or make a new certificate |

After installing fail2ban, configure it via the **🛡 Security** tab in the dashboard. After installing Tailscale, run `sudo tailscale up` and authenticate — your Tailscale IP then appears in the Security tab.

---

## Security

The **Security** tab (scroll down in the dashboard, or click the 🛡 Security link) covers three areas: fail2ban brute force protection, Tailscale VPN access, and UFW firewall rules.

### What the dashboard sends and accepts (v1.4.92)

- **Same origin only.** The dashboard is served by the toolkit itself, so the browser talks to one address. No CORS headers are sent: another website cannot read the toolkit's answers.
- **Headers on every answer:** `X-Frame-Options: DENY` and `frame-ancestors 'none'` (no other site can show the dashboard in a frame), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and a `Content-Security-Policy` that allows scripts, data and connections from the toolkit's own address only.
- **API key** compared in constant time, so the response time says nothing about how much of a guessed key was right.
- **Packages:** `requirements.txt` pins every Python package; the web dashboard is built with `npm ci` from `.build/package-lock.json`, so every install builds with exactly the same versions. An install on Python older than 3.10 keeps the packages it has; `update.sh` says so.

### Login lockout

The dashboard locks out an address after 5 wrong logins within 15 minutes, for 15 minutes (v1.4.65). It answers `429` with the time left and does not check passwords from that address meanwhile; a correct login resets the count. Opening the dashboard before logging in does not count. This works on every install, with or without fail2ban, and is kept in memory, so a toolkit restart clears it. Change it in `config/setup.json`:

```json
"auth_lockout_attempts": 5,
"auth_lockout_minutes": 15
```

`"auth_lockout_attempts": 0` switches it off. Logins from this machine itself (and from your LAN in `toolkit_mode: local`) need no password and are never counted.

### fail2ban

fail2ban is an extra on top of the lockout: it blocks an address in the firewall, for every port, and keeps the ban across toolkit restarts. It matters mostly where port 5000 is reachable from the internet; behind Tailscale or on a LAN it adds little.

fail2ban protects port 5000 (toolkit dashboard) against brute force login attempts. The toolkit creates and manages one jail: `mysterium-dashboard`. This jail monitors login failures on port 5000 and bans IPs after repeated failures.

**What the toolkit manages:**
- Only the `mysterium-dashboard` jail — nothing else
- Written to its own file, `/etc/fail2ban/jail.d/zz-mysterium-toolkit.conf`, with its filter in `/etc/fail2ban/filter.d/mysterium-dashboard.conf`. The `zz-` makes fail2ban read it after other products' files, so their defaults cannot change this jail's port. Older versions used `jail.d/mysterium-toolkit.conf` or a block in `jail.local`; both are cleaned up.
- All other jails (sshd, nginx, etc.) and `jail.local` are left untouched

**Toolkit managed toggle** — if you already use another tool to manage fail2ban, disable the toggle in the Security tab. The toolkit then operates read-only: it shows fail2ban status but never writes a jail.

**Custom jails** go in `jail.local` or a file of your own in `jail.d/`; the toolkit never touches them.

Setup offers the jail in step 12.5: it installs fail2ban when it is missing, and adds the jail when fail2ban is already there (since v1.4.89; before, an installed fail2ban meant no jail). Later: the CLI menu → Security & Upgrades, or `sudo apt install fail2ban` and the Security tab.

### Tailscale

Tailscale creates a private VPN network between your devices. With Tailscale active, the dashboard is reachable via your Tailscale IP (`100.x.x.x`) without exposing port 5000 to the internet.

Install via CLI menu → Security & Upgrades → option 2, or manually:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

After connecting, your Tailscale IP appears in the Security tab. Optionally block port 5000 from the public internet once Tailscale is working:

```bash
sudo ufw deny 5000
sudo ufw allow in on tailscale0
```

> ⚠ Only run these commands after confirming Tailscale works — the dashboard will only be reachable via Tailscale IP afterwards.

---

## Data Management

The **Data Management** card (below System Health) gives full control over all persistent storage.

### Databases

| Database | File | Records | Interval |
|----------|------|---------|----------|
| Earnings history | `backend/databases/earnings_history.db` | Daily snapshots | every 10 min |
| Earnings rollup | `backend/databases/earnings_rollup.db` | Permanent per-day lifetime totals (never pruned) | every 10 min |
| Traffic history | `backend/databases/traffic_history.db` | Monthly vnstat data | on import |
| Session archive | `backend/databases/sessions_history.db` | All sessions | at startup |
| Node quality | `backend/databases/quality_history.db` | Score, latency, bandwidth | every 10 min |
| System metrics | `backend/databases/system_metrics.db` | CPU, RAM, disk, temp | every 5 min |
| Service events | `backend/databases/service_events.db` | Start/stop events | on change |
| Uptime log | `config/uptime_log.json` | Poll cycles | every 10 min |

**Earnings while the total stands still** (v1.4.91). The earnings figures come from the first database: they are the rise of the node's lifetime total. The session archive holds what each session was paid, independently of that total. For periods of 24 hours or longer in which the total did not rise, the daily, weekly and monthly figures and the chart count the paid sessions that started in them, also for past days, once they add up to 0.01 MYST or more. A session still running when the total rises again is left out, because the rise contains it. An amount belongs to the day its session started. Lifetime and unsettled stay what the node reports. A fleet card shows this once the node's own toolkit runs v1.4.91 or newer.

All history is kept **indefinitely by default** — nothing is ever deleted automatically unless you explicitly enable it. Pruning only starts for a data type once you set and save a retention window for it in the Data Manager panel; that save also sets the opt-in flag the daily prune checks for. Editing `config/setup.json` by hand does **not** enable pruning — use the dashboard.

Suggested retention windows shown in the Data Manager (pick any subset — types you don't set are kept forever):

| Database | Suggested retention |
|----------|-------------------|
| Earnings history | 365 days |
| Session archive | 90 days |
| Traffic history | 730 days |
| Node quality | 90 days |
| System metrics | 30 days |
| Service events | 30 days |
| Uptime log | 90 days |

Once saved via the dashboard, the daily prune deletes rows older than your chosen window for that type — every other type stays untouched forever. Changes take effect immediately, no restart needed.

---

## Compatibility

| | Details |
|-|---------|
| Python | 3.10 or newer |
| Node.js | 20.19+ or 22.12+ with npm, for the web dashboard. Where none is installed, setup installs Node.js 24 LTS from nodejs.org (22 on armv7), after checking its SHA256 |
| Architectures | x86_64 · amd64 · aarch64 / arm64 · armv7l / armhf |
| Distros | Debian · Ubuntu · Raspberry Pi OS · Parrot OS (tested); Fedora · Arch Linux (node through Docker). Without systemd (Alpine) there is no service or auto-update: start with `./start.sh` |
| Environments | Bare metal · LXC · Proxmox · KVM VPS · Raspberry Pi. The node may run in Docker; the toolkit itself runs on the host and has no Docker image |
| Firewall | firewalld · ufw · nftables · iptables-nft · iptables-legacy |

**armv6 (Pi Zero, Pi 1)** has no Node.js build, so there is no web dashboard on those
boards. Setup says so and installs everything else; a fleet master shows the node in full.

**`provider_tunnel_ip` (node 1.39.0)** appears in the node's connection contract
(`tequilapi/contract/connection.go`), which describes an outgoing connection made by a
consumer. It is not present in the provider's sessions, node status or identity
endpoints, so on a machine that only provides service the field never has a value.
Nothing for the toolkit to read; recorded here so the question is not reopened.

### Node versions: apt and GitHub can disagree

The node installer uses the `.deb` from Mysterium's GitHub releases, and on Ubuntu the
project's own `install.sh`, which adds Mysterium's package repository (PPA). That
repository can lag behind the GitHub releases by days: node 1.39.2 was published on GitHub
while `apt` still offered 1.38.5, so `apt-get install --only-upgrade myst` reported
everything was current.

To install a newer release, use the update button in the Node Status card. It downloads
the release for this machine, checks it against the checksum GitHub publishes, and stops
when apt would want a kernel package. Do not install the `.deb` with `dpkg -i` followed by
`apt-get install -f -y`: that second command accepts whatever apt proposes, and on a
system whose kernel is not the distribution's own that can be another kernel.

A later `apt upgrade` may put the repository version back once it catches up, which is
harmless. From node 1.39.0 onwards the package also installs `myst-updater.timer`,
which updates the node on its own every 6 to 12 hours, but only with a package from the
Mysterium PPA that is newer than the installed one. A package installed by hand from
GitHub carries the plain version (e.g. 1.39.8) and ranks below the PPA build of the same
release, so the updater installs that release again once the PPA has it. The dashboard
shows the updater's state under the node version. Changing it is left to the operator, because the
file belongs to the node package and writing it would need a sudo right the toolkit has
no other use for:

```bash
sudo sed -i 's/^MYST_UPDATER_ENABLED=true/MYST_UPDATER_ENABLED=false/' /etc/default/myst-updater
```

Both switches matter: the systemd timer and that flag. An active timer with the flag
set to false does nothing, which is why the dashboard reads both.

**Raspberry Pi** is detected from `/proc/device-tree/model`. When found, the wizard
enables `pi_mode`: log level WARNING instead of INFO, to cut down on SD card writes,
and a web server thread pool of 10 instead of 30. Both can be changed afterwards in
`config/setup.json` or from the dashboard.

Note that `pi_mode` suppresses INFO logging, so routine confirmations do not appear in
`journalctl` on a Pi. Outcomes that changed data on disk are reported at WARNING for
that reason.

**EOL distributions** (Debian Buster and similar) can fail to install Node.js and
sqlite3 from their package manager. The installer falls back to a direct download from
nodejs.org and a Debian snapshot for sqlite3, matched to the detected architecture.

---

## CLI (Terminal Dashboard)

```bash
python cli/dashboard.py
python cli/dashboard.py --url http://remote-node:5000 --interval 10
```

Lightweight terminal UI using curses — no browser needed. Ideal for slow laptops or older Raspberry Pi devices. It reads the same backend `/metrics` API as the web dashboard, so its data is always in sync.

**Pages:** `1` Status (node info, resources, quality, **connected consumers with their wallets, and tunnels with idle status**) · `2` Earnings (unsettled, net earned, fiat value, history chart)

The Status page shows the same live consumers as the web dashboard, from the node's own live session list, plus the tunnels with their idle/transferring state. When the node does not give that list, it shows the consumers seen in the last 10 minutes, and the title says so.

**Keys:** `Tab`/`1-2` page · `r` refresh · `t` theme · `T` test node · `h` health · `c` config · `w` restart node · `S` twice stop node · `G` start node · `$` settle · `?` help · `q` quit · `+/-` adjust interval

---

## Re-install on existing machine

Run `sudo ./setup.sh` again on a machine with a toolkit and it offers **Update this install** (keeps the configuration, runs every other step — service, helper, sudoers, timer, firewall — and starts the toolkit) or **Start over** (deletes `config/setup.json`, `.env`, the venv and the frontend build; tracked data and the fleet list stay).

---

## Autostart

Setup installs and enables the `mysterium-toolkit` service: it starts at boot, after the Mysterium node service, and restarts on a crash. `./start.sh` → **Autostart on Boot** switches it off and on.

```bash
sudo systemctl status mysterium-toolkit
tail -f logs/backend.log
sudo journalctl -u mysterium-toolkit -f
```

The toolkit writes its own log to `logs/backend.log`, rotated at 10 MB with three
backups. That file is where the application's own messages go — database repairs,
fleet reloads, configuration warnings. `journalctl` shows what systemd captured
around the service, which on most installs is little more than sudo entries, so
start with the log file. A backend started without the service (`./start.sh`, or
`update.sh` on an install without the service) writes its console output — start-up
errors included — to `logs/backend.console.log`.

---