#!/usr/bin/env python3
"""
Mysterium Node Installer
=========================
Full interactive installer for the Mysterium node on any Linux distro.

Supports:
  - APT install       (Debian / Ubuntu / Parrot / Mint / Pop / Kali)
  - Docker install    (any distro with Docker; the route for Fedora / RHEL,
                       which have no Mysterium packages, and for Alpine)
  - AUR install       (Arch / Manjaro / EndeavourOS)
  - Manual .deb       (offline / specific version)
  - Script install    (curl | bash — Mysterium official, Debian / Ubuntu only)

Author: Ian Johnsons
License: CC BY-NC-SA 4.0
"""

import subprocess
import sys
import os
import shutil
import time
import json
import urllib.request
import tempfile
from pathlib import Path

# ── Colors ────────────────────────────────────────────────────────────────────
GREEN  = '\033[0;32m'
YELLOW = '\033[1;33m'
RED    = '\033[0;31m'
CYAN   = '\033[96m'
BOLD   = '\033[1m'
DIM    = '\033[2m'
NC     = '\033[0m'

def c(color, sym, msg):
    print(f"  {color}{sym}{NC} {msg}")

def header(title):
    w = min(70, max(len(title) + 8, 52))
    inner = w - 2
    print(f"\n  {BOLD}{CYAN}╔{'═' * inner}╗{NC}")
    print(f"  {BOLD}{CYAN}║  {title:<{inner - 3}}║{NC}")
    print(f"  {BOLD}{CYAN}╚{'═' * inner}╝{NC}\n")

def ask(prompt, options=None, default=None):
    """Simple prompt. If options given, validates input. Returns string."""
    if options:
        while True:
            try:
                choice = input(f"  {CYAN}{prompt}{NC} ").strip()
                if not choice and default is not None:
                    return default
                if choice in options:
                    return choice
                print(f"  {YELLOW}⚠ Enter one of: {', '.join(options)}{NC}")
            except (KeyboardInterrupt, EOFError):
                # v1.4.87: exit 1. Exit 0 told setup.sh a node had been installed.
                print()
                sys.exit(1)
    else:
        try:
            val = input(f"  {CYAN}{prompt}{NC} ").strip()
            return val if val else (default or '')
        except (KeyboardInterrupt, EOFError):
            print()
            sys.exit(1)

def run(cmd, timeout=60, check=False, capture=False, env=None):
    """Run a shell command. Returns (returncode, stdout)."""
    try:
        r = subprocess.run(
            cmd if isinstance(cmd, list) else cmd,
            shell=isinstance(cmd, str),
            capture_output=capture,
            text=True,
            timeout=timeout,
            env=env
        )
        return r.returncode, (r.stdout or '').strip()
    except subprocess.TimeoutExpired:
        return -1, 'timeout'
    except FileNotFoundError:
        return -1, 'not found'
    except Exception as e:
        return -1, str(e)

def need_sudo():
    """Check if sudo is needed (not running as root)."""
    return os.geteuid() != 0

def sudo(cmd):
    """Prefix with sudo if needed."""
    if need_sudo():
        if isinstance(cmd, list):
            return ['sudo'] + cmd
        return 'sudo ' + cmd
    return cmd

def _service_active(wait=20):
    """True once mysterium-node is active, polling up to `wait` seconds. An install
    counts as done only then (v1.4.87): a package that installed but whose node
    does not run is not a working node."""
    deadline = time.time() + wait
    while True:
        rc, _ = run(['systemctl', 'is-active', 'mysterium-node'], capture=True)
        if rc == 0:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2)


def node_package_installed():
    """Detail string when the node is installed but not running, else None.
    v1.4.87: a stopped or restarting node used to read as "no node" and the
    installer offered to install a second one."""
    rc, out = run(['systemctl', 'list-unit-files', 'mysterium-node.service', '--no-legend'],
                  capture=True)
    if rc == 0 and out.strip().startswith('mysterium-node.service'):
        rc2, state = run(['systemctl', 'is-active', 'mysterium-node'], capture=True)
        return f"mysterium-node service is installed but {state or 'not running'}"
    if shutil.which('dpkg-query'):
        rc, out = run(['dpkg-query', '-W', '-f=${Status}', 'myst'], capture=True)
        if rc == 0 and 'install ok installed' in out:
            return "the myst package is installed, but no mysterium-node service was found"
    return None


def node_arch():
    """The node's .deb architecture for this system, or None when there is none.
    v1.4.87: from dpkg, not the kernel — a 64-bit kernel with a 32-bit userland
    reports aarch64 but needs armhf — and an unknown machine is no longer
    treated as amd64. Raspbian on an ARMv6 board reports armhf but needs the
    separate armv6l build."""
    import platform
    machine = platform.machine().lower()
    arch = ''
    if shutil.which('dpkg'):
        rc, out = run(['dpkg', '--print-architecture'], capture=True)
        if rc == 0:
            arch = out.strip()
    if not arch:
        arch = {'x86_64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64',
                'armv7l': 'armhf', 'armv6l': 'armhf'}.get(machine, '')
    if arch == 'armhf' and machine == 'armv6l':
        return 'armv6l'
    return arch if arch in ('amd64', 'arm64', 'armhf') else None


