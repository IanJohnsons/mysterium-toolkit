#!/usr/bin/env python3
"""
Mysterium Node Toolkit - Setup Wizard
=====================================
Interactive setup that tests connections and configures everything for you.
"""

import os
import sys
import json
import time
import requests
import base64
import subprocess
from pathlib import Path
from typing import Tuple


def detect_docker_myst():
    """Detect if Mysterium node is running in Docker. Returns (found, port, container_name) or (False, None, None)."""
    try:
        result = subprocess.run(
            ['docker', 'ps', '--format', '{{.ID}}\t{{.Image}}\t{{.Ports}}\t{{.Names}}'],
            capture_output=True, timeout=5, text=True
        )
        if result.returncode != 0:
            return False, None, None

        for line in result.stdout.strip().split('\n'):
            if not line.strip():
                continue
            parts = line.split('\t')
            if len(parts) < 4:
                continue
            cid, image, ports, name = parts[0], parts[1], parts[2], parts[3]
            if 'myst' in image.lower() or 'myst' in name.lower():
                # Parse port mapping: "0.0.0.0:4449->4449/tcp" → extract host port
                mapped_port = None
                if ports:
                    for mapping in ports.split(','):
                        mapping = mapping.strip()
                        if '4449' in mapping or '4050' in mapping:
                            # Format: 0.0.0.0:PORT->CONTAINER/tcp
                            if '->' in mapping and ':' in mapping:
                                host_part = mapping.split('->')[0]
                                mapped_port = int(host_part.split(':')[-1])
                                break
                return True, mapped_port, name
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return False, None, None

# Color codes for terminal output
class Colors:
    HEADER = '\033[96m'   # Cyan (matches web dashboard)
    OKBLUE = '\033[94m'
    OKCYAN = '\033[96m'
    OKGREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'

def print_header(text):
    """Print header in a box that fits the terminal"""
    try:
        tw = os.get_terminal_size().columns
    except OSError:
        tw = 80
    box_w = min(tw - 2, max(72, len(text) + 6))
    inner = box_w - 2  # inside the ║ ... ║
    print(f"\n{Colors.BOLD}{Colors.HEADER}╔{'═' * inner}╗{Colors.ENDC}")
    print(f"{Colors.BOLD}{Colors.HEADER}║ {text:<{inner - 2}} ║{Colors.ENDC}")
    print(f"{Colors.BOLD}{Colors.HEADER}╚{'═' * inner}╝{Colors.ENDC}\n")

def print_success(text):
    """Print success message"""
    print(f"{Colors.OKGREEN}✓ {text}{Colors.ENDC}")

def print_error(text):
    """Print error message"""
    print(f"{Colors.FAIL}✗ {text}{Colors.ENDC}")

def print_warning(text):
    """Print warning message"""
    print(f"{Colors.WARNING}⚠ {text}{Colors.ENDC}")

def _write_setup_json(config_json, path=None):
    """Write the wizard's answers into config/setup.json without losing the rest.

    Until v1.4.52 the wizard wrote its ten keys over the whole file, so a re-run
    dropped everything set elsewhere: TLS, server threads, pi_mode,
    fail2ban_managed and the retention saved in the Data Manager. Now the
    existing file is read and the wizard's keys are laid over it. A file that
    cannot be read is kept aside under a new name rather than lost. The write
    goes to a temporary file that is renamed over the original, with the
    original's permissions.
    """
    p = Path(path) if path is not None else Path('config/setup.json')
    merged, mode = {}, None
    if p.exists():
        mode = p.stat().st_mode & 0o7777
        try:
            existing = json.loads(p.read_text())
            if not isinstance(existing, dict):
                raise ValueError('not a JSON object')
            merged = existing
        except Exception as e:
            aside = p.with_name(f'{p.name}.unreadable-{time.strftime("%Y%m%d-%H%M%S")}')
            os.replace(p, aside)
            print(f'  ⚠ {p} could not be read ({e}); kept as {aside.name}, writing a new one')
    merged.update(config_json)
    tmp = p.with_name(f'.{p.name}.tmp-{os.getpid()}')
    try:
        with open(tmp, 'w') as f:
            f.write(json.dumps(merged, indent=2))
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return merged

