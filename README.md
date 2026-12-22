# Mysterium Node Toolkit

![Version](https://img.shields.io/badge/version-1.4.95-brightgreen) ![License](https://img.shields.io/badge/license-AGPL--3.0-blue) ![Platform](https://img.shields.io/badge/platform-Linux-lightgrey) ![Python](https://img.shields.io/badge/python-3.8%2B-blue)

A monitoring and management dashboard for [Mysterium Network](https://mysterium.network) VPN node operators. It runs on your own machine: no account, no cloud backend, no telemetry. Your session history, earnings and consumer data live in local SQLite files. A handful of public APIs are contacted for prices, node quality and update checks — every one of them is listed under [Privacy](#privacy).

![Fleet overview](docs/images/01-fleet.png)

**Author:** Ian Johnsons — [github.com/IanJohnsons](https://github.com/IanJohnsons)
**License:** AGPL-3.0 — free to use and modify, modifications must be open source

---

## Before you start

One rule: **install the toolkit on every machine that runs a node, and add the others in the dashboard.** There is no install type to choose.

| On this machine | What setup does |
|---|---|
| **A node is running** | Detects it and installs the toolkit. |
| **A node is installed but stopped** | Says so and offers to start it — it never installs a second one. |
| **No node yet** | Asks: install a node here now, or use this toolkit only to watch nodes on other machines. |

"Only watch other nodes" is for a home PC or a small server without a node of its own: the dashboard opens in the fleet view, empty, and you add your node machines there.

### Requirements

- Linux with systemd — Debian, Ubuntu, Raspberry Pi OS and Parrot are tested; Fedora and Arch install the node with Docker
- x86_64, arm64 or armv7 — a Raspberry Pi 3, 4 or 5 is fine
- Python 3.10 or newer
- Node.js 20.19+ or 22.12+ with npm, for the web dashboard — setup installs both when they are missing (Node.js 24 LTS, or 22 on armv7)
- `sudo` access
- Disk space grows with your history — the install itself is small, the databases are what accumulate

On a Raspberry Pi the installer reads `/proc/device-tree/model`, recognises the board and turns on **Pi mode**: the log level drops to WARNING to spare the SD card, and the web server runs a smaller thread pool. You can change it later in the dashboard, on the Pi Mode card.

Where no Node.js build exists (Pi Zero and Pi 1, armv6), setup installs everything except the web dashboard. The toolkit still collects all data, has the terminal dashboard (`python3 cli/dashboard.py`), and shows up in full on a fleet master.

---

## Install

```bash
git clone https://github.com/IanJohnsons/mysterium-toolkit
cd mysterium-toolkit
sudo ./setup.sh
```

![Setup asks only when there is no node](docs/images/setup-step0.png)

Setup checks the node first, then installs what is missing and asks what it cannot decide for you: the node's NodeUI password, how you log in to the dashboard, whether to use HTTPS (it suggests the answer), and whether you want the optional extras — the recommended system settings, fail2ban, Tailscale. Everything else is done for you — firewall rules, the service that starts the toolkit at boot, the hourly auto-update, and the permissions the dashboard needs. It ends with the toolkit running and the addresses to open.

> Clone to a fixed directory name, without a version number in it. The service points at this path — rename the directory and run `sudo ./setup.sh` again.

**Installing a node with setup.** Setup installs the official Mysterium package and changes nothing about how the node works. The toolkit never installs a kernel, a boot loader or a kernel module. On a system whose running kernel is not the distribution's own (Parrot, a custom kernel), the node's `wireguard` dependency makes apt ask for one; setup then stops, shows what apt wanted and offers the Docker install of the node, which needs no kernel package. The package asks you to accept Mysterium's terms. After that, setup pauses while you finish the node's onboarding in NodeUI (`http://<this machine>:4449`): set the node password, claim the node on mystnodes.com with your MMN API key, and set your payout wallet. Then it asks for that node password and checks that the node is registered.

**Three secrets, three names.** The *NodeUI password* is the node's own login; the toolkit uses it to read the node. The *MMN API key* comes from mystnodes.com and is entered in NodeUI only — the toolkit never needs it. The *toolkit API key* is your login for this dashboard, and what a fleet master uses to read this machine. Setup shows it once; it is also in `config/setup.json` (`dashboard_api_key`).

When setup is done:

![The end of setup](docs/images/setup-done.png)

```
Dashboard: http://localhost:5000          (this machine)
           http://192.168.1.20:5000       (local network)
           http://100.x.y.z:5000          (Tailscale, when it runs)
Login:     your toolkit API key
```

> **Keep port 5000 off the internet.** Reach the dashboard from outside your home through Tailscale or a VPN, not a router port forward. On a machine with a public address (a VPS) setup requires a login from every device; at home, devices on your own network open the dashboard without one (`toolkit_mode` in `config/setup.json` changes that). **System Health → Dashboard Exposure** tells you whether this machine is exposed and gives the commands. The same goes for NodeUI on 4449.

### More than one node

Install the toolkit on each node machine, exactly as above. Then pick the machine you want as your control screen and open its dashboard: **⊕ Add Node** takes the other machine's toolkit address (port 5000) and its toolkit API key. The machine where you add nodes becomes the fleet master; its own node gets a card too (the fleet page offers to add it in one click).

Fleet traffic carries API keys, so send it over a private network. [Tailscale](docs/REFERENCE.md#tailscale) is the simplest way. A machine whose toolkit logs in with a username and password instead of an API key is added with that login. The fleet data of a node is given only to a master that sends its key or login, on the local network too.

**One node per public IP.** Mysterium accepts one node per public IP address; other nodes on the same address may show as offline and earn no rewards. The address that counts is the one the internet sees — your router's — not a Tailscale or LAN address, which differ per machine even behind one router. When two or more nodes in your fleet report the same public IP, the fleet page says so.

---

## Daily use

**Node installer on its own.** `./start.sh` → option **N**, or `python3 scripts/node_installer.py`, installs the official Mysterium node — apt, Docker, the official script or a .deb — and detects an existing install first. It is the same installer setup offers when no node is found.


```bash
./start.sh      # control menu: start, stop, autostart, security, upgrades
./stop.sh       # stop the toolkit
./update.sh     # pull the latest version and restart
```

`update.sh` runs its system steps as root by itself (sudoers allows exactly that) and everything else — git, pip, npm, the toolkit — as you. Running it with sudo does the same.

**The toolkit updates itself.** A systemd timer checks hourly whether the VERSION
on your branch differs from the installed one, and if it does it pulls and
restarts the service. It follows the branch the install is checked out on, so an
install on `main` only moves when a release lands there. What it decided is in
the journal:

```bash
journalctl -u mysterium-toolkit-update -n 20
```

Turn it off with the auto-update toggle in the dashboard header, or disable the
timer with `sudo systemctl disable --now mysterium-toolkit-update.timer`.

**The update button** in the dashboard starts the same update right away; on a
fleet master it can do so for every node at once. On an install
that runs as a user it starts the timer's own service, so its output is in the
same journal; on an install that runs as root it is in `logs/update.log`.
Only a new version number starts an update: a commit that keeps the number is picked up with the next
release, or by running `./update.sh` by hand.

**Autostart:** setup installs the `mysterium-toolkit` service, which starts after the node at every boot and restarts on a crash. `./start.sh` → Autostart switches it off and on.

```bash
systemctl status mysterium-toolkit
tail -f logs/backend.log      # the toolkit's own log — start here
cat logs/backend.console.log  # start-up errors when it was started without the service
journalctl -u mysterium-toolkit -f
```

---

## What you see

![Node overview](docs/images/02-node.png)

**Node status, earnings and quality** across the top. Unsettled is what the node holds and has not paid out yet; lifetime gross is everything ever earned, before the 20% Hermes fee. The quality score comes from Mysterium's own discovery service, not from the toolkit. Mysterium counts 1.8 or higher as good for all services and 0.5 or higher as still good for business (B2B) traffic; a new node without enough data is set to 1.5. The dashboard colours the score green, amber and red at those two thresholds.

**MystNodes rewards** have conditions the dashboard can show: at least 100 MYST in the wallet connected to your MystNodes account for holding points (the wallet card shows whether the payout wallet holds that much), and at least 14 hours online a day for uptime points (shown under Node Quality). Points for data shared have no minimum.

![Earnings history](docs/images/03-earnings.png)

**Earnings history** by day, week, month, or the full record. Built from ten-minute snapshots, so it survives node restarts and keeps going where the node API forgets. Traffic, session archive and per-service analytics sit below it.

![System health](docs/images/04-health.png)

**System health** checks fourteen subsystems that affect how much a node earns: connection tracking, kernel network tuning, NIC settings, firewall backend, port reachability, the node's NAT chain, and more. Targets scale with load rather than being fixed — a quiet node is not told to reserve memory it will never use.

Most subsystems can be fixed with one click and locked so the change survives a reboot, and **Fix All** only touches the ones reporting a problem. Seven report only: the firewall backend, swap, router port mapping, the NAT chain, dashboard exposure, the toolkit itself and the node payment config. Most of those change the machine rather than the node — the iptables backend is shared with ufw, Docker and fail2ban, and a swapfile wears down an SD card. For these the toolkit reports what it sees and gives the command, and you decide whether to run it. Their findings are shown as information rather than warnings: a card you cannot act on is not a fault.

The CPU governor, CPU load balancing (RPS and irqbalance), the auto-RPS watcher and BBR are no longer part of the toolkit (v1.4.93). They tuned the machine for packet rates a node does not reach, or, for BBR, only the machine's own TCP connections, not the traffic of its consumers. What older versions installed for them is removed by the update; settings that are active stay until the machine restarts, then the system's defaults apply again.

**Payment errors** are counted separately. A node ends a session when the payment server answers with something its own code does not recognise; the dashboard shows how many sessions that cost in the last 24 hours, so a quiet earnings day can be told apart from a broken setup. This is read from the node's journal and happens inside the node, not in the toolkit. The node writes these lines at warning and error level, so the card works whatever log level the node runs at.

**Node log level.** The node logs at **debug** unless it is started with `--log-level=info` (or warn). Debug fills the journal fast — over a million lines in three days on a busy node — which matters on an SD card. Info keeps it small and loses nothing the dashboard counts. System Health → Node Payment Config shows the level the node runs at and how much the journal holds. Which one you run is your choice; the toolkit never changes the node's configuration.

**Clients, sessions and tunnels.** A client is a consumer identity (0x…) with a live session: the identity that opened the session and pays for it. For a VPN user that is the user; for a business service — B2B VPN, scraping, data transfer — it is the business, and the people or systems behind it are not visible to the node or the toolkit. The node keeps one session per consumer per service, and gives each session of a tunnel service its own tunnel (myst0, myst1…). All traffic figures count from your node's side: ↑ Out is what the node sent to the consumer, ↓ In what it received.

Also included: node control (start, stop, restart, settle, payment config), an on-chain wallet view via Polygonscan, a data manager with retention settings, fail2ban integration, eleven themes, and a terminal CLI.

**Start and Stop** (v1.4.95) sit next to Restart on a node's page, on each fleet card and in the CLI (`S` twice to stop, `G` to start). They go through systemd or Docker on the node's own machine, so Start works while the node is down. Stop asks first: it ends every session. A node stopped this way shows as **Stopped**; a node that is down by itself stays **Offline**. Stop does not change whether the node starts at boot.

---

## Reading the numbers

A few things on screen are abbreviated. The same explanations are in the dashboard under **? Help**.

**`Up: 90.3% → 5.0774/day at 100%`** — the node was reachable for 90.3% of the last 24 hours. The figure after the arrow is today's earnings divided by that uptime: what the day would have produced had the node been reachable throughout. It is not extra income, it is the cost of the downtime. At 100% uptime it would only repeat today's number, so it is left out.

**Days on which the total stands still** — Today, daily, weekly and monthly are the rise of the node's own earnings total. That total can stand still while sessions are paid: the node refuses a payment promise lower than the one it already holds. When it has not risen for 24 hours or longer, the toolkit counts what the paid sessions of that period earned. Lifetime and unsettled stay what the node reports.

**NAT types** describe how your router exposes the node, and they matter for earnings:

| Shown | Meaning |
|---|---|
| No NAT (public) | Public IP, no translation — typical on a VPS |
| Full Cone | Any host can reach the mapped port — best case behind a router |
| Restricted Cone | Reachable by hosts you contacted first — fine |
| Port Restricted | Works, but hole punching succeeds less often, so fewer sessions |
| Symmetric | A new mapping per destination — defeats hole punching, severely limits earnings |

UPnP or a manual port forward usually improves a restricted or symmetric result.

**Service types** — the node advertises four, and the toolkit shows friendly names: **Public** (`wireguard`, open to the whole network), **VPN** (`dvpn`, restricted to the Mysterium access policy), and two B2B services for business traffic, usually long-running and the largest earners.

**Earnings per GiB** — Mysterium pays you twice for the same session: a rate per GiB of data and a rate per hour of uptime. Every service type pays the same hourly rate; the data rate differs between them by up to a factor of eighteen. Dividing total earnings by bytes hands the hourly pay to the data, which on a long-running service carrying little traffic is most of the figure. The efficiency card therefore shows the data rate with the hourly component removed, `+X% time` for the share that came from uptime, and your node's own list price in brackets. Rates come from the node's live pricing, so applying them to older sessions is an approximation — prices track the exchange rate.

**Lifetime totals and the service split** are read from a daily rollup, not from the session list. Nothing is deleted unless you save a retention window in Data Management. If you do, old sessions go and the rollup stays: it is never pruned, which is what keeps a day's earnings after its sessions are gone. If the two ever disagree, the rollup is the one that survived.

**Payment config** (⚙ in Node Status) offers one setting: the auto-settle threshold, the unsettled amount at which the node pays out. Supported: above 0 and below 20 MYST; the node default is 5. Hermes takes a fixed 20% at settlement, so a threshold of 12.5 arrives as about 10 MYST. The other two payment limits, Max Unsettled (20 MYST) and Max Settle Fee (0.05), are kept at the node's defaults by the toolkit itself: if your node holds either at another value, the toolkit removes it from the node config and shows that under System Health. Like every node config change, it takes effect at the next node start; until then a notice at the top of that node's dashboard says so, with a restart button, and it disappears by itself once the node has started again.

Toolkit versions before 1.4.44 wrote `payments.provider.invoice-frequency` as a bare number such as `60`. The node reads that as 60 nanoseconds, not seconds: it invoiced every consumer far too often at the start of a session and never ended a session for a consumer who stopped paying. From 1.4.44 the toolkit removes that value from the node's own config, together with six keys the node never reads, and shows it under System Health → Node Payment Config. It does not restart the node. The removal takes effect at the next node start, whenever you choose.

**Toolkit node — full history** on a fleet card means that node runs the toolkit, so history and system metrics come across.

---

## When something goes wrong

**Dashboard will not open.** Check that the service runs and that the port is open:

```bash
systemctl status mysterium-toolkit
curl -s localhost:5000/api/version
```

**A fleet node shows offline.** Open its card, click ✎, then **Test Connection**. The error names the cause. The address to enter is the other machine's toolkit (port 5000), never its node API (4050).

**`update.sh` fails on a git error.** Almost always file ownership after something was run with sudo:

```bash
sudo chown -R $(whoami): ~/mysterium-toolkit
./update.sh
```

**Charts are empty or stop updating.** Check that the databases are writable:

```bash
curl -s localhost:5000/api/database-health | python3 -m json.tool
```

**Node quality is 0.00.** Usually port mapping. Check that UPnP works, or forward the node's UDP range manually. `./start.sh` → diagnostics reports what it can reach.

Still stuck? Open an issue with the output of `./bin/diagnose.sh`.

---

## Privacy

The toolkit sends no telemetry and reports nothing back to its author. There is no account and no cloud backend. It does contact a few public APIs over HTTPS, and two of them receive identifiers that are already public:

| Destination | What is sent | Why |
|---|---|---|
| `discovery.mysterium.network` | Your provider ID | Quality score, latency, bandwidth |
| `api.etherscan.io` | Your beneficiary address and your own API key | On-chain balance and settlements |
| `api.coinpaprika.com` | Nothing but your IP address | MYST price in USD |
| `api.frankfurter.dev` | Nothing but your IP address | USD to EUR conversion |
| `api.ipify.org` | Nothing but your IP address | This machine's public address for the TLS certificate — once, when you turn HTTPS on |
| `raw.githubusercontent.com` | Nothing but your IP address | Toolkit update check |
| `api.github.com` | Nothing but your IP address | Node release check |

Your provider ID is published by the node itself to the discovery service, and your beneficiary address is visible on the Polygon blockchain. Neither is a secret; they are listed so you know exactly what leaves the machine.

Never sent anywhere: session records, consumer addresses, earnings history, traffic figures, system metrics, logs, configuration files and API keys.

---

## More detail

Everything else — ports and firewall rules, kernel tuning, permissions and sudoers, TLS, Tailscale, fleet configuration, Ansible, Docker, database schemas and the CLI — is in **[docs/REFERENCE.md](docs/REFERENCE.md)**.

Version history is in [CHANGELOG.md](CHANGELOG.md).

---

## Built with

**Backend**

| Project | Author | License |
|---|---|---|
| [Flask](https://flask.palletsprojects.com) | Pallets Projects | BSD-3 |
| [cheroot](https://cheroot.cherrypy.dev) | CherryPy team | BSD-3 |
| [psutil](https://github.com/giampaolo/psutil) | Giampaolo Rodolà | BSD-3 |
| [requests](https://requests.readthedocs.io) | Kenneth Reitz | Apache-2 |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | Saurabh Kumar | BSD-3 |
| [SQLite](https://sqlite.org) | D. Richard Hipp | Public Domain |

**Frontend**

| Project | Author | License |
|---|---|---|
| [React](https://react.dev) and react-dom | Meta / React contributors | MIT |
| [Tailwind CSS](https://tailwindcss.com) | Tailwind Labs | MIT |
| [Vite](https://vitejs.dev) and @vitejs/plugin-react | Evan You / Vite contributors | MIT |
| [PostCSS](https://postcss.org) and Autoprefixer | Andrey Sitnik | MIT |
| [Lucide Icons](https://lucide.dev) | Lucide contributors | ISC |

**System tools the installer uses**

| Tool | Author | License |
|---|---|---|
| [vnstat](https://humdi.net/vnstat) | Teemu Toivola | GPL-2 |
| [ethtool](https://mirrors.edge.kernel.org/pub/software/network/ethtool) | Linux kernel project | GPL-2 |
| [miniupnpc](http://miniupnp.free.fr) | Thomas Bernard | BSD |
| [conntrack-tools](https://netfilter.org/projects/conntrack-tools) | Netfilter project | GPL-2 |
| [lm-sensors](https://github.com/lm-sensors/lm-sensors) | lm-sensors project | GPL-2 |
| [curl](https://curl.se) | Daniel Stenberg | curl license |
| [fail2ban](https://www.fail2ban.org) | Cyril Jaquier and contributors | GPL-2 |
| [Tailscale](https://tailscale.com) | Tailscale Inc. | BSD-3 |

**External APIs** — see [Privacy](#privacy) for exactly what is sent to each

| Service | Used for | Key required |
|---|---|---|
| [Mysterium Discovery](https://discovery.mysterium.network) | Node quality, latency, bandwidth | No |
| [Etherscan / Polygonscan](https://etherscan.io) | On-chain balance and settlements | Yes, your own |
| [CoinPaprika](https://coinpaprika.com) | MYST price in USD | No |
| [Frankfurter](https://frankfurter.dev) | USD to EUR, ECB rates | No |
| [GitHub API](https://docs.github.com/rest) | Node and toolkit update checks | No |

The Mysterium node itself is a separate project by [Mysterium Network](https://github.com/mysteriumnetwork/node) and is not distributed with this toolkit.

---

## Support the project

If the toolkit saves you time or helps you earn more MYST:

**MYST — Polygon network**
`0x032aA9dBAAa65035BF1e3965f1FdB1C82Af6819A`

---

## License

[AGPL-3.0](LICENSE) — free to use and modify. Modifications must be open source.