# v1.4.79: packages an install may only touch with the operator's consent. On a
# Parrot test machine `dpkg -i` + `apt-get install -f -y` satisfied the node's
# `wireguard` dependency by installing the realtime kernel, which changed the
# GRUB default — and a 60 s timeout let the installer carry on while dpkg ran.
_RISKY_PREFIXES = ('linux-image', 'linux-headers', 'linux-modules', 'linux-kbuild',
                   'grub', 'shim-signed', 'systemd-boot')

# Wait for another apt or dpkg run instead of failing on its lock (apt >= 1.9.11;
# older apt ignores the option).
_APT_LOCK = '-o DPkg::Lock::Timeout=600'


def _apt_plan(sim_output):
    """Split `apt-get -s` output into (installs, removals)."""
    inst, remv = [], []
    for line in (sim_output or '').splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == 'Inst':
            inst.append(parts[1])
        elif len(parts) >= 2 and parts[0] == 'Remv':
            remv.append(parts[1])
    return inst, remv


def _risky_changes(inst, remv):
    """Kernel or boot packages to be installed, plus every removal."""
    risky = [p for p in inst if p.startswith(_RISKY_PREFIXES) or p.endswith('-dkms')]
    return risky, list(remv)


# The toolkit never installs a kernel, a boot loader or a kernel-module (DKMS)
# package (v1.4.88). On a system whose running kernel did not come from the
# distribution's own kernel packages (Parrot, a custom kernel), the node's
# `wireguard` dependency makes apt pick one — on Debian 13 the real-time kernel,
# after which the machine no longer started its desktop. Set when an install
# stops for that reason; main() then offers the Docker install, which needs no
# kernel package.
_NEEDS_KERNEL_PACKAGES = False


def _explain_kernel_stop(risky):
    """The message for an install that would need a kernel or boot package."""
    global _NEEDS_KERNEL_PACKAGES
    _NEEDS_KERNEL_PACKAGES = True
    print()
    c(YELLOW, '⚠', "To install the node, apt would also install:")
    for p in risky:
        print(f"    {p}")
    print()
    c(CYAN, '·', "The toolkit never installs a kernel, a boot loader or a kernel module:")
    c(CYAN, '·', "a new kernel can change what your machine starts into.")
    c(CYAN, '·', f"Your running kernel: {os.uname().release}"
                 + (" (it already has WireGuard)" if kernel_has_wireguard() else ""))
    c(CYAN, '·', "apt asks for it because the node's 'wireguard' package wants a kernel")
    c(CYAN, '·', "package from this distribution, and the running kernel is not one.")
    c(YELLOW, '⚠', "Nothing was installed.")


def _kernel_packages_needed_for(packages):
    """Kernel, boot or DKMS packages apt would add to install `packages` (a dry
    run after refreshing the package lists). [] when there are none or apt
    cannot tell."""
    run(sudo(f"apt-get {_APT_LOCK} update -qq"), timeout=None)
    rc, sim = run(f"apt-get -s --no-install-recommends install {packages}",
                  timeout=None, capture=True)
    if rc != 0:
        return []
    inst, _ = _apt_plan(sim)
    return [p for p in inst if p.startswith(_RISKY_PREFIXES) or p.endswith('-dkms')]


def kernel_has_wireguard():
    """True when the running kernel has WireGuard built in or as a module."""
    rel = os.uname().release
    if Path('/sys/module/wireguard').exists():
        return True
    for f in ('modules.builtin', 'modules.dep'):
        try:
            if 'wireguard' in Path(f'/lib/modules/{rel}/{f}').read_text(errors='ignore'):
                return True
        except OSError:
            continue
    rc, _ = run(['modinfo', 'wireguard'], capture=True)
    return rc == 0