def _hash_dashboard_password(plain: str) -> str:
    """Salted scrypt hash, in the same format app.py verifies against.

    Kept deliberately simple and dependency-free: hashlib is standard library, and
    the format string ('scrypt$<salt>$<key>', both base64) is parsed by
    _verify_password() in backend/app.py. Change one and the other must follow.
    """
    import hashlib
    salt = os.urandom(16)
    dk = hashlib.scrypt(plain.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return 'scrypt$' + base64.b64encode(salt).decode() + '$' + base64.b64encode(dk).decode()


def print_info(text):
    """Print info message"""
    print(f"{Colors.OKCYAN}{text}{Colors.ENDC}")

def input_text(prompt: str, default: str = "") -> str:
    """Get text input from user"""
    if default:
        prompt = f"{prompt} [{default}]: "
    else:
        prompt = f"{prompt}: "

    user_input = input(f"{Colors.OKBLUE}{prompt}{Colors.ENDC}").strip()
    return user_input if user_input else default

def input_choice(prompt: str, options: list) -> str:
    """Get choice from user"""
    print(f"\n{Colors.OKBLUE}{prompt}{Colors.ENDC}")
    for i, option in enumerate(options, 1):
        print(f"  {i}. {option}")

    while True:
        try:
            choice = int(input(f"\n{Colors.OKBLUE}Select (1-{len(options)}): {Colors.ENDC}"))
            if 1 <= choice <= len(options):
                return options[choice - 1]
            print_error(f"Please select a number between 1 and {len(options)}")
        except ValueError:
            print_error("Please enter a valid number")

def input_port(prompt: str, default: str = "4050") -> int:
    """Get and validate a port number"""
    while True:
        try:
            port_input = input_text(prompt, default)
            port = int(port_input)

            if 1 <= port <= 65535:
                return port
            else:
                print_error("Port must be between 1 and 65535")
        except ValueError:
            print_error(f"'{port_input}' is not a valid port number. Enter a number like {default}")
            print_info("(If you pasted your Mystnodes.com API key here, that's NOT what we need!)")
            print()

def test_tequilapi_connection(host: str, port: int, username: str, password: str) -> Tuple[bool, str]:
    """Test connection to TequilAPI and verify credentials.

    Strategy:
    1. POST /auth/authenticate with username+password → get JWT token (proper auth test)
    2. If that works, GET /healthcheck with the token → confirm version
    3. If /auth/authenticate returns 401 → wrong password, say so clearly
    4. /healthcheck alone is NOT a credential test — it may succeed even with wrong password
    """
    base = f"http://{host}:{port}"
    basic_headers = {
        'Authorization': f'Basic {base64.b64encode(f"{username}:{password}".encode()).decode()}'
    }

    try:
        # Step 1: Try JWT auth (newer nodes) — this actually verifies the password
        auth_resp = requests.post(
            f"{base}/auth/authenticate",
            json={"username": username, "password": password},
            headers={"Content-Type": "application/json"},
            timeout=5,
        )

        if auth_resp.status_code == 200:
            token = auth_resp.json().get("token", "")
            bearer = {"Authorization": f"Bearer {token}"} if token else basic_headers
        elif auth_resp.status_code == 401:
            return False, "Authentication failed — password is incorrect"
        else:
            # /auth/authenticate not available on this node version — fall back to Basic
            bearer = basic_headers

        # Step 2: GET /healthcheck to confirm node is running and get version
        hc = requests.get(f"{base}/healthcheck", headers=bearer, timeout=5)
        if hc.status_code == 200:
            version = hc.json().get("version", "unknown")
            return True, f"Connected! Node version: {version}"
        elif hc.status_code == 401:
            return False, "Authentication failed — password is incorrect"
        elif hc.status_code == 404:
            return False, "API endpoint not found — check host and port"
        else:
            return False, f"HTTP {hc.status_code}: {hc.reason}"

    except requests.exceptions.ConnectionError:
        return False, f"Cannot connect to {host}:{port} — node not running or wrong port"
    except requests.exceptions.Timeout:
        return False, "Connection timeout — node is not responding"
    except Exception as e:
        return False, f"Error: {str(e)}"


def setup_wizard():
    """Run the setup wizard (uses loop instead of recursion for retries)"""

    while True:
        result = _run_wizard_steps()
        if result:
            return True
        # If _run_wizard_steps returns False, the user chose to restart


def _run_wizard_steps() -> bool:
    """Execute all wizard steps. Returns True on success, False to restart."""

    print_header("Mysterium Node Toolkit - Setup Wizard")

    # Read setup mode from environment (set by setup.sh)
    import os as _os
    _setup_mode_env = _os.environ.get('TOOLKIT_SETUP_MODE', '1')
    _setup_mode_map = {'1': 'full', '2': 'fleet_master', '3': 'lightweight'}
    _setup_mode = _setup_mode_map.get(_setup_mode_env, 'full')

    # v1.4.87: setup.sh has already settled where the node is — on this machine
    # (modes 1 and 3) or nowhere (mode 2, a toolkit that only watches other
    # nodes). The old "where is your node" question here was the third time the
    # role was asked, and its "another machine" answer ran a remote-TequilAPI
    # mode that needed port 4050 open to the LAN.
    if _setup_mode == 'fleet_master':
        return _run_easy_wizard(local_node=False)
    return _run_easy_wizard(local_node=True)


def _check_registration(host: str, port: int, username: str, password: str) -> str:
    """The node identity's registration status ('Registered', 'Unregistered',
    'InProgress', ...) or '' when it cannot be read. v1.4.87: setup used to end
    with a node that was installed but never onboarded, and nothing said so."""
    try:
        r = requests.post(f"http://{host}:{port}/auth/authenticate",
                          json={"username": username, "password": password}, timeout=5)
        if r.status_code != 200:
            return ''
        hdr = {"Authorization": f"Bearer {r.json().get('token', '')}"}
        ids = requests.get(f"http://{host}:{port}/identities", headers=hdr, timeout=5)
        lst = (ids.json() or {}).get('identities') or [] if ids.status_code == 200 else []
        if not lst:
            return ''
        ident = lst[0].get('id', '')
        reg = requests.get(f"http://{host}:{port}/identities/{ident}", headers=hdr, timeout=5)
        if reg.status_code == 200:
            return reg.json().get('registration_status', '') or ''
    except Exception:
        pass
    return ''


def _run_easy_wizard(local_node: bool = True) -> bool:
    """The setup questions. local_node=False: this toolkit only watches other nodes
    (setup.sh choice 2) — no node connection to ask for."""
    print_header("Setup")
    config = {'local_node': local_node}

    if not local_node:
        print_info("No node on this machine: the dashboard starts in the fleet view,")
        print_info("where you add the toolkits on your node machines with ⊕ Add Node.")
        config.update({'node_host': 'localhost', 'node_port': 4050,
                       'node_username': 'myst', 'node_password': ''})
        return _ask_dashboard_and_save(config)

    print_info("Looking for the node on this machine...")
    print_info("")

    # Try common ports in order
    node_host = 'localhost'
    found_port = None
    found_version = None

    for port in [4050, 4449]:
        try:
            import requests as _req
            resp = _req.get(f"http://localhost:{port}/healthcheck", timeout=2)
            if resp.status_code == 200:
                found_port = port
                found_version = resp.json().get('version', 'unknown')
                break
        except Exception:
            pass

    if found_port:
        print_success(f"Node found on port {found_port}  (version {found_version})")
        config['node_host'] = 'localhost'
        config['node_port'] = found_port

        # Check if this node is a Docker container — affects password hint
        _docker_found, _docker_port, _docker_name = detect_docker_myst()
        _is_docker = _docker_found and (_docker_port == found_port or _docker_port is None)
        if _is_docker:
            config['docker_mode'] = True
            config['docker_container'] = _docker_name
    else:
        print_warning("The node on this machine does not answer on port 4050.")
        print_info("  Installed as a package:  sudo systemctl start mysterium-node")
        print_info("  Installed with Docker:   sudo docker start myst")
        print_info("")
        retry = input_choice("What now?", ["Check again", "Exit setup"])
        if retry.startswith("Check"):
            return False   # setup_wizard() runs the steps again
        sys.exit(1)

    # The node password. T12 (v1.4.87): three different secrets are in play and
    # two of them were both called "API key". Name each one.
    print_info("")
    print_info("The toolkit reads your node with the NodeUI password — the password")
    print_info("you chose in NodeUI's onboarding (http://<this machine>:4449).")
    print_info("It is not the MMN API key from mystnodes.com; that one is entered in")
    print_info("NodeUI itself and the toolkit never needs it.")
    if _is_docker:
        print_info(f"Docker container: {_docker_name}")
    print_info("")
    username = "myst"
    while True:
        password = input_text("NodeUI password", "")
        success, msg = test_tequilapi_connection(node_host, found_port, username, password)
        if success:
            print_success(msg)
            break
        print_warning(f"Login to the node failed: {msg}")
        again = input_choice("What now?", ["Enter the password again",
                                           "Continue without a working login (fix it later in config/setup.json)"])
        if not again.startswith("Enter"):
            break

    config['node_username'] = username
    config['node_password'] = password

    # N17 (v1.4.87): a node that is installed but not onboarded earns nothing.
    if success:
        while True:
            reg = _check_registration(node_host, found_port, username, password)
            if reg == 'Registered':
                print_success("Node identity is registered.")
                break
            print_warning(f"Node identity registration: {reg or 'unknown'}.")
            print_info("Finish the onboarding in NodeUI (http://<this machine>:4449):")
            print_info("accept the terms, set the password, claim the node on mystnodes.com")
            print_info("with your MMN API key and set your payout wallet. Registration can")
            print_info("take a few minutes after that.")
            again = input_choice("What now?", ["Check again", "Continue — I will finish it later"])
            if not again.startswith("Check"):
                break

    return _ask_dashboard_and_save(config)


def _ask_dashboard_and_save(config: dict) -> bool:
    """The questions about the dashboard itself, then save. Shared by both modes."""

    # Dashboard authentication
    print_info("")
    print_info("=" * 60)
    print_info("DASHBOARD LOGIN")
    print_info("=" * 60)
    print_info("")
    print_info("How do you want to log in to this dashboard?")
    print_info("")
    print_info("  1. Toolkit API key  — a long secret you paste in the login screen.")
    print_info("     A fleet master also uses it to read this toolkit.")
    print_info("     (Not the MMN API key from mystnodes.com.)")
    print_info("")
    print_info("  2. Admin + password — username is always: admin")
    print_info("")

    import secrets as _secrets
    auth_choice = input_choice(
        "Login method:",
        [
            "Toolkit API key (recommended — copy/paste, no typos)",
            "Admin + password (username: admin)"
        ]
    )

    if auth_choice.startswith("Toolkit API key"):
        api_key_input = input_text(
            "Toolkit API key (leave blank to generate one)", ""
        )
        if not api_key_input:
            api_key_input = _secrets.token_urlsafe(32)

        config['dashboard_api_key']    = api_key_input
        config['dashboard_auth_method'] = 'apikey'

        print_info("")
        print_info("=" * 60)
        print_info("  IMPORTANT — SAVE YOUR TOOLKIT API KEY")
        print_info("=" * 60)
        print_info("")
        print_success(f"  Toolkit API key: {api_key_input}")
        print_info("")
        print_info("  Login screen: paste this key exactly — do NOT type it.")
        print_info("  Store it in a password manager or secure note now.")
        print_info("  You can find it later in: .env  and  config/setup.json")
        print_info("=" * 60)
        print_info("")
        input("  Press Enter to continue...")

    else:
        dash_pass = input_text("Dashboard password (leave blank to auto-generate)", "")
        if not dash_pass:
            dash_pass = _secrets.token_urlsafe(16)

        config['dashboard_username']   = 'admin'
        # v1.4.36: the advanced path has hashed this since v1.4.6; this one kept
        # writing the password itself into setup.json and .env, which is where
        # most installs got it from. The plain value is shown once, below, and
        # then only the hash is stored.
        config['dashboard_password']   = _hash_dashboard_password(dash_pass) if dash_pass else ''
        config['dashboard_auth_method'] = 'userpass'

        print_info("")
        print_info("=" * 60)
        print_info("  IMPORTANT — SAVE YOUR CREDENTIALS")
        print_info("=" * 60)
        print_info("")
        print_success(f"  Username : admin")
        print_success(f"  Password : {dash_pass}")
        print_info("")
        print_info("  The login screen will ask for these credentials.")
        print_info("  Store the password now — it is saved as a hash, so it cannot")
        print_info("  be read back from .env or config/setup.json later.")
        print_info("=" * 60)
        print_info("")
        input("  Press Enter to continue...")

    config['update_interval'] = 10
    config['debug'] = False

    # Port — detect conflict and auto-suggest
    import socket as _sock
    def _port_free(p):
        try:
            s = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
            s.settimeout(1)
            result = s.connect_ex(('127.0.0.1', p))
            s.close()
            return result != 0
        except Exception:
            return True

    default_port = 5000
    if not _port_free(default_port):
        for _p in range(5001, 5020):
            if _port_free(_p):
                default_port = _p
                break
        print_warning(f"Port 5000 is already in use — suggesting port {default_port}")
        print_info("Press Enter to accept or type a different port number:")
        _port_input = input(f"  Dashboard port [{default_port}]: ").strip()
        if _port_input.isdigit():
            default_port = int(_port_input)

    config['dashboard_port'] = default_port

    # Auto-detect system timezone for easy mode
    import subprocess as _sp2, os as _os2
    _sys_tz2 = 'UTC'
    try:
        _sys_tz2 = _sp2.check_output(['timedatectl', 'show', '--property=Timezone', '--value'],
                                      text=True, stderr=_sp2.DEVNULL).strip() or 'UTC'
    except Exception:
        try:
            _sys_tz2 = _os2.readlink('/etc/localtime').split('zoneinfo/')[-1]
        except Exception:
            _sys_tz2 = 'UTC'
    config['timezone'] = _sys_tz2
    print_success(f"Timezone auto-detected: {_sys_tz2} (change in config/setup.json if needed)")

    # Optional wallet address
    print_info("")
    print_info("=" * 60)
    print_info("POLYGON WALLET ADDRESS (optional)")
    print_info("=" * 60)
    print_info("")
    print_info("This is the Polygon wallet where your settled MYST lands.")
    print_info("It is set in your node's own UI — the toolkit reads it from there.")
    print_info("Leave blank to skip — the dashboard auto-detects it from settlement history.")
    print_info("")
    ben = input_text("Polygon wallet address (0x...) — press Enter to skip", "")
    if ben and ben.startswith('0x') and len(ben) == 42:
        config['beneficiary_address'] = ben
        print_success(f"Saved: {ben[:8]}...{ben[-6:]}")
    else:
        config['beneficiary_address'] = ''
        if ben:
            print_warning("Invalid format — skipped. The dashboard will auto-detect it later.")

    # Polygonscan API key
    print_info("")
    print_info("=" * 60)
    print_info("POLYGONSCAN API KEY (optional but recommended)")
    print_info("=" * 60)
    print_info("")
    print_info("Used to show your on-chain MYST balance in real-time.")
    print_info("Without it: balance refreshes once per hour.")
    print_info("With it:    refreshes on demand after each settlement.")
    print_info("")
    print_info("Get a FREE key at: https://etherscan.io → My Account → API Keys")
    print_info("(Etherscan and Polygonscan share the same account)")
    print_info("")
    _poly_easy = input_text("Polygonscan API key — press Enter to skip", "")
    if _poly_easy and len(_poly_easy) >= 20:
        config['polygonscan_api_key'] = _poly_easy
        print_success("API key saved.")
    else:
        config['polygonscan_api_key'] = ''
        if _poly_easy:
            print_warning("Key too short — skipped. Add it later in config/setup.json.")

    # Pi detection — auto set log level to WARNING to reduce SD card writes
    _is_pi = False
    try:
        with open('/proc/cpuinfo') as _f:
            # One read: a second _f.read() returns '' and never matched 'BCM'.
            _cpuinfo = _f.read()
        _is_pi = 'Raspberry Pi' in _cpuinfo or 'BCM' in _cpuinfo
    except Exception:
        pass
    if not _is_pi:
        try:
            import subprocess as _sp_pi
            _model = _sp_pi.check_output(['cat', '/proc/device-tree/model'],
                                          text=True, stderr=_sp_pi.DEVNULL).strip()
            _is_pi = 'Raspberry Pi' in _model
        except Exception:
            pass

    if _is_pi:
        config['log_level'] = 'WARNING'
        config['pi_mode'] = True
        print_info("")
        print_success("Raspberry Pi detected — log level set to WARNING to reduce SD card writes.")
        print_info("  You can change this in the dashboard Settings → Pi Mode.")
    else:
        config['log_level'] = 'INFO'
        config['pi_mode'] = False

    return _save_config(config)



def _public_ipv4() -> str:
    """The first public IPv4 address on this machine's interfaces, or ''.
    Private, loopback, link-local, CGNAT (Tailscale) and the node's own tunnels
    do not count — the same rule setup.sh uses for its TLS suggestion."""
    import ipaddress
    import subprocess as _sp
    try:
        out = _sp.check_output(['ip', '-4', '-o', 'addr', 'show'], text=True,
                               stderr=_sp.DEVNULL, timeout=5)
    except Exception:
        return ''
    cgnat = ipaddress.ip_network('100.64.0.0/10')
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[1].startswith(('lo', 'myst')):
            continue
        try:
            ip = ipaddress.ip_address(parts[3].split('/')[0])
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip in cgnat:
            continue
        return str(ip)
    return ''


def _save_config(config: dict) -> bool:
    """Save .env and config/setup.json. Shared by easy and advanced wizard."""
    import os as _os
    _setup_mode_env = _os.environ.get('TOOLKIT_SETUP_MODE', '1')
    _setup_mode_map = {'1': 'full', '2': 'fleet_master', '3': 'lightweight'}
    if 'setup_mode' not in config:
        config['setup_mode'] = _setup_mode_map.get(_setup_mode_env, 'full')
    print_header("Saving Configuration")

    Path('config').mkdir(parents=True, exist_ok=True)
    Path('logs').mkdir(parents=True, exist_ok=True)

    # Create .env file
    env_content = f"""# Mysterium Node API Configuration
# NOTE: URL has no /api suffix - TequilAPI endpoints are at root (e.g. /healthcheck)
MYSTERIUM_NODE_API=http://{config['node_host']}:{config['node_port']}
MYSTERIUM_NODE_USERNAME={config['node_username']}
MYSTERIUM_NODE_PASSWORD={config['node_password']}

# Dashboard API Server
DASHBOARD_PORT={config['dashboard_port']}

# Dashboard Authentication
"""

    if config.get('dashboard_auth_method') == 'apikey':
        env_content += f"DASHBOARD_API_KEY={config['dashboard_api_key']}\n"
    elif config.get('dashboard_auth_method') == 'userpass':
        env_content += f"DASHBOARD_USERNAME={config['dashboard_username']}\nDASHBOARD_PASSWORD={config['dashboard_password']}\n"
    else:
        env_content += "ALLOW_NO_AUTH=true\n"

    env_content += f"""
# Monitoring Configuration
DEBUG={'true' if config.get('debug') else 'false'}
LOG_LEVEL={config.get('log_level', 'INFO')}
"""

    Path('.env').write_text(env_content)
    print_success(".env file created")

    # Wallet address (skip interactive prompt if already in config from easy mode)
    if 'beneficiary_address' not in config:
        print()
        print_header("On-Chain Wallet Address (optional)")
        print_info("Polygon wallet where settled MYST lands. Leave blank to skip.")
        print_info("Dashboard will auto-detect it from your settlement history.")
        print()
        ben_addr = input("  Beneficiary wallet address (0x...): ").strip()
        if ben_addr and ben_addr.startswith('0x') and len(ben_addr) == 42:
            config['beneficiary_address'] = ben_addr
            print_success(f"Saved: {ben_addr[:8]}...{ben_addr[-6:]}")
        else:
            config['beneficiary_address'] = ''
            if ben_addr:
                print_warning("Invalid format — skipped.")

    # Log level
    if 'log_level' not in config:
        print()
        print_header("Log Level")
        print_info("Controls how much detail is written to logs/backend.log")
        print_info("  1. Normal  — INFO level (recommended)")
        print_info("  2. Minimal — WARNING and above only (less disk usage)")
        print_info("  3. Verbose — DEBUG level (very detailed, for troubleshooting)")
        log_choice = input("  Select (1-3) [default: 1]: ").strip() or '1'
        level_map = {'1': 'INFO', '2': 'WARNING', '3': 'DEBUG'}
        config['log_level'] = level_map.get(log_choice, 'INFO')
        print_success(f"Log level: {config['log_level']}")

    # Polygonscan API key (skip if already in config)
    if 'polygonscan_api_key' not in config:
        print()
        print_header("Polygonscan API Key (optional)")
        print_info("Used to show your on-chain MYST balance. Without it: once/hour refresh.")
        print_info("Get a free key at https://etherscan.io → My Account → API Keys")
        print()
        poly_key = input("  API key (or press Enter to skip): ").strip()
        if poly_key and len(poly_key) >= 20:
            config['polygonscan_api_key'] = poly_key
            print_success("API key saved.")
        else:
            config['polygonscan_api_key'] = ''

    # MYST price — no setup needed, just inform the user
    print()
    print_header("MYST Token Price")
    print_info("Live MYST/EUR and MYST/USD prices are shown in the Earnings card.")
    print_info("Source: CoinPaprika (USD) + Frankfurter ECB rates (EUR) — both free, no account, no API key.")
    print_info("Price is fetched automatically and cached every 5 minutes.")

    # Build and write setup.json
    # S13 (v1.4.87): toolkit_mode decides whether devices on the local network
    # reach the dashboard without logging in ('local') or not ('remote'). It was
    # 'local' on every install with the node on this machine — a VPS included,
    # where the "local network" is the provider's data centre.
    _public = _public_ipv4()
    toolkit_mode = 'remote' if _public else 'local'
    config_json = {
        'node_host':             config['node_host'],
        'node_port':             config['node_port'],
        'dashboard_port':        config['dashboard_port'],
        'dashboard_auth_method': config.get('dashboard_auth_method', 'userpass'),
        'toolkit_mode':          toolkit_mode,
        'local_node':            bool(config.get('local_node', True)),
    }
    if _public:
        print_info(f"This machine has a public address ({_public}): every device must log in,")
        print_info("also on the local network (toolkit_mode: remote).")
    else:
        print_info("Only local-network addresses: devices on your own network open the")
        print_info("dashboard without logging in (toolkit_mode: local). Set toolkit_mode to")
        print_info("\"remote\" in config/setup.json to require a login everywhere.")

    if config.get('beneficiary_address'):
        config_json['beneficiary_address'] = config['beneficiary_address']
    if config.get('polygonscan_api_key'):
        config_json['polygonscan_api_key'] = config['polygonscan_api_key']
    if config.get('dashboard_auth_method') == 'apikey':
        config_json['dashboard_api_key'] = config.get('dashboard_api_key')
    # Save setup mode so backend knows if it's lightweight (Type 3)
    if config.get('setup_mode'):
        config_json['setup_mode'] = config['setup_mode']
    # Save timezone
    config_json['timezone'] = config.get('timezone', 'UTC')

    # NOTE (v1.3.3): no data_retention block is pre-written any more. All history is
    # kept indefinitely by default; the daily auto-prune only activates after the
    # operator explicitly saves retention in the Data Manager, which sets
    # data_retention_enabled: true in this file. Pre-writing defaults here made every
    # install look user-configured and re-enabled the prune nobody asked for.

    _write_setup_json(config_json)
    print_success("config/setup.json saved (settings the wizard does not ask about are kept)")

    # Summary
    print_header("Setup Complete!")

    if config.get('dashboard_auth_method') == 'apikey':
        print()
        print(f"{Colors.WARNING}{'='*60}{Colors.ENDC}")
        print(f"{Colors.WARNING}  IMPORTANT — SAVE YOUR API KEY NOW{Colors.ENDC}")
        print(f"{Colors.WARNING}{'='*60}{Colors.ENDC}")
        print(f"\n  {config.get('dashboard_api_key', '')}\n")
        print(f"{Colors.WARNING}  You will need this key to log into the dashboard.{Colors.ENDC}")
        print(f"{Colors.WARNING}  It is stored in config/setup.json — keep that file safe.{Colors.ENDC}")
        print()
        input(f"{Colors.OKBLUE}  → Press Enter once you have saved the API key...{Colors.ENDC}")
        print()
    elif config.get('dashboard_auth_method') == 'userpass':
        print()
        print(f"{Colors.WARNING}{'='*60}{Colors.ENDC}")
        print(f"{Colors.WARNING}  IMPORTANT — SAVE YOUR LOGIN CREDENTIALS{Colors.ENDC}")
        print(f"{Colors.WARNING}{'='*60}{Colors.ENDC}")
        # The password itself was shown once, above; only its hash is stored.
        print(f"\n  Username: {config.get('dashboard_username', 'admin')}")
        print("  Password: the one shown above")
        print()
        print(f"{Colors.WARNING}  You will need these to log into the dashboard.{Colors.ENDC}")
        print(f"{Colors.WARNING}  They are stored in config/setup.json — keep that file safe.{Colors.ENDC}")
        print()
        input(f"{Colors.OKBLUE}  → Press Enter once you have saved your credentials...{Colors.ENDC}")
        print()

    if config.get('polygonscan_api_key'):
        print(f"{Colors.OKGREEN}Polygonscan API key saved to config/setup.json{Colors.ENDC}")
    else:
        print(f"{Colors.WARNING}No Polygonscan API key — wallet balance refreshes once per hour.{Colors.ENDC}")
        print(f"  Get a free key at https://etherscan.io and add it to config/setup.json")
        print(f"  as \"polygonscan_api_key\": \"your_key_here\"\n")

    print(f"{Colors.OKBLUE}Configuration saved!{Colors.ENDC}")
    # The address to open is printed by setup.sh once the service runs (S12,
    # v1.4.87): only then are the scheme, port and reachable addresses known.
    print()

    return True


if __name__ == "__main__":
    try:
        setup_wizard()
        sys.exit(0)
    except KeyboardInterrupt:
        print_error("\nSetup cancelled")
        sys.exit(1)
    except Exception as e:
        print_error(f"Setup failed: {e}")
        sys.exit(1)