def apt_install_deb(deb_path):
    """Install a local .deb with apt, after showing what else apt would change.

    Replaces `dpkg -i` + `apt-get install -f -y`. apt resolves the dependencies
    in one step; a simulation runs first. A plan that installs a kernel, a
    boot loader or a DKMS module stops the install (the toolkit never installs
    one); a plan that removes anything is shown and needs an explicit yes. No time limit: a slow mirror must not leave dpkg running behind
    the installer's back."""
    deb = str(Path(deb_path).resolve())

    c(CYAN, '·', "Refreshing package lists...")
    rc, _ = run(sudo(f"apt-get {_APT_LOCK} update -qq"), timeout=None)
    if rc != 0:
        c(YELLOW, '⚠', "apt-get update reported errors — continuing with the lists already present.")

    rc, sim = run(f"apt-get -s --no-install-recommends install '{deb}'", timeout=None, capture=True)
    if rc != 0:
        c(RED, '✗', "apt cannot resolve the node's dependencies on this system:")
        for line in (sim or '').splitlines()[-8:]:
            print(f"    {line}")
        c(CYAN, '·', "Nothing was installed.")
        return False

    inst, remv = _apt_plan(sim)
    risky, removals = _risky_changes(inst, remv)
    others = [p for p in inst if p not in risky]
    if others:
        c(CYAN, '·', f"apt will also install: {', '.join(others)}")
    if risky:
        _explain_kernel_stop(risky)
        return False
    if removals:
        print()
        c(YELLOW, '⚠', "To install the node, apt also wants to REMOVE:")
        for p in removals:
            print(f"    {p}")
        print()
        c(CYAN, '·', "If unsure, answer N and ask for help — nothing will be changed.")
        val = ask("Remove these and install the node? [y/N]:", options=['y', 'Y', 'n', 'N', ''], default='n')
        if val.lower() != 'y':
            c(YELLOW, '⚠', "Node install cancelled — your system was not changed.")
            return False

    # N9 (v1.4.87): the package asks for this itself, in a dialog that appeared
    # without warning in the middle of the apt output. Say it first; the answer
    # stays the operator's.
    c(CYAN, '·', "The node package asks you to accept Mysterium's terms and conditions")
    c(CYAN, '·', "during the install (a text or blue dialog). Read them and answer yes")
    c(CYAN, '·', "to continue — no answers the install off.")
    c(CYAN, '→', "Installing the node package (this can take a few minutes)...")
    rc, _ = run(sudo(f"apt-get {_APT_LOCK} install -y --no-install-recommends '{deb}'"), timeout=None)
    if rc != 0:
        c(RED, '✗', "Package install failed — see the apt output above.")
        c(CYAN, '·', "When apt says a package was left unconfigured, fix the cause it names,")
        c(CYAN, '·', "then finish with: sudo dpkg --configure -a")
        return False
    c(GREEN, '✓', "Node package installed.")
    return True


def detect_container():
    """Return the container type this is running in, or '' on bare metal / a VM.

    Mysterium's own install.sh already guards its kernel-header step:

        if [[ "$container" != "docker" ]]; then
            apt install -y "linux-headers-$(uname -r)"
        fi

    But `container` is never set inside that script — it comes from the
    environment, and only Docker images set it to `docker`. An LXD container
    such as ChromeOS/FydeOS Penguin sets `container=lxc`, so the guard misses
    and the script installs kernel headers for a kernel that does not belong to
    the container. `uname -r` there is the host's ChromeOS kernel, for which no
    Debian header package exists, and with `set -e` at the top the install stops
    part-way. `apt install wireguard` then pulls in dkms, which compiles against
    a kernel that is not there and triggers update-initramfs. What is left is a
    half-configured dpkg that blocks every later apt operation — an install that
    takes the machine's package manager with it.

    Detection order matters: systemd-detect-virt is authoritative when present,
    the environment variable is what install.sh itself reads, and /proc/1/cgroup
    is the fallback for systems with neither.
    """
    rc, out = run(['systemd-detect-virt', '--container'], capture=True)
    if rc == 0 and out and out != 'none':
        return out.strip()
    env = os.environ.get('container', '').strip()
    if env:
        return env
    try:
        with open('/proc/1/cgroup') as f:
            blob = f.read()
        for marker in ('docker', 'lxc', 'kubepods', 'containerd'):
            if marker in blob:
                return marker
    except Exception:
        pass
    return ''


def _container_env():
    """Environment for install.sh that makes it skip the kernel-header step.

    Setting `container=docker` is not a lie about what we are running in — it is
    the only value that script tests for, and skipping kernel headers is exactly
    the right behaviour in any container. A container shares the host kernel; it
    has no business installing headers for it, and no way to build modules
    against it.
    """
    env = dict(os.environ)
    env['container'] = 'docker'
    return env


# ── Distro detection ──────────────────────────────────────────────────────────
def detect_distro():
    info = {'id': 'unknown', 'id_like': '', 'pretty': 'Linux', 'version': ''}
    try:
        with open('/etc/os-release') as f:
            for line in f:
                if '=' in line:
                    k, v = line.strip().split('=', 1)
                    v = v.strip('"')
                    if k == 'ID':           info['id'] = v.lower()
                    elif k == 'ID_LIKE':    info['id_like'] = v.lower()
                    elif k == 'PRETTY_NAME': info['pretty'] = v
                    elif k == 'VERSION_ID':  info['version'] = v
    except Exception:
        pass
    return info

def get_pkg_manager(distro):
    """Return package manager name for the distro."""
    d = distro['id']
    like = distro['id_like']
    if d in ('debian', 'ubuntu', 'parrot', 'linuxmint', 'pop', 'elementary',
             'kali', 'raspbian', 'neon') or 'debian' in like or 'ubuntu' in like:
        return 'apt'
    if d in ('fedora',) or 'fedora' in like:
        return 'dnf'
    if d in ('rhel', 'centos', 'rocky', 'almalinux', 'ol') or 'rhel' in like:
        rc, _ = run(['dnf', '--version'], capture=True)
        return 'dnf' if rc == 0 else 'yum'
    if d in ('arch', 'manjaro', 'endeavouros', 'garuda') or 'arch' in like:
        return 'pacman'
    if d in ('alpine',):
        return 'apk'
    if d in ('opensuse-leap', 'opensuse-tumbleweed', 'sles') or 'suse' in like:
        return 'zypper'
    return 'unknown'

# ── Node detection ────────────────────────────────────────────────────────────
def detect_node():
    """Check if a node is already running. Returns (running, method, detail)."""
    rc, _ = run(['systemctl', 'is-active', 'mysterium-node'], capture=True)
    if rc == 0:
        return True, 'systemd', 'mysterium-node service is active'

    # v1.4.82: with sudo — without it a user outside the docker group never sees the container.
    rc, out = run(sudo(['docker', 'ps', '--filter', 'name=^myst$', '--format', '{{.Names}}']),
                  capture=True)
    if rc == 0 and out:
        return True, 'docker', f'Docker container: {out.splitlines()[0]}'

    rc, out = run(['pgrep', '-af', 'myst'], capture=True)
    if rc == 0 and out:
        skip_keywords = ['mysterium-toolkit', 'setup.sh', 'start.sh', 'setup_wizard',
                         'node_install', 'node_installer', 'dashboard.py', 'app.py']
        for line in out.splitlines():
            if any(kw in line for kw in skip_keywords):
                continue
            if 'mysterium' in line.lower() or '/myst' in line:
                return True, 'process', f'Process: {line[:60]}'

    try:
        urllib.request.urlopen('http://127.0.0.1:4050/healthcheck', timeout=2)
        return True, 'api', 'TequilAPI responding on port 4050'
    except Exception:
        pass

    return False, None, None

# ── Install methods ───────────────────────────────────────────────────────────

def install_apt(distro):
    """Native install via apt. On Debian 12/13 (no apt-key), uses direct .deb download."""
    header("APT Install — Debian / Ubuntu / Parrot / Kali")
    c(CYAN, '·', f"Detected: {distro['pretty']}")
    print()
    c(CYAN, '·', "The installer will run automatically. This may take 1-3 minutes.")
    print()
    val = ask("Continue? [Y/n]:", options=['y', 'Y', 'n', 'N', ''], default='y')
    if val.lower() == 'n':
        return False
    print()

    # Check if apt-key is available
    import shutil
    has_apt_key = shutil.which('apt-key') is not None

    ctype = detect_container()
    if ctype:
        c(YELLOW, '⚠', f"Running inside a {ctype} container.")
        c(CYAN, '·', "Kernel headers will be skipped — a container shares the host")
        c(CYAN, '·', "kernel and cannot build modules against it. Installing them")
        c(CYAN, '·', "anyway is what leaves dpkg half-configured and apt unusable.")
        print()

    if has_apt_key:
        # install.sh runs `apt install -y wireguard myst` with no dry run.
        risky = _kernel_packages_needed_for('wireguard')
        if risky:
            _explain_kernel_stop(risky)
            return False
        c(CYAN, '→', "Using official Mysterium install script...")
        rc, _ = run(
            "curl -sSf https://raw.githubusercontent.com/mysteriumnetwork/node/master/install.sh | bash",
            timeout=None,  # v1.4.79: never give up while apt or dpkg may still run
            env=_container_env() if ctype else None
        )
        if rc == 0:
            time.sleep(2)
            rc, _ = run(['systemctl', 'is-active', 'mysterium-node'], capture=True)
            if rc == 0:
                c(GREEN, '✓', "Mysterium node installed and running!")
                return True
            run(sudo('systemctl start mysterium-node'))
            time.sleep(3)
            rc, _ = run(['systemctl', 'is-active', 'mysterium-node'], capture=True)
            if rc == 0:
                c(GREEN, '✓', "Service started!")
                return True

    # Debian 12/13: apt-key removed, PPA not supported — use direct .deb
    c(CYAN, '→', "Downloading latest .deb directly from GitHub releases...")
    return _install_deb_direct()


def _install_deb_direct():
    """Download latest .deb directly from GitHub releases — auto-detects architecture."""
    arch = node_arch()
    if not arch:
        import platform
        c(RED, '✗', f"No Mysterium .deb exists for this system ({platform.machine()}).")
        c(CYAN, '·', "Use the Docker install, or see https://github.com/mysteriumnetwork/node/releases")
        return False
    c(CYAN, '·', f"Architecture: {arch}")
    c(CYAN, '·', "Fetching latest release from GitHub...")

    try:
        url = "https://api.github.com/repos/mysteriumnetwork/node/releases/latest"
        req = urllib.request.Request(url, headers={'User-Agent': 'mysterium-toolkit'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())

        version = data.get('tag_name', 'unknown')
        c(CYAN, '·', f"Latest version: {version}")

        # Look for matching .deb — name format: myst_linux_amd64.deb
        deb_url = None
        for asset in data.get('assets', []):
            name = asset['name']
            if name.endswith(f'_{arch}.deb') and 'myst' in name:
                deb_url = asset['browser_download_url']
                c(CYAN, '·', f"Found: {name}")
                break

        if not deb_url:
            c(RED, '✗', f"No .deb found for arch={arch} in release {version}.")
            c(CYAN, '·', f"Check manually: https://github.com/mysteriumnetwork/node/releases")
            return False

        fd, tmp = tempfile.mkstemp(suffix='.deb')
        os.close(fd)
        c(CYAN, '·', f"Downloading {deb_url} ...")
        rc, _ = run(f"curl -fsSL '{deb_url}' -o {tmp}", timeout=120)
        if rc != 0:
            c(RED, '✗', "Download failed.")
            return False

        try:
            ok = apt_install_deb(tmp)
        finally:
            os.unlink(tmp)
        if not ok:
            return False

        # v1.4.80: no `sudo myst service --agreed-terms-and-conditions` here. That
        # starts a second node as root in the foreground, with its own identity in
        # /root/.mysterium, until the timeout kills it. The package's own unit
        # already passes --agreed-terms-and-conditions and post-install starts it.
        run(sudo("systemctl enable --now mysterium-node"), timeout=15)
        if not _service_active():
            c(RED, '✗', "The package is installed, but the node did not start.")
            c(CYAN, '·', "Check: sudo journalctl -u mysterium-node -n 30 --no-pager")
            return False
        _note_updater()
        return True

    except Exception as e:
        c(RED, '✗', f"Direct .deb install failed: {e}")
        return False


def _note_updater():
    """T15 (v1.4.87): the package enables myst-updater, which installs updates
    only from Mysterium's Ubuntu PPA. A .deb installed without that repository
    leaves an updater that fails on every run. Say so; change nothing."""
    try:
        found = False
        for p in [Path('/etc/apt/sources.list')] + list(Path('/etc/apt/sources.list.d').glob('*')):
            try:
                if 'mysteriumnetwork' in p.read_text(errors='ignore'):
                    found = True
                    break
            except OSError:
                continue
        if found:
            return
    except Exception:
        return
    print()
    c(YELLOW, '⚠', "The node's own updater (myst-updater) installs updates only from")
    c(CYAN, '·', "Mysterium's Ubuntu PPA, which this system does not use. It will log a")
    c(CYAN, '·', "failure on each run and the node will not update itself.")
    c(CYAN, '·', "The toolkit dashboard shows a new node version in the Node Status card,")
    c(CYAN, '·', "with a button that installs it from GitHub.")


def install_docker():
    """Install Mysterium node via Docker."""
    header("Docker Install")

    # Check Docker is available
    rc, docker_ver = run(['docker', '--version'], capture=True)
    if rc != 0:
        c(YELLOW, '⚠', "Docker not found. Installing Docker first...")
        install_docker_engine()
        rc, docker_ver = run(['docker', '--version'], capture=True)
        if rc != 0:
            c(RED, '✗', "Docker install failed. Install Docker manually: https://docs.docker.com/engine/install/")
            return False

    c(GREEN, '✓', f"Docker found: {docker_ver}")
    print()

    # v1.4.82: the container ran with `-p 4449:4449` in Docker's bridge network.
    # The node image needs the host network (WireGuard interfaces, NAT discovery,
    # its UDP port range), docker needs root for a user outside the docker group,
    # an existing container was stopped and removed without a word, and the
    # container's log grew without limit.
    c(CYAN, '·', "This will create a Docker container named 'myst' with:")
    print(f"    · Host networking (--net host) — the node needs it for WireGuard")
    print(f"    · Volume 'myst-data' for persistent storage (identity and settings)")
    print(f"    · NET_ADMIN capability (required for WireGuard)")
    print(f"    · Log size capped at 3 × 10 MB")
    print()

    val = ask("Continue? [Y/n]:", options=['y', 'Y', 'n', 'N', ''], default='y')
    if val.lower() == 'n':
        return False

    # An existing container is replaced only with the operator's consent.
    rc, existing = run(sudo(['docker', 'ps', '-a', '--filter', 'name=^myst$', '--format', '{{.Names}} {{.Status}}']),
                       capture=True)
    replace_existing = rc == 0 and bool(existing.strip())
    if replace_existing:
        print()
        c(YELLOW, '⚠', f"A container named 'myst' already exists: {existing.strip()}")
        c(CYAN, '·', "Replacing it stops that node. Its data in the 'myst-data' volume is kept.")
        val = ask("Replace the existing container? [y/N]:", options=['y', 'Y', 'n', 'N', ''], default='n')
        if val.lower() != 'y':
            c(YELLOW, '⚠', "Docker install cancelled — the existing container was not touched.")
            return False

    # Pull image
    c(CYAN, '→', "Pulling Mysterium node image...")
    rc, _ = run(sudo("docker pull mysteriumnetwork/myst:latest"), timeout=None)
    if rc != 0:
        c(RED, '✗', "Failed to pull Docker image. Check your internet connection.")
        return False
    c(GREEN, '✓', "Image pulled.")

    if replace_existing:
        run(sudo("docker rm -f myst"), timeout=60)

    # Run container
    c(CYAN, '→', "Creating and starting container...")
    cmd = sudo(
        "docker run --cap-add NET_ADMIN --net host -d --name myst --restart=unless-stopped "
        "--log-opt max-size=10m --log-opt max-file=3 "
        "-v myst-data:/var/lib/mysterium-node "
        "mysteriumnetwork/myst:latest "
        "service --agreed-terms-and-conditions"
    )
    rc, _ = run(cmd, timeout=120)
    if rc != 0:
        c(RED, '✗', "Failed to start container.")
        return False

    time.sleep(5)
    rc, out = run(sudo("docker ps --filter name=^myst$ --format '{{.Status}}'"), capture=True)
    if 'Up' in out:
        c(GREEN, '✓', "Container is running!")
        c(CYAN, '·', "NodeUI: http://localhost:4449 — follow the onboarding there.")
        return True
    else:
        c(RED, '✗', "Container not running. Check: sudo docker logs myst")
        return False


def install_docker_engine():
    """Install Docker on Debian/Ubuntu."""
    distro = detect_distro()
    pkg = get_pkg_manager(distro)
    c(CYAN, '→', "Installing Docker Engine...")
    if pkg == 'apt':
        cmds = [
            sudo("apt-get update -qq"),
            sudo("apt-get install -y ca-certificates curl gnupg"),
            "curl -fsSL https://get.docker.com | sudo bash",
        ]
    else:
        cmds = ["curl -fsSL https://get.docker.com | sudo bash"]

    for cmd in cmds:
        run(cmd, timeout=300)
    run(sudo(f"usermod -aG docker {os.environ.get('USER', 'root')}"))


def install_script():
    """Install via the official Mysterium install script (Debian and Ubuntu based systems)."""
    header("Script Install — Official Mysterium Installer")

    c(CYAN, '·', "Uses the official install.sh from mysteriumnetwork/node on GitHub.")
    c(CYAN, '·', "For Debian and Ubuntu based systems only.")
    print()
    val = ask("Continue? [Y/n]:", options=['y', 'Y', 'n', 'N', ''], default='y')
    if val.lower() == 'n':
        return False

    ctype = detect_container()
    if ctype:
        c(YELLOW, '⚠', f"Running inside a {ctype} container.")
        c(CYAN, '·', "Kernel headers will be skipped — see the apt install path for why.")
        print()

    # install.sh runs `apt install -y wireguard myst` with no dry run.
    risky = _kernel_packages_needed_for('wireguard')
    if risky:
        _explain_kernel_stop(risky)
        return False
    print()
    c(CYAN, '→', "Running official install script...")
    print()
    rc, _ = run(
        "curl -sSf https://raw.githubusercontent.com/mysteriumnetwork/node/master/install.sh | sudo bash",
        timeout=None,  # v1.4.79: never give up while apt or dpkg may still run
        env=_container_env() if ctype else None
    )
    if rc == 0:
        run(sudo("systemctl enable --now mysterium-node"))
        if _service_active():
            c(GREEN, '✓', "Install complete — the node is running.")
            return True
        c(RED, '✗', "The script finished, but the node is not running.")
        c(CYAN, '·', "Check: sudo journalctl -u mysterium-node -n 30 --no-pager")
        return False
    c(RED, '✗', "Install script failed. Check your internet connection or try Docker install.")
    return False


def install_deb_manual():
    """Manual .deb download and install."""
    header("Manual .deb Install")

    c(CYAN, '·', "Downloads the latest .deb directly from GitHub releases.")
    print()

    # Try to get latest release URL
    latest_deb = None
    try:
        import json
        import urllib.request
        url = "https://api.github.com/repos/mysteriumnetwork/node/releases/latest"
        with urllib.request.urlopen(url, timeout=8) as r:
            data = json.loads(r.read())
        for asset in data.get('assets', []):
            name = asset['name']
            if name.endswith('.deb') and 'amd64' in name and 'myst_' in name:
                latest_deb = asset['browser_download_url']
                c(GREEN, '✓', f"Latest release: {name}")
                break
    except Exception:
        c(YELLOW, '⚠', "Could not auto-detect latest release.")

    if latest_deb:
        val = ask(f"Download and install {latest_deb.split('/')[-1]}? [Y/n]:",
                  options=['y', 'Y', 'n', 'N', ''], default='y')
        if val.lower() == 'n':
            latest_deb = None

    if not latest_deb:
        c(CYAN, '·', "Get .deb from: https://github.com/mysteriumnetwork/node/releases")
        latest_deb = ask("Paste .deb download URL or local file path:")
        if not latest_deb:
            return False

    with tempfile.TemporaryDirectory() as tmp:
        deb_name = latest_deb.split('/')[-1].split('?')[0] or 'myst.deb'
        local_path = Path(tmp) / deb_name

        if latest_deb.startswith('http'):
            c(CYAN, '→', f"Downloading {deb_name}...")
            try:
                urllib.request.urlretrieve(latest_deb, local_path)
                c(GREEN, '✓', "Downloaded.")
            except Exception as e:
                c(RED, '✗', f"Download failed: {e}")
                return False
        else:
            local_path = Path(latest_deb).expanduser().resolve()
            if not local_path.exists():
                c(RED, '✗', f"File not found: {local_path}")
                return False

        c(CYAN, '→', f"Installing {local_path.name}...")
        if not apt_install_deb(local_path):
            return False

        run(sudo("systemctl enable --now mysterium-node"))
        if _service_active():
            c(GREEN, '✓', "Node installed and running!")
            _note_updater()
            return True
        c(RED, '✗', "Installed, but the node did not start.")
        c(CYAN, '·', "Check: sudo journalctl -u mysterium-node -n 30 --no-pager")
        return False


def install_arch():
    """Install on Arch/Manjaro via AUR or manual."""
    header("Arch Linux Install")

    c(CYAN, '·', "Checking for yay/paru AUR helper...")
    has_yay  = shutil.which('yay')  is not None
    has_paru = shutil.which('paru') is not None

    if has_yay or has_paru:
        helper = 'yay' if has_yay else 'paru'
        c(GREEN, '✓', f"Found: {helper}")
        print()
        val = ask(f"Install mysterium-node from AUR via {helper}? [Y/n]:",
                  options=['y', 'Y', 'n', 'N', ''], default='y')
        if val.lower() != 'n':
            rc, _ = run(f"{helper} -S --noconfirm mysterium-node", timeout=300)
            if rc == 0:
                run(sudo("systemctl enable --now mysterium-node"))
                if _service_active():
                    c(GREEN, '✓', "Installed from AUR — the node is running.")
                    return True
                c(RED, '✗', "Installed from AUR, but the node did not start.")
                return False
    else:
        c(YELLOW, '⚠', "No AUR helper found (yay/paru).")

    c(CYAN, '·', "Falling back to Docker install...")
    return install_docker()


def install_alpine():
    """Install on Alpine Linux."""
    header("Alpine Linux Install")
    c(CYAN, '·', "Mysterium does not provide an Alpine APK package.")
    c(CYAN, '·', "Using Docker install instead (recommended on Alpine).")
    print()
    return install_docker()


# v1.4.81: no password step. It wrote tequilapi.auth.password with `myst config
# set`, which the node does not use to log in, and told the operator to remember
# the password for the toolkit. The password is set in NodeUI's onboarding.
def main(args=None):
    import argparse
    parser = argparse.ArgumentParser(description='Mysterium Node Installer')
    parser.add_argument('--install', action='store_true',
                        help='Jump directly to install method selection')
    parser.add_argument('--method', choices=['apt', 'docker', 'script', 'deb'],
                        help='Skip method selection')
    parser.add_argument('--detect', action='store_true',
                        help='Print running, stopped or none and exit (used by setup.sh)')
    opts = parser.parse_args(args)

    if opts.detect:
        # v1.4.87: one detection for setup.sh and the installer alike.
        running, method, detail = detect_node()
        if running:
            print(f"running\t{detail}")
        else:
            stopped = node_package_installed()
            print(f"stopped\t{stopped}" if stopped else "none\t")
        return True

    header("Mysterium Node Installer")

    distro = detect_distro()
    pkg    = get_pkg_manager(distro)

    c(CYAN, 'ℹ', f"Detected OS: {distro['pretty']}")
    c(CYAN, 'ℹ', f"Package manager: {pkg}")
    print()

    # Check if already installed
    running, method, detail = detect_node()
    if running:
        c(GREEN, '✓', f"Mysterium node already running ({method})")
        c(DIM,   ' ', detail)
        print()
        val = ask("Node is already installed. Reinstall? [y/N]:",
                  options=['y', 'Y', 'n', 'N', ''], default='n')
        if val.lower() != 'y':
            return True
    else:
        # N2 (v1.4.87): installed but stopped or restarting is not "no node".
        stopped = node_package_installed()
        if stopped:
            c(YELLOW, '⚠', f"A Mysterium node is installed but not running: {stopped}.")
            c(CYAN, '·', "Installing again would not fix that. Start it and look at its log:")
            c(CYAN, '·', "  sudo systemctl start mysterium-node")
            c(CYAN, '·', "  sudo journalctl -u mysterium-node -n 30 --no-pager")
            print()
            val = ask("Start the node now? [Y/n]:", options=['y', 'Y', 'n', 'N', ''], default='y')
            if val.lower() == 'n':
                return False
            run(sudo(['systemctl', 'start', 'mysterium-node']), timeout=30)
            if _service_active():
                c(GREEN, '✓', "The node is running.")
                return True
            c(RED, '✗', "The node did not start — its log above or in journalctl says why.")
            return False

    # Method selection. With --method the menu is not shown (N22, v1.4.87):
    # it was printed and then ignored.
    show_menu = not opts.method
    _p = print if show_menu else (lambda *a, **k: None)
    _p(f"  {BOLD}Choose installation method:{NC}")
    _p()

    options = {}
    num = 1

    # Recommended method per distro
    if pkg == 'apt':
        _p(f"  {CYAN}{num}{NC}. {BOLD}APT install{NC} (recommended for {distro['pretty']})")
        _p(f"     Installs the official Mysterium package with apt")
        options[str(num)] = ('apt', False)
        num += 1
    elif pkg in ('dnf', 'yum'):
        # v1.4.83: Mysterium publishes no RPM packages and its install script is
        # for Debian/Ubuntu only, so the old DNF option could only fail.
        _p(f"  {CYAN}{num}{NC}. {BOLD}Docker install{NC} (recommended for {distro['pretty']})")
        _p(f"     Mysterium publishes no RPM packages — Docker is the official route here")
        options[str(num)] = ('docker', False)
        num += 1
    elif pkg == 'pacman':
        _p(f"  {CYAN}{num}{NC}. {BOLD}AUR install{NC} (recommended for Arch)")
        options[str(num)] = ('arch', False)
        num += 1
    elif pkg == 'apk':
        _p(f"  {CYAN}{num}{NC}. {BOLD}Docker install{NC} (recommended for Alpine)")
        options[str(num)] = ('docker', False)
        num += 1

    _p(f"  {CYAN}{num}{NC}. {BOLD}Docker install{NC} — works on any Linux")
    _p(f"     Runs node in a container (isolated, easy to update)")
    options[str(num)] = ('docker', True)
    num += 1

    if pkg == 'apt':
        _p(f"  {CYAN}{num}{NC}. {BOLD}Manual .deb{NC} — download and install specific version")
        options[str(num)] = ('deb', False)
        num += 1

    if pkg == 'apt':
        _p(f"  {CYAN}{num}{NC}. {BOLD}Official script{NC} — curl | bash (Debian / Ubuntu)")
        options[str(num)] = ('script', False)
        num += 1

    _p(f"  {CYAN}0{NC}. Cancel")
    options['0'] = ('cancel', False)
    _p()

    if opts.method:
        method_key = opts.method
    else:
        choice = ask(f"Select (0-{num-1}):", options=list(options.keys()))
        method_key, _ = options[choice]

    if method_key == 'cancel':
        c(DIM, '·', "Install cancelled.")
        return False

    # Run chosen installer
    if method_key == 'apt':
        success = install_apt(distro)
        if not success and _NEEDS_KERNEL_PACKAGES:
            print()
            c(CYAN, '·', "The Docker install runs the official node image and needs no kernel package.")
            val = ask("Install the node with Docker instead? [Y/n]:",
                      options=['y', 'Y', 'n', 'N', ''], default='y')
            if val.lower() != 'n':
                success = install_docker()
    elif method_key == 'docker':
        success = install_docker()
    elif method_key == 'deb':
        success = install_deb_manual()
        if not success and _NEEDS_KERNEL_PACKAGES:
            print()
            c(CYAN, '·', "The Docker install runs the official node image and needs no kernel package.")
            val = ask("Install the node with Docker instead? [Y/n]:",
                      options=['y', 'Y', 'n', 'N', ''], default='y')
            if val.lower() != 'n':
                success = install_docker()
    elif method_key == 'script':
        success = install_script()
        if not success and _NEEDS_KERNEL_PACKAGES:
            print()
            c(CYAN, '·', "The Docker install runs the official node image and needs no kernel package.")
            val = ask("Install the node with Docker instead? [Y/n]:",
                      options=['y', 'Y', 'n', 'N', ''], default='y')
            if val.lower() != 'n':
                success = install_docker()
    elif method_key == 'arch':
        success = install_arch()
    elif method_key == 'alpine':
        success = install_alpine()
    else:
        success = install_script()

    if success:
        print()
        # v1.4.83: no services are started here. The node starts its own defaults
        # (scraping, data_transfer, dvpn, monitoring); the public VPN service is
        # the operator's choice in NodeUI. The removed step also started
        # wireguard and noop before the onboarding and wrote active-services to
        # the invoking user's config, which the node service does not read.
        c(GREEN, '✓', "Node install complete!")
        print()
        c(CYAN, '·', "━" * 55)
        c(CYAN, '·', "IMPORTANT: Complete your node setup in the browser:")
        print()
        c(CYAN, '·', "  1. Open the Node UI to claim it:")
        c(CYAN, '·', "     • On this machine:  http://localhost:4449")
        c(CYAN, '·', "     • Remote / VPS:     open an SSH tunnel first, then use localhost:")
        c(CYAN, '·', "         ssh -L 4449:127.0.0.1:4449 USER@THIS_SERVER_IP")
        c(CYAN, '·', "       then open http://localhost:4449 on your own computer.")
        c(CYAN, '·', "     NodeUI listens on this machine's own network address. On a VPS,")
        c(CYAN, '·', "     keep port 4449 closed in the firewall and use the SSH tunnel.")
        print()
        c(CYAN, '·', "  2. Follow the onboarding: accept the Terms & Conditions and")
        c(CYAN, '·', "     choose your own node password (it replaces the default)")
        c(CYAN, '·', "  3. Claim your node on mystnodes.com:")
        c(CYAN, '·', "     Settings → MMN API Key → paste your key")
        c(CYAN, '·', "  4. Set your payout wallet (beneficiary address)")
        print()
        c(CYAN, '·', "━" * 55)
        print()
        c(CYAN, '·', "Then return here and continue the toolkit setup wizard.")
    else:
        print()
        c(RED, '✗', "Node installation failed.")
        c(CYAN, '·', "Manual install docs: https://docs.mysterium.network/node-runners/node-ui/")
        c(CYAN, '·', "Docker install: https://docs.mysterium.network/node-runners/setup/docker/")

    return success


if __name__ == '__main__':
    try:
        result = main()
        sys.exit(0 if result else 1)
    except KeyboardInterrupt:
        print()
        print(f"\n  {YELLOW}⚠ Install cancelled.{NC}")
        sys.exit(1)
