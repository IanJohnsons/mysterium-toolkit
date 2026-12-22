"""
Mysterium Node Monitoring API Backend
====================================
Complete monitoring system that collects metrics from Mysterium Node TequilAPI.
Configured via setup wizard for easy user setup.
"""

import os
import re
import json
import copy
import time
import shutil
import socket
import sqlite3
import psutil
import subprocess
import requests
import base64
import hashlib
import hmac
import ipaddress
import ssl
import tempfile
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone, timedelta
from functools import wraps
from collections import deque
from threading import Thread, Lock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, request
from dotenv import load_dotenv

# System health module
import sys
sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
try:
    import system_health
except ImportError:
    system_health = None
# v1.4.60: every change made as root goes through the toolkit helper.
import privileged as _priv

# ============ VERSION ============
_VERSION_FILE = Path(__file__).parent.parent / 'VERSION'
APP_VERSION = _VERSION_FILE.read_text().strip() if _VERSION_FILE.exists() else 'unknown'

# ============ ENSURE DIRECTORIES EXIST ============
Path('logs').mkdir(parents=True, exist_ok=True)
Path('config').mkdir(parents=True, exist_ok=True)

# ============ PERSISTENT VPN TRAFFIC TRACKER ============
class VpnTrafficSnapshot:
    """Simple VPN traffic snapshot — NO persistent accumulation.

    Why: The old VpnTrafficTracker accumulated phantom data because myst* interfaces
    are ephemeral (created/destroyed per consumer). Each disconnect looked like a
    "counter reset" and inflated baselines.

    New approach:
    - "Today" and "Month" come from vnstat (if it tracks myst* interfaces)
    - If no vnstat, show psutil counters labeled "since service start"
    - Per-interface breakdown always from psutil (real-time, accurate)
    """
    _lock = Lock()

    @classmethod
    def get_snapshot(cls):
        """Return current psutil VPN counters as-is. No baseline magic."""
        with cls._lock:
            rx_total = 0
            tx_total = 0
            iface_details = {}
            try:
                per_nic = psutil.net_io_counters(pernic=True)
                for name, c in per_nic.items():
                    # v1.4.89: only the node's own tunnels, as in VPN_IFACE_PREFIXES
                    # (v1.4.87). wg*/tun* are the machine's own VPNs, not the node's.
                    if name.startswith('myst'):
                        rx_total += c.bytes_recv
                        tx_total += c.bytes_sent
                        iface_details[name] = {
                            'rx': c.bytes_recv,
                            'tx': c.bytes_sent,
                        }
            except Exception:
                pass
            return rx_total, tx_total, iface_details

# ============ LOGGING SETUP ============
_log_level_str = os.getenv('LOG_LEVEL', 'INFO').upper()
_log_level = getattr(logging, _log_level_str, logging.INFO)

# v1.4.2: rotate the log. A plain FileHandler grows without bound — one install
# reached 154 MB, which fail2ban then had to scan on every pass. 10 MB x 3
# backups caps the logs directory at roughly 40 MB.
_LOG_MAX_BYTES = int(os.getenv('LOG_MAX_BYTES', 10 * 1024 * 1024))
_LOG_BACKUP_COUNT = int(os.getenv('LOG_BACKUP_COUNT', 3))
Path('logs').mkdir(exist_ok=True)

# One-time cleanup for installs that predate rotation: an existing oversized log
# is rotated aside immediately rather than being appended to for another month.
try:
    _existing = Path('logs/backend.log')
    if _existing.exists() and _existing.stat().st_size > _LOG_MAX_BYTES:
        _existing.replace(Path('logs/backend.log.oversized'))
except Exception as _rot_e:
    # Swallowing this let an oversized log keep growing with nobody told — the
    # exact failure mode this rotation exists to prevent. logger is not
    # configured yet at this point in startup, so this goes to stderr, which
    # systemd captures into the journal.
    print(f'WARNING: could not rotate oversized backend.log: {_rot_e}', file=sys.stderr)

# v1.4.6: and then remove it once it has served its purpose. RotatingFileHandler
# manages .1, .2 and .3 but knows nothing about .oversized, so the file it sets
# aside is never touched again — one install carried 32 MB from August onwards.
# A week is long enough to read it after a rotation, and short enough that it does
# not quietly become the largest file in the directory.
try:
    _over = Path('logs/backend.log.oversized')
    if _over.exists():
        _age_days = (time.time() - _over.stat().st_mtime) / 86400
        if _age_days > 7:
            _size_mb = _over.stat().st_size / 1024 / 1024
            _over.unlink()
            logging.getLogger(__name__).warning(
                f"Removed logs/backend.log.oversized ({_size_mb:.0f} MB, "
                f"{_age_days:.0f} days old) — rotation never reclaimed it"
            )
except Exception:
    pass

_file_handler = RotatingFileHandler(
    'logs/backend.log', maxBytes=_LOG_MAX_BYTES,
    backupCount=_LOG_BACKUP_COUNT, encoding='utf-8')

logging.basicConfig(
    level=_log_level,
    format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    handlers=[
        _file_handler,
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ============ DATABASE MODULE IMPORTS ============
sys.path.insert(0, str(Path(__file__).parent))
try:
    from databases.quality_db import QualityDB
    logger.info("QualityDB loaded")
except Exception as e:
    logger.warning(f"QualityDB not available: {e}")
    QualityDB = None

try:
    from databases.system_metrics_db import SystemMetricsDB
    logger.info("SystemMetricsDB loaded")
except Exception as e:
    logger.warning(f"SystemMetricsDB not available: {e}")
    SystemMetricsDB = None

try:
    from databases.service_events_db import ServiceEventsDB
    logger.info("ServiceEventsDB loaded")
except Exception as e:
    logger.warning(f"ServiceEventsDB not available: {e}")
    ServiceEventsDB = None

try:
    from databases.data_manager import DataManager
    logger.info("DataManager loaded")
except Exception as e:
    logger.warning(f"DataManager not available: {e}")
    DataManager = None

# ============ LOAD ENVIRONMENT ============
load_dotenv()

# Load setup configuration
setup_config = {}
setup_config_path = Path('config/setup.json')

# Every write to setup.json goes through _update_setup_json(). Until v1.4.52 each
# writer read, merged and wrote in place on its own, and three of them carried on
# with an empty dict when the read failed — writing back a file that held one key
# and had lost the API key, auth and TLS settings, without a word.
_SETUP_JSON_LOCK = Lock()


class SetupConfigUnreadable(Exception):
    """setup.json exists but could not be read; nothing was written."""


def _update_setup_json(mutate, path=None):
    """Read setup.json, let mutate(d) change the dict in place, write it back.

    mutate may return False to say nothing changed; the file is then not rewritten.

    Refuses to write over a file it cannot read or parse (raises
    SetupConfigUnreadable) instead of replacing it with a partial dict. Writes to
    a temporary file in the same directory and renames it over the original, so a
    reader never sees half a file; the original's permissions (and owner, when
    running as root) are kept. Writers in this process are serialised by a lock.
    Returns the dict that was written.
    """
    p = Path(path) if path is not None else setup_config_path
    with _SETUP_JSON_LOCK:
        if p.exists():
            try:
                d = json.loads(p.read_text())
            except Exception as e:
                raise SetupConfigUnreadable(f'{p} could not be read ({e}) — nothing was changed')
            if not isinstance(d, dict):
                raise SetupConfigUnreadable(f'{p} does not hold a JSON object — nothing was changed')
            st = p.stat()
        else:
            d, st = {}, None
        if mutate(d) is False:
            return d          # the mutator found nothing to change: leave the file alone
        tmp = p.with_name(f'.{p.name}.tmp-{os.getpid()}')
        try:
            with open(tmp, 'w') as f:
                f.write(json.dumps(d, indent=2))
                f.flush()
                os.fsync(f.fileno())
            if st is not None:
                os.chmod(tmp, st.st_mode & 0o7777)
                if os.geteuid() == 0:
                    try:
                        os.chown(tmp, st.st_uid, st.st_gid)
                    except OSError:
                        pass
            os.replace(tmp, p)
        finally:
            if tmp.exists():
                tmp.unlink()
        return d
if setup_config_path.exists():
    try:
        with open(setup_config_path) as f:
            setup_config = json.load(f)
        logger.info("Loaded configuration from setup wizard")
    except Exception as e:
        logger.warning(f"Could not load setup config: {e}")

# ── Pi mode — reduce log writes on SD card systems ────────────────────────
# When pi_mode is enabled, the root logger is set to WARNING level.
# This eliminates ~90% of disk writes to logs/backend.log (INFO + DEBUG lines).
# All error and warning messages are still captured.
# pi_mode can be toggled live via POST /settings/pi-mode without restart.
PI_MODE: bool = bool(setup_config.get('pi_mode', False))
FAIL2BAN_MANAGED: bool = bool(setup_config.get('fail2ban_managed', True))

# ── TLS (v1.4.0) ─────────────────────────────────────────────────────────────
# Off by default so existing installs are unaffected by an update. When enabled,
# the dashboard and the fleet peer endpoints are served over HTTPS using a
# self-signed certificate generated by setup.sh. No domain, no Let's Encrypt and
# no reverse proxy are required — the fleet master pins the certificate instead
# of validating it against a certificate authority.
HTTPS_ENABLED: bool = bool(setup_config.get('https_enabled', False))

# v1.4.87: a toolkit installed with "no node on this machine" (setup.sh, choice 2)
# only watches other nodes. It starts in the fleet view, empty until the first
# node is added, and stays there when the last one is removed.
NO_LOCAL_NODE: bool = setup_config.get('local_node') is False
TLS_CERT: str = setup_config.get('tls_cert', 'config/tls/cert.pem')
TLS_KEY: str = setup_config.get('tls_key', 'config/tls/key.pem')

# Thread pool for the production WSGI server. 30 threads with a 200-deep accept
# queue handled 150 concurrent requests at a 13 ms median in testing, against
# 80 ms for the Flask development server. Pi mode uses fewer threads because each
# one costs stack memory and a Pi will never see that kind of concurrency.
CHEROOT_THREADS: int = int(setup_config.get('server_threads', 10 if PI_MODE else 30))
CHEROOT_QUEUE: int = int(setup_config.get('server_queue_size', 200))
if PI_MODE:
    logging.getLogger().setLevel(logging.WARNING)
    logger.warning("Pi mode active — log level set to WARNING to reduce SD card writes")


def log_result(msg):
    """Log an outcome that must stay visible even when INFO is suppressed.

    v1.4.5. Pi mode drops the root logger to WARNING, which is right for routine
    chatter but wrong for anything that changed data on disk: the v1.4.5 backfill
    claimed 24 orphaned snapshots on the Pi and said so at INFO, so the only proof
    it had run was querying the database by hand. Report at INFO where INFO is
    visible, at WARNING where it is not — the message is never lost.
    """
    logger.log(logging.INFO if logger.isEnabledFor(logging.INFO) else logging.WARNING, msg)


def _node_self_updater_state():
    """What the node's own update timer is doing — and whether it is getting anywhere.

    v1.4.6 read `systemctl is-active myst-updater.timer` plus MYST_UPDATER_ENABLED
    and reported a boolean. That boolean was true on two test nodes while the
    service failed on every single run, so the dashboard promised an update that
    could never arrive.

    The timer being active says nothing about the service succeeding. `myst-updater`
    only accepts a candidate that comes from the Mysterium PPA (origin
    LP-PPA-mysteriumnetwork-node, hosts ppa.launchpadcontent.net or
    ppa.mysterium.network — see updater/deb/parse.go in the node source). Two ways
    a run fails, both observed in the field:
      - no PPA source in APT at all -> "authenticated APT metadata for origin ...
        was not found", exit 1. Every run fails until the PPA is added.
      - a package not from the PPA with a higher version than the PPA's (a .deb
        installed by hand, a custom build) -> APT keeps it as candidate and the
        updater answers "candidate X is not supplied by the Mysterium node PPA",
        exit 1. This one ends by itself: once the PPA carries a higher version,
        that becomes the candidate and the next run installs it.
    Neither is a toolkit fault, but both must be visible. The timer runs every
    6 to 12 hours (OnUnitActiveSec=6h, RandomizedDelaySec=6h).

    `systemctl show` on the service carries the outcome of the last run and needs no
    root and no journal access. Returns a dict:
      state      'on' | 'failing' | 'off' | 'absent'
      last_run   ISO-ish timestamp of the last run, or ''
      exit_code  exit status of the last run, or None
    """
    state = {'state': 'absent', 'last_run': '', 'exit_code': None}

    try:
        rc = subprocess.run(['systemctl', 'is-active', 'myst-updater.timer'],
                            capture_output=True, text=True, timeout=5)
        if rc.stdout.strip() != 'active':
            return state
    except Exception:
        return state

    enabled = True
    try:
        p = Path('/etc/default/myst-updater')
        if p.exists():
            for line in p.read_text().split('\n'):
                line = line.strip()
                if line.startswith('MYST_UPDATER_ENABLED='):
                    enabled = line.split('=', 1)[1].strip().strip('"\'').lower() == 'true'
                    break
    except Exception:
        pass
    if not enabled:
        state['state'] = 'off'
        return state

    # Timer is running and the flag is on, so the only remaining question is whether
    # the last run achieved anything.
    state['state'] = 'on'
    try:
        rc = subprocess.run(
            ['systemctl', 'show', 'myst-updater.service',
             '-p', 'Result', '-p', 'ExecMainStatus', '-p', 'ExecMainExitTimestamp'],
            capture_output=True, text=True, timeout=5)
        props = {}
        for line in rc.stdout.split('\n'):
            if '=' in line:
                key, value = line.split('=', 1)
                props[key.strip()] = value.strip()
        state['last_run'] = props.get('ExecMainExitTimestamp', '')
        raw_status = props.get('ExecMainStatus', '')
        if raw_status.isdigit():
            state['exit_code'] = int(raw_status)
        # No run recorded yet is not a failure — a fresh install has simply not
        # reached its first cycle.
        if state['last_run']:
            result = props.get('Result', '')
            if result not in ('', 'success') or (state['exit_code'] or 0) != 0:
                state['state'] = 'failing'
    except Exception:
        pass
    return state


# Same two hosts and the same base path that the node's own updater accepts —
# updater/deb/parse.go, isAllowedRepositoryURL(). Anything else is not the
# Mysterium PPA as far as myst-updater is concerned, whatever it calls itself.
_MYST_PPA_HOSTS = ('ppa.launchpadcontent.net', 'ppa.mysterium.network')
_MYST_PPA_PATH = '/mysteriumnetwork/node/ubuntu'


def _apt_source_is_myst_ppa(line):
    """Whether an apt-cache policy source line points at the Mysterium PPA."""
    for host in _MYST_PPA_HOSTS:
        marker = 'https://' + host + _MYST_PPA_PATH
        if marker in line:
            return True
    return False


def _apt_myst_state():
    """What APT itself would install, and where it would get it.

    v1.4.7. Knowing that myst-updater fails is half an answer; the other half is in
    `apt-cache policy myst`, which is readable without root. Two shapes seen in the
    field:

      1. no Mysterium PPA line at all, so the updater stops at "authenticated APT
         metadata for origin ... was not found" before it looks at any version;
      2. a package not from the PPA ranking above the PPA's version, so APT keeps
         it as the candidate and the updater answers "candidate X is not supplied
         by the Mysterium node PPA" — until the PPA has a higher version.

    Returns None where apt does not exist — Arch and Alpine installs get no badge
    rather than a misleading empty one.

    reason: 'ok' | 'no_ppa_source' | 'local_package_outranks_ppa' | 'ppa_update_pending'

    The short fields drop the build suffix; the *_full fields keep it. Without the
    suffix a custom build and the PPA build of the same release both read "1.39.7",
    and the line "PPA has 1.39.7, you run 1.39.7" looks like a contradiction.
    """
    try:
        rc = subprocess.run(['apt-cache', 'policy', 'myst'],
                            capture_output=True, text=True, timeout=15)
    except FileNotFoundError:
        return None
    except Exception:
        return None
    if rc.returncode != 0 or 'Installed:' not in rc.stdout:
        return None

    installed = candidate = ''
    ppa_version = ''
    candidate_from_ppa = False
    current_version = None

    for raw in rc.stdout.split('\n'):
        line = raw.strip()
        if line.startswith('Installed:'):
            installed = line.split(':', 1)[1].strip()
            continue
        if line.startswith('Candidate:'):
            candidate = line.split(':', 1)[1].strip()
            continue
        fields = line.replace('***', '').split()
        # A version row: "<version> <priority>". A source row underneath it:
        # "<priority> <url> <suite>/<component> <arch> Packages".
        if len(fields) == 2 and fields[1].isdigit() and not fields[0].isdigit():
            current_version = fields[0]
            continue
        if fields and fields[0].isdigit() and _apt_source_is_myst_ppa(line):
            if current_version:
                if not ppa_version or _deb_version_key(current_version) > _deb_version_key(ppa_version):
                    ppa_version = current_version
                if current_version == candidate:
                    candidate_from_ppa = True

    if not ppa_version:
        reason = 'no_ppa_source'
    elif not candidate_from_ppa:
        reason = 'local_package_outranks_ppa'
    elif candidate == installed:
        reason = 'ok'
    else:
        reason = 'ppa_update_pending'

    return {
        'installed':   _deb_version_short(installed),
        'candidate':   _deb_version_short(candidate),
        'ppa_version': _deb_version_short(ppa_version),
        'installed_full':   installed,
        'candidate_full':   candidate,
        'ppa_version_full': ppa_version,
        'reason':      reason,
    }


def _apt_myst_state_cached():
    """`apt-cache policy` reads the APT lists from disk, so it is not free.

    Fifteen minutes: long enough that a dashboard left open does not re-read the
    package lists on every poll, short enough that adding the PPA and running
    `apt update` shows up while the operator is still looking at the screen.
    """
    cached = getattr(_apt_myst_state_cached, '_value', None)
    stamp = getattr(_apt_myst_state_cached, '_time', 0)
    if cached is not None and time.time() - stamp < 900:
        return cached
    value = _apt_myst_state()
    _apt_myst_state_cached._value = value
    _apt_myst_state_cached._time = time.time()
    return value


def _deb_version_short(version):
    """Strip the build suffix: '1.37.9+build24173085846+focal' -> '1.37.9'."""
    return str(version or '').split('+', 1)[0].strip()


def _deb_version_key(version):
    """Rough numeric ordering, only used to pick the highest PPA row on offer.

    `re` is not imported at module level in this file; the other users import it
    locally, so this one does too rather than adding a top-level import that would
    be easy to lose in a later merge.
    """
    import re as _re
    parts = _re.findall(r'\d+', _deb_version_short(version))
    return tuple(int(p) for p in parts[:4])


def local_provider_id():
    """This node's identity, for stamping database rows.

    v1.4.5. `_local_node_id` is only set once the slow tier has reached the node,
    so anything written before that lands with an empty provider_id and sits in a
    bucket of its own, apart from the rows that do carry the identity. The identity
    file holds the last known value across restarts and closes that gap — the same
    fallback already applied to the system metrics write path.
    """
    if _local_node_id:
        return _local_node_id
    try:
        if IDENTITY_FILE.exists():
            return IDENTITY_FILE.read_text().strip()
    except Exception:
        pass
    return ''

# ============ TIMEZONE ============
# All "today" and "this month" calculations use this timezone.
# Earnings snapshot timestamps stay in UTC — only display bucketing uses local tz.
#
# Priority: setup.json 'timezone' → OS /etc/localtime symlink → UTC
# Auto-detected timezone is written back to setup.json so it persists across restarts.
# After a git pull + restart the correct timezone is picked up automatically.

def _detect_system_tz() -> str:
    """Detect OS timezone from /etc/localtime symlink. Returns IANA name or 'UTC'."""
    try:
        import os as _os
        lt = _os.readlink('/etc/localtime')
        # Typical: /usr/share/zoneinfo/Europe/Brussels
        if 'zoneinfo/' in lt:
            tz = lt.split('zoneinfo/')[-1].strip('/')
            if tz:
                return tz
    except Exception:
        pass
    try:
        # Fallback: read /etc/timezone (Debian/Ubuntu)
        with open('/etc/timezone') as _f:
            tz = _f.read().strip()
            if tz:
                return tz
    except Exception:
        pass
    return 'UTC'

try:
    from zoneinfo import ZoneInfo
    _tz_name = setup_config.get('timezone') or ''
    _tz_source = 'config'
    if not _tz_name:
        _tz_name = _detect_system_tz()
        _tz_source = 'auto-detected'
        # Persist detected timezone to setup.json so it survives restarts/updates
        try:
            _tz_written = []
            def _set_tz(_d):
                if _d.get('timezone'):
                    return False
                _d['timezone'] = _tz_name
                _tz_written.append(True)
            _update_setup_json(_set_tz)
            if _tz_written:
                logger.info(f"Timezone auto-detected and saved to setup.json: {_tz_name}")
        except Exception as _save_e:
            logger.warning(f"Could not save timezone to setup.json: {_save_e}")
    TOOLKIT_TZ = ZoneInfo(_tz_name)
    logger.info(f"Toolkit timezone: {_tz_name} (source: {_tz_source})")
except Exception as _tz_e:
    from datetime import timezone as _dtz
    TOOLKIT_TZ = _dtz.utc
    logger.warning(f"Could not load timezone, falling back to UTC: {_tz_e}")

def local_now() -> datetime:
    """Current datetime in the configured toolkit timezone."""
    return datetime.now(TOOLKIT_TZ)

def local_today() -> str:
    """Today's date string (YYYY-MM-DD) in the configured toolkit timezone."""
    return local_now().strftime('%Y-%m-%d')

# ============ CONFIGURATION ============
node_host = setup_config.get('node_host', 'localhost')
node_port = setup_config.get('node_port', 4050)  # 4050 = TequilAPI default (bare metal/LXC)
node_api_from_env = os.getenv('MYSTERIUM_NODE_API', '')

# Multi-node support:
# Option 1: MYSTERIUM_NODE_APIS=http://localhost:4050,http://localhost:4051
# Option 2: MYSTERIUM_NODE_PORTS=4050,4051 (assumes localhost)
# Option 3: Single MYSTERIUM_NODE_API=http://localhost:4050 (backwards compatible)
# Option 4: setup_config node_ports: [4050, 4051]
# Option 5: nodes.json file (v3.0.0 — full multi-node fleet monitoring)

def _normalize_url(url):
    """Strip trailing /api suffix so we have clean base URL"""
    url = url.strip().rstrip('/')
    if url.endswith('/api'):
        url = url[:-4]
    return url


# ============ NODES.JSON FLEET SYSTEM (v3.0.0) ============
NODES_JSON_PATHS = [
    Path('nodes.json'),
    Path('config/nodes.json'),
    Path(os.getenv('NODES_JSON', 'nodes.json')),
]

MULTI_NODE_MODE = False
_nodes_json_path = None
_nodes_json_mtime = 0
_node_registry = []  # List of {id, label, url, username, password}

# ── Fleet safety copy (v1.4.59) ──────────────────────────────────────────────
# A fresh clone, setup's "Fresh install" or an rm -rf of the install directory
# took nodes.json with it, and the master then came up as a single node with
# nothing in the log to say a fleet had existed. A copy now lives outside the
# install directory, so it survives all three; setup offers it back, update.sh
# reports on it and the dashboard shows a Restore button. Same format as
# nodes.json itself (a byte copy), mode 600 — it holds the same keys.
_FLEET_BACKUP_FILE = Path.home() / '.config' / 'mysterium-toolkit' / 'nodes.json'
_fleet_backup_cache = {'mtime': None, 'info': None}
# v1.4.66: the certificates pinned for https:// nodes (config/tls/peers/<id>.pem)
# were not in the copy. After a reinstall and Restore fleet, nodes.json pointed
# at files that no longer existed and those nodes failed on TLS.
_FLEET_BACKUP_PEERS = _FLEET_BACKUP_FILE.parent / 'peers'
_PEER_CERT_DIR = Path('config/tls/peers')
# Its own root: the fleet is loaded — and this copy made — at import time,
# before _toolkit_root further down exists.
_FLEET_ROOT = Path(__file__).resolve().parent.parent


def _fleet_peer_certs(data):
    """Pinned certificate files a nodes.json names, limited to config/tls/peers/ —
    the only place the toolkit writes them. Relative to the install directory."""
    nodes = data if isinstance(data, list) else (data or {}).get('nodes', [])
    out = []
    for n in nodes if isinstance(nodes, list) else []:
        cert = n.get('tls_cert') if isinstance(n, dict) else None
        if not cert:
            continue
        p = Path(cert)
        if not p.is_absolute():
            p = _FLEET_ROOT / p
        try:
            p = p.resolve()
            p.relative_to((_FLEET_ROOT / _PEER_CERT_DIR).resolve())
        except (ValueError, OSError):
            continue
        out.append(p)
    return out


def _fleet_backup_certs(data):
    """Copy the pinned certificates next to the safety copy. Returns how many are
    stored; never raises."""
    stored = 0
    for p in _fleet_peer_certs(data):
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        dst = _FLEET_BACKUP_PEERS / p.name
        try:
            if not (dst.exists() and dst.read_bytes() == raw):
                _FLEET_BACKUP_PEERS.mkdir(parents=True, exist_ok=True)
                os.chmod(_FLEET_BACKUP_PEERS, 0o700)
                dst.write_bytes(raw)
                os.chmod(dst, 0o600)
            stored += 1
        except OSError as e:
            logger.warning(f"Could not copy pinned certificate {p.name} to {_FLEET_BACKUP_PEERS}: {e}")
    return stored


def _fleet_restore_certs(data):
    """Put pinned certificates back from the safety copy where they are missing.
    Returns (restored, missing names)."""
    restored, missing = 0, []
    for p in _fleet_peer_certs(data):
        if p.exists():
            continue
        src = _FLEET_BACKUP_PEERS / p.name
        try:
            raw = src.read_bytes()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
            os.chmod(p, 0o600)
            restored += 1
        except OSError:
            missing.append(p.name)
    return restored, missing


def _fleet_count_nodes(data):
    """Nodes the loader would accept: an entry with a toolkit_url or a url."""
    nodes = data if isinstance(data, list) else (data or {}).get('nodes', [])
    out = []
    for n in nodes if isinstance(nodes, list) else []:
        if isinstance(n, str):
            n = {'url': n}
        if isinstance(n, dict) and (n.get('toolkit_url') or n.get('url')):
            out.append(n)
    return out


def _fleet_backup_save(src):
    """Copy nodes.json to the safety copy. Never raises: a failed copy is logged
    as a warning (it must not break a save) and reported, not swallowed."""
    try:
        src = Path(src)
        raw = src.read_bytes()
        try:
            _fleet_backup_certs(json.loads(raw))
        except Exception as e:
            logger.warning(f"Pinned certificates not copied with the fleet safety copy: {e}")
        try:
            if _FLEET_BACKUP_FILE.exists() and _FLEET_BACKUP_FILE.read_bytes() == raw:
                return True
        except OSError:
            pass
        _FLEET_BACKUP_FILE.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(_FLEET_BACKUP_FILE.parent, 0o700)
        fd, tmp = tempfile.mkstemp(dir=str(_FLEET_BACKUP_FILE.parent), prefix='.nodes.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw)
            os.chmod(tmp, 0o600)
            os.replace(tmp, _FLEET_BACKUP_FILE)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        logger.info(f"Fleet safety copy updated: {_FLEET_BACKUP_FILE}")
        return True
    except Exception as e:
        logger.warning(f"Could not write the fleet safety copy {_FLEET_BACKUP_FILE}: {e} — "
                       f"a reinstall would lose the fleet configuration")
        return False


def _fleet_restore_info():
    """What the dashboard needs to offer a restore, or None.

    Offered only when this toolkit runs without a fleet while the safety copy
    holds at least one node — exactly the state a reinstall leaves behind. A
    fleet emptied on purpose through the UI writes an empty copy, so it is not
    offered back."""
    if MULTI_NODE_MODE:
        return None
    try:
        mtime = _FLEET_BACKUP_FILE.stat().st_mtime
    except OSError:
        return None
    if _fleet_backup_cache['mtime'] != mtime:
        info = None
        try:
            with open(_FLEET_BACKUP_FILE) as f:
                nodes = _fleet_count_nodes(json.load(f))
            if nodes:
                info = {
                    'nodes':    len(nodes),
                    'labels':   [str(n.get('label') or n.get('id') or '')[:40] for n in nodes[:6]],
                    'saved_at': datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M'),
                    'path':     str(_FLEET_BACKUP_FILE),
                }
        except Exception as e:
            logger.warning(f"Fleet safety copy {_FLEET_BACKUP_FILE} is unreadable: {e}")
        _fleet_backup_cache.update(mtime=mtime, info=info)
    return dict(_fleet_backup_cache['info']) if _fleet_backup_cache['info'] else None


def _load_nodes_json():
    """Load nodes.json if it exists. Returns list of node dicts or empty list.
    Format: [{"label": "My VPS", "url": "http://host:port"}, ...] or
            {"nodes": [{"label": ..., "url": ...}, ...]}
    """
    global _nodes_json_path, _nodes_json_mtime
    for p in NODES_JSON_PATHS:
        if p.exists():
            try:
                _st = p.stat()
                mtime = _st.st_mtime
                # v1.4.89: nodes.json holds the nodes' keys and passwords; an older
                # save left it readable for every user of the machine.
                if _st.st_mode & 0o077:
                    try:
                        os.chmod(p, 0o600)
                        logger.info(f"{p}: permissions set to 0600 (it holds the fleet's API keys)")
                    except OSError as _ce:
                        logger.warning(f"{p} is readable for other users and could not be "
                                       f"restricted: {_ce}")
                with open(p) as f:
                    data = json.load(f)
                nodes = data if isinstance(data, list) else data.get('nodes', [])
                result = []
                for i, n in enumerate(nodes):
                    if isinstance(n, str):
                        # Simple URL string
                        n = {'url': n}
                    # v1.4.53: a peer node needs only toolkit_url — the master never
                    # talks to a remote node's TequilAPI, which listens on that node's
                    # own 127.0.0.1. Requiring `url` silently dropped every node added
                    # through the fleet form without one: in nodes.json, in no view.
                    if not n.get('url') and not n.get('toolkit_url'):
                        logger.warning(f"nodes.json: skipping node '{n.get('id', i)}' — it has "
                                       f"neither a toolkit_url nor a url")
                        continue
                    # Skip template nodes — never installed by user
                    if 'REPLACE_WITH_NODE_IP' in n.get('url', '')                             or 'REPLACE_WITH_NODE_IP' in n.get('toolkit_url', '')                             or 'REPLACE_WITH_DASHBOARD_API_KEY' in n.get('toolkit_api_key', ''):
                        logger.info(f"nodes.json: skipping template node '{n.get('id', i)}' — placeholder values not replaced")
                        continue
                    raw_url = _normalize_url(n['url']) if n.get('url') else ''
                    # Auto-correct: port 4449 is the MystNodes UI, not TequilAPI (4050).
                    # Silently remap so existing nodes.json files work without manual editing.
                    if ':4449' in raw_url:
                        raw_url = raw_url.replace(':4449', ':4050')
                        logger.info(f"nodes.json: auto-corrected port 4449→4050 for node '{n.get('id', i)}'")
                    entry = {
                        'id': n.get('id', f'node{i}'),
                        'label': n.get('label', n.get('name', f'Node {i}')),
                        'url': raw_url,
                        'username': n.get('username', NODE_USERNAME),
                        'password': n.get('password', NODE_PASSWORD),
                    }
                    # Peer mode fields — must be preserved for toolkit-to-toolkit comms
                    if n.get('toolkit_url'):
                        entry['toolkit_url'] = _normalize_url(n['toolkit_url'])
                    if n.get('toolkit_api_key'):
                        entry['toolkit_api_key'] = n['toolkit_api_key']
                    if n.get('toolkit_username'):
                        entry['toolkit_username'] = n['toolkit_username']
                    if n.get('toolkit_password'):
                        entry['toolkit_password'] = n['toolkit_password']
                    # TLS fields (v1.4.0) — only meaningful when toolkit_url is https://
                    if n.get('tls_cert'):
                        entry['tls_cert'] = n['tls_cert']
                    if 'tls_verify' in n:
                        entry['tls_verify'] = bool(n['tls_verify'])
                    result.append(entry)
                if result:
                    _nodes_json_path = p
                    _nodes_json_mtime = mtime
                    logger.info(f"Loaded {len(result)} nodes from {p}")
                    # v1.4.59: keep the safety copy current — also for fleets that
                    # were written by hand or predate the copy.
                    _fleet_backup_save(p)
                else:
                    # v1.4.5: mtime was only recorded when nodes were found, so a file
                    # that is briefly empty or malformed stayed "changed" forever and
                    # the watcher reloaded it on every pass, silently.
                    _nodes_json_path = p
                    _nodes_json_mtime = mtime
                    logger.warning(f"{p} contains no usable nodes — fleet is empty")
                return result
            except Exception as e:
                logger.warning(f"Error loading {p}: {e}")
    return []


def _check_nodes_json_changed():
    """Hot-reload: check if nodes.json was modified, or appeared, since last load.

    _nodes_json_path is only set once a file has been found, so an install that
    started without nodes.json kept comparing against None and never noticed the
    file being created — the first node added by hand stayed invisible until a
    restart. The UI's Add Node route reloads the registry itself, which is why
    this only ever showed up when the file was written directly.
    """
    if _nodes_json_path and _nodes_json_path.exists():
        try:
            return _nodes_json_path.stat().st_mtime > _nodes_json_mtime
        except OSError:
            pass
        return False
    # No file seen yet — watch for one appearing.
    for p in NODES_JSON_PATHS:
        try:
            if p.exists():
                return True
        except OSError:
            continue
    return False


def reload_node_registry():
    """Reload node registry from nodes.json. Returns True if multi-node mode active.

    IMPORTANT: NODE_API_URLS is NOT overwritten with fleet node URLs.
    The local background_collector uses NODE_API_URLS to poll the local node only.
    Fleet nodes are collected separately by multi_node_background_collector.
    Mixing them causes metrics_cache to contain data from remote nodes.
    """
    global MULTI_NODE_MODE, _node_registry
    loaded = _load_nodes_json()
    if loaded:
        # v1.4.6: enabling TLS changes what this machine serves on port 5000, but
        # nothing revisits nodes.json. The fleet master's own entry is usually
        # http://localhost:5000, so the moment https_enabled went on it was talking
        # plain HTTP to a port that only speaks TLS — every card for the master
        # answered 502, while the other nodes were fine. Correct the scheme for
        # entries that point back at this host, and say so.
        if HTTPS_ENABLED:
            _self_hosts = {'localhost', '127.0.0.1', '::1', '[::1]'}
            try:
                for _a in psutil.net_if_addrs().values():
                    for _x in _a:
                        if getattr(_x, 'family', None) == socket.AF_INET and _x.address:
                            _self_hosts.add(_x.address)
            except Exception:
                pass
            for _n in loaded:
                _u = _n.get('toolkit_url', '')
                if not _u.lower().startswith('http://'):
                    continue
                _host = _u.split('://', 1)[1].split('/')[0].split(':')[0]
                if _host in _self_hosts:
                    _n['toolkit_url'] = 'https://' + _u[7:]
                    _n.setdefault('tls_verify', False)  # own self-signed cert
                    logger.warning(
                        f"Node {_n.get('id')!r} pointed at this host over http while "
                        f"https_enabled is on — using {_n['toolkit_url']} instead. "
                        f"Update config/nodes.json to make this permanent."
                    )
        _node_registry = loaded
        MULTI_NODE_MODE = True
        logger.info(f"Multi-node mode: {len(loaded)} nodes registered")
        # v1.4.78: removed nodes leave the fleet view now, not at the next restart.
        # Called at import too, before the caches exist — nothing to drop then.
        if '_per_node_metrics' in globals():
            _fleet_forget_removed()
        return True
    if NO_LOCAL_NODE:
        # Fleet view without nodes yet: the Add Node button lives there.
        _node_registry = []
        MULTI_NODE_MODE = True
    return False


# ============ SINGLE-NODE CONFIGURATION (unchanged) ============
NODE_API_URLS = []

# Node TequilAPI credentials — declared here so _load_nodes_json can use them as defaults
NODE_USERNAME = os.getenv('MYSTERIUM_NODE_USERNAME', 'myst')
NODE_PASSWORD = os.getenv('MYSTERIUM_NODE_PASSWORD', setup_config.get('node_password', 'mystberry'))

# Check for multi-node env vars first
multi_apis = os.getenv('MYSTERIUM_NODE_APIS', '')
multi_ports = os.getenv('MYSTERIUM_NODE_PORTS', '')
config_ports = setup_config.get('node_ports', [])

if multi_apis:
    NODE_API_URLS = [_normalize_url(u) for u in multi_apis.split(',') if u.strip()]
elif multi_ports:
    NODE_API_URLS = [f"http://{node_host}:{p.strip()}" for p in multi_ports.split(',') if p.strip()]
elif config_ports:
    NODE_API_URLS = [f"http://{node_host}:{p}" for p in config_ports]
elif node_api_from_env:
    NODE_API_URLS = [_normalize_url(node_api_from_env)]
else:
    NODE_API_URLS = [f"http://{node_host}:{node_port}"]

# v1.4.89: a toolkit set up without a node of its own (local_node: false) has no
# local node to read. With localhost:4050 in this list the collector, the session
# store and the identity reads asked a node that is not there, with warnings
# every two minutes. Every loop over this list is then simply empty.
if NO_LOCAL_NODE:
    NODE_API_URLS = []

# Try loading nodes.json — overrides all above if found
reload_node_registry()

# v1.4.59: no fleet, but a safety copy with nodes — a reinstall lost nodes.json.
# Until now this started as a single node without a single log line about it.
_restore_at_start = _fleet_restore_info()
if _restore_at_start:
    logger.warning(
        f"Fleet configuration missing: no usable config/nodes.json, but a saved copy with "
        f"{_restore_at_start['nodes']} node(s) from {_restore_at_start['saved_at']} exists at "
        f"{_restore_at_start['path']}. Running as a single node until it is restored — use "
        f"Restore fleet in the dashboard, or copy that file to config/nodes.json."
    )

# Keep single NODE_API_URL for backward compatibility (first node)
NODE_API_URL = NODE_API_URLS[0] if NODE_API_URLS else f"http://{node_host}:{node_port}"

API_KEY = os.getenv('DASHBOARD_API_KEY', setup_config.get('dashboard_api_key'))
USERNAME = os.getenv('DASHBOARD_USERNAME', setup_config.get('dashboard_username'))
PASSWORD = os.getenv('DASHBOARD_PASSWORD', setup_config.get('dashboard_password'))


def _hash_password(plain: str) -> str:
    """Hash a dashboard password with scrypt, salted, from the standard library.

    v1.4.6: the password was stored in plain text in setup.json and .env, compared
    directly, and printed on screen by the setup wizard. Anyone who could read the
    config — a backup, a stray chmod, a support paste — had the credential itself.
    scrypt needs no extra dependency and is deliberately slow, which is what makes
    a stolen hash worth little.
    """
    salt = os.urandom(16)
    dk = hashlib.scrypt(plain.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return 'scrypt$' + base64.b64encode(salt).decode() + '$' + base64.b64encode(dk).decode()


def _migrate_plaintext_password(plain: str) -> str:
    """Replace a plain-text dashboard password on disk with a salted hash.

    v1.4.6 hashed new passwords, but only along the advanced setup path. The easy
    path kept writing the password itself into config/setup.json and .env, so a
    large share of installs still hold the credential in readable form — found on
    an operator's machine where `grep DASHBOARD .env` printed his login. Nothing
    here changes how anyone logs in: _verify_password() accepts both forms, and
    the hash replaces the same value it was made from.

    Returns what the caller should use as PASSWORD from now on: the hash when a
    file was rewritten, the original value when there was nothing to migrate or
    nothing could be written.
    """
    if not plain or plain.startswith('scrypt$'):
        return plain
    hashed = _hash_password(plain)
    rewrote = []

    cfg = Path('config/setup.json')
    try:
        if cfg.exists():
            _hashed_here = []
            def _swap(_d):
                if _d.get('dashboard_password') != plain:
                    return False
                _d['dashboard_password'] = hashed
                _hashed_here.append(True)
            _update_setup_json(_swap, path=cfg)
            if _hashed_here:
                rewrote.append(str(cfg))
    except Exception as e:
        logger.warning(f"Could not hash the password in config/setup.json: {e}")

    env = Path('.env')
    try:
        if env.exists():
            lines = env.read_text().splitlines(keepends=True)
            out, hit = [], False
            for line in lines:
                if line.strip().startswith('DASHBOARD_PASSWORD=') and line.split('=', 1)[1].strip() == plain:
                    out.append(f'DASHBOARD_PASSWORD={hashed}\n')
                    hit = True
                else:
                    out.append(line)
            if hit:
                env.write_text(''.join(out))
                rewrote.append(str(env))
    except Exception as e:
        logger.warning(f"Could not hash the password in .env: {e}")

    if rewrote:
        # log_result, not logger.info: pi_mode drops the root logger to WARNING,
        # so on a Pi the only record that a credential on disk was rewritten was
        # invisible. Found the same evening the migration shipped — the operator
        # grepped for it and got nothing, on the one machine where it had run.
        log_result("Dashboard password was stored in plain text and has been replaced "
                   f"with a salted hash in {', '.join(rewrote)}. Your login is unchanged.")
        return hashed
    return plain


PASSWORD = _migrate_plaintext_password(PASSWORD)


def _verify_password(plain: str, stored: str) -> bool:
    """Check a password against either a hash or a legacy plain-text value.

    Existing installs keep working: a stored value without the scrypt prefix is
    compared directly, so nobody is locked out by upgrading. The comparison is
    constant-time in both branches — a plain-text comparison that returns early
    leaks the length and the matching prefix through timing.
    """
    if not stored or plain is None:
        return False
    if stored.startswith('scrypt$'):
        try:
            _, salt_b64, dk_b64 = stored.split('$', 2)
            salt = base64.b64decode(salt_b64)
            expected = base64.b64decode(dk_b64)
            dk = hashlib.scrypt(plain.encode(), salt=salt, n=16384, r=8, p=1,
                                dklen=len(expected))
            return hmac.compare_digest(dk, expected)
        except Exception as e:
            logger.warning(f"Password hash could not be read: {e}")
            return False
    return hmac.compare_digest(plain.encode(), stored.encode())
# v1.4.45: scrypt once per credential, not once per request.
#
# The dashboard sends Basic credentials with every fetch and a fleet master polls
# every few seconds, so with a hashed password each request ran scrypt
# (n=16384, r=8: 16 MB and ~45 ms on one x86 core, several times that on a Pi).
# Measured in a container: one request 51 ms, the 41st of 40 concurrent ones
# 1.78 s, against 1.6 ms for the same load without the hash. On a Pi in pi_mode
# (10 server threads) the pool fills with hashing and the login page hangs.
#
# A credential that verified once is remembered as an HMAC under a key that
# exists only in this process's memory, so the cache holds nothing that can be
# turned back into the password or checked offline. The stored hash is part of
# the HMAC input, so a password change invalidates every entry. Only successes
# are cached; a wrong password still pays for scrypt every time.
_AUTH_CACHE_KEY = os.urandom(32)
_auth_ok_cache = set()
_auth_ok_cache_lock = Lock()
_AUTH_CACHE_MAX = 64


def _basic_auth_ok(user, pwd):
    if user != USERNAME:
        return False
    tag = hmac.new(_AUTH_CACHE_KEY,
                   '\0'.join((user, pwd, PASSWORD or '')).encode(), hashlib.sha256).digest()
    with _auth_ok_cache_lock:
        if tag in _auth_ok_cache:
            return True
    if not _verify_password(pwd, PASSWORD):
        return False
    with _auth_ok_cache_lock:
        if len(_auth_ok_cache) >= _AUTH_CACHE_MAX:
            _auth_ok_cache.clear()
        _auth_ok_cache.add(tag)
    return True


ALLOW_NO_AUTH = os.getenv('ALLOW_NO_AUTH', 'false').lower() == 'true'

# Log auth source for debugging
_api_key_src = 'env' if os.getenv('DASHBOARD_API_KEY') else ('setup.json' if setup_config.get('dashboard_api_key') else 'none')
_pass_src = 'env' if os.getenv('DASHBOARD_PASSWORD') else ('setup.json' if setup_config.get('dashboard_password') else 'none')
if API_KEY:
    logger.info(f"Auth: API Key loaded from {_api_key_src} (last 6: ...{API_KEY[-6:]})")
elif USERNAME:
    logger.info(f"Auth: Username/Password loaded from {_pass_src} (user: {USERNAME})")

# Credentials plus toolkit_mode 'local' reads like a protected dashboard and is not
# one: require_auth lets every is_local_request() through, and in local mode that
# covers the whole RFC1918 network. Deliberate — this is a LAN monitoring tool — but
# invisible, so anyone who sets a password believes their dashboard is closed to the
# other devices in the house. Said once at startup and repeated in the banner below.
if (API_KEY or USERNAME) and str(setup_config.get('toolkit_mode', 'local')).lower() == 'local':
    logger.warning(
        "Auth is configured, but toolkit_mode is 'local', so any device on your local "
        "network reaches the dashboard without logging in. Set toolkit_mode to 'remote' "
        "in config/setup.json to require the credentials from everything except this machine."
    )

# If no auth configured at all, allow local-only access automatically
if not API_KEY and not USERNAME and not PASSWORD and not ALLOW_NO_AUTH:
    ALLOW_NO_AUTH = True
    logger.warning("No dashboard credentials configured — allowing local access only. Run setup wizard for remote access.")

PORT = int(os.getenv('DASHBOARD_PORT', setup_config.get('dashboard_port', 5000)))
DEBUG = os.getenv('DEBUG', 'false').lower() == 'true'
# UPDATE_INTERVAL: old setup.sh wrote 10 to .env — override that stale value.
# 3s backend collection ensures fresh data is always ready for 5s frontend polls.
_raw_interval = int(os.getenv('UPDATE_INTERVAL', 3))
UPDATE_INTERVAL = 3 if _raw_interval >= 10 else max(_raw_interval, 2)

# FLEET_POLL_INTERVAL (v1.3.8, tuned to 10s in v1.3.9): separate from UPDATE_INTERVAL on
# purpose — that constant governs how fast the LOCAL node's own metrics_cache refreshes
# for the 5s frontend poll, and its "force down to 3s" logic exists specifically to
# override a stale .env value from old setup.sh installs. Fleet peer polling
# (multi_node_background_collector, remote nodes only) is a different concern: the LIGHT
# poll (live status, speed, temps, sessions) benefits from staying reasonably fresh for
# anyone actively viewing a remote node's dashboard — 10s balances that against bandwidth
# (measured: ~2 GB/month per remote node at 10s vs ~168 MB/month at 60s, still ~35x below
# the pre-v1.3.8 cost of the OLD full-payload-every-3s design, which was ~68 GB/month and
# growing unbounded). The heavy history fields (earnings/traffic/uptime/logs) are on a
# separate, once-per-day cache regardless of this interval — see _get_node_heavy_data.
FLEET_POLL_INTERVAL = max(int(os.getenv('FLEET_POLL_INTERVAL', 10)), 5)
# v1.4.58: nodes are polled in parallel by this many workers. Serial polling with
# a stagger took 161 s per round for 100 nodes (10 hanging) on the test bench.
FLEET_POLL_WORKERS = max(1, int(setup_config.get('fleet_poll_workers', 4 if PI_MODE else 10)))

if MULTI_NODE_MODE:
    logger.info(f"=== MULTI-NODE MODE: {len(_node_registry)} nodes from nodes.json ===")
    for n in _node_registry:
        logger.info(f"  {n['id']}: {n['label']} → {n['url'] or n.get('toolkit_url', '')}")
else:
    logger.info(f"Single-node mode: {NODE_API_URLS}")
logger.info(f"Update Interval: {UPDATE_INTERVAL}s")
logger.info(f"Port: {PORT}")


def detect_environment():
    """Detect if running in Docker, LXC, Proxmox, or bare metal.
    Returns dict with 'type', 'details', and 'in_container'.

    Detection order:
      1. Proxmox host   — /etc/pve/.version or pve kernel
      2. LXC container  — /run/systemd/container, environ, cgroup v1/v2, marker files
      3. Docker         — /run/systemd/container, /.dockerenv, cgroup v1/v2
      4. Docker host    — docker daemon reachable from host
      5. bare_metal     — fallback
    """
    env = {'type': 'bare_metal', 'details': '', 'in_container': False}
    try:
        # ── 1. Proxmox host ───────────────────────────────────────────────────
        if os.path.exists('/etc/pve/.version'):
            env['type'] = 'proxmox_host'
            env['details'] = 'Proxmox VE host'
            return env
        try:
            with open('/proc/version', 'r') as f:
                if 'pve' in f.read().lower():
                    env['type'] = 'proxmox_host'
                    env['details'] = 'Proxmox VE kernel'
                    return env
        except Exception:
            pass

        # ── Read cgroup once (used by both LXC and Docker checks) ─────────────
        cgroup_text = ''
        try:
            with open('/proc/1/cgroup', 'r') as f:
                cgroup_text = f.read()
        except Exception:
            pass

        # ── 2. LXC container ──────────────────────────────────────────────────
        # /run/systemd/container is the most reliable indicator on systemd hosts
        try:
            with open('/run/systemd/container', 'r') as f:
                ct = f.read().strip().lower()
                if 'lxc' in ct:
                    env['type'] = 'lxc_container'
                    env['details'] = 'LXC container (systemd)'
                    env['in_container'] = True
                    return env
        except Exception:
            pass

        # container=lxc in /proc/1/environ (set by Proxmox LXC)
        try:
            with open('/proc/1/environ', 'rb') as f:
                environ_data = f.read().replace(b'\x00', b'\n').decode('utf-8', errors='ignore')
                if 'container=lxc' in environ_data:
                    env['type'] = 'lxc_container'
                    env['details'] = 'LXC container (environ)'
                    env['in_container'] = True
                    return env
        except Exception:
            pass

        # cgroup v1 string match
        if 'lxc' in cgroup_text:
            env['type'] = 'lxc_container'
            env['details'] = 'LXC container (cgroup v1)'
            env['in_container'] = True
            return env

        # cgroup v2 — check /sys/fs/cgroup for lxc marker
        try:
            with open('/sys/fs/cgroup/cgroup.controllers', 'r') as f:
                pass  # file exists → cgroup v2 active
            if os.path.exists('/dev/.lxc') or os.path.exists('/.lxc.conf') or os.path.exists('/run/.lxc'):
                env['type'] = 'lxc_container'
                env['details'] = 'LXC container (cgroup v2)'
                env['in_container'] = True
                return env
        except Exception:
            pass

        # Marker files fallback
        if os.path.exists('/.lxc.conf') or os.path.exists('/run/.lxc'):
            env['type'] = 'lxc_container'
            env['details'] = 'LXC container (marker)'
            env['in_container'] = True
            return env

        # ── 3. Docker container ───────────────────────────────────────────────
        # /run/systemd/container
        try:
            with open('/run/systemd/container', 'r') as f:
                ct = f.read().strip().lower()
                if 'docker' in ct:
                    env['type'] = 'docker_container'
                    env['details'] = 'Docker container (systemd)'
                    env['in_container'] = True
                    return env
        except Exception:
            pass

        # /.dockerenv marker (most common)
        if os.path.exists('/.dockerenv'):
            env['type'] = 'docker_container'
            env['details'] = 'Docker container'
            env['in_container'] = True
            return env

        # cgroup v1
        if 'docker' in cgroup_text or '/docker/' in cgroup_text:
            env['type'] = 'docker_container'
            env['details'] = 'Docker container (cgroup v1)'
            env['in_container'] = True
            return env

        # cgroup v2 — /proc/self/mountinfo contains docker overlay
        try:
            with open('/proc/self/mountinfo', 'r') as f:
                mi = f.read()
                if '/docker/' in mi or 'overlay' in mi:
                    # Only treat as docker if combined with other evidence
                    if not os.path.exists('/etc/hostname') or \
                       open('/etc/hostname').read().strip().isalnum():
                        env['type'] = 'docker_container'
                        env['details'] = 'Docker container (cgroup v2)'
                        env['in_container'] = True
                        return env
        except Exception:
            pass

        # ── 4. Docker host (daemon reachable) ─────────────────────────────────
        try:
            result = subprocess.run(['docker', 'ps', '-q'],
                                    capture_output=True, timeout=2)
            if result.returncode == 0:
                env['type'] = 'docker_host'
                env['details'] = 'Docker host'
        except Exception:
            pass

    except Exception:
        pass
    return env


RUNTIME_ENV = detect_environment()
logger.info(f"Runtime environment: {RUNTIME_ENV['type']} — {RUNTIME_ENV.get('details', '')}")

# ============ INITIALIZATION ============
# Serve built frontend from dist/ if it exists (production mode)
# Falls back gracefully when dist/ is not built yet (dev mode with Vite)
_toolkit_root = Path(__file__).resolve().parent.parent
_dist_dir     = _toolkit_root / 'dist'
_has_dist     = (_dist_dir / 'index.html').exists()

if _has_dist:
    app = Flask(__name__, static_folder=str(_dist_dir), static_url_path='')
    logger.info(f"Production mode: serving frontend from {_dist_dir}")
else:
    app = Flask(__name__)
    logger.info("Dev mode: frontend served by Vite dev server (run npm start)")

# v1.4.92: no CORS. The dashboard is served by this backend, so its requests are
# same-origin; the Vite dev server reaches it through its own proxy. The
# blanket CORS setup that stood here let any website read the answers, and flask-cors sent a header opening private
# networks to outside pages.


@app.after_request
def _security_headers(resp):
    """v1.4.92: keep the dashboard out of other sites' frames and scripts."""
    h = resp.headers
    h.setdefault('X-Frame-Options', 'DENY')
    h.setdefault('X-Content-Type-Options', 'nosniff')
    h.setdefault('Referrer-Policy', 'no-referrer')
    h.setdefault('Content-Security-Policy',
                 "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                 "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
                 "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
    return resp


# ── gzip for JSON answers — v1.4.65 ───────────────────────────────────────────
# The dashboard polls /metrics every few seconds and a fleet master fetches
# /peer/data from every node; both are JSON that compresses about 7:1 (measured:
# /peer/data 145 KB -> 19 KB). requests and every browser ask for gzip and unpack
# it themselves. Only JSON is compressed: static files and the event streams pass
# through untouched, and small answers are not worth the CPU.
_GZIP_MIN_BYTES = 1024


@app.after_request
def _gzip_json(response):
    try:
        if (response.direct_passthrough or response.is_streamed
                or response.status_code < 200 or response.status_code >= 300
                or 'Content-Encoding' in response.headers
                or response.mimetype != 'application/json'
                or 'gzip' not in (request.headers.get('Accept-Encoding') or '').lower()):
            return response
        body = response.get_data()
        if len(body) < _GZIP_MIN_BYTES:
            return response
        import gzip as _gzip
        packed = _gzip.compress(body, compresslevel=5)
        response.set_data(packed)
        response.headers['Content-Encoding'] = 'gzip'
        response.headers['Content-Length'] = str(len(packed))
        vary = response.headers.get('Vary', '')
        if 'accept-encoding' not in vary.lower():
            response.headers['Vary'] = (vary + ', ' if vary else '') + 'Accept-Encoding'
    except Exception as e:
        logger.debug(f'gzip skipped: {e}')
    return response


# Metrics storage
metrics_cache = {}
metrics_lock = Lock()
# v1.4.47: a small summary per cycle, not a deep copy of everything. The full
# copies (200 of them, one every UPDATE_INTERVAL, made while holding
# metrics_lock) were read by nothing but /history, which no client calls, and on
# a busy Pi held 2.0 GB and stalled every request waiting on the lock.
metrics_history = deque(maxlen=200)
SESSION_ITEMS_IN_POLL = 200
# v1.4.67: what a fleet summary poll leaves out, and how long a node page counts
# as open after its last poll. Measured with 100 nodes on a test bench: these
# three lists were 91% of every light poll, and only the node page reads them.
# The browser polls an open node page every 5 s; 30 s covers a slow phone
# without keeping the full poll going long after the page was closed.
SESSION_LISTS_NOT_IN_SUMMARY = ('items', 'active_items', 'observed_active')
FLEET_DETAIL_WINDOW = 30
# How long /fleet/node/<id> waits for a node's full poll when its page opens.
# The browser gives up on that request after 10 s.
FLEET_DETAIL_WAIT = 4
last_update_time = time.time()
node_status = {'connected': False, 'error': None}
peak_clients = 0  # Persistent peak tracker — highest connected count seen

# ============ TIERED COLLECTION ============
# Fast (every cycle ~5s): performance, live_connections, resources — psutil only
# Medium (every 120s): bandwidth, services, sessions, clients — TequilAPI calls
# Slow (every 600s / 10min): earnings, node_status — blockchain/identity data
_tier_medium_cache = {}
_tier_medium_last = 0
TIER_MEDIUM_INTERVAL = 120  # seconds — reduced API calls (was 60)

_tier_slow_cache = {}
_traffic_history_imported = False  # Set True after first vnstat history import

# Fast tier snapshot — written after each fast collection, read by get_resources()
# for tunnel count, speed and latency when writing SystemMetricsDB snapshots.
_last_fast_data = {}

class VpnDayCounter:
    """Today's VPN bytes when vnstat does not track the myst* interfaces (v1.4.75).

    Until v1.4.74 this was "sum of the counters of the tunnels alive now, minus
    the same sum at midnight", taken once per 10 minutes. Mysterium creates one
    interface per consumer and removes it when the session ends, so every tunnel
    that closed during the day took its bytes with it and the day came out far
    too low. Now the fast tier (every few seconds) adds each interface's growth
    since the previous look:
      - an interface not seen before: all its bytes are new
      - counters lower than before: the name was re-used, the counters restarted
      - at midnight the running interfaces stay as the baseline, so what they
        carried before midnight stays on yesterday
    The first look after a toolkit start can attribute nothing (no baseline), so
    the day starts from what the database already holds for it.
    """
    _lock = Lock()
    _date = None
    _rx = 0
    _tx = 0
    _last = {}

    @classmethod
    def observe(cls, per_iface, today, seed=None):
        """per_iface: {name: (rx_bytes, tx_bytes)}. seed: callable giving today's
        stored (rx_bytes, tx_bytes), used once after a start. Returns (rx, tx)."""
        with cls._lock:
            if cls._date != today:
                first = cls._date is None
                cls._date, cls._rx, cls._tx = today, 0, 0
                if first:
                    if seed:
                        try:
                            s_rx, s_tx = seed()
                            cls._rx, cls._tx = int(s_rx or 0), int(s_tx or 0)
                        except Exception as e:
                            logger.warning(f'VpnDayCounter: could not read today from the database: {e}')
                    cls._last = dict(per_iface)
                    return cls._rx, cls._tx
            for name, (rx, tx) in per_iface.items():
                prev = cls._last.get(name)
                if prev is None or rx < prev[0] or tx < prev[1]:
                    d_rx, d_tx = rx, tx
                else:
                    d_rx, d_tx = rx - prev[0], tx - prev[1]
                cls._rx += d_rx
                cls._tx += d_tx
            cls._last = dict(per_iface)
            return cls._rx, cls._tx

    @classmethod
    def totals(cls, today):
        """(rx, tx) counted for `today`, or None before the first look today."""
        with cls._lock:
            return (cls._rx, cls._tx) if cls._date == today else None
_tier_slow_last = 0
TIER_SLOW_INTERVAL = 600    # 10 minutes — reduced API calls (was 300)
# v1.4.86: a light liveness check between slow-tier runs. Node status came from the
# slow tier only, so a stopped node stayed "Online" with frozen uptime and clients
# — and /health said node_connected: true — for up to ten minutes. When the
# node's answer changes (up <-> down) the slow tier runs at once.
LIVE_CHECK_INTERVAL = 30
_live_check_last = 0.0
_live_last_ok = None
_last_medium_unsettled = None   # last unsettled MYST seen on medium tier (settle detection)

# ============ DATA RETENTION ============
# Default retention periods (days) per database type.
# Override in config/setup.json under key 'data_retention': {'earnings': 365, ...}
_DEFAULT_RETENTION = {
    'earnings': 365,
    'sessions':  90,
    'traffic':  730,
    'quality':   90,
    'system':    30,
    'services':  30,
    'uptime':    90,
}
_last_prune_date = ''         # 'YYYY-MM-DD' — date data was ACTUALLY last deleted (shown in UI)
_last_prune_check_date = ''  # 'YYYY-MM-DD' — date the daily gate last ran (once-per-day guard only)


# The exact dict update.sh wrote into setup.json on every install that lacked
# one, from an unknown version until v1.4.16. Kept verbatim: the migration below
# removes a retention block only when it matches this byte for byte, because that
# is the only way to tell "the toolkit put this here" from "the operator chose
# these numbers and they happen to look ordinary".
_UPDATE_SH_WRITTEN_DEFAULTS = {
    'earnings': 365, 'sessions': 90, 'traffic': 730,
    'quality': 90, 'system': 30, 'services': 30, 'uptime': 90,
}


def _migrate_unowned_retention():
    """Remove a retention block the operator never chose.

    setup_wizard.py stopped pre-writing retention defaults in v1.3.3, so that a
    fresh install keeps everything until someone decides otherwise. update.sh
    then added them back on every install that had none, which undid that intent
    without anyone noticing: a Pi that had never had its Data Manager opened
    carried 30/90/365/730, and the card displayed them as if they were a running
    schedule.

    Nothing was ever deleted by this — pruning also requires
    data_retention_enabled, which only a real save sets. But the numbers were
    shown as fact, so they go.

    Three conditions, all required. No enabled flag, so a configured install is
    never touched. An exact match with the dict above, so anything the operator
    edited stays. And the file must be writable, because failing to rewrite it is
    not worth an exception at startup.
    """
    try:
        cfg_path = Path('config/setup.json')
        if not cfg_path.exists():
            return
        _removed = []
        def _drop_unowned(d):
            if d.get('data_retention_enabled') or d.get('data_retention') != _UPDATE_SH_WRITTEN_DEFAULTS:
                return False
            del d['data_retention']
            _removed.append(True)
        _update_setup_json(_drop_unowned, path=cfg_path)
        if not _removed:
            return
        logger.info('Removed the retention defaults update.sh had written into '
                    'setup.json — no retention was configured, and nothing was '
                    'being pruned. All data is kept until you save retention '
                    'in the Data Manager.')
    except Exception as e:
        logger.warning(f'Retention migration skipped: {e}')


def _get_stored_retention():
    """(stored, enabled): the data_retention block exactly as saved, valid values
    only, and whether data_retention_enabled is set. A block without the flag was
    saved before v1.3.3 introduced it; it is shown, never pruned with."""
    try:
        cfg_path = Path('config/setup.json')
        if not cfg_path.exists():
            return {}, False
        d = json.loads(cfg_path.read_text())
        raw = d.get('data_retention')
        stored = {k: v for k, v in raw.items()
                  if k in _DEFAULT_RETENTION and isinstance(v, int) and not isinstance(v, bool) and v > 0} \
            if isinstance(raw, dict) else {}
        return stored, bool(d.get('data_retention_enabled'))
    except Exception as e:
        logger.warning(f'Could not read stored retention: {e}')
        return {}, False


def _retention_payload() -> dict:
    """What GET and POST /data/retention answer with.

    stored_inactive marks a block saved before v1.3.3: the numbers are the
    operator's, the prune has ignored them since, and the first save used to
    switch the whole block on together with the one window that was changed."""
    stored, enabled = _get_stored_retention()
    active = _get_user_retention_config()
    return {
        'retention':       _get_retention_config(),
        'defaults':        _DEFAULT_RETENTION,
        'enabled':         bool(active),
        'active':          active,
        'stored':          stored,
        'stored_inactive': bool(stored) and not enabled,
        'last_prune':      _last_prune_date or None,
    }


def _get_retention_config() -> dict:
    """Read data retention config from setup.json. Falls back to defaults."""
    try:
        cfg_path = Path('config/setup.json')
        if cfg_path.exists():
            d = json.loads(cfg_path.read_text())
            user_ret = d.get('data_retention', {})
            if isinstance(user_ret, dict):
                result = dict(_DEFAULT_RETENTION)
                for k, v in user_ret.items():
                    if k in result and isinstance(v, int) and v > 0:
                        result[k] = v
                return result
    except Exception:
        pass
    return dict(_DEFAULT_RETENTION)


def _get_user_retention_config() -> dict:
    """Return retention windows ONLY when the operator explicitly enabled pruning.

    Used by the daily auto-prune. Requires BOTH:
      1. `data_retention_enabled: true` in setup.json — set only when the operator
         saves retention via the Data Manager (POST /data/retention), and
      2. a `data_retention` dict with positive integer values.

    The enabled flag exists because the setup wizard used to pre-write a
    `data_retention` block with defaults into setup.json at install time, which made
    every install look "user-configured" and defeated the v1.3.1 opt-in — the daily
    prune kept deleting history nobody asked to expire. With this gate, data is kept
    forever until the operator explicitly saves retention in the Data Manager.
    """
    try:
        cfg_path = Path('config/setup.json')
        if cfg_path.exists():
            d = json.loads(cfg_path.read_text())
            if not d.get('data_retention_enabled'):
                return {}
            user_ret = d.get('data_retention', {})
            if isinstance(user_ret, dict):
                return {k: v for k, v in user_ret.items()
                        if k in _DEFAULT_RETENTION and isinstance(v, int) and v > 0}
    except Exception:
        pass
    return {}


# ── Daily data-integrity log (v1.3.10) ──────────────────────────────────────
# Append-only, independent of any other DB/cache — a small, permanent record that
# nobody (including this code) can silently rewrite or delete. Written once per
# calendar day. Lets the operator verify with their own eyes whether session/consumer
# counts ever go DOWN — hard, timestamped evidence instead of trusting any assistant's
# word. At ~114 bytes/day this is ~40 KB/year, ~400 KB/decade — negligible even on a
# Raspberry Pi's SD card; it never needs rotation or cleanup.
_INTEGRITY_LOG_PATH = Path(__file__).parent / 'databases' / 'integrity_log.jsonl'
_last_integrity_log_date = ''


def _write_daily_integrity_log():
    """Append one line to integrity_log.jsonl, at most once per calendar day.

    Uses CAST(tokens AS REAL) for the token sum — SUM(tokens) on the raw INTEGER
    column can raise 'integer overflow' in SQLite once a corrupted session (tokens
    clamped to 2^63-1, a node-side artifact — see CHANGELOG v1.3.10) is summed with
    others. corrupt_rows counts sessions stuck at exactly that clamp value, so their
    (known-wrong) contribution to the sum is visible and can be judged separately.
    """
    global _last_integrity_log_date
    today = local_today()
    if _last_integrity_log_date == today:
        return
    try:
        conn = sqlite3.connect(str(Path(__file__).parent / 'databases' / 'sessions_history.db'), timeout=10)
        cur = conn.cursor()
        total_sessions = cur.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        unique_consumers = cur.execute("SELECT COUNT(DISTINCT consumer_id) FROM sessions").fetchone()[0]
        # v1.4.4: sum exactly in Python. tokens is TEXT (wei exceeds SQLite's
        # 64-bit INTEGER), and CAST AS REAL loses the low digits of a wei total.
        tokens_sum = 0
        for (t,) in cur.execute("SELECT tokens FROM sessions"):
            try:
                tokens_sum += int(t or 0)
            except (TypeError, ValueError):
                pass
        # Rows still holding the pre-v1.4.4 clamp value. These are corrected
        # automatically once the node serves that session again; sessions the node
        # has already forgotten keep the clamped amount permanently.
        corrupt_rows = cur.execute(
            "SELECT COUNT(*) FROM sessions WHERE CAST(tokens AS TEXT) = '9223372036854775807'"
        ).fetchone()[0]
        oldest = cur.execute("SELECT MIN(started_at) FROM sessions").fetchone()[0]
        conn.close()

        line = json.dumps({
            'date':             today,
            'timestamp':        datetime.now(timezone.utc).isoformat(),
            'total_sessions':   total_sessions,
            'unique_consumers': unique_consumers,
            'tokens_myst_safe': round(tokens_sum / 1e18, 4),
            'corrupt_rows':     corrupt_rows,
            'oldest_session':   oldest,
        })
        _INTEGRITY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_INTEGRITY_LOG_PATH, 'a') as f:
            f.write(line + '\n')
        _last_integrity_log_date = today
        logger.info(f"Daily integrity log written: {total_sessions} sessions, {unique_consumers} consumers")
    except Exception as e:
        logger.warning(f"Daily integrity log failed: {e}")


def _prune_old_data():
    """Delete rows older than the retention window the USER configured. Runs once a day.

    Only prunes data types the operator explicitly set a retention for in the Data
    Manager (config/setup.json → data_retention). With nothing configured, nothing is
    deleted — all history is kept indefinitely. This matches the rule that a purge must
    only happen when set/executed via the Data Manager, never automatically on defaults.

    _last_prune_date (shown in the Data Manager as "Last pruned") is updated ONLY when
    rows were actually deleted. It used to be stamped with today's date on every daily
    check regardless of outcome, via the same variable as the once-per-day run guard —
    so the UI showed "Last pruned: <today>" even on days nothing was configured and
    nothing was deleted, looking exactly like an unwanted daily purge. The once-per-day
    guard now uses its own _last_prune_check_date instead.
    """
    global _last_prune_date, _last_prune_check_date
    today = local_today()
    if _last_prune_check_date == today:
        return
    _last_prune_check_date = today
    if DataManager is None:
        return
    retention = _get_user_retention_config()
    if not retention:
        logger.debug("Daily retention prune: no user-configured retention — keeping all data")
        return
    node_id = _local_node_id if _local_node_id else None
    pruned = {}
    for data_type, keep_days in retention.items():
        try:
            res = DataManager.delete_range(
                data_type=data_type,
                node_id=node_id,
                keep_days=keep_days,
            )
            deleted = sum(
                v.get('deleted', 0)
                for v in res.get('results', {}).values()
                if isinstance(v, dict)
            )
            if deleted:
                pruned[data_type] = deleted
        except Exception as _pe:
            logger.warning(f"Retention prune {data_type}: {_pe}")
    if pruned:
        _last_prune_date = today
        logger.info(f"Daily retention prune (user-configured): {pruned}")
    else:
        logger.debug("Daily retention prune: nothing to remove")

# Discovery API (external) — quality data.  Separate interval to keep it
# clearly distinct from TequilAPI calls and not risk cross-contamination.
TIER_DISCOVERY_INTERVAL = 600   # 10 minutes — same cadence as slow tier
_discovery_cache = {}
_discovery_last = 0
_discovery_wallet = ''  # Track which wallet the cache belongs to

# ── Database write failure tracking (v1.4.2) ─────────────────────────────────
# Write failures used to be logged at DEBUG level and swallowed. On one install a
# sudo migration left backend/databases/ owned by root while the service ran as a
# normal user: three databases stopped recording for six weeks and nothing in the
# dashboard showed it. Failures are now logged as warnings (once per database, to
# avoid flooding the log) and exposed through /api/database-health.
_db_write_failures = {}          # {db_name: {'error', 'first_seen', 'last_seen', 'count'}}
_db_write_lock = Lock()


def record_db_failure(db_name, exc):
    """Register a database write failure and warn once per database."""
    msg = str(exc)[:200]
    now_iso = datetime.now(timezone.utc).isoformat()
    with _db_write_lock:
        entry = _db_write_failures.get(db_name)
        if entry is None:
            _db_write_failures[db_name] = {
                'error': msg, 'first_seen': now_iso, 'last_seen': now_iso, 'count': 1,
            }
            hint = ''
            low = msg.lower()
            if 'readonly' in low or 'permission' in low or 'unable to open' in low:
                hint = (" — this usually means the database file is not writable by the "
                        "service user. Check ownership of backend/databases/")
            logger.warning(f"{db_name} write failed: {msg}{hint}")
        else:
            entry['error'] = msg
            entry['last_seen'] = now_iso
            entry['count'] += 1


def record_db_success(db_name):
    """Clear a previously recorded failure once writes succeed again."""
    if not _db_write_failures:
        return
    with _db_write_lock:
        if _db_write_failures.pop(db_name, None):
            logger.info(f"{db_name} is writable again")
_local_node_id = ''         # Cached local node identity for DB writes (set by slow tier)
_sysmetrics_backfilled = False  # v1.4.5: one-shot guard for SystemMetricsDB.backfill_node_id
_identity_cache = {'address': '', 'ts': 0}  # Cache identity to reduce /identities API calls
_registration_cache = {'identity': '', 'status': ''}  # v1.4.86: kept once Registered

# Uptime tracking — persisted to disk so 30-day stats survive restarts
UPTIME_FILE    = Path('config/uptime_log.json')   # list of epoch timestamps (online pings)
IDENTITY_FILE  = Path('config/node_identity.txt')  # last known node identity — reset uptime if changed


# ============ TEQUILAPI RESPONSE CACHE ============
# Fetch each TequilAPI endpoint ONCE per medium cycle, share across functions
_tequila_cache = {}          # {endpoint: response_data}
_tequila_cache_time = 0

# ============ AUTHENTICATION ============
def _tokens_to_myst(value):
    """Convert a stored token amount to MYST (v1.4.4).

    sessions.tokens and daily_totals.tokens are TEXT columns: wei exceeds SQLite's
    signed 64-bit INTEGER range, so the value arrives as a string. Anything doing
    arithmetic on a row read straight from the database must go through here —
    `row['tokens'] / 1e18` raises TypeError on a string.
    """
    try:
        return int(value or 0) / 1e18
    except (TypeError, ValueError):
        return 0.0


def _tokens_to_int(value):
    """Return a stored token amount as an exact integer in wei (v1.4.4)."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _client_ip():
    """Return the client's real address for logging (v1.4.4).

    request.remote_addr is the immediate peer, which is the proxy when one sits in
    front — so an authentication failure logged from behind a proxy read 127.0.0.1
    and fail2ban had nothing usable to ban. X-Forwarded-For carries the original
    address in that case.

    v1.4.45: the header is only believed when the connection comes from this
    machine, i.e. from a proxy here. Taken from anyone it let a client choose the
    address that fail2ban bans — someone else's, the fleet master's — and, in
    is_local_request(), pass as 127.0.0.1 and skip authentication altogether.
    """
    peer = request.remote_addr or ''
    if peer in ('127.0.0.1', '::1'):
        fwd = request.headers.get('X-Forwarded-For', '').split(',')[0].strip()
        if fwd:
            return fwd
    return peer or 'unknown'


def _log_auth_failure(reason):
    """Log a failed authentication attempt in a form fail2ban can match.

    The toolkit's fail2ban filter used to look for an access-log line
    (`<HOST> - - [date] "GET ..." 401`), which werkzeug produced. Since v1.4.4 the
    dashboard is served by cheroot, which writes no access log at all — so the jail
    loaded, reported zero bans and saw nothing. This line is written by the
    application itself and therefore does not depend on the web server.
    """
    logger.warning(f"Auth failed from {_client_ip()} — {reason}")


# ── Login lockout — v1.4.65 ───────────────────────────────────────────────────
# The dashboard had no limit of its own on wrong passwords: without fail2ban an
# address could keep guessing for ever, slowed only by scrypt. After
# auth_lockout_attempts wrong credentials within auth_lockout_minutes, that
# address gets 429 for auth_lockout_minutes, without checking the password —
# which also spares the CPU the scrypt work. A missing Authorization header is
# not counted: the dashboard sends one before anyone has logged in. A successful
# login clears the count. 0 attempts in setup.json switches it off.
_auth_fail_times = {}      # ip -> [timestamps of wrong credentials]
_auth_blocked_until = {}   # ip -> unix time
_auth_lock = Lock()


def _auth_lockout_settings():
    try:
        attempts = int(setup_config.get('auth_lockout_attempts', 5))
        minutes = float(setup_config.get('auth_lockout_minutes', 15))
    except (TypeError, ValueError):
        attempts, minutes = 5, 15.0
    return max(attempts, 0), max(minutes, 1.0)


def _auth_blocked_for(ip):
    """Seconds this address is still locked out, 0 when it is not."""
    with _auth_lock:
        until = _auth_blocked_until.get(ip, 0)
        left = until - time.time()
        if left <= 0:
            _auth_blocked_until.pop(ip, None)
            return 0
        return int(left) + 1


def _auth_record_failure(ip):
    attempts, minutes = _auth_lockout_settings()
    if attempts <= 0:
        return
    now = time.time()
    window = minutes * 60
    with _auth_lock:
        times = [t for t in _auth_fail_times.get(ip, []) if now - t < window]
        times.append(now)
        if len(times) >= attempts:
            _auth_blocked_until[ip] = now + window
            _auth_fail_times.pop(ip, None)
            logger.warning(f"Auth lockout: {ip} blocked for {minutes:g} min after "
                           f"{attempts} wrong logins")
        else:
            _auth_fail_times[ip] = times
        # Keep the tables small: drop addresses with nothing recent.
        if len(_auth_fail_times) > 5000:
            for k in [k for k, v in _auth_fail_times.items() if not v or now - v[-1] >= window]:
                _auth_fail_times.pop(k, None)
        if len(_auth_blocked_until) > 5000:
            for k in [k for k, v in _auth_blocked_until.items() if v <= now]:
                _auth_blocked_until.pop(k, None)


def _auth_record_success(ip):
    with _auth_lock:
        _auth_fail_times.pop(ip, None)


def _auth_wrong(reason, message):
    """Log, count and answer a wrong credential."""
    _log_auth_failure(reason)
    _auth_record_failure(_client_ip())
    return jsonify({'error': message}), 401


def require_auth(f):
    """Decorator for API authentication.
    Local requests (127.0.0.1, ::1) always bypass auth — this is a local monitoring tool.
    Auth is only enforced for remote/network access."""
    return _auth_decorator(f, lan_ok=True)


def require_auth_peer(f):
    """Like require_auth, but only this machine itself goes without credentials
    (v1.4.89). For /peer/data, which carries everything a fleet master shows:
    on the local network it used to be answered to any device without a key.
    A master added with Add Node always sends its key or login."""
    return _auth_decorator(f, lan_ok=False)


def _auth_decorator(f, lan_ok):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Always allow localhost — no reason to auth against yourself
        if (is_local_request() if lan_ok else _client_ip() in ('127.0.0.1', '::1')):
            return f(*args, **kwargs)

        ip = _client_ip()
        left = _auth_blocked_for(ip)
        if left:
            resp = jsonify({'error': f'Too many wrong logins from this address — try again in '
                                     f'{max(1, round(left / 60))} min',
                            'retry_after': left})
            resp.headers['Retry-After'] = str(left)
            return resp, 429

        auth = request.headers.get('Authorization')
        if not auth:
            _log_auth_failure('missing Authorization header')
            return jsonify({'error': 'Missing Authorization header'}), 401

        # Bearer token (API Key)
        if auth.startswith('Bearer '):
            token = auth.split(' ', 1)[1]
            # v1.4.92: constant-time, so response timing reveals nothing about the key.
            if API_KEY and hmac.compare_digest(token.encode(), API_KEY.encode()):
                _auth_record_success(ip)
                return f(*args, **kwargs)
            return _auth_wrong('invalid API key', 'Invalid API key')

        # Basic Auth
        if auth.startswith('Basic '):
            try:
                credentials = base64.b64decode(auth.split(' ', 1)[1]).decode('utf-8')
                user, pwd = credentials.split(':', 1)
                if _basic_auth_ok(user, pwd):
                    _auth_record_success(ip)
                    return f(*args, **kwargs)
            except Exception as e:
                logger.warning(f"Basic auth error: {e}")
            return _auth_wrong('invalid username or password', 'Invalid credentials')

        return _auth_wrong('unrecognised Authorization scheme', 'Invalid authorization')

    return decorated_function


def is_local_request():
    """Check if request originates from local network.

    When requests come through the Vite dev proxy, Flask sees remote_addr=127.0.0.1
    (the proxy itself). We check X-Forwarded-For for the real client IP so that
    remote browsers accessing via the Vite proxy are correctly identified as non-local
    and require authentication.

    Security: on remote/VPS installs (toolkit_mode = 'remote') RFC1918 addresses are
    NOT treated as trusted. On datacenter networks multiple servers share the same
    10.x or 172.x subnet — treating those as local would bypass auth for any neighbour
    on the same internal network. Only 127.0.0.1 and ::1 are trusted in remote mode.
    On local installs (toolkit_mode = 'local', default) RFC1918 is trusted as before.
    """
    # Real client IP from Vite proxy (set by vite.config.js configure hook)
    # v1.4.45: X-Forwarded-For is only believed from a proxy on this machine
    # (see _client_ip). It used to be taken from anyone: a request with a wrong
    # password and 'X-Forwarded-For: 127.0.0.1' was answered 200, in every
    # toolkit_mode and for API keys as well, because this check runs before
    # authentication.
    check_addr = _client_ip()

    # Remote/VPS mode: only loopback is trusted — RFC1918 requires auth
    _toolkit_mode = setup_config.get('toolkit_mode', 'local')
    if _toolkit_mode == 'remote':
        return check_addr in ('127.0.0.1', '::1', 'localhost')

    # Local mode: full RFC1918 is trusted (home LAN, local network)
    # v1.4.89: by address, not by text. "172.2" and "172.3" also matched public
    # addresses such as 172.32.x.x and 172.217.x.x; 172.16.0.0/12 ends at 172.31.
    def _is_local(addr):
        if addr in ('127.0.0.1', '::1', 'localhost'):
            return True
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False
        return ip.is_loopback or (ip.version == 4 and any(
            ip in ipaddress.ip_network(net)
            for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))

    return _is_local(check_addr)


# ============ METRIC COLLECTION ============

# v1.4.89: interfaces that are not a physical NIC and not the node's own tunnel.
# Their traffic also crosses the physical NIC, so they stay out of the NIC total.
_VIRTUAL_IFACE_PREFIXES = ('lo', 'docker', 'br-', 'veth', 'virbr', 'tailscale', 'wg', 'tun',
                           'tap', 'zt', 'vnet', 'lxc', 'cni', 'flannel', 'kube')

# v1.4.89: how often the WireGuard handshakes are read through sudo (see
# MetricsCollector._wg_recent_handshake_ifaces).
WG_HANDSHAKE_READ_SECS = 30

# v1.4.89: which session field holds which direction. The node counts a
# provider session's bytes from the consumer's side: in the WireGuard stats
# publisher "Up" is what the provider sent, and the session store files Up as
# DataReceived (services/wireguard/service/stats_publisher.go,
# consumer/session/session_storage.go). So `bytes_received` is what this node
# SENT to the consumer and `bytes_sent` what it RECEIVED. Everything the
# dashboard shows is from this node's side, like the tunnel counters
# (Out = sent to consumers), so the two are read through these names.
_NODE_OUT_FIELD = 'bytes_received'   # sent by this node to the consumer
_NODE_IN_FIELD = 'bytes_sent'        # received by this node from the consumer


class SessionStore:
    """Full session history store with pagination support.

    Problem: TequilAPI /sessions returns 50 items per page by default. A node with
    2393 sessions across 48 pages would only ever see the most recent 50 without
    pagination — 97.9% of history invisible, earnings calculations severely wrong.

    Strategy:
    - Startup: fetch ALL pages once in a background thread (~15s for 48 pages).
    - Medium cycle (every 120s): fetch page 1 only, merge any new sessions.
    - Sessions stored by ID in a dict — O(1) deduplication, no duplicates.
    - get_all() returns the full in-memory store sorted by started desc.
    """

    _sessions = {}          # {session_id: raw_session_dict}
    _lock = Lock()
    _initialized = {}       # {node_url: bool} — True once full fetch completes
    _total_items = {}       # {node_url: int} — API-reported total
    _loading = {}           # {node_url: bool} — startup fetch in progress
    # v1.4.76: the node's own /sessions error, per node. Until now a non-200 answer
    # was dropped (page 1) or only logged (full fetch), and the dashboard showed
    # "Active (0)" and "History (0)" as if the node simply had no sessions. Seen on
    # a node whose session database held a damaged record: every /sessions call
    # answered HTTP 500 "Could not list sessions: json: cannot unmarshal string
    # into Go value of type session.History".
    _list_error = {}        # {node_url: {'status': int, 'message': str, 'since': float}}
    _history_failed = {}    # {node_url: True} — the full fetch got no history; retried once /sessions answers again

    @staticmethod
    def _error_text(resp):
        """The node's own error message from a non-200 /sessions answer."""
        try:
            body = resp.json()
            err = body.get('error') if isinstance(body, dict) else None
            msg = err.get('message') if isinstance(err, dict) else None
            if not msg and isinstance(body, dict):
                msg = body.get('message')
            if msg:
                return str(msg)[:300]
        except Exception:
            pass
        return (resp.text or '').strip()[:300] or f'HTTP {resp.status_code}'

    @classmethod
    def _note_list_error(cls, node_url, resp):
        """Remember a non-200 /sessions answer and log it once per new message."""
        msg = cls._error_text(resp)
        prev = cls._list_error.get(node_url)
        if prev and prev.get('message') == msg and prev.get('status') == resp.status_code:
            return
        cls._list_error[node_url] = {'status': resp.status_code, 'message': msg,
                                     'since': prev.get('since') if prev else time.time()}
        logger.warning(f"SessionStore: {node_url}/sessions answered HTTP {resp.status_code}: {msg}")

    @classmethod
    def _clear_list_error(cls, node_url):
        if cls._list_error.pop(node_url, None) is not None:
            logger.info(f"SessionStore: {node_url}/sessions answers normally again")

    @classmethod
    def list_error(cls, node_urls):
        """The first node in node_urls whose /sessions currently answers with an error,
        as {'status', 'message', 'since'}, or None."""
        for url in node_urls:
            err = cls._list_error.get(url)
            if err:
                return dict(err)
        return None

    @classmethod
    def fetch_all_pages(cls, node_url, headers):
        """Fetch every page from TequilAPI /sessions. Called ONCE at startup per node.
        Runs in a dedicated daemon thread — does not block the main collector."""
        cls._loading[node_url] = True
        page = 1
        fetched = 0
        total_pages = 1
        try:
            while page <= total_pages:
                try:
                    resp = requests.get(
                        f'{node_url}/sessions',
                        params={'page': page, 'page_size': 50},
                        headers=headers, timeout=15
                    )
                    if resp.status_code != 200:
                        cls._note_list_error(node_url, resp)
                        if fetched == 0:
                            cls._history_failed[node_url] = True
                        break
                    cls._clear_list_error(node_url)
                    cls._history_failed.pop(node_url, None)
                    data = resp.json()
                    items = data.get('items', [])
                    if not items:
                        break
                    with cls._lock:
                        for s in items:
                            sid = s.get('id', '')
                            if sid:
                                cls._sessions[sid] = s
                    # Persist to SessionDB before Mysterium zeros tokens after settlement
                    try:
                        SessionDB.upsert_sessions(items)
                    except Exception as _sdb_e:
                        logger.warning(f"SessionDB upsert (fetch_all): {_sdb_e}")
                    fetched += len(items)
                    total_pages = data.get('total_pages', 1)
                    cls._total_items[node_url] = data.get('total_items', fetched)
                    page += 1
                    if page <= total_pages:
                        time.sleep(0.3)   # gentle rate — no burst against TequilAPI
                except Exception as e:
                    logger.warning(f"SessionStore: page {page} fetch failed for {node_url}: {e}")
                    break
        finally:
            cls._initialized[node_url] = True
            cls._loading[node_url] = False
            # After full history load: backfill consumer_country for all sessions that have it
            try:
                all_with_country = [s for s in cls._sessions.values() if s.get('consumer_country') and s.get('id')]
                if all_with_country:
                    updated = SessionDB.backfill_countries(all_with_country)
                    logger.info(f"SessionStore: country backfill after full load — {updated} rows updated from {len(all_with_country)} sessions with country")
                else:
                    logger.info(f"SessionStore: no sessions with consumer_country in full history")
            except Exception as _bf_e:
                logger.debug(f"SessionStore: country backfill failed: {_bf_e}")
            # After full history load: backfill provider_id for all sessions stored with empty
            # provider_id (happens when IDENTITY_FILE doesn't exist yet at startup).
            # Without this, DataManager stats (which filter by provider_id) show 0 sessions.
            try:
                _pid = ''
                if IDENTITY_FILE.exists():
                    _pid = IDENTITY_FILE.read_text().strip()
                if not _pid:
                    # Identity not in file yet — try fetching directly from TequilAPI
                    try:
                        _headers = MetricsCollector.get_tequilapi_headers()
                        _id_resp = requests.get(f'{node_url}/identities', headers=_headers, timeout=5)
                        if _id_resp.status_code == 200:
                            _ids = _id_resp.json().get('identities', [])
                            if _ids:
                                _pid = _ids[0].get('id', '')
                    except Exception:
                        pass
                if _pid:
                    updated_pid = SessionDB.backfill_provider_id(_pid)
                    if updated_pid > 0:
                        logger.info(f"SessionStore: provider_id backfill — set provider_id on {updated_pid} sessions that had empty provider_id")
            except Exception as _pid_e:
                logger.debug(f"SessionStore: provider_id backfill failed: {_pid_e}")
            logger.info(
                f"SessionStore: loaded {fetched} sessions from {node_url} "
                f"({page - 1}/{total_pages} pages, "
                f"total_items={cls._total_items.get(node_url, '?')})"
            )
            # Invalidate sessions/analytics cache so next UI request recomputes
            # country breakdown and service breakdown with ALL loaded sessions.
            # Without this, the cache built before the fetch completed shows wrong data
            # (e.g. 1 country DE instead of DE/RO/FI/FR) until the next 120s cycle.
            try:
                with metrics_lock:
                    metrics_cache.pop('sessions', None)
                    metrics_cache.pop('analytics', None)
                logger.info("SessionStore: sessions cache invalidated after full fetch — analytics will recompute on next request")
            except Exception as _ci_e:
                logger.debug(f"SessionStore: cache invalidation failed: {_ci_e}")

    @classmethod
    def refresh_page1(cls, node_url, headers):
        """Fetch the latest page (page 1 = most recent sessions) and merge into store.
        Called every 120s medium cycle. Adds new sessions without re-fetching history."""
        try:
            resp = requests.get(
                f'{node_url}/sessions',
                params={'page': 1, 'page_size': 50},
                headers=headers, timeout=8
            )
            if resp.status_code != 200:
                cls._note_list_error(node_url, resp)
            if resp.status_code == 200:
                cls._clear_list_error(node_url)
                # The startup fetch got no history because /sessions answered with an
                # error; now that it answers, load the full history once more.
                if cls._history_failed.get(node_url) and not cls._loading.get(node_url):
                    cls._history_failed.pop(node_url, None)
                    cls._loading[node_url] = True
                    logger.info(f"SessionStore: {node_url}/sessions answers again — reloading the full history")
                    Thread(target=cls.fetch_all_pages, args=(node_url, headers), daemon=True).start()
                data = resp.json()
                items = data.get('items', [])
                with cls._lock:
                    for s in items:
                        sid = s.get('id', '')
                        if sid:
                            cls._sessions[sid] = s
                # Persist page 1 (most recent sessions) to SessionDB
                try:
                    SessionDB.upsert_sessions(items)
                    # Backfill consumer_country for any archived sessions that had it empty
                    live_with_country = [s for s in items if s.get('consumer_country')]
                    if live_with_country:
                        SessionDB.backfill_countries(live_with_country)
                except Exception as _sdb_e:
                    logger.warning(f"SessionDB upsert (page1): {_sdb_e}")
                cls._total_items[node_url] = data.get('total_items', 0)
        except Exception as e:
            logger.debug(f"SessionStore: page1 refresh failed for {node_url}: {e}")

    @staticmethod
    def _node_pages(url, params, headers, max_pages):
        """Yield the items of every page of GET {url}/sessions with these params.

        Read the way the node answers (v1.4.56 got this wrong and missed 60 open
        rows): total_pages sits at the top level — there is no 'paging' object —
        and a page past the end returns the last page again. So: follow
        total_pages when present, and stop anyway on a short page or a page
        that brings no new ids. Raises on an unreachable node or a non-200."""
        page_size = params.get('page_size', 100)
        seen = set()
        page = 1
        while page <= max_pages:
            r = requests.get(f'{url}/sessions', params={**params, 'page': page, 'page_size': page_size},
                             headers=headers, timeout=15)
            if r.status_code != 200:
                raise RuntimeError(f'/sessions answered HTTP {r.status_code}')
            d = r.json()
            items = d.get('items', []) or []
            fresh = [s for s in items if s.get('id') and s.get('id') not in seen]
            if not fresh:
                return
            seen.update(s['id'] for s in fresh)
            yield fresh
            total = d.get('total_pages') or (d.get('paging') or {}).get('total_pages')
            if len(items) < page_size or (total and page >= int(total)):
                return
            page += 1

    @classmethod
    def reconcile_open(cls, node_urls, headers):
        """Update rows this store still holds as New that the node has closed (v1.4.56).

        The store loads the full history once and then re-reads page 1 only. A
        session that leaves page 1 while still New — a long B2B session among
        many short ones — was never read again, so the node's clean close never
        reached the toolkit and the row stayed New for good: the "ghost" active
        sessions (laptop, 4–5 Oct 2026; the node had closed all of them).

        Asks each node for every session it still has as New. A row held here
        as New that no node has is re-read by its start day and consumer (two
        filters the node supports) and replaced by the node's final record, in
        memory and in SessionDB. A row not found that way is left as it is —
        not proven closed (v1.4.56 marked those Completed, which on the laptop
        hit 60 rows the node still had open); the live list keeps it off
        "active" either way. If the open list cannot be read, nothing changes."""
        if any(cls._loading.values()):
            return    # the startup full fetch is still filling the store
        open_ids = set()
        for url in node_urls:
            try:
                for items in cls._node_pages(url, {'status': 'New', 'page_size': 100}, headers, 100):
                    open_ids.update(s['id'] for s in items)
            except Exception as e:
                logger.warning(f'SessionStore: open-session check skipped for {url}: {e}')
                return
        with cls._lock:
            stale = {sid: dict(s) for sid, s in cls._sessions.items()
                     if str(s.get('status', '')).lower() == 'new' and sid not in open_ids}
        if not stale:
            return
        found = {}
        lookups = {(str(s.get('created_at', ''))[:10], s.get('consumer_id', '')) for s in stale.values()}
        for url in node_urls:
            for day, consumer in sorted(lookups):
                if not day or not consumer:
                    continue
                try:
                    for items in cls._node_pages(url, {'status': 'Completed', 'date_from': day, 'date_to': day,
                                                       'consumer_id': consumer, 'page_size': 100}, headers, 20):
                        for s in items:
                            if s['id'] in stale:
                                found[s['id']] = s
                except Exception:
                    continue
        if not found:
            logger.info(f'SessionStore: {len(stale)} session(s) held as New are not open in the node, '
                        f'but no final record was found — left as they are')
            return
        with cls._lock:
            for sid, row in found.items():
                cls._sessions[sid] = row
        try:
            SessionDB.upsert_sessions(list(found.values()))
        except Exception as e:
            logger.warning(f'SessionDB upsert (closed sessions): {e}')
        logger.info(f'SessionStore: {len(found)} session(s) closed by the node after leaving page 1 '
                    f'updated with their final record'
                    + (f'; {len(stale) - len(found)} not found, left as they are' if len(stale) > len(found) else ''))

    @classmethod
    def get_all(cls):
        """Return all sessions as a list (thread-safe copy)."""
        with cls._lock:
            return list(cls._sessions.values())

    @classmethod
    def is_ready(cls, node_url):
        """True once the startup full-fetch has completed for this node."""
        return cls._initialized.get(node_url, False)

    @classmethod
    def stats(cls):
        """Return a summary dict for diagnostics."""
        with cls._lock:
            return {
                'total_in_store': len(cls._sessions),
                'initialized': dict(cls._initialized),
                'loading': dict(cls._loading),
                'total_items_api': dict(cls._total_items),
            }


class PriceCache:
    """Current Mysterium prices per service type, from TequilAPI /v2/prices/current.

    Mysterium pays a provider twice for the same session: a rate per GiB and a
    rate per hour. Measured on a live node in September 2026:

        wireguard      0.000462 MYST/hour   1.663293 MYST/GiB
        scraping       0.000462 MYST/hour   0.093329 MYST/GiB
        quic_scraping  0.000462 MYST/hour   0.110886 MYST/GiB

    The hourly rate is identical across service types; only the data rate differs,
    and by a factor of eighteen between wireguard and scraping.

    This matters because dividing total earnings by bytes attributes the hourly
    component to the data. A 300-hour scraping session moving 0.15 GiB earns
    0.1386 MYST for the time and 0.014 for the data, and reporting that as
    1.01 MYST/GiB is off by a factor of eleven against the advertised 0.093.

    Endpoint verified in the node source (tequilapi/endpoints/proposals.go:433).
    `/prices` does not exist; `/prices/current` returns wireguard only, while
    `/v2/prices/current` returns every service type.

    Prices move with the exchange rate, so applying today's rate to an old
    session is an approximation. It is a far better one than attributing the
    entire hourly component to bytes, but callers should label it as current
    pricing rather than as what was actually paid at the time.
    """

    _prices = {}        # {service_type: {'per_hour': float, 'per_gib': float}}
    _fetched_at = 0.0
    _ttl = 3600         # prices change slowly; an hour is plenty
    _lock = Lock()

    @classmethod
    def get(cls, headers=None, force=False):
        """Return {service_type: {per_hour, per_gib}} in MYST. Empty dict on failure."""
        import time as _t
        with cls._lock:
            if not force and cls._prices and (_t.time() - cls._fetched_at) < cls._ttl:
                return dict(cls._prices)
        fresh = {}
        for node_url in NODE_API_URLS:
            try:
                resp = requests.get(f'{node_url}/v2/prices/current',
                                    headers=headers or {}, timeout=6)
                if resp.status_code != 200:
                    continue
                for entry in resp.json() or []:
                    st = entry.get('service_type')
                    if not st:
                        continue
                    fresh[st] = {
                        'per_hour': _tokens_to_myst(
                            (entry.get('price_per_hour_tokens') or {}).get('wei')
                            or entry.get('price_per_hour') or 0),
                        'per_gib': _tokens_to_myst(
                            (entry.get('price_per_gib_tokens') or {}).get('wei')
                            or entry.get('price_per_gib') or 0),
                    }
                if fresh:
                    break
            except Exception as e:
                logger.debug(f'PriceCache: /v2/prices/current failed for {node_url}: {e}')
        if fresh:
            with cls._lock:
                cls._prices = fresh
                cls._fetched_at = _t.time()
            return dict(fresh)
        # Keep the previous values rather than reporting no pricing at all: a
        # stale hourly rate still splits earnings far better than ignoring it.
        with cls._lock:
            return dict(cls._prices)


class TequilaCache:
    """Fetch each TequilAPI endpoint ONCE per cycle, share data across all functions.
    Sessions are managed by SessionStore (full pagination). This class handles /services."""

    _data = {}       # {endpoint: response_json}
    _headers = None
    _lock = Lock()

    @classmethod
    def refresh(cls, headers):
        """Fetch /services for all nodes. Sessions handled separately by SessionStore.
        SAFETY: Only replaces cache if at least one call succeeded."""
        cls._headers = headers
        if not NODE_API_URLS:   # v1.4.89: no local node — nothing to read, nothing failed
            return
        new_data = {}
        for node_url in NODE_API_URLS:
            try:
                resp = requests.get(f'{node_url}/services', headers=headers, timeout=8)
                if resp.status_code == 200:
                    key = f'{node_url}/services'
                    new_data[key] = resp.json()
            except Exception as e:
                logger.debug(f"TequilaCache: /services failed for {node_url}: {e}")

            # Merge latest sessions (page 1 only — history already in SessionStore)
            SessionStore.refresh_page1(node_url, headers)

        # v1.4.56: page 1 alone never sees a session close once it has left page 1.
        SessionStore.reconcile_open(NODE_API_URLS, headers)

        if new_data:
            cls._data = new_data
        else:
            logger.warning("TequilaCache: /services call failed — keeping previous cache")

    @classmethod
    def get(cls, node_url, endpoint):
        """Get cached response for a node+endpoint combo."""
        return cls._data.get(f'{node_url}{endpoint}')

    @classmethod
    def get_all_sessions(cls):
        """Return all sessions from SessionStore (full history, all pages)."""
        return SessionStore.get_all()

    @classmethod
    def get_all_services(cls):
        """Get all service objects across all nodes (cached)."""
        services = []
        for node_url in NODE_API_URLS:
            data = cls.get(node_url, '/services')
            if data and isinstance(data, list):
                services.extend(data)
        return services


# ─────────────────────────────────────────────────────────────────────────────
# Traffic History Database
# Stores daily VPN + NIC traffic snapshots for 3-month, yearly, all-time views.
# vnstat keeps day[] for 30 days only — we persist daily data in SQLite forever.
# vnstat months[] and years[] are also imported at startup for complete history.
# ─────────────────────────────────────────────────────────────────────────────
class TrafficDB:
    """Persistent traffic history using SQLite.

    Schema:
      daily_traffic(date TEXT PRIMARY KEY,
                    vpn_rx_mb REAL, vpn_tx_mb REAL,
                    nic_rx_mb REAL, nic_tx_mb REAL,
                    source TEXT)   -- 'vnstat_daily' | 'vnstat_month_import' | 'snapshot'

    One row per calendar day. Updated once per slow cycle from live vnstat data.
    At startup we import all historical vnstat month[] entries so history is
    complete from the day vnstat was first installed — not just from toolkit install.
    """

    _db_path = Path(__file__).parent / 'databases' / 'traffic_history.db'
    _initialized = False
    _lock = Lock()

    @classmethod
    def _conn(cls):
        conn = sqlite3.connect(str(cls._db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @classmethod
    def init(cls):
        """Create table if needed. Idempotent."""
        if cls._initialized:
            return
        cls._db_path.parent.mkdir(parents=True, exist_ok=True)
        with cls._lock:
            try:
                conn = cls._conn()
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS daily_traffic (
                        date       TEXT PRIMARY KEY,
                        vpn_rx_mb  REAL DEFAULT 0,
                        vpn_tx_mb  REAL DEFAULT 0,
                        nic_rx_mb  REAL DEFAULT 0,
                        nic_tx_mb  REAL DEFAULT 0,
                        source     TEXT DEFAULT 'snapshot'
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_date ON daily_traffic(date)")
                # v1.4.5: same as earnings_snapshots — `date` alone was the key, so a
                # second node's day-total silently replaced or was dropped against the
                # first one's, and nothing recorded which node a row belonged to.
                _tcols = [r[1] for r in conn.execute("PRAGMA table_info(daily_traffic)").fetchall()]
                _tpk   = [r[1] for r in conn.execute("PRAGMA table_info(daily_traffic)").fetchall() if r[5]]
                if 'provider_id' not in _tcols or _tpk == ['date']:
                    _tpid = ''
                    try:
                        if IDENTITY_FILE.exists():
                            _tpid = IDENTITY_FILE.read_text().strip()
                    except Exception:
                        pass
                    _thas = 'provider_id' in _tcols
                    _tn = conn.execute("SELECT COUNT(*) FROM daily_traffic").fetchone()[0]
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS daily_traffic_v2 (
                            date        TEXT NOT NULL,
                            vpn_rx_mb   REAL DEFAULT 0,
                            vpn_tx_mb   REAL DEFAULT 0,
                            nic_rx_mb   REAL DEFAULT 0,
                            nic_tx_mb   REAL DEFAULT 0,
                            source      TEXT DEFAULT 'snapshot',
                            provider_id TEXT DEFAULT '',
                            PRIMARY KEY (date, provider_id)
                        )
                    """)
                    if _thas:
                        conn.execute("""INSERT OR IGNORE INTO daily_traffic_v2
                                        (date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source, provider_id)
                                        SELECT date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source,
                                               COALESCE(provider_id, '') FROM daily_traffic""")
                    else:
                        conn.execute("""INSERT OR IGNORE INTO daily_traffic_v2
                                        (date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source, provider_id)
                                        SELECT date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source, ?
                                        FROM daily_traffic""", (_tpid,))
                    _tmoved = conn.execute("SELECT COUNT(*) FROM daily_traffic_v2").fetchone()[0]
                    if _tmoved < _tn:
                        conn.execute("ROLLBACK")
                        logger.error(f"TrafficDB migration aborted — {_tn} rows in, {_tmoved} out. "
                                     f"Table left untouched.")
                    else:
                        conn.execute("DROP TABLE daily_traffic")
                        conn.execute("ALTER TABLE daily_traffic_v2 RENAME TO daily_traffic")
                        conn.execute("COMMIT")
                        logger.warning(f"TrafficDB: rebuilt with PRIMARY KEY (date, provider_id) — "
                                       f"{_tmoved} row(s) preserved")
                conn.commit()
                conn.close()
                cls._initialized = True
            except Exception as e:
                logger.warning(f"TrafficDB init failed: {e}")

    @classmethod
    def get_vpn_bytes(cls, date_str):
        """(vpn_rx_bytes, vpn_tx_bytes) stored for this node on date_str, (0, 0) if none.
        v1.4.75: the starting point for VpnDayCounter after a toolkit start, so a
        restart in the afternoon does not shrink the day to what came after it."""
        cls.init()
        MB = 1024 * 1024
        with cls._lock:
            conn = cls._conn()
            try:
                row = conn.execute(
                    "SELECT vpn_rx_mb, vpn_tx_mb FROM daily_traffic WHERE date = ? AND provider_id = ?",
                    (date_str, local_provider_id())).fetchone()
            finally:
                conn.close()
        if not row:
            return 0, 0
        return int((row['vpn_rx_mb'] or 0) * MB), int((row['vpn_tx_mb'] or 0) * MB)

    @classmethod
    def upsert_day(cls, date_str, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source='snapshot'):
        """Insert or update one day's traffic. date_str = YYYY-MM-DD."""
        cls.init()
        with cls._lock:
            try:
                conn = cls._conn()
                conn.execute("""
                    INSERT INTO daily_traffic(date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source, provider_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(date, provider_id) DO UPDATE SET
                        vpn_rx_mb = excluded.vpn_rx_mb,
                        vpn_tx_mb = excluded.vpn_tx_mb,
                        nic_rx_mb = excluded.nic_rx_mb,
                        nic_tx_mb = excluded.nic_tx_mb,
                        source    = excluded.source
                """, (date_str, round(vpn_rx_mb, 3), round(vpn_tx_mb, 3),
                      round(nic_rx_mb, 3), round(nic_tx_mb, 3), source, local_provider_id()))
                conn.commit()
                conn.close()
            except Exception as e:
                logger.warning(f"TrafficDB upsert_day failed: {e}")

    @classmethod
    def import_vnstat_history(cls, vnstat_data):
        """Import vnstat day[] and month[] data at startup — VPN-only filter.

        Runs once per toolkit start (_traffic_history_imported flag).

        FILTER RULE — only import days/months where VPN traffic actually existed:
          - A day is imported ONLY if myst*/wg*/tun* interfaces had traffic that day.
          - NIC (eno1) data is included alongside VPN data for correct overhead calc.
          - Days with no VPN activity are skipped entirely — no relevance to
            Mysterium node monitoring, avoids polluting overhead with non-Mysterium
            traffic (browsing, SSH, updates, etc.).
          - Protects fresh installs: vnstat history before Mysterium = not imported.

        Priority rules:
          - vnstat_daily rows from the running backend are never overwritten.
          - vnstat_month_import rows are replaced by daily rows for same month.
          - Monthly fallback only for months with VPN data but no daily rows.
        """
        cls.init()
        if not vnstat_data:
            return 0
        interfaces = vnstat_data.get("interfaces", [])
        json_ver = vnstat_data.get("jsonversion", "2")
        unit_mult = 1024 if json_ver == "1" else 1
        MB = 1024 * 1024
        vpn_prefixes = ("myst", "wg", "tun")

        day_vpn = {}   # YYYY-MM-DD -> {rx, tx}  VPN interfaces only
        day_nic = {}   # YYYY-MM-DD -> {rx, tx}  physical NIC only
        month_vpn = {} # YYYY-MM -> {rx, tx}
        month_nic = {}

        for iface in interfaces:
            name = iface.get("name", "")
            is_vpn = any(name.startswith(p) for p in vpn_prefixes)
            traffic = iface.get("traffic", {})

            for entry in traffic.get("day", []):
                d = entry.get("date", {})
                yr, mo, dy = d.get("year", 0), d.get("month", 0), d.get("day", 0)
                if not yr or not mo or not dy:
                    continue
                key = f"{yr:04d}-{mo:02d}-{dy:02d}"
                rx_mb = entry.get("rx", 0) * unit_mult / MB
                tx_mb = entry.get("tx", 0) * unit_mult / MB
                if is_vpn:
                    if key not in day_vpn:
                        day_vpn[key] = {"rx": 0.0, "tx": 0.0}
                    day_vpn[key]["rx"] += rx_mb
                    day_vpn[key]["tx"] += tx_mb
                else:
                    if key not in day_nic:
                        day_nic[key] = {"rx": 0.0, "tx": 0.0}
                    day_nic[key]["rx"] += rx_mb
                    day_nic[key]["tx"] += tx_mb

            for m in traffic.get("month", []):
                d = m.get("date", {})
                yr, mo = d.get("year", 0), d.get("month", 0)
                if not yr or not mo:
                    continue
                key = f"{yr:04d}-{mo:02d}"
                rx_mb = m.get("rx", 0) * unit_mult / MB
                tx_mb = m.get("tx", 0) * unit_mult / MB
                if is_vpn:
                    if key not in month_vpn:
                        month_vpn[key] = {"rx": 0.0, "tx": 0.0}
                    month_vpn[key]["rx"] += rx_mb
                    month_vpn[key]["tx"] += tx_mb
                else:
                    if key not in month_nic:
                        month_nic[key] = {"rx": 0.0, "tx": 0.0}
                    month_nic[key]["rx"] += rx_mb
                    month_nic[key]["tx"] += tx_mb

        imported_days = 0
        imported_months = 0

        with cls._lock:
            try:
                conn = cls._conn()

                # Step 1: Daily rows — only where VPN traffic existed
                for date_str in sorted(day_vpn.keys()):
                    v = day_vpn[date_str]
                    if v["rx"] + v["tx"] == 0:
                        continue  # No VPN traffic this day — skip
                    n = day_nic.get(date_str, {"rx": 0.0, "tx": 0.0})
                    # Remove month_import placeholder — daily is better
                    conn.execute(
                        "DELETE FROM daily_traffic WHERE date = ? AND source = ?",
                        (date_str[:7] + "-01", "vnstat_month_import")
                    )
                    # Never overwrite vnstat_daily rows from the running backend
                    conn.execute("""
                        INSERT OR IGNORE INTO daily_traffic
                            (date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source, provider_id)
                        VALUES (?, ?, ?, ?, ?, 'vnstat_backfill', ?)
                    """, (date_str,
                          round(v["rx"], 3), round(v["tx"], 3),
                          round(n["rx"], 3), round(n["tx"], 3), local_provider_id()))
                    imported_days += conn.execute("SELECT changes()").fetchone()[0]

                # Step 2: Monthly fallback — only months with VPN traffic, no daily rows
                for key in sorted(month_vpn.keys()):
                    v = month_vpn[key]
                    if v["rx"] + v["tx"] == 0:
                        continue  # No VPN traffic this month — skip
                    existing = conn.execute(
                        "SELECT COUNT(*) FROM daily_traffic WHERE strftime('%Y-%m', date) = ? AND source != ?",
                        (key, "vnstat_month_import")
                    ).fetchone()[0]
                    if existing > 0:
                        continue
                    n = month_nic.get(key, {"rx": 0.0, "tx": 0.0})
                    conn.execute("""
                        INSERT OR REPLACE INTO daily_traffic
                            (date, vpn_rx_mb, vpn_tx_mb, nic_rx_mb, nic_tx_mb, source, provider_id)
                        VALUES (?, ?, ?, ?, ?, 'vnstat_month_import', ?)
                    """, (key + "-01",
                          round(v["rx"], 3), round(v["tx"], 3),
                          round(n["rx"], 3), round(n["tx"], 3), local_provider_id()))
                    imported_months += conn.execute("SELECT changes()").fetchone()[0]

                conn.commit()
                conn.close()
                if imported_days:
                    logger.info(f"TrafficDB: imported {imported_days} vnstat daily rows (VPN-filtered)")
                if imported_months:
                    logger.info(f"TrafficDB: imported {imported_months} vnstat month fallback rows (VPN-filtered)")
            except Exception as e:
                logger.warning(f"TrafficDB import_vnstat_history failed: {e}")

        return imported_days + imported_months

    @classmethod
    def get_range(cls, days_back=None, months_back=None):
        """Return list of daily records sorted ascending.
        days_back=30    → last 30 calendar days
        months_back=3   → first day of the month 3 months ago (real boundaries)
        None            → all records
        """
        cls.init()
        # De-duplication filter: exclude vnstat_month_import records for any month
        # that already has vnstat_daily records — avoids double-counting.
        no_dupe = """
            NOT (
                source = 'vnstat_month_import'
                AND strftime('%Y-%m', date) IN (
                    SELECT DISTINCT strftime('%Y-%m', date)
                    FROM daily_traffic
                    WHERE source = 'vnstat_daily'
                )
            )
        """
        try:
            conn = cls._conn()
            if days_back is not None:
                cutoff = (datetime.now() - timedelta(days=days_back)).strftime('%Y-%m-%d')
                rows = conn.execute(
                    f"SELECT * FROM daily_traffic WHERE date >= ? AND {no_dupe} ORDER BY date ASC",
                    (cutoff,)
                ).fetchall()
            elif months_back is not None:
                # Use real month boundary: first day of the month N months ago
                from datetime import date as _date
                today = _date.today()
                month = today.month - months_back
                year  = today.year + month // 12
                month = month % 12 or 12
                if today.month - months_back <= 0:
                    year  = today.year - ((-( today.month - months_back) // 12) + 1)
                    month = (today.month - months_back) % 12 or 12
                cutoff = f"{year:04d}-{month:02d}-01"
                rows = conn.execute(
                    f"SELECT * FROM daily_traffic WHERE date >= ? AND {no_dupe} ORDER BY date ASC",
                    (cutoff,)
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM daily_traffic WHERE {no_dupe} ORDER BY date ASC"
                ).fetchall()
            conn.close()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"TrafficDB get_range failed: {e}")
            return []

    @classmethod
    def get_totals(cls):
        """Return all-time totals, consistent with get_range() live-month supplement.

        The current month's partial daily rows are replaced by the live vnstat
        monthly total — same logic as the supplement in get_traffic_history() —
        so All Time never differs from the history-tab totals.
        """
        cls.init()
        try:
            from datetime import date as _date
            today = _date.today()
            this_month = today.strftime('%Y-%m')

            conn = cls._conn()

            # Sum all rows except current month (current month replaced by live data below)
            row = conn.execute("""
                SELECT
                    SUM(vpn_rx_mb) as vpn_rx,
                    SUM(vpn_tx_mb) as vpn_tx,
                    SUM(nic_rx_mb) as nic_rx,
                    SUM(nic_tx_mb) as nic_tx,
                    MIN(date) as oldest,
                    COUNT(*) as days
                FROM daily_traffic
                WHERE strftime('%Y-%m', date) != ?
                AND NOT (
                    source = 'vnstat_month_import'
                    AND strftime('%Y-%m', date) IN (
                        SELECT DISTINCT strftime('%Y-%m', date)
                        FROM daily_traffic
                        WHERE source = 'vnstat_daily'
                    )
                )
            """, (this_month,)).fetchone()
            conn.close()

            vpn_rx = row['vpn_rx'] or 0
            vpn_tx = row['vpn_tx'] or 0
            nic_rx = row['nic_rx'] or 0
            nic_tx = row['nic_tx'] or 0
            oldest = row['oldest']
            days   = row['days'] or 0

            # Add live current-month data from vnstat (same supplement as get_range)
            try:
                vnstat = MetricsCollector._get_vnstat_traffic()
                if vnstat:
                    MB = 1024 * 1024
                    vpn_rx += vnstat.get('vpn_month_rx', 0) / MB
                    vpn_tx += vnstat.get('vpn_month_tx', 0) / MB
                    nic_rx += vnstat.get('month_rx', 0) / MB
                    nic_tx += vnstat.get('month_tx', 0) / MB
                    days   += 1  # current month counts as 1 entry
            except Exception:
                pass

            return {
                'vpn_rx_mb':  round(vpn_rx, 2),
                'vpn_tx_mb':  round(vpn_tx, 2),
                'nic_rx_mb':  round(nic_rx, 2),
                'nic_tx_mb':  round(nic_tx, 2),
                'oldest':     oldest,
                'newest':     today.isoformat(),
                'days':       days,
            }
        except Exception as e:
            logger.warning(f"TrafficDB get_totals failed: {e}")
        return {'vpn_rx_mb': 0, 'vpn_tx_mb': 0, 'nic_rx_mb': 0, 'nic_tx_mb': 0,
                'oldest': None, 'newest': None, 'days': 0}


_node_start_state = {'pid': None, 'start': None, 'source': '', 'checked': 0.0,
                     'logged_source': ''}
_node_start_lock = Lock()


def _parse_go_duration(text):
    """Seconds in a Go time.Duration string such as '43m34.200713967s'."""
    import re as _re
    units = {'h': 3600.0, 'm': 60.0, 's': 1.0, 'ms': 1e-3,
             'us': 1e-6, 'µs': 1e-6, 'ns': 1e-9}
    parts = _re.findall(r'([\d.]+)(ms|us|µs|ns|h|m|s)', text or '')
    if not parts:
        raise ValueError(f'not a duration: {text!r}')
    return sum(float(n) * units[u] for n, u in parts)


def _node_process_start_iso():
    """ISO-8601 start time (UTC) of the node process that owns the sessions.

    This is the cutoff for orphaned session rows: a provider session lives in the
    node's memory, so no live session can predate the process. Rows started
    earlier are left behind by a node that stopped before they closed, and the
    node reports them as 'New' forever.

    v1.4.38. This used to scan for a process named exactly 'myst' and fall back
    to now-7d, silently, when there was none. A node started from any other
    binary name was never found — on 23 September 2026 the laptop and the VPS,
    both running a custom build as `myst-dev`, were on the fallback, and three
    orphans from 19-20 September showed as active sessions for 89 hours on a
    node that had been up 43 minutes. A substring match is no better: psutil also
    lists kernel threads such as `kworker/…-wg-crypt-myst0`.

    The node now says which process it is. /healthcheck is an unprotected
    TequilAPI route (tequilapi/tequil/routes.go) returning the PID and uptime:
      1. PID start time, when that PID exists here and agrees with the uptime
         (a node in Docker reports a PID from its own namespace; the check
         keeps an unrelated host process from being taken for it)
      2. now - uptime, when the PID cannot be used — TequilAPI starts a few
         seconds after the process, which only makes the cutoff slightly later
      3. the last good answer, while the node does not respond
      4. a process named exactly 'myst'
      5. now - 7 days, logged, because every orphan younger than that then
         shows as a live session
    The source is kept in _node_start_state and reported in the sessions payload.
    """
    now = datetime.now(timezone.utc)
    if NO_LOCAL_NODE:   # v1.4.89: no node here to ask, nothing left open by one
        return now.isoformat()
    with _node_start_lock:
        st = _node_start_state
        # Two callers per collector cycle; one healthcheck serves both.
        if st['start'] is not None and time.time() - st['checked'] < 30:
            return st['start'].isoformat()

        start, source, pid = None, '', None
        hc_error = ''
        try:
            resp = requests.get(f'{NODE_API_URL}/healthcheck', timeout=3)
            if resp.status_code == 200:
                hc = resp.json()
                pid = hc.get('process')
                up_start = now - timedelta(seconds=_parse_go_duration(hc.get('uptime')))
                start, source = up_start, 'healthcheck_uptime'
                if pid:
                    try:
                        ct = datetime.fromtimestamp(psutil.Process(int(pid)).create_time(),
                                                    tz=timezone.utc)
                        # The process starts first, TequilAPI follows within
                        # seconds. Allow five minutes for a slow bootstrap.
                        if timedelta(seconds=-5) <= (up_start - ct) <= timedelta(minutes=5):
                            start, source = ct, 'healthcheck_pid'
                    except (psutil.Error, ValueError, TypeError, OverflowError):
                        pass
            else:
                hc_error = f'HTTP {resp.status_code}'
        except Exception as e:
            hc_error = type(e).__name__

        if start is None and st['start'] is not None and st['source'] != 'fallback_7d':
            start = st['start']
            source = st['source'].replace('_cached', '') + '_cached'
            pid = st['pid']

        if start is None:
            try:
                starts = [p.info['create_time'] for p in psutil.process_iter(['name', 'create_time'])
                          if (p.info.get('name') or '').lower() == 'myst' and p.info.get('create_time')]
                if starts:
                    start = datetime.fromtimestamp(min(starts), tz=timezone.utc)
                    source = 'process_name'
            except Exception:
                pass

        if start is None:
            start, source = now - timedelta(days=7), 'fallback_7d'

        if source != st['logged_source']:
            if source == 'fallback_7d':
                logger.warning(
                    f'Node start time unknown (healthcheck: {hc_error or "no usable answer"}, '
                    f'no process named myst) — sessions from the last 7 days that the node '
                    f'left open count as active until this resolves')
            else:
                log_result(f'Node start time from {source}: {start.isoformat()}'
                           + (f' (pid {pid})' if pid else ''))
            st['logged_source'] = source

        st.update({'pid': pid, 'start': start, 'source': source, 'checked': time.time()})
        return start.isoformat()


def _node_start_source():
    """How the current node start time was determined — see _node_process_start_iso."""
    return _node_start_state.get('source') or 'unknown'


# Earnings below this threshold (in MYST) are treated as zero for consumer
# classification. The node occasionally emits sessions with tokens=1 (1 wei =
# 1e-18 MYST) — a node-side artifact, not a real payment. With strict ==0 /
# >0 comparisons those 1-wei artifacts made probe-pattern consumers count as
# "paying" and suppressed their 🔧 probe flag. The smallest real payment
# observed is ~1.3e-5 MYST, so 1e-6 cleanly separates artifacts from payments.
PROBE_EARNINGS_EPSILON = 1e-6

# v1.4.57: consumers are grouped by what the node recorded, nothing guessed.
# The former "probe" rule (>=5 sessions, ~0 MYST, <2 MB/session) labelled
# consumers "Mysterium quality monitoring" without evidence: it hid a consumer
# confirmed on-chain as a real user and missed the costliest non-payer (88.8 MB,
# >2 MB per session). Real monitoring services (monitoring, noop) are still
# excluded by service type.
NO_TRAFFIC_MAX_MB = 0.01     # up to ~10 KB: nothing transferred worth naming
UNPAID_MIN_MB = 1.0          # unpaid with less than this: a connection test


def _payment_class(earnings_myst, data_mb):
    """'paying', 'unpaid' (data served, nothing paid), 'test' (at most a token
    amount — the 1-wei first invoice — and under UNPAID_MIN_MB) or 'no_traffic'
    (nothing paid, nothing transferred) — from the node's own figures."""
    if (earnings_myst or 0) > PROBE_EARNINGS_EPSILON:
        return 'paying'
    if (data_mb or 0) <= NO_TRAFFIC_MAX_MB and not (earnings_myst or 0) > 0:
        return 'no_traffic'        # nothing paid, nothing transferred
    if data_mb < UNPAID_MIN_MB:
        return 'test'
    return 'unpaid'


def _payment_summary(consumers):
    """Counts per payment class, plus the data served to unpaid consumers."""
    cls = [c.get('payment_class') for c in consumers]
    return {
        'paying_consumers':     cls.count('paying'),
        'unpaid_consumers':     cls.count('unpaid'),
        'unpaid_mb':            round(sum(c.get('total_data_mb') or 0 for c in consumers
                                          if c.get('payment_class') == 'unpaid'), 1),
        'test_consumers':       cls.count('test'),
        'no_traffic_consumers': cls.count('no_traffic'),
    }


class SessionDB:
    """Persistent session history database using SQLite.

    Stores every session fetched from TequilAPI before Mysterium zeros the
    tokens field after settlement. This gives permanent per-session earnings
    history that survives node restarts, settlements, and toolkit updates.

    Schema:
      sessions(
        id              TEXT PRIMARY KEY,   -- TequilAPI session UUID
        consumer_id     TEXT,
        service_type    TEXT,
        status          TEXT,
        started_at      TEXT,               -- ISO datetime
        duration_secs   INTEGER,
        bytes_sent      INTEGER,
        bytes_received  INTEGER,
        tokens          INTEGER,            -- raw wei — saved BEFORE zeroing
        consumer_country TEXT,
        first_seen      TEXT,               -- when toolkit first recorded it
        last_seen       TEXT,               -- last update from API
        tokens_frozen   INTEGER DEFAULT 0   -- 1 = tokens were > 0 when first seen
      )
    """

    _db_path = Path(__file__).parent / 'databases' / 'sessions_history.db'
    _initialized = False
    _lock = Lock()
    # Set by init() when the v1.4.4 tokens migration runs, so the rollup — which was
    # aggregated from clamped values — gets rebuilt from the corrected sessions.
    _tokens_migrated = False

    @classmethod
    def _conn(cls):
        conn = sqlite3.connect(str(cls._db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @classmethod
    def init(cls):
        if cls._initialized:
            return
        cls._db_path.parent.mkdir(parents=True, exist_ok=True)
        with cls._lock:
            try:
                conn = cls._conn()
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS sessions (
                        id               TEXT PRIMARY KEY,
                        consumer_id      TEXT DEFAULT '',
                        service_type     TEXT DEFAULT '',
                        status           TEXT DEFAULT '',
                        started_at       TEXT DEFAULT '',
                        duration_secs    INTEGER DEFAULT 0,
                        bytes_sent       INTEGER DEFAULT 0,
                        bytes_received   INTEGER DEFAULT 0,
                        tokens           TEXT    DEFAULT '0',
                        consumer_country TEXT DEFAULT '',
                        first_seen       TEXT DEFAULT '',
                        last_seen        TEXT DEFAULT '',
                        tokens_frozen    INTEGER DEFAULT 0,
                        provider_id      TEXT DEFAULT ''
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_started ON sessions(started_at)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_service ON sessions(service_type)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_provider ON sessions(provider_id)")
                # Migrate existing databases — add provider_id column if missing
                try:
                    conn.execute("ALTER TABLE sessions ADD COLUMN provider_id TEXT DEFAULT ''")
                    conn.execute("CREATE INDEX IF NOT EXISTS idx_provider ON sessions(provider_id)")
                    logger.info("SessionDB: added provider_id column to existing database")
                except Exception:
                    pass  # Column already exists
                # Note: we do NOT backfill provider_id for existing rows.
                # Existing rows without provider_id may belong to a different node
                # that was migrated. Only new sessions get provider_id set.
                # Analytics uses date filter as fallback for rows without provider_id.

                # v1.4.4: migrate tokens from INTEGER to TEXT.
                #
                # The node reports tokens as a Go *big.Int (consumer/session/session.go
                # and tequilapi/contract/session.go), serialised as a JSON number with
                # unlimited precision — there is no cap on the node side. SQLite's
                # INTEGER is signed 64-bit, topping out at 9223372036854775807, which
                # is only 9.223372 MYST. upsert_sessions clamped incoming values to
                # that maximum, so every session worth more than ~9.22 MYST was stored
                # short. Verified against a live node: session a8e09bbb reported
                # 13779037025053810949 (13.779 MYST) while the database held the clamp
                # value — 4.556 MYST lost on that one session.
                #
                # TEXT stores wei exactly. Clamped rows are corrected automatically by
                # upsert_sessions as soon as the node serves that session again.
                try:
                    cols = conn.execute("PRAGMA table_info(sessions)").fetchall()
                    tokens_type = next((c[2] for c in cols if c[1] == 'tokens'), '')
                    if str(tokens_type).upper() != 'TEXT':
                        clamped = conn.execute(
                            "SELECT COUNT(*) FROM sessions WHERE tokens = 9223372036854775807"
                        ).fetchone()[0]
                        logger.info("SessionDB: migrating tokens column from INTEGER to TEXT "
                                    f"({clamped} rows currently stuck at the clamp value)")
                        conn.execute("ALTER TABLE sessions RENAME TO sessions_old_int")
                        conn.execute("""
                            CREATE TABLE sessions (
                                id               TEXT PRIMARY KEY,
                                consumer_id      TEXT DEFAULT '',
                                service_type     TEXT DEFAULT '',
                                status           TEXT DEFAULT '',
                                started_at       TEXT DEFAULT '',
                                duration_secs    INTEGER DEFAULT 0,
                                bytes_sent       INTEGER DEFAULT 0,
                                bytes_received   INTEGER DEFAULT 0,
                                tokens           TEXT    DEFAULT '0',
                                consumer_country TEXT DEFAULT '',
                                first_seen       TEXT DEFAULT '',
                                last_seen        TEXT DEFAULT '',
                                tokens_frozen    INTEGER DEFAULT 0,
                                provider_id      TEXT DEFAULT ''
                            )
                        """)
                        conn.execute("""
                            INSERT INTO sessions
                                (id, consumer_id, service_type, status, started_at,
                                 duration_secs, bytes_sent, bytes_received, tokens,
                                 consumer_country, first_seen, last_seen, tokens_frozen,
                                 provider_id)
                            SELECT id, consumer_id, service_type, status, started_at,
                                   duration_secs, bytes_sent, bytes_received,
                                   CAST(tokens AS TEXT),
                                   consumer_country, first_seen, last_seen, tokens_frozen,
                                   provider_id
                            FROM sessions_old_int
                        """)
                        conn.execute("DROP TABLE sessions_old_int")
                        conn.execute("CREATE INDEX IF NOT EXISTS idx_started ON sessions(started_at)")
                        conn.execute("CREATE INDEX IF NOT EXISTS idx_service ON sessions(service_type)")
                        conn.execute("CREATE INDEX IF NOT EXISTS idx_provider ON sessions(provider_id)")
                        logger.info("SessionDB: tokens column migrated to TEXT")
                        cls._tokens_migrated = True
                        # The rollup was aggregated from clamped session values, so its
                        # daily totals are short by the truncated amount. Wipe it here,
                        # inside the migration, rather than relying on startup ordering:
                        # the background collector can call backfill_if_empty() before
                        # the startup hook runs, and a rollup that is already populated
                        # would then never be rebuilt.
                        try:
                            RollupDB.clear()
                            logger.info("RollupDB: cleared for rebuild from corrected sessions")
                        except Exception as e:
                            logger.warning(f"RollupDB clear after tokens migration failed: {e}")
                except Exception as e:
                    logger.warning(f"SessionDB tokens migration failed: {e}")

                conn.commit()
                conn.close()
                cls._initialized = True
            except Exception as e:
                logger.warning(f"SessionDB init failed: {e}")

    @classmethod
    def upsert_sessions(cls, sessions_list):
        """Upsert a batch of sessions from TequilAPI.

        Critical: on INSERT we save the tokens value as-is.
        On UPDATE we only overwrite tokens if the new value > 0 OR if tokens
        were never frozen (tokens_frozen=0). This prevents a zeroed API
        response from wiping a previously recorded real token value.
        """
        cls.init()
        if not sessions_list:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        # Read provider identity from file — set once, never changes for this install
        _provider_id = ''
        try:
            if IDENTITY_FILE.exists():
                _provider_id = IDENTITY_FILE.read_text().strip()
        except Exception:
            pass
        saved = 0
        with cls._lock:
            try:
                conn = cls._conn()
                for s in sessions_list:
                    sid = s.get('id', '')
                    if not sid:
                        continue
                    # v1.4.4: store the exact value. This used to be
                    #   tokens = min(_raw_tokens, 9223372036854775807)
                    # because the column was INTEGER. The node sends a *big.Int with
                    # no upper bound, so anything above ~9.22 MYST was silently
                    # truncated to the clamp value. The column is TEXT now.
                    tokens = str(int(s.get('tokens', 0) or 0))
                    conn.execute("""
                        INSERT INTO sessions
                            (id, consumer_id, service_type, status, started_at,
                             duration_secs, bytes_sent, bytes_received, tokens,
                             consumer_country, first_seen, last_seen, tokens_frozen,
                             provider_id)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET
                            status           = excluded.status,
                            -- Duration: only trust the API value for Completed sessions.
                            -- For 'New' rows the node fabricates duration = now - Started
                            -- on every API call (node source: consumer/session/session.go
                            -- GetDuration — Updated is zero for New rows). Dead sessions
                            -- with a lost final write stay 'New' forever, so accepting
                            -- excluded.duration_secs made the stored value grow without
                            -- bound on every poll (days of fake duration). Freeze at the
                            -- first recorded value instead; the exact duration arrives
                            -- with the Completed write if the session ever closes cleanly.
                            duration_secs    = CASE
                                WHEN excluded.status = 'Completed' THEN excluded.duration_secs
                                ELSE sessions.duration_secs
                            END,
                            bytes_sent       = MAX(sessions.bytes_sent,    excluded.bytes_sent),
                            bytes_received   = MAX(sessions.bytes_received, excluded.bytes_received),
                            -- Preserve tokens: only update if incoming > 0 or never frozen.
                            -- v1.4.4: tokens is TEXT now, and in SQLite any TEXT value
                            -- compares greater than any INTEGER — so `excluded.tokens > 0`
                            -- would be true even for '0' and ''. CAST AS REAL compares the
                            -- numeric value; precision loss is irrelevant for a > 0 test.
                            tokens           = CASE
                                WHEN CAST(excluded.tokens AS REAL) > 0 THEN excluded.tokens
                                WHEN sessions.tokens_frozen = 1 THEN sessions.tokens
                                ELSE excluded.tokens
                            END,
                            tokens_frozen    = CASE
                                WHEN CAST(excluded.tokens AS REAL) > 0 THEN 1
                                ELSE sessions.tokens_frozen
                            END,
                            last_seen        = excluded.last_seen,
                            -- Only update country if we don't have it yet
                            consumer_country = CASE
                                WHEN sessions.consumer_country = '' THEN excluded.consumer_country
                                ELSE sessions.consumer_country
                            END,
                            provider_id      = CASE
                                WHEN sessions.provider_id = '' THEN excluded.provider_id
                                ELSE sessions.provider_id
                            END
                    """, (
                        sid,
                        s.get('consumer_id', ''),
                        s.get('service_type', ''),
                        s.get('status', ''),
                        s.get('created_at', s.get('started_at', '')),
                        int(s.get('duration', 0) or 0),
                        int(s.get('bytes_sent', 0) or 0),
                        int(s.get('bytes_received', 0) or 0),
                        tokens,
                        s.get('consumer_country', ''),
                        now,  # first_seen (ignored on conflict)
                        now,  # last_seen
                        # tokens is a string now — compare the numeric value
                        1 if int(tokens) > 0 else 0,
                        _provider_id,
                    ))
                    saved += 1
                conn.commit()
                conn.close()
            except Exception as e:
                logger.warning(f"SessionDB upsert failed: {e}")
        return saved

    @classmethod
    def raise_live_totals(cls, live_sessions):
        """Raise stored tokens and bytes to what the node holds in memory (v1.4.69).

        The node writes a session's tokens and bytes only when it closes cleanly; while
        it runs they exist in the node's memory (/events/state). A node restart or crash
        during a multi-day session loses that final write, and the archive kept 0 for a
        session that had earned — 16.55 MYST on one live session when this was found.

        Only raises: tokens are written when the live value is larger, bytes take the
        maximum, status and duration are left alone (a late live value can never turn a
        Completed row back). Only rows that already exist are touched; the regular
        upsert creates them. Returns the number of rows whose tokens went up, or None
        when the database could not be written (logged)."""
        cls.init()
        raised = 0
        with cls._lock:
            try:
                conn = cls._conn()
                for s in live_sessions:
                    sid = s.get('id')
                    if not sid:
                        continue
                    tok = str(int(s.get('tokens') or 0))
                    if int(tok) > 0:
                        cur = conn.execute(
                            "UPDATE sessions SET tokens = ?, tokens_frozen = 1 "
                            "WHERE id = ? AND CAST(? AS REAL) > CAST(tokens AS REAL)",
                            (tok, sid, tok))
                        raised += cur.rowcount
                    conn.execute(
                        "UPDATE sessions SET bytes_sent = MAX(bytes_sent, ?), "
                        "bytes_received = MAX(bytes_received, ?) WHERE id = ?",
                        (int(s.get('bytes_sent') or 0), int(s.get('bytes_received') or 0), sid))
                conn.commit()
                conn.close()
            except Exception as e:
                logger.warning(f"SessionDB live totals not stored: {e}")
                return None
        return raised

    @classmethod
    def get_stats(cls):
        """Return summary stats for display."""
        cls.init()
        try:
            conn = cls._conn()
            row = conn.execute("""
                SELECT COUNT(*) as total,
                       SUM(CASE WHEN tokens_frozen=1 THEN 1 ELSE 0 END) as with_earnings,
                       MIN(started_at) as oldest,
                       MAX(started_at) as newest
                FROM sessions WHERE service_type != 'monitoring'
            """).fetchone()
            # v1.4.4: tokens is TEXT and holds wei, which is beyond the range where a
            # float keeps every digit — sum it exactly in Python. Bytes stay in SQL;
            # they fit comfortably in 64-bit.
            _tok_total = 0
            for (t,) in conn.execute(
                    "SELECT tokens FROM sessions WHERE service_type != 'monitoring'"):
                try:
                    _tok_total += int(t or 0)
                except (TypeError, ValueError):
                    pass
            row2 = conn.execute("""
                SELECT SUM(CAST(bytes_sent AS REAL) + CAST(bytes_received AS REAL)) as total_bytes
                FROM sessions WHERE service_type != 'monitoring'
            """).fetchone()
            conn.close()
            if row:
                total_tokens = float(_tok_total)
                total_bytes  = float(row2['total_bytes']  or 0) if row2 else 0.0
                return {
                    'total':         row['total'] or 0,
                    'with_earnings': row['with_earnings'] or 0,
                    'total_tokens':  int(total_tokens),
                    'total_myst':    round(total_tokens / 1e18, 6),
                    'total_gb':      round(total_bytes / (1024**3), 3),
                    'oldest':        (row['oldest'] or '')[:10],
                    'newest':        (row['newest'] or '')[:10],
                }
        except Exception as e:
            logger.warning(f"SessionDB get_stats failed: {e}")
        return {'total': 0, 'with_earnings': 0, 'total_tokens': 0,
                'total_myst': 0, 'total_gb': 0, 'oldest': None, 'newest': None}

    @classmethod
    def get_observed_active(cls, window_secs=600, min_started_iso=None):
        """Return sessions we observed active recently, from the local session log.

        The Mysterium node never exposes live-active sessions over the API — they
        live only in the node's in-memory map. But every time the node DOES surface a
        session (on open/update), upsert_sessions records it here with the real consumer
        wallet, time and bytes. This returns those records whose last_seen is within the
        window and that are not yet marked Completed.

        min_started_iso (v1.3.4): the node's /sessions list permanently contains stale
        'New' rows that were never closed (e.g. after a node crash). Every fetch
        refreshes their last_seen, so a last_seen window alone let ~50 months-old
        zombies through as "active". A live session cannot predate the node process
        that owns it, so callers pass the node process start time and anything started
        before it is excluded — real multi-day consumers (started after the last node
        boot) still show.
        """
        cls.init()
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(seconds=window_secs)).isoformat()
            params = [cutoff]
            started_clause = ''
            if min_started_iso:
                started_clause = 'AND started_at >= ?'
                params.append(min_started_iso)
            conn = cls._conn()
            rows = conn.execute(f"""
                SELECT id, consumer_id, service_type, status, started_at,
                       duration_secs, bytes_sent, bytes_received, tokens,
                       consumer_country, first_seen, last_seen
                FROM sessions
                WHERE service_type != 'monitoring'
                  AND last_seen >= ?
                  {started_clause}
                  AND LOWER(status) NOT IN ('completed', 'closed', '')
                ORDER BY last_seen DESC
                LIMIT 50
            """, params).fetchall()
            conn.close()
            out = []
            for r in rows:
                tokens = int(r['tokens'] or 0)
                out.append({
                    'id':               r['id'],
                    'consumer_id':      r['consumer_id'] or 'unknown',
                    'service_type':     r['service_type'] or '',
                    'status':           r['status'] or '',
                    'started':          r['started_at'] or '',
                    'duration_secs':    int(r['duration_secs'] or 0),
                    # v1.4.89: the node counts a session's bytes from the consumer's
                    # side (see _NODE_OUT_FIELD); Out is what this node sent.
                    'data_out':         round(int(r['bytes_received'] or 0) / (1024 * 1024), 2),
                    'data_in':          round(int(r['bytes_sent'] or 0) / (1024 * 1024), 2),
                    'data_total':       round((int(r['bytes_sent'] or 0) + int(r['bytes_received'] or 0)) / (1024 * 1024), 2),
                    'tokens':           tokens,
                    'earnings_myst':    round(tokens / 1e18, 8),
                    'consumer_country': r['consumer_country'] or '',
                    'last_seen':        r['last_seen'] or '',
                    'observed_active':  True,
                })
            return out
        except Exception as e:
            logger.warning(f"SessionDB get_observed_active failed: {e}")
            return []

    @classmethod
    def get_range(cls, limit=500, offset=0, service_type=None, search=None):
        """Return sessions sorted newest first.

        search: optional substring matched (case-insensitive) against
        consumer_id (wallet) OR session id — used by the dashboard search bar.
        """
        cls.init()
        try:
            conn = cls._conn()
            where, params = cls._build_filter(service_type, search)
            rows = conn.execute(
                f"SELECT * FROM sessions WHERE {where} "
                "ORDER BY started_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset]
            ).fetchall()
            conn.close()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"SessionDB get_range failed: {e}")
            return []

    @staticmethod
    def _build_filter(service_type=None, search=None):
        """Build the shared WHERE clause + params for get_range / count."""
        where = ["service_type!='monitoring'"]
        params = []
        if service_type:
            where.append("service_type=?")
            params.append(service_type)
        if search:
            where.append("(LOWER(consumer_id) LIKE ? OR LOWER(id) LIKE ?)")
            like = f"%{search.lower()}%"
            params.extend([like, like])
        return " AND ".join(where), params

    @classmethod
    def count(cls, service_type=None, search=None):
        """Count sessions matching the same filter as get_range."""
        cls.init()
        try:
            conn = cls._conn()
            where, params = cls._build_filter(service_type, search)
            n = conn.execute(
                f"SELECT COUNT(*) FROM sessions WHERE {where}", params
            ).fetchone()[0]
            conn.close()
            return int(n)
        except Exception as e:
            logger.warning(f"SessionDB count failed: {e}")
            return 0

    @classmethod
    def backfill_countries(cls, live_sessions):
        """Backfill consumer_country for archived sessions that have an empty country.

        Called after get_sessions() loads live TequilAPI data.
        Matches by session ID and updates the DB row when:
        - The DB row has consumer_country = ''
        - The live TequilAPI session has a non-empty consumer_country

        This repairs old archive entries that were saved before consumer_country
        was available (e.g. sessions saved while API was loading).
        """
        cls.init()
        if not live_sessions:
            return 0
        # Build lookup: id → country from live sessions
        country_map = {
            s['id']: s['consumer_country']
            for s in live_sessions
            if s.get('id') and s.get('consumer_country')
        }
        if not country_map:
            return 0
        updated = 0
        try:
            with cls._lock:
                conn = cls._conn()
                for sid, country in country_map.items():
                    cur = conn.execute(
                        "UPDATE sessions SET consumer_country=? WHERE id=? AND consumer_country=''",
                        (country, sid)
                    )
                    updated += cur.rowcount
                conn.commit()
                conn.close()
            if updated:
                logger.info(f"SessionDB.backfill_countries: updated {updated} rows")
        except Exception as e:
            logger.warning(f"SessionDB.backfill_countries failed: {e}")
        return updated

    @classmethod
    def backfill_provider_id(cls, provider_id: str) -> int:
        """Set provider_id on all sessions that have empty provider_id.

        Called after the full startup fetch completes. During backfill, sessions
        are inserted before the identity is known, so provider_id is stored as ''.
        This one-time fix ensures DataManager stats (which filter by provider_id)
        count all backfilled sessions correctly.

        v1.4.5 — REFUSE when the table already holds rows from another node.
        The schema migration above states plainly that empty provider_id rows may
        belong to a different, migrated node and must not be backfilled. This
        method did exactly that anyway: it stamped every empty row with the local
        identity, which turned imported foreign sessions into local ones and
        destroyed the only evidence that they came from elsewhere. Blank rows
        written by this install before its identity was known are safe to claim;
        blank rows sitting next to a foreign provider_id are not, and that case is
        now reported instead of silently rewritten.
        """
        if not provider_id:
            return 0
        cls.init()
        updated = 0
        try:
            with cls._lock:
                conn = cls._conn()
                others = [r[0] for r in conn.execute(
                    "SELECT DISTINCT provider_id FROM sessions "
                    "WHERE provider_id != '' AND provider_id IS NOT NULL"
                ).fetchall()]
                foreign = [p for p in others if p != provider_id]
                if foreign:
                    blank = conn.execute(
                        "SELECT COUNT(*) FROM sessions "
                        "WHERE provider_id='' OR provider_id IS NULL"
                    ).fetchone()[0]
                    conn.close()
                    logger.warning(
                        f"SessionDB: provider_id backfill REFUSED — this database holds "
                        f"sessions from {len(foreign)} other node(s): "
                        f"{', '.join(p[:10] + '…' for p in foreign[:3])}. "
                        f"{blank} rows with no provider_id were left untouched; claiming "
                        f"them for {provider_id[:10]}… could mislabel another node's "
                        f"sessions. Check /api/database-health."
                    )
                    return 0
                cur = conn.execute(
                    "UPDATE sessions SET provider_id=? WHERE provider_id='' OR provider_id IS NULL",
                    (provider_id,)
                )
                updated = cur.rowcount
                conn.commit()
                conn.close()
        except Exception as e:
            logger.warning(f"SessionDB.backfill_provider_id failed: {e}")
        return updated


class RollupDB:
    """Permanent per-day aggregate of session earnings/data/counts, decoupled from
    the prunable raw session list (finding G1).

    Once a day is rolled up it survives session pruning forever, so 'lifetime'
    totals never shrink when old sessions are pruned. One row per
    (date, provider_id, service_type). This table is NEVER pruned — it is only
    cleared by an explicit user reset via /data/delete (full wipe).
    """
    _db_path = Path(__file__).parent / 'databases' / 'earnings_rollup.db'
    _lock = Lock()
    _backfilled = False
    # v1.4.73: PRAGMA user_version of the rollup database. Below this, the days
    # emptied by the old refresh_recent() are rebuilt once from the sessions table.
    REPAIR_VERSION = 1

    @classmethod
    def _conn(cls):
        conn = sqlite3.connect(str(cls._db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @classmethod
    def init(cls):
        cls._db_path.parent.mkdir(parents=True, exist_ok=True)
        with cls._lock:
            conn = cls._conn()
            conn.execute("""
                CREATE TABLE IF NOT EXISTS daily_totals (
                    date           TEXT    NOT NULL,
                    provider_id    TEXT    NOT NULL DEFAULT '',
                    service_type   TEXT    NOT NULL DEFAULT 'unknown',
                    sessions       INTEGER NOT NULL DEFAULT 0,
                    bytes_sent     INTEGER NOT NULL DEFAULT 0,
                    bytes_received INTEGER NOT NULL DEFAULT 0,
                    tokens         TEXT    NOT NULL DEFAULT '0',
                    PRIMARY KEY (date, provider_id, service_type)
                )
            """)
            # v1.4.3 migration: tokens was INTEGER. Token amounts are summed in wei,
            # and a single day of earnings exceeds SQLite's signed 64-bit ceiling of
            # ~9.2e18 — under 10 MYST. Every insert raised OverflowError, the
            # exception was swallowed, and the rollup never recorded a single row.
            # TEXT keeps wei exact; REAL would round and corrupt the earnings figures.
            try:
                cols = conn.execute("PRAGMA table_info(daily_totals)").fetchall()
                tokens_type = next((c[2] for c in cols if c[1] == 'tokens'), '')
                if str(tokens_type).upper() != 'TEXT':
                    logger.info("RollupDB: migrating tokens column from INTEGER to TEXT")
                    conn.execute("ALTER TABLE daily_totals RENAME TO daily_totals_old")
                    conn.execute("""
                        CREATE TABLE daily_totals (
                            date           TEXT    NOT NULL,
                            provider_id    TEXT    NOT NULL DEFAULT '',
                            service_type   TEXT    NOT NULL DEFAULT 'unknown',
                            sessions       INTEGER NOT NULL DEFAULT 0,
                            bytes_sent     INTEGER NOT NULL DEFAULT 0,
                            bytes_received INTEGER NOT NULL DEFAULT 0,
                            tokens         TEXT    NOT NULL DEFAULT '0',
                            PRIMARY KEY (date, provider_id, service_type)
                        )
                    """)
                    conn.execute("""
                        INSERT INTO daily_totals
                            (date, provider_id, service_type, sessions,
                             bytes_sent, bytes_received, tokens)
                        SELECT date, provider_id, service_type, sessions,
                               bytes_sent, bytes_received, CAST(tokens AS TEXT)
                        FROM daily_totals_old
                    """)
                    conn.execute("DROP TABLE daily_totals_old")
                    logger.info("RollupDB: tokens column migrated to TEXT")
            except Exception as e:
                logger.warning(f"RollupDB tokens migration failed: {e}")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_rollup_date ON daily_totals(date)")
            conn.commit()
            conn.close()

    @staticmethod
    def _aggregate(rows):
        """Aggregate raw session rows into {(date, provider_id, service_type): totals}."""
        agg = {}
        for r in rows:
            d = (r.get('started_at') or '')[:10]   # YYYY-MM-DD (UTC)
            if not d:
                continue
            key = (d, r.get('provider_id', '') or '',
                   r.get('service_type', 'unknown') or 'unknown')
            a = agg.setdefault(key, {'sessions': 0, 'bs': 0, 'br': 0, 'tok': 0})
            a['sessions'] += 1
            a['bs']  += int(r.get('bytes_sent', 0) or 0)
            a['br']  += int(r.get('bytes_received', 0) or 0)
            # tokens is a TEXT column holding wei. int() on an empty or
            # non-numeric value raises ValueError, and this runs inside
            # refresh_recent's try, so a single odd row used to abort the whole
            # rollup pass with nothing but a warning behind it.
            try:
                a['tok'] += int(r.get('tokens', 0) or 0)
            except (TypeError, ValueError):
                logger.warning(f"RollupDB: unusable tokens value {r.get('tokens')!r} "
                               f"in session {r.get('id', '?')} — counted as 0")
        return agg

    @classmethod
    def _upsert(cls, agg):
        if not agg:
            return
        try:
            with cls._lock:
                conn = cls._conn()
                for (d, prov, svc), a in agg.items():
                    conn.execute("""
                        INSERT INTO daily_totals
                            (date, provider_id, service_type, sessions, bytes_sent, bytes_received, tokens)
                        VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(date, provider_id, service_type) DO UPDATE SET
                            sessions=excluded.sessions, bytes_sent=excluded.bytes_sent,
                            bytes_received=excluded.bytes_received, tokens=excluded.tokens
                    """, (d, prov, svc, a['sessions'], a['bs'], a['br'], str(a['tok'])))
                conn.commit()
                conn.close()
            record_db_success('RollupDB')
        except Exception as e:
            # This used to propagate to a caller that only logged at debug level.
            record_db_failure('RollupDB', e)
            raise

    @classmethod
    def backfill_if_empty(cls):
        """Build the full rollup from all current sessions when it is empty — or
        when it is incomplete, which is the case the original version missed.

        The rollup used to be built once, the first time the table was empty, and
        `refresh_recent()` covered only the last few days from then on. On a fresh
        install those two run in the wrong order: the toolkit starts, the backfill
        aggregates a nearly empty sessions table and sets its flag, and only then
        does the collector pull months of history from the node. Everything older
        than the refresh window never reaches the rollup, and nothing notices —
        the dashboard's lifetime totals and service breakdown read from here, so
        they quietly describe a fraction of the data.

        Measured on a Pi: 620 sessions spanning 1 June to 14 September, a rollup
        holding 130 sessions across four days, and two of five service types
        missing entirely from the analytics card.

        The check is two indexed MIN() queries. If the oldest session predates the
        oldest rollup day, the rollup cannot be complete and is rebuilt once.

        v1.4.73: a third reason, 'repair'. Until v1.4.72 refresh_recent() emptied
        every day as it left its three-day window (see there), so a rollup can be
        complete at its oldest day and still miss almost every day after it. Each
        install rebuilds once from what its sessions table still holds, marked with
        PRAGMA user_version so a restart does not repeat it. In the repair a day
        only goes up: the oldest day in the sessions table can be partly pruned,
        and its rollup row may hold more than the sessions left for it.
        """
        cls.init()
        try:
            with cls._lock:
                conn = cls._conn()
                n = conn.execute("SELECT COUNT(*) FROM daily_totals").fetchone()[0]
                oldest_rollup = conn.execute(
                    "SELECT MIN(date) FROM daily_totals").fetchone()[0] if n else None
                user_version = conn.execute("PRAGMA user_version").fetchone()[0]
                conn.close()

            reason = None
            if n == 0:
                reason = 'empty'
            else:
                with SessionDB._lock:
                    sconn = SessionDB._conn()
                    oldest_session = sconn.execute(
                        "SELECT MIN(substr(started_at,1,10)) FROM sessions").fetchone()[0]
                    sconn.close()
                if oldest_session and oldest_rollup and oldest_session < oldest_rollup:
                    reason = f'incomplete (sessions from {oldest_session}, rollup from {oldest_rollup})'
            if reason is None and user_version < cls.REPAIR_VERSION:
                reason = 'repair (days emptied by the refresh before v1.4.73)'

            if reason is None:
                cls._backfilled = True
                return

            rows = SessionDB.get_range(limit=10_000_000, offset=0)
            agg = cls._aggregate(rows)
            if reason.startswith('repair'):
                agg = cls._without_lower_days(agg)
            # No DELETE before the rebuild. daily_totals is the permanent record:
            # sessions are pruned after 90 days by default, this table never is,
            # so it holds days whose sessions no longer exist anywhere. Clearing
            # it and rebuilding from the sessions table would destroy exactly the
            # history it is kept for. _upsert already does ON CONFLICT DO UPDATE
            # on (date, provider_id, service_type), so the days the aggregate
            # covers are corrected and every other row is left untouched.
            cls._upsert(agg)
            # Only after a successful upsert: _upsert raises on failure, and the
            # repair then runs again on the next pass.
            with cls._lock:
                conn = cls._conn()
                conn.execute(f"PRAGMA user_version = {int(cls.REPAIR_VERSION)}")
                conn.commit()
                conn.close()
            cls._backfilled = True
            log_result(f"RollupDB backfill [{reason}]: aggregated {len(rows)} sessions "
                       f"into {len(agg)} daily_totals rows")
        except Exception as e:
            logger.warning(f"RollupDB backfill failed: {e}")

    @classmethod
    def _without_lower_days(cls, agg):
        """Drop the aggregate rows that would lower an existing rollup row."""
        with cls._lock:
            conn = cls._conn()
            existing = {(r['date'], r['provider_id'], r['service_type']): r
                        for r in conn.execute(
                            "SELECT date, provider_id, service_type, sessions, tokens "
                            "FROM daily_totals")}
            conn.close()
        out = {}
        for key, a in agg.items():
            old = existing.get(key)
            if old is not None:
                try:
                    old_tok = int(old['tokens'] or 0)
                except (TypeError, ValueError):
                    old_tok = 0
                if (old_tok, int(old['sessions'] or 0)) > (a['tok'], a['sessions']):
                    continue
            out[key] = a
        return out

    @classmethod
    def refresh_recent(cls, days=3):
        """Recompute only the last `days` days from current sessions.
        Older rollup rows are never touched, so they survive session pruning.

        v1.4.73: whole days. This deleted every day from the cutoff's date onward
        but read back only sessions started after the cutoff's time of day, so the
        oldest day was rewritten with less of itself on every pass and left the
        window empty. Since v1.2.31 that happened to every day; lifetime totals
        and the service breakdown counted only what a full backfill had written.
        The bound is now the date itself: 'YYYY-MM-DD' sorts before every
        timestamp of that day and after every timestamp of the day before."""
        cls.init()
        if not cls._backfilled:
            cls.backfill_if_empty()
            return
        try:
            since_date = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d')
            with SessionDB._lock:
                sconn = SessionDB._conn()
                rows = [dict(r) for r in sconn.execute(
                    "SELECT * FROM sessions WHERE started_at >= ?", (since_date,)).fetchall()]
                sconn.close()
            agg = cls._aggregate(rows)
            # Clear then re-insert recent days so deleted sessions don't leave stale rows.
            with cls._lock:
                conn = cls._conn()
                conn.execute("DELETE FROM daily_totals WHERE date >= ?", (since_date,))
                conn.commit()
                conn.close()
            cls._upsert(agg)
        except Exception as e:
            logger.warning(f"RollupDB refresh_recent failed: {e}")

    @classmethod
    def clear(cls):
        """Wipe the rollup entirely — only on an explicit user reset (start from zero)."""
        cls.init()
        try:
            with cls._lock:
                conn = cls._conn()
                conn.execute("DELETE FROM daily_totals")
                conn.commit()
                conn.close()
            cls._backfilled = False
            logger.info("RollupDB cleared (user reset)")
        except Exception as e:
            logger.warning(f"RollupDB clear failed: {e}")

    @classmethod
    def get_totals(cls, provider_id=None):
        """Permanent lifetime totals + per-service breakdown from the rollup.
        Excludes internal service types (monitoring/noop). Merges quic_scraping
        into scraping to match the live analytics. Returns None on failure so the
        caller can fall back to the live computation."""
        cls.init()
        try:
            where = "service_type NOT IN ('monitoring', 'noop', '')"
            params = []
            if provider_id:
                where += " AND provider_id = ?"
                params.append(provider_id)
            with cls._lock:
                conn = cls._conn()
                # Aggregate in Python rather than in SQL: wei amounts are stored as
                # TEXT because they exceed SQLite's 64-bit INTEGER range, and
                # SUM(CAST(... AS REAL)) would quietly round the earnings.
                rows = conn.execute(
                    f"SELECT service_type AS svc, sessions AS s, "
                    f"(bytes_sent + bytes_received) AS b, tokens AS tok "
                    f"FROM daily_totals WHERE {where}", params
                ).fetchall()
                conn.close()
            svc_map = {}
            tot_s = 0
            tot_b = 0
            tot_t = 0
            for r in rows:
                st = r['svc'] or 'unknown'
                if st == 'quic_scraping':
                    st = 'scraping'
                try:
                    tok = int(r['tok'] or 0)
                except (TypeError, ValueError):
                    tok = 0
                e = svc_map.setdefault(st, {'sessions': 0, 'bytes': 0, 'tokens': 0})
                e['sessions'] += int(r['s'] or 0)
                e['bytes']    += int(r['b'] or 0)
                e['tokens']   += tok
                tot_s += int(r['s'] or 0)
                tot_b += int(r['b'] or 0)
                tot_t += tok
            tot_earn = tot_t / 1e18
            tot_mb   = tot_b / (1024 * 1024)
            breakdown = []
            for st, e in sorted(svc_map.items(), key=lambda x: -x[1]['tokens']):
                earn = e['tokens'] / 1e18
                mb   = e['bytes'] / (1024 * 1024)
                breakdown.append({
                    'service_type':  st,
                    'sessions':      e['sessions'],
                    'earnings_myst': round(earn, 6),
                    'data_mb':       round(mb, 2),
                    'pct_earnings':  round(earn / tot_earn * 100, 1) if tot_earn > 0 else 0.0,
                    'pct_sessions':  round(e['sessions'] / tot_s * 100, 1) if tot_s > 0 else 0.0,
                    'pct_data':      round(mb / tot_mb * 100, 1) if tot_mb > 0 else 0.0,
                })
            return {
                'sessions':      tot_s,
                'earnings_myst': round(tot_earn, 6),
                'data_mb':       round(tot_mb, 2),
                'service_breakdown': breakdown,
            }
        except Exception as e:
            logger.warning(f"RollupDB get_totals failed: {e}")
            return None


class EarningsDB:
    """Permanent SQLite storage for earnings snapshots.

    Replaces the 31-day JSON cap with unlimited storage.
    One row per hourly snapshot: time, unsettled, lifetime.
    Grows ~8 KB/month. After 3 years: ~300 KB.

    Schema:
      earnings_snapshots(
        time       TEXT PRIMARY KEY,  -- ISO datetime UTC
        unsettled  REAL,              -- current unsettled MYST
        lifetime   REAL,              -- cumulative lifetime gross MYST
        source     TEXT DEFAULT 'identity'
      )
    """

    _db_path = Path(__file__).parent / 'databases' / 'earnings_history.db'
    _initialized = False
    _lock = Lock()

    @classmethod
    def _conn(cls):
        conn = sqlite3.connect(str(cls._db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @classmethod
    def init(cls):
        if cls._initialized:
            return
        cls._db_path.parent.mkdir(parents=True, exist_ok=True)
        with cls._lock:
            try:
                conn = cls._conn()
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS earnings_snapshots (
                        time       TEXT PRIMARY KEY,
                        unsettled  REAL DEFAULT 0,
                        lifetime   REAL DEFAULT 0,
                        source     TEXT DEFAULT 'identity'
                    )
                """)
                # v1.4.5: `time` alone was the primary key, so two nodes writing a
                # snapshot in the same second collided and INSERT OR IGNORE dropped
                # the second one without a word. Rebuild with (time, provider_id).
                # Existing rows are attributed to this node's identity only when the
                # database holds one node's data; otherwise they stay blank, since it
                # cannot be reconstructed.
                _cols = [r[1] for r in conn.execute("PRAGMA table_info(earnings_snapshots)").fetchall()]
                _pk   = [r[1] for r in conn.execute("PRAGMA table_info(earnings_snapshots)").fetchall() if r[5]]
                if 'provider_id' not in _cols or _pk == ['time']:
                    _pid = ''
                    try:
                        if IDENTITY_FILE.exists():
                            _pid = IDENTITY_FILE.read_text().strip()
                    except Exception:
                        pass
                    _has_pid_col = 'provider_id' in _cols
                    _n = conn.execute("SELECT COUNT(*) FROM earnings_snapshots").fetchone()[0]
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS earnings_snapshots_v2 (
                            time        TEXT NOT NULL,
                            unsettled   REAL DEFAULT 0,
                            lifetime    REAL DEFAULT 0,
                            source      TEXT DEFAULT 'identity',
                            provider_id TEXT DEFAULT '',
                            PRIMARY KEY (time, provider_id)
                        )
                    """)
                    if _has_pid_col:
                        conn.execute("""INSERT OR IGNORE INTO earnings_snapshots_v2
                                        (time, unsettled, lifetime, source, provider_id)
                                        SELECT time, unsettled, lifetime, source,
                                               COALESCE(provider_id, '') FROM earnings_snapshots""")
                    else:
                        conn.execute("""INSERT OR IGNORE INTO earnings_snapshots_v2
                                        (time, unsettled, lifetime, source, provider_id)
                                        SELECT time, unsettled, lifetime, source, ?
                                        FROM earnings_snapshots""", (_pid,))
                    _moved = conn.execute("SELECT COUNT(*) FROM earnings_snapshots_v2").fetchone()[0]
                    if _moved < _n:
                        conn.execute("ROLLBACK")
                        logger.error(f"EarningsDB migration aborted — {_n} rows in, {_moved} out. "
                                     f"Table left untouched.")
                    else:
                        conn.execute("DROP TABLE earnings_snapshots")
                        conn.execute("ALTER TABLE earnings_snapshots_v2 RENAME TO earnings_snapshots")
                        conn.execute("COMMIT")
                        logger.warning(f"EarningsDB: rebuilt with PRIMARY KEY (time, provider_id) — "
                                       f"{_moved} row(s) preserved"
                                       + (f", attributed to {_pid[:10]}…" if _pid and not _has_pid_col else ""))
                conn.execute("CREATE INDEX IF NOT EXISTS idx_time ON earnings_snapshots(time)")
                conn.commit()
                conn.close()
                cls._initialized = True
            except Exception as e:
                logger.warning(f"EarningsDB init failed: {e}")

    @classmethod
    def migrate_from_json(cls, json_path):
        """One-time import of existing earnings_history.json into SQLite.
        Preserves all snapshots without the 31-day cutoff.
        """
        cls.init()
        if not Path(json_path).exists():
            return 0
        try:
            data = json.loads(Path(json_path).read_text())
            snaps = data.get('snapshots', [])
            imported = 0
            with cls._lock:
                conn = cls._conn()
                for s in snaps:
                    t = s.get('time', '')
                    if not t:
                        continue
                    conn.execute("""
                        INSERT OR IGNORE INTO earnings_snapshots(time, unsettled, lifetime, source, provider_id)
                        VALUES (?, ?, ?, ?, ?)
                    """, (t, float(s.get('unsettled', 0) or 0),
                          float(s.get('lifetime', 0) or 0),
                          s.get('source', 'identity'), local_provider_id()))
                    imported += conn.execute("SELECT changes()").fetchone()[0]
                conn.commit()
                conn.close()
            if imported:
                logger.info(f"EarningsDB: migrated {imported} snapshots from JSON")
            return imported
        except Exception as e:
            logger.warning(f"EarningsDB migrate_from_json failed: {e}")
            return 0

    @classmethod
    def record(cls, time_iso, unsettled, lifetime, source='identity'):
        """Insert a snapshot. Silently ignores duplicates (same time)."""
        cls.init()
        with cls._lock:
            try:
                conn = cls._conn()
                conn.execute("""
                    INSERT OR IGNORE INTO earnings_snapshots(time, unsettled, lifetime, source, provider_id)
                    VALUES (?, ?, ?, ?, ?)
                """, (time_iso, round(unsettled, 6), round(lifetime, 6), source, local_provider_id()))
                conn.commit()
                conn.close()
            except Exception as e:
                logger.warning(f"EarningsDB record failed: {e}")

    @classmethod
    def find_nearest(cls, target_dt, max_diff_seconds=7200):
        """Return snapshot closest to target_dt within max_diff_seconds, or None."""
        cls.init()
        try:
            # Search within ±max_diff_seconds window
            t_lo = (target_dt - timedelta(seconds=max_diff_seconds)).isoformat()
            t_hi = (target_dt + timedelta(seconds=max_diff_seconds)).isoformat()
            target_iso = target_dt.isoformat()
            conn = cls._conn()
            row = conn.execute("""
                SELECT *, ABS(julianday(time) - julianday(?)) as diff
                FROM earnings_snapshots
                WHERE time >= ? AND time <= ? AND source = 'identity'
                ORDER BY diff ASC
                LIMIT 1
            """, (target_iso, t_lo, t_hi)).fetchone()
            conn.close()
            if row:
                return dict(row)
        except Exception as e:
            logger.warning(f"EarningsDB find_nearest failed: {e}")
        return None

    @classmethod
    def get_all_for_chart(cls, days_back=None):
        """Return all snapshots for chart aggregation, newest first."""
        cls.init()
        try:
            conn = cls._conn()
            if days_back:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat()
                rows = conn.execute(
                    "SELECT * FROM earnings_snapshots WHERE time >= ? AND source='identity' ORDER BY time ASC",
                    (cutoff,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM earnings_snapshots WHERE source='identity' ORDER BY time ASC"
                ).fetchall()
            conn.close()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning(f"EarningsDB get_all_for_chart failed: {e}")
            return []


_earnings_db_migrated = False  # one-time JSON migration flag

# Polygonscan wallet balance cache — refreshed at most once per hour
_polygonscan_cache = {
    'balance':   None,     # float MYST or None
    'timestamp': 0.0,      # epoch of last successful fetch
    'address':   '',       # address the cache belongs to
}
POLYGONSCAN_CACHE_TTL = 3600  # 1 hour
# v1.4.84: the last good list of MYST transfers from Etherscan. Etherscan sometimes
# hangs for tens of seconds; the wallet card then lost its transaction list and the
# Network Rewards block until the next successful call. The last good list is kept,
# re-used for ONCHAIN_TX_TTL, and shown with its age while Etherscan does not answer.
_onchain_tx_cache = {'address': None, 'txs': None, 'at': 0.0}
ONCHAIN_TX_TTL = 600  # 10 minutes

# v1.4.85: Etherscan is asked in the background, never while a page waits. The
# settle-history route answered only after up to two 10-second Etherscan calls,
# and a failed call was not remembered, so every page load while Etherscan hung
# waited again. The route now returns the cached data at once and starts one
# refresh; after a failure the next attempt waits WALLET_RETRY_AFTER seconds.
MYST_POLYGON_CONTRACT = '0x1379e8886a944d2d9d440b3d88df536aea08d9f3'
WALLET_RETRY_AFTER = 180
_wallet_refresh = {'running': False, 'address': None, 'last_fail': 0.0,
                   'balance_error': None, 'tx_error': None}
_wallet_refresh_lock = Lock()


def _etherscan_get(params, what):
    """One Etherscan v2 call (chainid 137 = Polygon): (json, None) or (None, reason).

    The legacy api.polygonscan.com endpoint only answers with a 301 since the
    Etherscan V2 migration; V2 accepts legacy Polygonscan keys too."""
    try:
        r = requests.get('https://api.etherscan.io/v2/api',
                         params=dict(params, chainid='137'), timeout=10)
    except requests.exceptions.Timeout:
        logger.warning(f'Wallet {what}: Etherscan did not answer within 10 s')
        return None, 'timeout'
    except Exception as e:
        logger.warning(f'Wallet {what}: Etherscan request failed: {e}')
        return None, 'error'
    if r.status_code != 200:
        logger.warning(f'Wallet {what}: Etherscan HTTP {r.status_code}')
        return None, 'error'
    try:
        return r.json(), None
    except Exception:
        logger.warning(f'Wallet {what}: Etherscan answered with something that is not JSON')
        return None, 'error'


def _etherscan_balance(beneficiary, api_key):
    """MYST balance on Polygon: (float, None) or (None, reason)."""
    d, err = _etherscan_get({'module': 'account', 'action': 'tokenbalance',
                             'contractaddress': MYST_POLYGON_CONTRACT, 'address': beneficiary,
                             'tag': 'latest', 'apikey': api_key}, 'balance')
    if err:
        return None, err
    if d.get('status') == '1' and str(d.get('result', '')).isdigit():
        return round(int(d['result']) / 1e18, 6), None
    msg = f"{d.get('message', '')} {d.get('result', '')}"
    if 'rate limit' in msg.lower():
        logger.warning('Wallet balance: Etherscan rate limit')
        return None, 'rate_limit'
    logger.warning(f'Wallet balance: Etherscan answered {msg[:120]}')
    return None, 'error'


def _etherscan_transfers(beneficiary, api_key):
    """MYST transfers of the wallet, as card rows: (list, None) or (None, reason).
    A wallet without transfers is ([], None)."""
    import datetime as _dt
    d, err = _etherscan_get({'module': 'account', 'action': 'tokentx',
                             'contractaddress': MYST_POLYGON_CONTRACT, 'address': beneficiary,
                             'sort': 'desc', 'apikey': api_key}, 'transfers')
    if err:
        return None, err
    if not (d.get('status') == '1' and isinstance(d.get('result'), list)):
        msg = f"{d.get('message', '')} {d.get('result', '')}"
        if 'no transactions found' in msg.lower():
            return [], None
        if 'rate limit' in msg.lower():
            logger.warning('Wallet transfers: Etherscan rate limit')
            return None, 'rate_limit'
        logger.warning(f'Wallet transfers: Etherscan answered {msg[:120]}')
        return None, 'error'
    ben_lower, rows = beneficiary.lower(), []
    for tx in d['result']:
        try:
            ts = int(tx.get('timeStamp', 0) or 0)
            tx_hash = tx.get('hash', '')
            rows.append({
                'date':            _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime('%Y-%m-%d %H:%M') if ts else '—',
                'amount_myst':     round(int(tx.get('value', 0) or 0) / 1e18, 6),
                'direction':       'in' if tx.get('to', '').lower() == ben_lower else 'out',
                'tx_hash':         tx_hash,
                'polygonscan_url': f'https://polygonscan.com/tx/{tx_hash}' if tx_hash else None,
                'from':            tx.get('from', ''),
                'to':              tx.get('to', ''),
            })
        except Exception:
            pass
    return rows, None


def _wallet_stale(beneficiary, now):
    """(balance stale, transfers stale) for this wallet."""
    bal_fresh = (_polygonscan_cache['address'] == beneficiary and _polygonscan_cache['balance'] is not None
                 and now - _polygonscan_cache['timestamp'] < POLYGONSCAN_CACHE_TTL)
    tx_fresh = (_onchain_tx_cache['address'] == beneficiary and _onchain_tx_cache['txs'] is not None
                and now - _onchain_tx_cache['at'] < ONCHAIN_TX_TTL)
    return not bal_fresh, not tx_fresh


def _wallet_refresh_worker(beneficiary, api_key, need_balance, need_tx):
    failed = False
    try:
        if need_balance:
            bal, err = _etherscan_balance(beneficiary, api_key)
            if bal is not None:
                _polygonscan_cache.update({'balance': bal, 'timestamp': time.time(), 'address': beneficiary})
            _wallet_refresh['balance_error'] = err
            failed = failed or err is not None
        if need_tx:
            rows, err = _etherscan_transfers(beneficiary, api_key)
            if rows is not None:
                _onchain_tx_cache.update({'address': beneficiary, 'txs': rows, 'at': time.time()})
            _wallet_refresh['tx_error'] = err
            failed = failed or err is not None
    except Exception as e:
        logger.warning(f'Wallet refresh failed: {e}')
        failed = True
    finally:
        with _wallet_refresh_lock:
            if failed:
                _wallet_refresh['last_fail'] = time.time()
            _wallet_refresh['running'] = False


def _wallet_start(target, args):
    Thread(target=target, args=args, daemon=True, name='wallet-refresh').start()


def _wallet_kick(beneficiary, api_key):
    """Start one background refresh when the wallet data is stale."""
    now = time.time()
    need_balance, need_tx = _wallet_stale(beneficiary, now)
    if not (need_balance or need_tx):
        return
    with _wallet_refresh_lock:
        if _wallet_refresh['running']:
            return
        if _wallet_refresh['address'] != beneficiary:
            _wallet_refresh.update({'address': beneficiary, 'last_fail': 0.0,
                                    'balance_error': None, 'tx_error': None})
        elif now - _wallet_refresh['last_fail'] < WALLET_RETRY_AFTER:
            return
        _wallet_refresh['running'] = True
    _wallet_start(_wallet_refresh_worker, (beneficiary, api_key, need_balance, need_tx))


class EarningsDeltaTracker:
    """Track earnings over time by recording unsettled balance snapshots.
    Persists to disk so it survives toolkit restarts.

    Problem: TequilAPI /sessions only returns sessions from current node process.
    After a node restart, daily/weekly/monthly all show the same (all sessions are 'new').

    Solution: Record unsettled balance every hour. Compute:
      daily = current_unsettled - unsettled_24h_ago
      weekly = current_unsettled - unsettled_7d_ago
      monthly = current_unsettled - unsettled_30d_ago
    Falls back to session-based calculation when no history exists yet.
    """

    _data_file = Path(__file__).parent.parent / 'config' / 'earnings_history.json'
    _snapshots = []   # [{'time': iso_str, 'unsettled': float, 'lifetime': float}]
    _loaded = False
    _load_date = None  # date of last full DB reload — triggers daily refresh
    _was_rate_limited = False  # True after a rate-limited cycle — forces immediate snapshot on recovery

    @classmethod
    def _load(cls, force=False):
        """Load snapshots from SQLite (primary) with one-time JSON migration.
        Auto-refreshes daily so the 35-day rolling window stays current."""
        today = datetime.now(timezone.utc).date()
        if cls._loaded and not force and cls._load_date == today:
            return
        cls._loaded = True
        cls._load_date = today
        global _earnings_db_migrated
        # One-time migration from JSON to SQLite
        if not _earnings_db_migrated:
            EarningsDB.migrate_from_json(cls._data_file)
            _earnings_db_migrated = True
        # Load from SQLite into memory cache (35 days — 5 day margin over 30d delta window
        # prevents snap_30d from missing due to minor timestamp drift near the boundary)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=35)).isoformat()
        rows = EarningsDB.get_all_for_chart(days_back=35) or []
        cls._snapshots = rows

    @classmethod
    def _save(cls):
        """No-op: EarningsDB writes directly in record(). JSON no longer used."""
        pass

    @classmethod
    def record(cls, unsettled, lifetime, identity_ok=True):
        """Record a snapshot of blockchain earnings for delta tracking.

        CRITICAL: Only record when the identity API is confirmed reachable
        (identity_ok=True). When TequilAPI is rate-limited, the identity
        endpoint returns zeros and the caller falls back to session_total —
        a cumulative sum of raw session tokens that can be 50-100+ MYST.
        If we store that as a snapshot and compute deltas against it after
        rate-limiting lifts, we get absurd daily figures like 89 MYST/day.
        Block all non-identity data from entering the history file.
        """
        if not identity_ok:
            logger.info("EarningsDeltaTracker: skipping snapshot — identity API not available")
            cls._was_rate_limited = True  # flag: force immediate snapshot on recovery
            return

        cls._load()
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()

        # On recovery from rate limit: bypass cooldown so the snapshot is timestamped
        # at the actual recovery moment — correct day attribution after a gap.
        recovering = cls._was_rate_limited
        cls._was_rate_limited = False  # clear flag regardless

        # Only record if last snapshot is >9 minutes old (or recovering from rate limit)
        if cls._snapshots:
            last_time = cls._snapshots[-1].get('time', '')
            last_lifetime = float(cls._snapshots[-1].get('lifetime', 0) or 0)
            elapsed = 0.0   # stays 0 when last_time is unreadable — falls back to the 50 MYST floor below
            try:
                last_dt = datetime.fromisoformat(last_time.replace('Z', '+00:00'))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                elapsed = (now - last_dt).total_seconds()
                if elapsed < 540 and not recovering:  # 9 min — bypass on rate-limit recovery
                    logger.info(f"EarningsDeltaTracker: skip snapshot — only {int(elapsed)}s since last ({last_time[:16]})")
                    return  # Too soon
                else:
                    if recovering:
                        logger.info(f"EarningsDeltaTracker: rate-limit recovery — forcing snapshot after {int(elapsed)}s gap")
                    else:
                        logger.info(f"EarningsDeltaTracker: {int(elapsed)}s since last snapshot — recording new one")
            except (ValueError, TypeError) as e:
                logger.warning(f"EarningsDeltaTracker: bad last_time format '{last_time}' — {e}")
                last_lifetime = 0.0

            # Sanity check: lifetime must be >= previous and must not jump more than
            # the elapsed time can account for. The cap used to be a flat 50 MYST
            # regardless of the gap, which deadlocked any install whose toolkit had
            # been down for weeks while the node kept earning: the real jump was
            # legitimate, every snapshot was refused, the stored one never advanced,
            # and earnings history never resumed. Seen on a node that had recorded
            # nothing for a month and had genuinely earned 69.9 MYST in that time.
            # 50 MYST per elapsed day, with 50 as the floor, keeps the original
            # protection for the normal hourly case.
            _gap_days = max(1.0, elapsed / 86400.0)
            _max_jump = 50.0 * _gap_days
            if lifetime < last_lifetime:
                logger.warning(
                    f"EarningsDeltaTracker: REJECTED snapshot — lifetime went backwards "
                    f"({last_lifetime:.4f} → {lifetime:.4f}). Corrupt or wrong-node data."
                )
                return
            if last_lifetime > 0 and (lifetime - last_lifetime) > _max_jump:
                logger.warning(
                    f"EarningsDeltaTracker: REJECTED snapshot — lifetime jumped {lifetime - last_lifetime:.4f} MYST "
                    f"({last_lifetime:.4f} → {lifetime:.4f}) in {_gap_days:.1f} day(s), above the {_max_jump:.1f} MYST "
                    f"allowed for that gap. Check whether this node's own earnings really moved that much; if they did, "
                    f"the limit is too tight. Other causes: data from another node, or a rate-limited identity read."
                )
                return
        else:
            last_lifetime = 0.0

        snap = {
            'time': now_iso,
            'unsettled': round(unsettled, 6),
            'lifetime': round(lifetime, 6),
            'source': 'identity',
        }
        # Write to permanent SQLite storage
        EarningsDB.record(now_iso, unsettled, lifetime, source='identity')
        # Update in-memory cache so 55-min check sees the new snapshot immediately
        # Without this, _snapshots stays stale and the 55-min gate never opens again
        cls._snapshots.append(snap)
        logger.info(f"EarningsDeltaTracker: snapshot recorded — unsettled={unsettled:.4f} lifetime={lifetime:.4f} total_in_memory={len(cls._snapshots)}")
        cls._save()  # no-op but kept for safety

    @classmethod
    def get_deltas(cls, current_unsettled, current_lifetime):
        """Calculate daily/weekly/monthly earnings from snapshot history.

        Strategy:
        - daily:   snapshot closest to 24h ago, within 2h window
        - weekly:  snapshot closest to 168h ago but NEVER older than 168h
                   (stays strictly within 7 days — no inflation possible)
                   search window is dynamic: wider when DB is sparse (startup),
                   tighter when DB is dense (normal operation)
        - monthly: same logic, strictly within 30 days
        - If exact target not found, fallback to oldest available snapshot
          within the period boundary.
        """
        cls._load()
        now = datetime.now(timezone.utc)

        # Dynamic search window based on DB density.
        # With 15-min snapshots: 96/day. A full 7d DB has ~672 snapshots.
        # When sparse (fresh install / gaps), we widen the window so startup
        # periods still produce useful values without crossing period boundaries.
        snap_count = len(cls._snapshots)
        if snap_count < 48:       # less than ~12h of data
            window_long = 28800   # 8 hours
        elif snap_count < 192:    # less than ~2 days
            window_long = 21600   # 6 hours
        else:
            window_long = 14400   # 4 hours (normal operation)

        def find_nearest(hours_ago, max_window_seconds, within_only=False):
            """Find snapshot closest to hours_ago.

            Args:
                hours_ago:          Target age in hours.
                max_window_seconds: Maximum allowed distance from target in seconds.
                within_only:        If True, only consider snapshots that are
                                    YOUNGER than the target time (i.e. strictly
                                    within the period). This prevents a snapshot
                                    from 8 days ago being used as a 7-day baseline.
            """
            target = now - timedelta(hours=hours_ago)
            best = None
            best_diff = float('inf')
            for snap in cls._snapshots:
                try:
                    t = datetime.fromisoformat(snap['time'].replace('Z', '+00:00'))
                    if t.tzinfo is None:
                        t = t.replace(tzinfo=timezone.utc)
                    # within_only: snapshot must be newer than target
                    # (i.e. between target and now — inside the period)
                    if within_only and t < target:
                        continue
                    diff = abs((t - target).total_seconds())
                    if diff < best_diff:
                        best_diff = diff
                        best = snap
                except (ValueError, TypeError, KeyError):
                    pass
            if best and best_diff < max_window_seconds:
                return best
            return None

        result = {'daily': None, 'weekly': None, 'monthly': None, 'source': 'delta'}

        # daily: 2h window, no within_only (small period, both sides fine)
        snap_24h = find_nearest(24,      7200,         within_only=False)
        # weekly: dynamic window, strictly within 7 days
        snap_7d  = find_nearest(24 * 7,  window_long,  within_only=True)
        # monthly: dynamic window, strictly within 30 days
        snap_30d = find_nearest(24 * 30, window_long,  within_only=True)

        def oldest_within(max_age_days):
            """Return the oldest snapshot strictly within max_age_days.
            Never returns a snapshot older than the period — 7d cap stays hard.
            """
            if not cls._snapshots:
                return None
            cutoff = (now - timedelta(days=max_age_days)).isoformat()
            candidates = [
                s for s in cls._snapshots
                if s.get('time', '') >= cutoff
            ]
            if not candidates:
                return None
            try:
                return sorted(candidates, key=lambda s: s.get('time', ''))[0]
            except Exception:
                return None

        if snap_24h:
            result['daily'] = round(max(0, current_lifetime - snap_24h['lifetime']), 4)

        if snap_7d:
            result['weekly'] = round(max(0, current_lifetime - snap_7d['lifetime']), 4)
        elif snap_24h:
            # No snapshot near 7d mark — use oldest within 7 days as partial week baseline.
            # oldest_within guarantees we never cross the 7-day boundary.
            old_snap = oldest_within(max_age_days=7)
            if old_snap:
                delta = round(max(0, current_lifetime - old_snap['lifetime']), 4)
                result['weekly'] = delta if delta <= 20.0 * 7 else None

        if snap_30d:
            result['monthly'] = round(max(0, current_lifetime - snap_30d['lifetime']), 4)
        elif snap_24h:
            # No snapshot near 30d mark — use oldest within 30 days as partial month baseline.
            old_snap = oldest_within(max_age_days=30)
            if old_snap:
                delta = round(max(0, current_lifetime - old_snap['lifetime']), 4)
                result['monthly'] = delta if delta <= 20.0 * 30 else None

        # Sanity check: weekly can never exceed monthly
        if result['weekly'] is not None and result['monthly'] is not None:
            if result['weekly'] > result['monthly']:
                result['weekly'] = result['monthly']

        # If no 24h snapshot yet, signal caller to use session fallback
        if not snap_24h:
            result['source'] = 'sessions'
            return result

        return result


class SessionEarnings:
    """What paid sessions earned while the node's lifetime total stood still (v1.4.91).

    Every earnings figure is the rise of the node's lifetime total. That total is the
    last Hermes promise the node stored. The node refuses a promise lower than the one
    it holds, so the total can stand still for days while sessions are paid, and the
    dashboard then showed 0.0000 for those days. A session's tokens are published only
    after Hermes accepted the payment, so for those periods they are what was earned.

    Counted only for periods of a day or longer in which the total did not rise, so
    nothing is counted twice. Lifetime and unsettled stay what the node reports.
    """
    MIN_MYST = 0.01               # less than this in a period proves nothing
    FLAT_MYST = 0.0001            # the node's total is stored with four decimals
    PERIOD_SECS = 24 * 3600       # how long the total must stand still
    # A session needs a few minutes to its first payment, and the total is read
    # every ten: one that started just before the total rose was simply on its way.
    GRACE_SECS = 30 * 60
    # A corrupted session row holds this instead of an amount.
    _INT64_MAX = 9223372036854775807
    # The identity the node answered with. local_provider_id() is still empty during
    # the first collection after a start on a new install.
    identity = ''

    @staticmethod
    def _dt(value):
        t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)

    @classmethod
    def paid_sessions(cls):
        """[(started_at, ended_at, MYST)] of this node's stored paid sessions,
        without the network's own monitoring sessions."""
        with SessionDB._lock:
            conn = SessionDB._conn()
            try:
                rows = conn.execute(
                    "SELECT started_at, duration_secs, tokens FROM sessions "
                    "WHERE service_type NOT IN ('monitoring', 'noop') "
                    "AND CAST(tokens AS REAL) > 0 AND provider_id IN (?, '')",
                    (local_provider_id() or cls.identity,)).fetchall()
            finally:
                conn.close()
        out = []
        for r in rows:
            try:
                tok = int(r['tokens'])
                if tok < cls._INT64_MAX:
                    t = cls._dt(r['started_at'])
                    out.append((t, t + timedelta(seconds=int(r['duration_secs'] or 0)), tok / 1e18))
            except (TypeError, ValueError, OverflowError):
                continue
        return out

    @classmethod
    def flat_periods(cls, snapshots):
        """[(start, end, rise)] in which the total did not rise for PERIOD_SECS or
        more, from snapshots oldest first. rise: how much the first reading after
        it was higher, None while the total still stands still. Skips the readings
        the chart skips: a total never falls, nor jumps by 50 MYST."""
        out = []
        start = end = base = seen = None

        def _close(rise=None):
            if start is not None and (end - start).total_seconds() >= cls.PERIOD_SECS:
                out.append((start, end, rise))
        for s in snapshots or []:
            try:
                t, life = cls._dt(s['time']), float(s.get('lifetime') or 0)
            except (KeyError, TypeError, ValueError):
                continue
            if seen is not None and not (seen - 0.001) <= life <= (seen + 50):
                continue
            seen = life
            if base is not None and life - base <= cls.FLAT_MYST:
                end = t
                continue
            _close(None if base is None else life - base)
            start = end = t
            base = life
        _close()
        return out

    @classmethod
    def missed(cls, snapshots, sessions):
        """[(started_at, MYST)] of the paid sessions the total does not contain."""
        out = []
        for start, end, rise in cls.flat_periods(snapshots):
            limit = end - timedelta(seconds=cls.GRACE_SECS)
            # A session still running when the total rose again is in that rise.
            paid = [(t, m) for t, stop, m in sessions
                    if start <= t <= limit and not (rise is not None and stop > limit)]
            amount = sum(m for _, m in paid)
            # A total that caught up in one step contains them all already.
            if amount >= cls.MIN_MYST and not (rise is not None and rise + cls.FLAT_MYST >= amount):
                out.extend(paid)
        return out

    @classmethod
    def add_to_days(cls, days, snapshots):
        """Add the missed sessions to 'earned' of each {'date', 'earned'}, on the
        day a session started."""
        try:
            by_day = {}
            for t, m in cls.missed(snapshots, cls.paid_sessions()):
                d = t.astimezone(TOOLKIT_TZ).strftime('%Y-%m-%d')
                by_day[d] = by_day.get(d, 0.0) + m
            for d in days:
                if d['date'] in by_day:
                    d['earned'] = round(d['earned'] + by_day[d['date']], 4)
        except Exception as e:
            logger.warning(f'SessionEarnings: chart shows the rise of the total only: {e}')
        return days

    @classmethod
    def add_to_figures(cls, snapshots, daily, weekly, monthly, now=None):
        """The three figures with the missed sessions of the last 1, 7 and 30 days
        added. A figure that is None (not enough history yet) stays None."""
        now = now or datetime.now(timezone.utc)
        try:
            missed = cls.missed(snapshots, cls.paid_sessions())
        except Exception as e:
            logger.warning(f'SessionEarnings: figures show the rise of the total only: {e}')
            return daily, weekly, monthly
        return tuple(
            v if v is None else round(v + sum(m for t, m in missed if t >= now - timedelta(days=n)), 4)
            for v, n in ((daily, 1), (weekly, 7), (monthly, 30)))


def _refresh_health_uptime(health):
    """Return health with every check that carries 'started_at' given a current
    "XhYm" detail (v1.4.61). Builds new dicts for what it changes, so the cached
    scan it was given is never modified."""
    if not isinstance(health, dict) or not isinstance(health.get('subsystems'), list):
        return health
    now = time.time()
    subs, changed = [], False
    for sub in health['subsystems']:
        checks = sub.get('checks') if isinstance(sub, dict) else None
        if not isinstance(checks, list) or not any(
                isinstance(c, dict) and isinstance(c.get('started_at'), (int, float)) for c in checks):
            subs.append(sub)
            continue
        new_checks = []
        for c in checks:
            if isinstance(c, dict) and isinstance(c.get('started_at'), (int, float)):
                up = max(0, int(now - c['started_at']))
                suffix = ' (recent restart)' if str(c.get('detail', '')).endswith('(recent restart)') else ''
                c = {**c, 'detail': f'{up // 3600}h{(up % 3600) // 60}m{suffix}'}
            new_checks.append(c)
        subs.append({**sub, 'checks': new_checks})
        changed = True
    return {**health, 'subsystems': subs} if changed else health


class MetricsCollector:
    """Collects all metrics from Mysterium Node"""

    @staticmethod
    def get_tequilapi_headers():
        """Get auth headers for TequilAPI"""
        auth_string = base64.b64encode(f"{NODE_USERNAME}:{NODE_PASSWORD}".encode()).decode()
        return {'Authorization': f'Basic {auth_string}'}

    @staticmethod
    def _node_label(node_url):
        """Generate short label from node URL, e.g. 'myst0' for port 4050"""
        try:
            port = int(node_url.split(':')[-1].split('/')[0])
            idx = NODE_API_URLS.index(node_url)
            return f"myst{idx}"
        except Exception:
            return node_url

    @staticmethod
    def node_alive():
        """True when any configured node answers /healthcheck within 2 s (v1.4.86)."""
        for url in NODE_API_URLS:
            try:
                if requests.get(f'{url}/healthcheck', timeout=2).status_code == 200:
                    return True
            except Exception:
                pass
        return False

    @staticmethod
    def get_node_status():
        """Get node status from TequilAPI — checks all configured nodes"""
        try:
            headers = MetricsCollector.get_tequilapi_headers()
            nodes_online = []
            nodes_info = []

            for node_url in NODE_API_URLS:
                try:
                    response = requests.get(
                        f'{node_url}/healthcheck',
                        headers=headers,
                        timeout=5
                    )
                    label = MetricsCollector._node_label(node_url)
                    if response.status_code == 200:
                        data = response.json()
                        nodes_online.append(label)
                        nodes_info.append({
                            'label': label,
                            'url': node_url,
                            'status': 'online',
                            'uptime': data.get('uptime', '0s'),
                            'version': data.get('version', 'unknown'),
                        })
                    else:
                        nodes_info.append({
                            'label': label,
                            'url': node_url,
                            'status': 'error',
                            'uptime': '0s',
                            'version': 'unknown',
                        })
                except Exception:
                    label = MetricsCollector._node_label(node_url)
                    nodes_info.append({
                        'label': label,
                        'url': node_url,
                        'status': 'offline',
                        'uptime': '0s',
                        'version': 'unknown',
                    })

            if nodes_online:
                node_status['connected'] = True
                node_status['error'] = None
                # Use first online node's uptime as primary
                primary = nodes_info[0] if nodes_info else {}

                # Fetch NAT type from first online node
                nat_type = 'unknown'
                public_ip = ''
                try:
                    primary_url = primary.get('url', NODE_API_URL)
                    for ep in ('/nat/type', '/connection/status'):
                        try:
                            resp = requests.get(f'{primary_url}{ep}', headers=headers, timeout=3)
                            if resp.status_code == 200:
                                data = resp.json()
                                nt = data.get('type') or data.get('nat_type', '')
                                # 'none' = no NAT (direct connection — best case for VPS)
                                # Accept it as a valid nat_type, not as Python None
                                if nt and nt.lower() != 'unknown':
                                    nat_type = nt.lower()
                                    break
                        except Exception:
                            continue
                    # Fetch public IP
                    try:
                        resp = requests.get(f'{primary_url}/connection/ip', headers=headers, timeout=3)
                        if resp.status_code == 200:
                            public_ip = resp.json().get('ip', '')
                        else:
                            logger.warning(f'Public IP lookup returned HTTP {resp.status_code} '
                                           f'from {primary_url}/connection/ip — the node card will '
                                           f'show no IP')
                    except Exception as _ip_e:
                        # The IP simply vanishes from the card when this fails, because
                        # the render is conditional on a non-empty value. Silence here
                        # means an operator sees a missing field and no reason for it.
                        logger.warning(f'Public IP lookup failed: {_ip_e}')
                except Exception:
                    pass

                # Fetch identity from primary node for quality tracking
                # Use cached value if recent (< 10 min) to avoid duplicate /identities calls
                identity_addr = ''
                try:
                    global _identity_cache
                    if _identity_cache['address'] and (time.time() - _identity_cache['ts']) < 600:
                        identity_addr = _identity_cache['address']
                    else:
                        primary_url = primary.get('url', NODE_API_URL)
                        id_resp = requests.get(
                            f'{primary_url}/identities',
                            headers=headers, timeout=3
                        )
                        if id_resp.status_code == 200:
                            ids = id_resp.json().get('identities', [])
                            if ids:
                                identity_addr = ids[0].get('id', '')
                                _identity_cache = {'address': identity_addr, 'ts': time.time()}
                except Exception:
                    pass

                # v1.4.86: the identity's registration status. The quality card said
                # "Start VPN" for every node missing from discovery; on a fresh node
                # the real reason is that the onboarding is not done. Asked on each
                # slow-tier run until the answer is Registered, then kept.
                registration_status = ''
                if identity_addr:
                    global _registration_cache
                    if (_registration_cache['identity'] == identity_addr
                            and _registration_cache['status'] == 'Registered'):
                        registration_status = 'Registered'
                    else:
                        try:
                            primary_url = primary.get('url', NODE_API_URL)
                            reg = requests.get(f'{primary_url}/identities/{identity_addr}',
                                               headers=headers, timeout=3)
                            if reg.status_code == 200:
                                registration_status = reg.json().get('registration_status', '') or ''
                                _registration_cache = {'identity': identity_addr, 'status': registration_status}
                        except Exception as _reg_e:
                            logger.debug(f'Registration status lookup failed: {_reg_e}')

                return {
                    'status': 'online',
                    'registration_status': registration_status,
                    'uptime': primary.get('uptime', '0s'),
                    'version': primary.get('version', 'unknown'),
                    'nat_type': nat_type,
                    'public_ip': public_ip,
                    'identity': identity_addr,
                    'nodes_online': len(nodes_online),
                    'nodes_total': len(NODE_API_URLS),
                    'nodes': nodes_info,
                }
            else:
                node_status['connected'] = False
                node_status['error'] = 'All nodes unreachable'

        except requests.exceptions.ConnectionError as e:
            node_status['error'] = 'Cannot connect to node'
            logger.warning(f"Node connection failed: {e}")
        except Exception as e:
            node_status['error'] = str(e)
            logger.warning(f"Error fetching node status: {e}")

        node_status['connected'] = False
        # Stopped on purpose or down by itself: the dashboard shows Stopped for the
        # first. Only asked when TequilAPI does not answer, and only of this machine.
        return {'status': 'offline', 'uptime': '0s', 'version': 'unknown', 'error': node_status['error'],
                'service_state': _node_service_state() if NODE_API_URLS else ''}

    @staticmethod
    def _wei_to_myst(wei_value):
        """Convert wei (big int) to MYST. Handles both raw wei and already-converted values."""
        try:
            val = int(wei_value)
            # If value is huge (> 1e15), it's in wei → convert
            # If small, it might already be in MYST from a _tokens field
            if val > 1e15:
                return round(val / 1e18, 4)
            else:
                return round(val, 4)
        except (ValueError, TypeError):
            return 0.0

    # Service types that are internal/infrastructure — excluded from analytics
    # monitoring = Mysterium network probes (0 MYST, infrastructure quality checks, access_policies=[mysterium])
    # noop       = test/registration service (0 MYST, access_policies=[] — public but no real tunnel traffic)
    # NOTE: wireguard = the "Public" service (NodeUI maps Public → wireguard type).
    #       Wireguard sessions ARE real consumer sessions with real MYST earnings.
    #       They must NOT be excluded from analytics.
    INTERNAL_SERVICE_TYPES = frozenset({'monitoring', 'noop'})

    @staticmethod
    def _get_identity_earnings(headers):
        """Get real balance/earnings from /identities/{id} endpoint across ALL nodes"""
        result = {'balance': 0.0, 'unsettled': 0.0, 'lifetime': 0.0,
                  'wallet_address': '', 'channel_address': '', 'hermes_id': '',
                  'channels': [], 'fee_quote': None,   # v1.4.52: per-channel view, transactor quote
                  'reachable': False}  # True when at least one node identity API responded
        try:
            for node_url in NODE_API_URLS:
                try:
                    # Step 1: Get identity list for this node
                    resp = requests.get(f'{node_url}/identities', headers=headers, timeout=5)
                    if resp.status_code != 200:
                        continue
                    identities = resp.json().get('identities', [])
                    if not identities:
                        continue
                    identity_address = identities[0].get('id', '')
                    if not identity_address:
                        continue

                    # Store wallet address (0x... identity)
                    if not result['wallet_address']:
                        result['wallet_address'] = identity_address

                    # Step 2: Get identity details with balance and earnings
                    resp = requests.get(
                        f'{node_url}/identities/{identity_address}',
                        # v1.4.42: 5s was too tight on a Raspberry Pi. An operator's
                        # node timed out on this call three times in one day; the
                        # collection then returns nothing, the dashboard reports a
                        # connection failure, and until this release that read as
                        # "Update in progress". A node that is not busy answers in
                        # well under a second, so the higher ceiling only costs time
                        # on the node that needs it.
                        headers=headers, timeout=15
                    )
                    if resp.status_code != 200:
                        continue
                    data = resp.json()

                    # v1.4.52: the node settles per Hermes channel; show each one
                    # against the threshold, and whether the transactor's fee quote
                    # is current (checked in the background, never on this poll).
                    _label = MetricsCollector._node_label(node_url)
                    result['channels'].extend(
                        {**c, 'node': _label}
                        for c in _settle_channels(node_url, data, _settle_threshold(node_url), time.time()))
                    if result['fee_quote'] is None:
                        result['fee_quote'] = _maybe_refresh_fee_quote(node_url, headers)

                    # Channel/hermes address if available
                    if not result['channel_address']:
                        result['channel_address'] = data.get('channel_address', '')
                    # hermes_id — needed by settle endpoint
                    if not result.get('hermes_id'):
                        result['hermes_id'] = data.get('hermes_id', '')

                    # Balance (settled)
                    balance_tokens = data.get('balance_tokens', {})
                    if isinstance(balance_tokens, dict) and 'ether' in balance_tokens:
                        result['balance'] += float(balance_tokens['ether'])
                    elif 'balance' in data:
                        result['balance'] += MetricsCollector._wei_to_myst(data['balance'])

                    # Unsettled earnings
                    earnings_tokens = data.get('earnings_tokens', {})
                    if isinstance(earnings_tokens, dict) and 'ether' in earnings_tokens:
                        result['unsettled'] += float(earnings_tokens['ether'])
                    elif 'earnings' in data:
                        result['unsettled'] += MetricsCollector._wei_to_myst(data['earnings'])

                    # Lifetime total
                    earnings_total_tokens = data.get('earnings_total_tokens', {})
                    if isinstance(earnings_total_tokens, dict) and 'ether' in earnings_total_tokens:
                        result['lifetime'] += float(earnings_total_tokens['ether'])
                    elif 'earnings_total' in data:
                        result['lifetime'] += MetricsCollector._wei_to_myst(data['earnings_total'])

                    label = MetricsCollector._node_label(node_url)
                    logger.info(f"Identity earnings [{label}]: unsettled={round(result['unsettled'],4)}")
                    result['reachable'] = True  # at least one node responded with valid identity data
                except Exception as e:
                    logger.warning(f"Error fetching identity from {node_url}: {e}")

            # Round final numeric sums
            for k, v in result.items():
                if isinstance(v, float):
                    result[k] = round(v, 4)
        except Exception as e:
            logger.warning(f"Error fetching identity earnings: {e}")
        return result

    @staticmethod
    def _get_session_earnings(headers):
        """Get time-based earnings breakdown from cached /sessions data"""
        result = {'daily': 0.0, 'weekly': 0.0, 'monthly': 0.0}
        try:
            now = datetime.now(timezone.utc)
            daily_tokens = 0
            weekly_tokens = 0
            monthly_tokens = 0

            items = TequilaCache.get_all_sessions()
            for session in items:
                if session.get('service_type', '').lower() in MetricsCollector.INTERNAL_SERVICE_TYPES:
                    continue
                tokens = int(session.get('tokens', 0))
                if tokens == 0:
                    continue
                started = session.get('created_at', session.get('started_at', ''))
                if started:
                    try:
                        session_time = datetime.fromisoformat(
                            started.replace('Z', '+00:00')
                        )
                        if session_time.tzinfo is None:
                            session_time = session_time.replace(tzinfo=timezone.utc)
                        age_days = (now - session_time).total_seconds() / 86400
                        if age_days <= 1:
                            daily_tokens += tokens
                        if age_days <= 7:
                            weekly_tokens += tokens
                        if age_days <= 30:
                            monthly_tokens += tokens
                        # Sessions older than 30d are simply not counted
                    except (ValueError, TypeError):
                        pass  # Skip sessions with unparseable timestamps

            result['daily'] = round(daily_tokens / 1e18, 4)
            result['weekly'] = round(weekly_tokens / 1e18, 4)
            result['monthly'] = round(monthly_tokens / 1e18, 4)
        except Exception as e:
            logger.warning(f"Error fetching session earnings: {e}")
        return result

    @staticmethod
    def get_earnings():
        """Get earnings combining identity balance (blockchain) with smart time breakdowns.

        Strategy:
        1. Try identity API for real unsettled/balance/lifetime (blockchain source of truth)
        2. Always compute session_total from /sessions tokens (available even when identity blocked)
        3. Record whichever value we have into EarningsDeltaTracker
        4. If 24h+ of history → daily/weekly/monthly from deltas (accurate)
        5. If <24h of history → show session_total as "since boot", don't fake daily=weekly=monthly
        """
        headers = MetricsCollector.get_tequilapi_headers()

        # Real balance/unsettled/lifetime from identity endpoint
        identity_data = MetricsCollector._get_identity_earnings(headers)

        # Always compute session total (works even when identity API is blocked)
        session_data = MetricsCollector._get_session_earnings(headers)
        session_total = session_data.get('monthly', 0)  # monthly = all sessions within 30d

        # identity_ok = True only when the identity API actually returned real blockchain data.
        # If rate-limited, identity_data is all zeros — we must NOT record session_total
        # as a snapshot because it will corrupt future delta calculations.
        # FIX: check 'reachable' flag instead of lifetime > 0.
        # A fresh node with 0 lifetime earnings is valid and must record snapshots.
        # Previously: identity_ok = identity_data['lifetime'] > 0 — wrong, blocked fresh nodes.
        identity_ok = identity_data.get('reachable', identity_data['lifetime'] > 0)

        # For delta tracking always use blockchain values — never session_total fallback.
        # session_total is a cumulative raw token sum (can be 100+ MYST) and would
        # produce absurd daily/weekly figures when compared against real lifetime later.
        if identity_ok:
            EarningsDeltaTracker.record(
                identity_data['unsettled'],
                identity_data['lifetime'],
                identity_ok=True,
            )

        # Try delta-based earnings (accurate across node restarts)
        delta = EarningsDeltaTracker.get_deltas(
            identity_data['unsettled'],
            identity_data['lifetime'],
        )

        if not identity_ok:
            # Rate-limited or blocked: identity API unavailable.
            # Show session_total as a rough indicator but clearly label it.
            # Never compute deltas without real data.
            daily = session_total if session_total > 0 else None
            weekly = None
            monthly = None
            earnings_source = 'rate_limited'
        elif delta['source'] == 'delta':
            # Best case: delta tracking has enough history → accurate period breakdowns.
            # v1.4.91: plus what sessions earned while the total stood still.
            SessionEarnings.identity = identity_data.get('wallet_address') or SessionEarnings.identity
            daily, weekly, monthly = SessionEarnings.add_to_figures(
                EarningsDeltaTracker._snapshots, delta['daily'], delta['weekly'], delta['monthly'])
            earnings_source = 'delta'
        else:
            # Identity API OK but <24h of snapshot history.
            # We DO NOT show session_total as "daily" — session_total is an
            # inflated cumulative sum of raw promise tokens (can be 1000+ MYST
            # while real lifetime is 277 MYST). It must never be labelled as
            # a time-period figure. Show None and let UI say "Building...".
            daily = None
            weekly = None
            monthly = None
            earnings_source = 'building'

        return {
            'balance': identity_data['balance'],
            'unsettled': identity_data['unsettled'],
            'lifetime': identity_data['lifetime'],
            'session_total': session_total,
            'daily': daily,
            'weekly': weekly,
            'monthly': monthly,
            'earnings_source': earnings_source,
            'wallet_address': identity_data.get('wallet_address', ''),
            'channel_address': identity_data.get('channel_address', ''),
            'channels': identity_data.get('channels', []),
            'fee_quote': identity_data.get('fee_quote'),
            # v1.4.86: did the identity API answer? The card said "Identity API
            # unavailable" whenever unsettled and session tokens were 0 — which is
            # simply a new node.
            'identity_reachable': bool(identity_ok),
        }

    # VPN interface name patterns (myst0..myst14+, wg0..wgN, tun0..tunN)
    # v1.4.87: the node names every tunnel it creates myst<N>
    # (services/wireguard/resources/iface.go). 'wg' and 'tun' also matched the
    # operator's own VPN (wg0, tun0) and counted it as consumer traffic.
    VPN_IFACE_PREFIXES = ('myst',)

    # v1.4.87: services whose sessions each get their own myst tunnel — one per
    # session, removed when the session ends (wireguard service, ProvideConfig).
    # quic_scraping runs over a QUIC stream and creates no interface, so a live
    # quic_scraping session without a tunnel is normal, not an orphan.
    TUNNEL_SERVICE_TYPES = frozenset({'wireguard', 'dvpn', 'scraping', 'data_transfer', 'monitoring'})

    # Active tunnel count from the latest get_live_connections() run, so every
    # figure uses one definition of a live tunnel (recent handshake, or traffic
    # in the last five minutes) instead of "ever carried a byte".
    _live_tunnels = {'active': None, 'at': 0.0}

    @staticmethod
    def get_bandwidth():
        """Get bandwidth using real data sources — no phantom accumulation.

        Data hierarchy (best → fallback):
        1. vnstat on myst*/wg*/tun* interfaces → accurate today/month with correct in/out
        2. psutil snapshot → live per-interface counters (since service start only)
        3. TequilAPI sessions → paid/unpaid breakdown only (underreports total)

        Traffic direction on myst* interfaces (exit node provider perspective):
          rx = bytes from consumer entering tunnel (requests — SMALL)
          tx = bytes to consumer leaving tunnel (content forwarded — BIG)
        So: tx is what you earn for. rx is consumer requests.
        """
        try:
            # ---- Live VPN interface snapshot (psutil) ----
            vpn_rx, vpn_tx, vpn_ifaces = VpnTrafficSnapshot.get_snapshot()

            # ---- vnstat for time-windowed data ----
            vnstat = MetricsCollector._get_vnstat_traffic()

            # ---- Determine today/month data source ----
            has_vpn_vnstat = vnstat and vnstat.get('has_vpn_vnstat', False)

            if has_vpn_vnstat:
                # Best source: vnstat tracks myst* interfaces directly
                today_rx = vnstat['vpn_today_rx']
                today_tx = vnstat['vpn_today_tx']
                month_rx = vnstat['vpn_month_rx']
                month_tx = vnstat['vpn_month_tx']
                data_source = 'vnstat'
            elif vpn_rx > 0 or vpn_tx > 0:
                # Fallback: psutil counters (only valid since last service start)
                today_rx = vpn_rx
                today_tx = vpn_tx
                month_rx = vpn_rx  # same — can't distinguish without vnstat
                month_tx = vpn_tx
                data_source = 'psutil'
            else:
                # No VPN interfaces visible — node likely runs in Docker.
                # Use cumulative bytes from TequilaCache sessions as best-effort.
                # These are lifetime totals from the node's own records.
                sess_rx, sess_tx = 0, 0
                for _s in TequilaCache.get_all_sessions():
                    if _s.get('service_type', '').lower() in MetricsCollector.INTERNAL_SERVICE_TYPES:
                        continue
                    sess_rx += int(_s.get(_NODE_IN_FIELD, 0))
                    sess_tx += int(_s.get(_NODE_OUT_FIELD, 0))
                today_rx = sess_rx
                today_tx = sess_tx
                month_rx = sess_rx
                month_tx = sess_tx
                data_source = 'sessions_api'

            # ---- Paid session traffic from TequilaCache (no HTTP calls) ----
            paid_in = 0
            paid_out = 0

            for session in TequilaCache.get_all_sessions():
                if session.get('service_type', '').lower() in MetricsCollector.INTERNAL_SERVICE_TYPES:
                    continue
                tokens = int(session.get('tokens', 0))
                if tokens > 0:
                    paid_in += int(session.get(_NODE_IN_FIELD, 0))
                    paid_out += int(session.get(_NODE_OUT_FIELD, 0))

            result = {
                # Data source indicator
                'data_source': data_source,

                # Today's VPN tunnel traffic
                'vpn_today_in': round(today_rx / (1024 * 1024), 2),
                'vpn_today_out': round(today_tx / (1024 * 1024), 2),
                'vpn_today_total': round((today_rx + today_tx) / (1024 * 1024), 2),

                # This month's VPN tunnel traffic
                'vpn_month_in': round(month_rx / (1024 * 1024), 2),
                'vpn_month_out': round(month_tx / (1024 * 1024), 2),
                'vpn_month_total': round((month_rx + month_tx) / (1024 * 1024), 2),

                # Live psutil snapshot (since service start)
                'in': round(vpn_rx / (1024 * 1024), 2),
                'out': round(vpn_tx / (1024 * 1024), 2),
                'total': round((vpn_rx + vpn_tx) / (1024 * 1024), 2),

                # Paid session bandwidth from TequilAPI
                'paid_in': round(paid_in / (1024 * 1024), 2),
                'paid_out': round(paid_out / (1024 * 1024), 2),
                'paid_total': round((paid_in + paid_out) / (1024 * 1024), 2),

                # Per-interface breakdown (always psutil, always live)
                'vpn_interfaces': {
                    name: {
                        'rx_mb': round(d['rx'] / (1024 * 1024), 2),
                        'tx_mb': round(d['tx'] / (1024 * 1024), 2),
                    } for name, d in vpn_ifaces.items()
                },
            }

            # Enrich with vnstat NIC data
            if vnstat:
                MB = 1024 * 1024
                result['vnstat_nic_name']     = vnstat['nic_name']
                result['vnstat_today_rx']     = round(vnstat['today_rx']    / MB, 2)
                result['vnstat_today_tx']     = round(vnstat['today_tx']    / MB, 2)
                result['vnstat_today_total']  = round(vnstat['today_total'] / MB, 2)
                result['vnstat_month_rx']     = round(vnstat['month_rx']    / MB, 2)
                result['vnstat_month_tx']     = round(vnstat['month_tx']    / MB, 2)
                result['vnstat_month_total']  = round(vnstat['month_total'] / MB, 2)
                result['vnstat_available']    = True
                result['has_vpn_vnstat']      = has_vpn_vnstat
            else:
                result['vnstat_nic_name']    = 'NIC'
                result['vnstat_today_rx']    = 0.0
                result['vnstat_today_tx']    = 0.0
                result['vnstat_today_total'] = 0.0
                result['vnstat_month_rx']    = 0.0
                result['vnstat_month_tx']    = 0.0
                result['vnstat_month_total'] = 0.0
                result['vnstat_available']   = False
                result['has_vpn_vnstat']     = False

            return result
        except Exception as e:
            logger.warning(f"Error fetching bandwidth: {e}")

        return {
            'paid_in': 0.0, 'paid_out': 0.0, 'paid_total': 0.0,
            'in': 0.0, 'out': 0.0, 'total': 0.0,
            'vpn_today_in': 0.0, 'vpn_today_out': 0.0, 'vpn_today_total': 0.0,
            'vpn_month_in': 0.0, 'vpn_month_out': 0.0, 'vpn_month_total': 0.0,
            'vnstat_available': False, 'vnstat_nic_name': 'NIC',
            'vnstat_today_total': 0.0, 'vnstat_month_total': 0.0,
            'vpn_interfaces': {}, 'has_vpn_vnstat': False, 'data_source': 'none',
        }

    @staticmethod
    def get_services():
        """Get running services from TequilaCache (no HTTP calls)"""
        try:
            services = []
            for node_url in NODE_API_URLS:
                data = TequilaCache.get(node_url, '/services')
                if not data:
                    continue
                items = data if isinstance(data, list) else data.get('items', data.get('services', []))
                node_label = MetricsCollector._node_label(node_url)

                for svc in items:
                    svc_type = svc.get('type', svc.get('service_type', 'unknown'))
                    svc_status = svc.get('status', 'unknown')
                    proposal = svc.get('proposal', {})

                    services.append({
                        'id': svc.get('id', ''),
                        'type': svc_type,
                        'status': svc_status,
                        'provider_id': proposal.get('provider_id', svc.get('provider_id', ''))[:16],
                        'is_active': svc_status.lower() in ('running', 'active'),
                        'node': node_label,
                    })

            if ServiceEventsDB:
                try:
                    ServiceEventsDB.record_services_snapshot(services, node_id=_local_node_id)
                    record_db_success('ServiceEventsDB')
                except Exception as e:
                    record_db_failure('ServiceEventsDB', e)
            return {
                'items': services,
                'total': len(services),
                'active': sum(1 for s in services if s['is_active']),
            }
        except Exception as e:
            logger.warning(f"Error fetching services: {e}")

        return {'items': [], 'total': 0, 'active': 0}

    @staticmethod
    def _count_vpn_tunnels():
        """Live myst tunnels on this machine. A tunnel is one session, not one
        consumer: one consumer can hold several, and quic_scraping sessions hold
        none. Taken from the latest live-connections run when it is recent;
        otherwise every myst interface that carried traffic."""
        lt = MetricsCollector._live_tunnels
        if lt.get('active') is not None and time.time() - lt.get('at', 0) < 120:
            return int(lt['active'])
        try:
            per_nic = psutil.net_io_counters(pernic=True)
            active = 0
            for name, counters in per_nic.items():
                if any(name.startswith(p) for p in MetricsCollector.VPN_IFACE_PREFIXES):
                    if counters.bytes_sent + counters.bytes_recv > 0:
                        active += 1
            return active
        except Exception:
            return 0

    @staticmethod
    def get_sessions():
        """Get actual client sessions from ALL configured nodes (via TequilaCache).
        Filters out monitoring probes and service registration entries.

        NOTE: the node writes a provider session to its stored list only when it starts
        and when it closes cleanly, so a live session can read New/0/0 for days and a
        session whose close was never written (a node restart) stays New forever. When
        the node closes a session it also tears down its tunnel. The tunnel → consumer
        wallet mapping is not exposed by any API (it lives only in the node's
        in-memory event bus; wg show yields only peer public keys), so we do NOT fabricate
        active sessions from recent history. The session list reflects only what the node
        genuinely reports; the tunnel view (live_connections) is the source of truth for
        live throughput. See tunnels_without_session in the return.
        """
        try:
            now = datetime.now(timezone.utc)
            sessions = []
            total_svc_connections = 0

            # Get connection count from cached services
            for svc in TequilaCache.get_all_services():
                cc = int(svc.get('connection_count', svc.get('connections_count', 0)))
                total_svc_connections += cc

            # Ground truth: count active VPN tunnel interfaces
            vpn_tunnel_count = MetricsCollector._count_vpn_tunnels()

            # Node process boot time as datetime — used by the orphaned-row filter
            # below. A session object lives only in the node's process memory, so no
            # session can genuinely predate the current node process.
            _boot_dt = None
            try:
                _boot_dt = datetime.fromisoformat(
                    _node_process_start_iso().replace('Z', '+00:00'))
                if _boot_dt.tzinfo is None:
                    _boot_dt = _boot_dt.replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                _boot_dt = None

            # Collect live VPN interface bytes (psutil, cumulative since boot)
            # These are the REAL bytes flowing through WireGuard/myst* interfaces.
            # TequilAPI only reports bytes AFTER session completion, so for active
            # sessions we show these totals as a live indicator instead.
            live_vpn_rx = 0
            live_vpn_tx = 0
            try:
                per_nic_live = psutil.net_io_counters(pernic=True)
                for iname, counters in per_nic_live.items():
                    if any(iname.startswith(p) for p in MetricsCollector.VPN_IFACE_PREFIXES):
                        live_vpn_rx += counters.bytes_recv
                        live_vpn_tx += counters.bytes_sent
            except Exception:
                pass

            # Process all cached sessions
            # v1.4.55: the node's live list decides what is active (None when
            # it is unavailable — then the stored-status rules below stand alone).
            _live = _live_sessions_view(NODE_API_URLS)
            for session in TequilaCache.get_all_sessions():
                tokens = int(session.get('tokens', 0))
                b_in = int(session.get(_NODE_IN_FIELD, 0))
                b_out = int(session.get(_NODE_OUT_FIELD, 0))
                service_type = session.get('service_type', 'unknown')
                status = session.get('status', '')
                session_id = session.get('id', '')

                if service_type.lower() in MetricsCollector.INTERNAL_SERVICE_TYPES:
                    continue
                # Only skip sessions with zero bytes AND zero tokens AND no duration
                # Sessions with bytes but 0 tokens are valid (tokens zeroed after settlement)
                if b_in == 0 and b_out == 0 and tokens == 0:
                    # Still include if session has a meaningful status
                    status_lower_check = (session.get('status', '') or '').lower()
                    if status_lower_check not in ('new', 'running', 'established', 'active'):
                        continue

                # Active detection from API status
                status_lower = status.lower().strip() if status else ''
                explicitly_closed = status_lower in (
                    'completed', 'closed', 'errored', 'canceled',
                    'cancelled', 'finished', 'terminated'
                )
                active_status_val = status_lower in (
                    'new', 'running', 'established', 'active', 'connecting'
                )
                no_status = status_lower == ''

                recently_updated = False
                updated_at = session.get('updated_at', '')
                if updated_at:
                    try:
                        update_time = datetime.fromisoformat(updated_at.replace('Z', '+00:00'))
                        if update_time.tzinfo is None:
                            update_time = update_time.replace(tzinfo=timezone.utc)
                        if (now - update_time).total_seconds() < 600:
                            recently_updated = True
                    except (ValueError, TypeError):
                        pass

                recently_started = False
                started = session.get('created_at', session.get('started_at', ''))
                if started and not explicitly_closed:
                    try:
                        start_time = datetime.fromisoformat(started.replace('Z', '+00:00'))
                        if start_time.tzinfo is None:
                            start_time = start_time.replace(tzinfo=timezone.utc)
                        if (now - start_time).total_seconds() < 86400:
                            recently_started = True
                    except (ValueError, TypeError):
                        pass

                is_active = (
                    active_status_val
                    or (no_status and (recently_updated or recently_started))
                    or (not explicitly_closed and recently_updated)
                )

                # Orphaned-row filter (v1.3.13 — corrects the v1.3.12 dead-session
                # filter, which was disproven by live debug logs).
                # A 'New' row with 0 bytes / 0 tokens is NOT necessarily dead: the
                # node persists provider sessions only at create and clean close
                # (consumer/session/session_storage.go), so a live multi-day B2B
                # session legitimately reports New/0/0 over the API for its entire
                # lifetime while earning in memory. Verified on this very node
                # (2026-07-26 debug log): three days-old New/0/0 sessions received
                # consumer keepalive pings every ~5s and held 10.37 / 2.48 / 0.32
                # MYST of in-memory SessionTokensEarned totals — live top earners,
                # not freeloaders. The v1.3.12 10-minute rule wrongly labeled these
                # "(dead — final write lost)" and hid them from Active.
                # The ONLY provable-dead case from the API alone: a row whose
                # started_at PREDATES the current node process. Session objects live
                # in node process memory and cannot survive a restart; such rows are
                # permanently orphaned (their final write never happened and never
                # will). Everything started after boot is treated as live.
                is_stale = False
                if is_active and b_in == 0 and b_out == 0 and tokens == 0:
                    if started and _boot_dt is not None:
                        try:
                            start_time = datetime.fromisoformat(started.replace('Z', '+00:00'))
                            if start_time.tzinfo is None:
                                start_time = start_time.replace(tzinfo=timezone.utc)
                            if start_time < _boot_dt:
                                is_active = False  # orphaned — predates node restart
                                is_stale = True
                        except (ValueError, TypeError):
                            pass

                # v1.4.55: live in the node = active, with its running bytes and
                # tokens. A stored "New" row the node no longer has ended without
                # a clean close — the ghost the stored list cannot tell apart.
                ended_unclean = False
                if _live is not None and not explicitly_closed:
                    _ls = _live.get(session_id)
                    if _ls is not None:
                        is_active, is_stale = True, False
                        try:
                            b_in = max(b_in, int(_ls.get(_NODE_IN_FIELD) or 0))
                            b_out = max(b_out, int(_ls.get(_NODE_OUT_FIELD) or 0))
                            tokens = max(tokens, int(_ls.get('tokens') or 0))
                        except (TypeError, ValueError):
                            pass
                    elif is_active:
                        is_active = False
                        ended_unclean = True

                # Parse duration — format HH:MM:SS
                # Priority: API-provided 'duration' field (seconds int) — accurate for all sessions.
                # Fallback for active sessions: now - created_at (elapsed so far).
                # The old updated_at - started_at approach is abandoned: updated_at is None
                # for historical sessions and started_at is also None (only created_at exists).
                duration_str = '00:00:00'
                started_fmt = ''

                # Format started timestamp for display
                if started:
                    try:
                        start_time = datetime.fromisoformat(started.replace('Z', '+00:00'))
                        if start_time.tzinfo is None:
                            start_time = start_time.replace(tzinfo=timezone.utc)
                        started_fmt = start_time.strftime('%d/%m/%Y, %H:%M:%S')
                    except (ValueError, TypeError):
                        started_fmt = ''

                # Duration calculation
                api_duration = session.get('duration')
                delta_secs = 0  # initialised before try so duration_secs is always defined
                try:
                    if api_duration is not None and not is_active:
                        # Completed session: use API-provided duration (seconds integer) — exact
                        delta_secs = max(0, int(api_duration))
                    elif started:
                        # Active session: elapsed since created_at
                        start_time = datetime.fromisoformat(started.replace('Z', '+00:00'))
                        if start_time.tzinfo is None:
                            start_time = start_time.replace(tzinfo=timezone.utc)
                        delta_secs = max(0, (now - start_time).total_seconds())
                    else:
                        delta_secs = 0
                    h = int(delta_secs // 3600)
                    m = int((delta_secs % 3600) // 60)
                    s = int(delta_secs % 60)
                    duration_str = f"{h:02d}:{m:02d}:{s:02d}"
                except (ValueError, TypeError):
                    duration_str = '—'

                # Extract consumer country (FIX 5)
                consumer_country = session.get('consumer_country', '')
                if not consumer_country:
                    consumer_country = session.get('consumer_location', {}).get('country', '') if isinstance(session.get('consumer_location'), dict) else ''

                # bytes_pending: True when session is active but TequilAPI hasn't
                # reported bytes yet (Mysterium only settles bytes at session close).
                # The frontend shows "—" instead of "0 MB" for these sessions.
                bytes_pending = is_active and b_in == 0 and b_out == 0

                # recently_closed: a Completed session that started within the last 10 minutes.
                # The Mysterium node never exposes live-active sessions over the API (they live
                # only in the node's in-memory map); /sessions returns only closed sessions from
                # storage. A just-closed session still carries the real consumer wallet, time,
                # bytes and service — so we surface these as "recent" (clearly labelled, not
                # disguised as live) to restore the operator's view of who used the node, using
                # genuine node data rather than any guess.
                recently_closed = False
                if not is_active and started:
                    try:
                        _st = datetime.fromisoformat(started.replace('Z', '+00:00'))
                        if _st.tzinfo is None:
                            _st = _st.replace(tzinfo=timezone.utc)
                        if 0 <= (now - _st).total_seconds() < 600:
                            recently_closed = True
                    except (ValueError, TypeError):
                        pass

                # Orphaned rows: the API-fabricated, ever-growing duration is
                # meaningless (the session object died with a previous node process;
                # Updated never came), and the real duration/bytes were never
                # recorded. Show '—' instead of a fake number and label honestly.
                if is_stale:
                    duration_str = '—'
                    delta_secs = 0
                    status = '(orphaned — predates node restart)'

                sessions.append({
                    'id': session_id,
                    'consumer_id': session.get('consumer_id', 'unknown'),
                    'service_type': service_type,
                    'status': ('ended — no clean close' if ended_unclean
                               else 'ended at node restart' if is_stale
                               else (status or '(active)')),
                    'started': started,
                    'started_fmt': started_fmt,
                    'duration': duration_str,
                    'duration_secs': round(delta_secs),
                    'data_in': round(b_in / (1024 * 1024), 2),
                    'data_out': round(b_out / (1024 * 1024), 2),
                    'data_total': round((b_in + b_out) / (1024 * 1024), 2),
                    'tokens': tokens,
                    'earnings_myst': round(tokens / 1e18, 8),
                    'is_paid': tokens > 0,
                    'is_active': is_active,
                    'is_stale': is_stale,
                    'ended_unclean': ended_unclean,
                    'recently_closed': recently_closed,
                    'bytes_pending': bytes_pending,
                    'consumer_country': consumer_country,
                })

            # Sort: active first, then by start time (most recent first)
            sessions.sort(key=lambda s: s.get('started', ''), reverse=True)   # newest first
            sessions.sort(key=lambda s: s['is_active'], reverse=True)          # active on top
            active_count = sum(1 for s in sessions if s['is_active'])

            # NOTE (honest live-session reporting):
            # We deliberately do NOT fabricate active sessions here. When TequilAPI
            # reports zero active sessions but WireGuard tunnels are live,
            # the mapping tunnel → consumer wallet is NOT retrievable — it lives only in
            # the node's in-memory event bus, is never exposed over any API, and `wg show`
            # only yields peer public keys. Previously we guessed by promoting the most
            # recent history rows to "active", which showed the wrong consumer (e.g. a
            # low-traffic probe) while the real 70 GB tunnel had no visible session.
            # Instead we surface the honest truth: the session list shows only what the
            # node genuinely reports, and the tunnel view is the source of truth for live
            # throughput. `tunnels_without_session` (computed in the return) tells the UI
            # how many live tunnels exist without a reported active session.

            # Reconnect ghost de-duplication — only for the stored list.
            # The node keeps one session per consumer per service: starting a
            # session closes that consumer's earlier sessions on the same service
            # (clearStaleSession, core/service/session_manager.go), for every
            # service type. Its live list therefore never holds two; the stored
            # list can, because a session that ended without a clean close stays
            # "New" there. Sessions are sorted newest-first within active, so the
            # first (consumer_id, service_type) pair is the live one. With the live
            # list (v1.4.55) "active" already comes from the node itself.
            seen_active = set()
            for s in (sessions if _live is None else []):
                if not s['is_active']:
                    continue
                key = (s.get('consumer_id', ''), s.get('service_type', ''))
                if key in seen_active:
                    s['is_active'] = False
                    s['status'] = '(ghost — reconnect)'
                else:
                    seen_active.add(key)
            active_count = sum(1 for s in sessions if s['is_active'])

            # Observed-active (computed once): sessions we genuinely saw active in the
            # node's own session log within the last 10 min that aren't Completed yet.
            # The started-after-node-boot cutoff drops the node's permanent stale 'New'
            # rows (see get_observed_active docstring) — a live session cannot predate
            # the node process that owns it.
            _observed_active = SessionDB.get_observed_active(
                600, min_started_iso=_node_process_start_iso())
            # A: build per-consumer stats from the FROZEN merge (SessionDB tokens preserved
            # before settlement) instead of live tokens, which Mysterium zeroes after
            # settlement. Live-only would mark settled real payers as 0-earning / non-paying.
            consumer_map = {}
            cm_db_rows = []
            try:
                cm_db_rows = SessionDB.get_range(limit=50000, offset=0)
            except Exception as _cm_e:
                logger.warning(f"SessionDB read for consumer_map failed: {_cm_e}")
            live_active_ids = {s.get('id') for s in sessions if s.get('is_active') and s.get('id')}
            db_seen_ids     = {r.get('id') for r in cm_db_rows if r.get('id')}

            def _cm_add(cid, country, data_mb, earnings, started, svc, is_active):
                if cid not in consumer_map:
                    consumer_map[cid] = {
                        'consumer_id': cid,
                        'consumer_country': country or '',
                        'sessions': 0,
                        'active_sessions': 0,
                        'total_data_mb': 0,
                        'total_earnings': 0,
                        'last_seen': '',
                        '_service_types': set(),
                    }
                c = consumer_map[cid]
                c['sessions'] += 1
                if is_active:
                    c['active_sessions'] += 1
                c['total_data_mb'] += data_mb
                c['total_earnings'] += earnings
                if country and not c['consumer_country']:
                    c['consumer_country'] = country
                if svc:
                    c['_service_types'].add(svc)
                if started and started > c['last_seen']:
                    c['last_seen'] = started

            # v1.4.69: a live session's tokens and bytes exist only in the node's
            # memory until it closes; its archived row holds 0 and 0. The session
            # list above already carries the live figures — take the larger value,
            # or a live 16 MYST consumer counted as "no traffic".
            live_by_id = {s.get('id'): s for s in sessions if s.get('is_active') and s.get('id')}

            # Durable, settlement-safe source: every archived session with frozen tokens.
            for row in cm_db_rows:
                cid = row.get('consumer_id', '') or 'unknown'
                data_mb = ((row.get('bytes_sent', 0) or 0) + (row.get('bytes_received', 0) or 0)) / (1024 * 1024)
                # tokens is TEXT since v1.4.4 — convert before arithmetic
                earn = _tokens_to_myst(row.get('tokens'))
                _lv = live_by_id.get(row.get('id'))
                if _lv:
                    data_mb = max(data_mb, _lv.get('data_total', 0) or 0)
                    earn = max(earn, _lv.get('earnings_myst', 0) or 0)
                _cm_add(cid, row.get('consumer_country', '') or '', data_mb, earn,
                        row.get('started_at', '') or '', row.get('service_type', '') or '',
                        row.get('id') in live_active_ids)

            # Add live in-flight sessions not yet written to the DB.
            for s in sessions:
                if s.get('id') in db_seen_ids:
                    continue
                cid = s.get('consumer_id', 'unknown')
                _cm_add(cid, s.get('consumer_country', '') or '', s.get('data_total', 0),
                        s.get('earnings_myst', 0), s.get('started', '') or '',
                        s.get('service_type', '') or '', s.get('is_active', False))

            # Sort consumers by earnings descending, convert sets to lists for JSON
            for c in consumer_map.values():
                c['service_types'] = sorted(c.pop('_service_types', set()))
            top_consumers = sorted(consumer_map.values(),
                                   key=lambda c: (-c['total_earnings'], -c['total_data_mb']))

            unique_consumers = len(consumer_map)
            paying_consumers = sum(1 for c in consumer_map.values()
                                   if c['total_earnings'] > PROBE_EARNINGS_EPSILON)

            # v1.4.57: a payment class from the node's figures (see _payment_class).
            for c in top_consumers:
                c['payment_class'] = _payment_class(c['total_earnings'], c['total_data_mb'])
            _pay_summary = _payment_summary(top_consumers)
            _class_of = {c['consumer_id']: c['payment_class'] for c in top_consumers}
            for s_item in sessions:
                s_item['payment_class'] = _class_of.get(s_item.get('consumer_id', ''), '')

            # ===== SERVICE TYPE BREAKDOWN =====
            # Count sessions, earnings and data per business service type.
            # Combine live TequilAPI sessions with all historical sessions from SessionDB.
            # SessionDB contains every session ever seen, with tokens frozen before settlement.
            # Live sessions override DB version for active sessions (most recent data wins).
            # No date filter — each node's database contains only its own sessions.
            # Cross-node mixing is prevented by migrate_data.py identity checks.
            db_sessions = []
            db_rows = []  # kept for country breakdown below
            try:
                db_rows = SessionDB.get_range(limit=50000, offset=0)
                live_ids = {s.get('id') for s in sessions if s.get('id')}
                for row in db_rows:
                    if row.get('id') not in live_ids:
                        tokens_wei = _tokens_to_int(row.get('tokens'))
                        earnings_myst = tokens_wei / 1e18
                        bytes_total = (row.get('bytes_sent', 0) or 0) + (row.get('bytes_received', 0) or 0)
                        db_sessions.append({
                            'id':               row.get('id', ''),
                            'service_type':     row.get('service_type', 'unknown') or 'unknown',
                            'consumer_country': row.get('consumer_country', '') or '',
                            'earnings_myst':    earnings_myst,
                            'data_total':       bytes_total / (1024 * 1024),
                            'is_active':        False,
                        })
            except Exception as _db_e:
                logger.warning(f"SessionDB read for analytics failed: {_db_e}")

            # Merge: live sessions first, then historical DB sessions not in live set
            analytics_sessions = sessions + db_sessions

            # monitoring and noop are excluded — they are internal infrastructure sessions.
            # wireguard = Public service — these ARE real consumer sessions (NodeUI confirms).
            svc_map = {}
            monitoring_sessions = 0  # monitoring probe sessions (excluded from analytics)
            total_earnings_all = 0.0
            total_data_all_mb  = 0.0
            total_session_time_s = 0
            total_sessions_all   = 0  # business sessions only
            for s in analytics_sessions:
                st = s.get('service_type', 'unknown') or 'unknown'
                if st in MetricsCollector.INTERNAL_SERVICE_TYPES:
                    if st == 'monitoring':
                        monitoring_sessions += 1
                    continue
                # quic_scraping is the QUIC variant of scraping — merge into scraping
                if st == 'quic_scraping':
                    st = 'scraping'
                total_sessions_all += 1
                if st not in svc_map:
                    svc_map[st] = {'service_type': st, 'sessions': 0,
                                   'earnings_myst': 0.0, 'data_mb': 0.0}
                svc_map[st]['sessions']      += 1
                svc_map[st]['earnings_myst'] += s.get('earnings_myst', 0)
                svc_map[st]['data_mb']       += s.get('data_total', 0)
                total_earnings_all += s.get('earnings_myst', 0)
                total_data_all_mb  += s.get('data_total', 0)

            service_breakdown = []
            for st, entry in sorted(svc_map.items(), key=lambda x: -x[1]['earnings_myst']):
                pct_earn = round(entry['earnings_myst'] / total_earnings_all * 100, 1) \
                           if total_earnings_all > 0 else 0.0
                pct_sess = round(entry['sessions'] / total_sessions_all * 100, 1) \
                           if total_sessions_all > 0 else 0.0
                pct_data = round(entry['data_mb'] / total_data_all_mb * 100, 1) \
                           if total_data_all_mb > 0 else 0.0
                service_breakdown.append({
                    'service_type':  st,
                    'sessions':      entry['sessions'],
                    'earnings_myst': round(entry['earnings_myst'], 6),
                    'data_mb':       round(entry['data_mb'], 2),
                    'pct_earnings':  pct_earn,
                    'pct_sessions':  pct_sess,
                    'pct_data':      pct_data,
                })

            # G1: override the lifetime money figures with the PERMANENT rollup so they
            # survive session pruning. The loop above (live + retained DB sessions) is the
            # fallback when the rollup is empty/unavailable. monitoring_sessions, session
            # time and the country breakdown intentionally keep using the live merge
            # (recent, retention-bound by design).
            try:
                _rollup = RollupDB.get_totals(provider_id=(_local_node_id or None))
                if _rollup and _rollup.get('sessions', 0) > 0:
                    total_sessions_all = _rollup['sessions']
                    total_earnings_all = _rollup['earnings_myst']
                    total_data_all_mb  = _rollup['data_mb']
                    service_breakdown  = _rollup['service_breakdown']
            except Exception as _rl_e:
                logger.warning(f"RollupDB totals override skipped: {_rl_e}")

            # ===== COUNTRY BREAKDOWN =====
            # IMPORTANT: scan ALL sessions for countries — not just analytics_sessions.
            # analytics_sessions filters out 0-bytes/0-tokens completed sessions (e.g. Public
            # sessions from RO/FI/FR that connected briefly but transferred nothing).
            # Those sessions are real consumers with a real country and must appear here.
            # We build country data from three sources:
            #   1. Full TequilaCache (all live sessions including 0-byte ones)
            #   2. SessionDB rows not already covered by live
            country_map = {}
            total_sessions_with_country = 0

            # Source 1: full live cache — includes 0-byte/0-token completed sessions
            all_live_for_country = TequilaCache.get_all_sessions()
            all_live_ids_country = set()
            for s in all_live_for_country:
                st_cc = (s.get('service_type', '') or '').lower()
                if st_cc in MetricsCollector.INTERNAL_SERVICE_TYPES:
                    continue
                sid = s.get('id', '')
                if sid:
                    all_live_ids_country.add(sid)
                cc = s.get('consumer_country', '') or ''
                if not cc:
                    continue
                total_sessions_with_country += 1
                if cc not in country_map:
                    country_map[cc] = {'country': cc, 'sessions': 0,
                                       'earnings_myst': 0.0, 'data_mb': 0.0}
                tokens_raw = int(s.get('tokens', 0) or 0)
                b_s = int(s.get('bytes_sent', 0) or 0)
                b_r = int(s.get('bytes_received', 0) or 0)
                country_map[cc]['sessions']      += 1
                country_map[cc]['earnings_myst'] += round(tokens_raw / 1e18, 8)
                country_map[cc]['data_mb']       += (b_s + b_r) / (1024 * 1024)

            # Source 2: DB sessions not in live cache
            for row in db_rows:
                if row.get('id') in all_live_ids_country:
                    continue
                st_cc = (row.get('service_type', '') or '').lower()
                if st_cc in MetricsCollector.INTERNAL_SERVICE_TYPES:
                    continue
                cc = row.get('consumer_country', '') or ''
                if not cc:
                    continue
                total_sessions_with_country += 1
                if cc not in country_map:
                    country_map[cc] = {'country': cc, 'sessions': 0,
                                       'earnings_myst': 0.0, 'data_mb': 0.0}
                tokens_wei = _tokens_to_int(row.get('tokens'))
                bytes_total = (row.get('bytes_sent', 0) or 0) + (row.get('bytes_received', 0) or 0)
                country_map[cc]['sessions']      += 1
                country_map[cc]['earnings_myst'] += tokens_wei / 1e18
                country_map[cc]['data_mb']       += bytes_total / (1024 * 1024)

            country_breakdown = sorted(
                [{'country': k,
                  'sessions': v['sessions'],
                  'earnings_myst': round(v['earnings_myst'], 6),
                  'data_mb': round(v['data_mb'], 2),
                  'pct_sessions': round(v['sessions'] / total_sessions_with_country * 100, 1)
                                  if total_sessions_with_country > 0 else 0.0}
                 for k, v in country_map.items()],
                key=lambda x: -x['sessions']
            )

            # ===== NODE TOTALS FROM TEQUILAPI (what the node currently has in memory) =====
            # This is what the node's /sessions endpoint reports — all pages loaded at startup.
            # Separate from SessionDB (toolkit archive) which is shown below in the UI.
            lifetime_totals = {
                'sessions':      total_sessions_all,
                'earnings_myst': round(total_earnings_all, 6),
                'data_gb':       round(total_data_all_mb / 1024, 3),
            }

            active_items = [s for s in sessions if s.get('is_active')]
            active_unique_consumers = len({s['consumer_id'] for s in sessions if s.get('is_active') and s.get('consumer_id')})

            # v1.4.87: tunnels, sessions and consumers are three different counts.
            # Every session of a tunnel service has its own myst tunnel; a
            # quic_scraping session has none; monitoring probes have a tunnel but
            # are left out of the session list. Compare like with like.
            _tun_types = MetricsCollector.TUNNEL_SERVICE_TYPES
            active_by_service = {}
            for _s in active_items:
                _st = (_s.get('service_type') or 'unknown').lower()
                active_by_service[_st] = active_by_service.get(_st, 0) + 1
            active_tunnel_sessions = sum(n for st, n in active_by_service.items() if st in _tun_types)
            active_no_tunnel_sessions = sum(n for st, n in active_by_service.items() if st not in _tun_types)
            monitoring_tunnels = 0
            if _live is not None:
                monitoring_tunnels = sum(
                    1 for _ls in _live.values()
                    if (_ls.get('direction') or 'Provided') == 'Provided'
                    and (_ls.get('service_type') or '').lower() == 'monitoring')
            consumer_tunnels = max(vpn_tunnel_count - monitoring_tunnels, 0)

            return {
                'items': sessions,
                'active_items': active_items,
                # v1.4.55: True when "active" came from the node's own live list;
                # False means it is unavailable and the stored list was used.
                'live_list': _live is not None,
                'ended_unclean_count': sum(1 for s in sessions if s.get('ended_unclean')),
                'active_unique_consumers': active_unique_consumers,
                'total': len(sessions),
                'total_shown': len(sessions),
                'total_in_store': len(sessions),
                'total_items_api': SessionStore._total_items.get(NODE_API_URLS[0] if NODE_API_URLS else '', 0),
                'history_loaded': SessionStore.is_ready(NODE_API_URLS[0] if NODE_API_URLS else ''),
                # v1.4.76: the node's own /sessions error, or None. When set, "Active"
                # and "History" are empty because the node cannot list its sessions,
                # not because there are none.
                'list_error': SessionStore.list_error(NODE_API_URLS),
                'active': active_count if (active_count > 0 or _live is not None) else len(_observed_active),
                'active_api': active_count,
                'recently_closed_count': sum(1 for s in sessions if s.get('recently_closed')),
                # Observed-active: sessions we saw active in the node's own log within the
                # last 10 min that aren't Completed yet — real wallets, shown while the node
                # temporarily drops live session status but the tunnel keeps running.
                'observed_active': _observed_active,
                'observed_active_count': len(_observed_active),
                'vpn_tunnel_count': vpn_tunnel_count,
                # Honest bridge: live tunnels the node reports NO active session for.
                # The UI uses this to say "N live tunnels, see Tunnels tab" instead of
                # showing an empty list (or a fabricated consumer) while traffic flows.
                'tunnels_without_session': max(consumer_tunnels - active_tunnel_sessions, 0),
                # v1.4.87: the parts the counts above are made of.
                'consumer_tunnels':          consumer_tunnels,
                'monitoring_tunnels':        monitoring_tunnels,
                'active_by_service':         active_by_service,
                'active_tunnel_sessions':    active_tunnel_sessions,
                'active_no_tunnel_sessions': active_no_tunnel_sessions,
                # The other direction, which nothing reported until v1.4.27:
                # sessions the node calls active while no tunnel carries them.
                # TequilAPI keeps a provider session until it is cleanly closed,
                # and a consumer that vanishes never closes cleanly, so rows can
                # outlive their tunnel by days — one node showed three at 25, 26
                # and 27 hours against a node process of 25h and four peers in
                # `wg show`.
                #
                # These are NOT filtered out. The v1.3.12 dead-session rule did
                # exactly that and hid live multi-day B2B sessions that were
                # earning in node memory while reporting New/0/0 over the API;
                # the only provably dead row is one that predates the current
                # process, which is handled above. Counting them is safe where
                # deleting them was not, and it lets the UI say the two numbers
                # disagree instead of presenting the larger one as fact.
                # v1.4.87: only sessions that should have a tunnel are compared
                # with the tunnels; a quic_scraping session never has one.
                'sessions_without_tunnel': max(active_tunnel_sessions - consumer_tunnels, 0),
                # v1.4.38: the cutoff behind the orphaned-row filter above, and
                # where it came from. 'fallback_7d' means the node's own start
                # time could not be determined and orphans up to a week old are
                # being shown as active — the state the laptop and VPS were in
                # for as long as they ran a node binary not named 'myst'.
                'node_started_at':   _boot_dt.isoformat() if _boot_dt else '',
                'node_start_source': _node_start_source(),
                'live_vpn_rx_mb': round(live_vpn_rx / (1024 * 1024), 2),
                'live_vpn_tx_mb': round(live_vpn_tx / (1024 * 1024), 2),
                'unique_consumers': unique_consumers,
                'paying_consumers': paying_consumers,
                **_pay_summary,
                # top_consumers removed from every poll in v1.3.7 — was shipped in full
                # (1000+ entries on an active node) on every 5s poll regardless of
                # whether the Consumers tab was open. Now fetched on demand via
                # GET /consumers/top, only when that tab is actually opened.
                'service_breakdown': service_breakdown,
                'monitoring_sessions': monitoring_sessions,
                'country_breakdown': country_breakdown,
                'lifetime_totals':   lifetime_totals,
            }
        except Exception as e:
            logger.warning(f"Error fetching sessions: {e}")

        return {'items': [], 'total': 0, 'active': 0, 'vpn_tunnel_count': 0,
                'unique_consumers': 0, 'paying_consumers': 0, 'top_consumers': [],
                'service_breakdown': [], 'country_breakdown': [], 'lifetime_totals': {'sessions': 0, 'earnings_myst': 0, 'data_gb': 0}}

    @staticmethod
    def get_clients(sessions=None):
        """Connected clients = distinct consumer wallets with an active session.

        Until v1.4.87 this was the number of tunnels, which is the number of
        sessions of the tunnel services: a consumer with two sessions counted
        twice and a quic_scraping session (no tunnel) not at all. It also read
        the session figures through `'data_cache' in dir()`, which is always
        False inside a function, so they were always 0.

        `sessions` is the get_sessions() result of the same collection cycle.
        When the node lists no active session while consumer tunnels carry
        traffic, the tunnels are the only sign of the consumers: they are used
        as the count then, and `from_tunnels` says so."""
        try:
            sessions = sessions if isinstance(sessions, dict) else {}
            svc_connections = 0
            for svc in TequilaCache.get_all_services():
                svc_connections += int(svc.get('connection_count', svc.get('connections_count', 0)) or 0)

            vpn_tunnels = MetricsCollector._count_vpn_tunnels()
            active_sessions = int(sessions.get('active', 0) or 0)
            unique_consumers = int(sessions.get('active_unique_consumers', 0) or 0)
            consumer_tunnels = int(sessions.get('consumer_tunnels', vpn_tunnels) or 0)

            from_tunnels = unique_consumers == 0 and consumer_tunnels > 0
            connected = consumer_tunnels if from_tunnels else unique_consumers

            global peak_clients
            if connected > peak_clients:
                peak_clients = connected

            return {
                'connected': connected,
                'peak': peak_clients,
                'from_tunnels': from_tunnels,
                'vpn_tunnels': vpn_tunnels,
                'api_connections': svc_connections,
                'active_sessions': active_sessions,
                'unique_consumers': unique_consumers,
            }
        except Exception as e:
            logger.warning(f"Error fetching clients: {e}")

        return {'connected': 0, 'peak': peak_clients, 'vpn_tunnels': 0, 'api_connections': 0}

    # Track previous net_io for delta-based speed calculation (per-VPN-interface)
    _prev_vpn_rx = None
    _prev_vpn_tx = None
    _prev_net_time = None

    # System-wide NIC speed tracking
    _prev_sys_rx = None
    _prev_sys_tx = None
    _prev_sys_time = None

    # Cached ping result — updated async so it doesn't block collection
    _cached_latency = 0.0
    _cached_packet_loss = 0.0
    _ping_thread = None

    # Cached CPU — use interval=0 (instant, delta from last call)
    _cpu_primed = False

    @staticmethod
    def _ping_worker():
        """Run ping in background, update cached result."""
        try:
            result = subprocess.run(
                ['ping', '-c', '1', '-W', '3', '8.8.8.8'],
                capture_output=True, timeout=5, text=True
            )
            if result.returncode == 0:
                for line in result.stdout.split('\n'):
                    if 'time=' in line:
                        try:
                            MetricsCollector._cached_latency = float(
                                line.split('time=')[1].split(' ')[0])
                        except (ValueError, IndexError):
                            pass
                        break
                MetricsCollector._cached_packet_loss = 0.0
            else:
                MetricsCollector._cached_packet_loss = 100.0
        except Exception:
            pass
        MetricsCollector._ping_thread = None

    @staticmethod
    def _ensure_vnstat_interfaces():
        """Auto-register any myst* interfaces that vnstat is not yet tracking.

        Called in the medium-tier collection cycle (every 120s).  Each myst*
        interface that exists in the kernel but is absent from vnstat's database
        is registered with `vnstat --add -i <iface>`.  The operation is harmless
        if the interface is already registered (vnstat prints an error and exits
        non-zero, which we just log and ignore).

        This mirrors what the udev rule does at the instant an interface appears,
        serving as a catch-all for interfaces created before the toolkit started
        or on systems where the udev rule has not yet been installed.
        """
        if not shutil.which('vnstat'):
            return  # vnstat not installed

        # Get list of currently active myst* interfaces from the kernel
        try:
            active_myst = [
                name for name in psutil.net_if_stats().keys()
                if name.startswith('myst')
            ]
        except Exception:
            return

        if not active_myst:
            return

        # Get list of interfaces already registered in vnstat's database
        registered = set()
        try:
            r = subprocess.run(
                ['vnstat', '--json'],
                capture_output=True, timeout=5, text=True
            )
            if r.returncode == 0:
                data = json.loads(r.stdout)
                for iface in data.get('interfaces', []):
                    registered.add(iface.get('name', ''))
        except Exception:
            pass  # If we can't query, attempt registration anyway

        # Register any myst* interfaces not yet in vnstat
        for iface in active_myst:
            if iface not in registered:
                try:
                    result = subprocess.run(
                        ['vnstat', '--add', '-i', iface],
                        capture_output=True, timeout=5, text=True
                    )
                    if result.returncode == 0:
                        logger.info(f"vnstat: registered new interface {iface}")
                    else:
                        # Already registered or permission error — not a problem
                        logger.debug(f"vnstat --add {iface}: {result.stderr.strip()}")
                except Exception as e:
                    logger.debug(f"vnstat --add {iface} failed: {e}")

    # ------------------------------------------------------------------ #
    #  NODE QUALITY — sourced from Mysterium's public Discovery API        #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _load_uptime_log() -> list:
        """Load persisted uptime ping timestamps from disk."""
        try:
            if UPTIME_FILE.exists():
                data = json.loads(UPTIME_FILE.read_text())
                if isinstance(data, list):
                    return [float(t) for t in data]
        except Exception:
            pass
        return []

    @staticmethod
    def _save_uptime_log(timestamps: list):
        """Persist uptime ping timestamps to disk, pruning entries > 365 days.

        v1.3.9: raised from 31 days. The 31-day cutoff was an intentional design choice
        for a *reliability percentage* (not meant as a long-term archive) but was flagged
        as an unnecessary data-loss risk once the operator wants to retain history much
        longer, matching the retention already used for earnings (365 days default). The
        24h/30d uptime percentages computed from this log are unaffected — only the raw
        pings kept on disk (and thus how far back a longer-window stat could ever look)
        are retained further.
        """
        cutoff = time.time() - (365 * 86400)
        pruned = [t for t in timestamps if t >= cutoff]
        try:
            UPTIME_FILE.parent.mkdir(parents=True, exist_ok=True)
            UPTIME_FILE.write_text(json.dumps(pruned))
        except Exception as e:
            logger.warning(f"uptime log write failed: {e}")
        return pruned

    @staticmethod
    def record_uptime_ping(identity=None):
        """Record that the node was observed online right now.

        If identity has changed (new node / reinstall), uptime log is reset
        so stale 30d data from a previous node is not shown.
        """
        # Identity guard — reset uptime log if identity changed OR on fresh install
        if identity:
            try:
                IDENTITY_FILE.parent.mkdir(parents=True, exist_ok=True)
                is_fresh = not IDENTITY_FILE.exists()
                stored = IDENTITY_FILE.read_text().strip() if not is_fresh else ''

                if is_fresh:
                    # Fresh install — always reset uptime log so we start clean
                    logger.info(f"Fresh install detected (identity: {identity[:10]}…) — resetting uptime log")
                    if UPTIME_FILE.exists():
                        UPTIME_FILE.unlink()
                elif stored != identity:
                    # Identity changed — reset uptime log
                    logger.info(f"Node identity changed ({stored[:10]}→{identity[:10]}) — resetting uptime log")
                    if UPTIME_FILE.exists():
                        UPTIME_FILE.unlink()

                IDENTITY_FILE.write_text(identity)
            except Exception as e:
                logger.warning(f"Identity file write failed: {e}")

        ts = time.time()
        pings = MetricsCollector._load_uptime_log()
        pings.append(ts)
        return MetricsCollector._save_uptime_log(pings)

    @staticmethod
    def compute_uptime_stats() -> dict:
        """Compute online percentage for last 24 h and last 30 days.

        Logic: count observed-online pings in each window, divide by the
        number of poll slots that actually occurred (i.e. when the toolkit
        was running).  Gaps larger than 2.5x the collection interval are treated
        as "toolkit not running" and excluded from the denominator so that
        server restarts do not falsely lower the uptime percentage.  Cap at 100%.

        Returns dict with keys:
          uptime_24h      — float 0-100
          uptime_30d      — float 0-100
          total_pings     — int (all stored pings)
          tracking_since  — ISO datetime of oldest ping, or None
          tracking_days   — int days of data accumulated, 0-30
        """
        pings = MetricsCollector._load_uptime_log()
        now = time.time()

        window_24h = now - 86400
        window_30d = now - (30 * 86400)

        interval = max(TIER_SLOW_INTERVAL, 1)
        gap_threshold = interval * 2.5  # gaps larger than this = toolkit was stopped

        def _active_slots(ping_list, window_start):
            """Count expected poll slots in window, excluding restart/stop gaps."""
            in_window = sorted(t for t in ping_list if t >= window_start)
            if not in_window:
                return 0
            slots = 1  # first ping counts as one slot
            prev = in_window[0]
            for t in in_window[1:]:
                gap = t - prev
                if gap <= gap_threshold:
                    slots += max(1, round(gap / interval))
                # else: toolkit was stopped — exclude gap from denominator
                prev = t
            # Add slots from last ping to now if tool is still running
            tail = now - in_window[-1]
            if tail <= gap_threshold:
                slots += max(0, round(tail / interval))
            return max(slots, len(in_window))  # never less than actual ping count

        pings_24h = sum(1 for t in pings if t >= window_24h)
        pings_30d = sum(1 for t in pings if t >= window_30d)

        # 24h: use standard time-based denominator (short window, low restart risk)
        max_24h = max(1, int(86400 / interval))

        tracking_since = None
        tracking_days  = 0
        max_30d        = max(1, int(30 * 86400 / interval))

        if pings:
            oldest = min(pings)
            tracking_since = datetime.fromtimestamp(oldest).isoformat(timespec='seconds')
            tracking_days  = min(30, int((now - oldest) / 86400))
            # 30d: use restart-aware active-slot count as denominator
            max_30d = max(1, _active_slots(pings, window_30d))

        # Minimum tracking requirement before showing percentages:
        # 24h: need at least 3 pings (30 min of data)
        # 30d: need at least 1 full day of tracking
        min_pings_24h = 3
        min_days_30d  = 1

        uptime_24h = min(100.0, round(pings_24h / max_24h * 100, 1)) if pings_24h >= min_pings_24h else 0.0
        uptime_30d = min(100.0, round(pings_30d / max_30d * 100, 1)) if tracking_days >= min_days_30d else 0.0

        return {
            'uptime_24h': uptime_24h,
            'uptime_30d': uptime_30d,
            'total_pings': len(pings),
            'tracking_since': tracking_since,
            'tracking_days':  tracking_days,   # actual days of data, 0-30
        }

    @staticmethod
    def get_node_quality(wallet_address: str) -> dict:
        """Fetch node quality metrics from Mysterium's public Discovery API.

        Endpoint:
          https://discovery.mysterium.network/api/v3/proposals
            ?provider_id=<identity>
            &include_monitoring_failed=true
            &access_policy=all

        access_policy=all is required: without it, Discovery only returns
        proposals under the default (public) access policy. When the provider
        runs Public in Verified mode the wireguard proposal moves to the
        'mysterium' access policy and would otherwise be omitted, making quality
        wrongly read as 0. With access_policy=all we see the node's proposals
        and quality regardless of mode (matches Mysterium's own troubleshooting URL).

        Discovery returns a list of proposals (one per service_type offered by
        the provider).  Each entry has a 'quality' sub-object:

          {
            "provider_id": "0x...",
            "service_type": "wireguard",
            "monitoring_failed": false,
            "quality": {
              "quality":   2.4,    // 0–3 composite score
              "latency":  45.2,    // ms (round-trip, 0 = no data yet)
              "bandwidth": 88.5,   // MB/s measured by monitoring agent
              "uptime":   0.98     // fraction 0–1 (24 h window)
            }
          }

        We aggregate across all proposals to build a summary.  If multiple
        service types are returned (e.g. dvpn + wireguard), we keep all of
        them individually and also surface the best quality score.

        Returns an empty/default dict on any error so callers never crash.
        """
        empty = {
            'available': False,
            'quality_score': None,
            'latency_ms': None,
            'bandwidth_mbps': None,
            'uptime_24h_net': None,   # Mysterium-reported 24 h uptime (0-100)
            'packet_loss_net': None,  # Mysterium monitoring agent packet loss (%)
            'monitoring_failed': None,
            'services': [],
            'error': None,
        }

        if not wallet_address:
            empty['error'] = 'No identity address available'
            return empty

        url = (
            'https://discovery.mysterium.network/api/v3/proposals'
            f'?provider_id={wallet_address}&include_monitoring_failed=true'
            '&access_policy=all'
        )

        try:
            resp = requests.get(url, timeout=8)
            if resp.status_code != 200:
                empty['error'] = f'Discovery API HTTP {resp.status_code}'
                return empty

            proposals = resp.json()
            if not proposals:
                empty['error'] = 'Node not found in Discovery (not yet registered or offline)'
                return empty

            services = []
            best_quality = None
            best_latency = None
            best_bandwidth = None       # wireguard-specific (matches mystnodes.com display)
            wg_bw_found = False         # True once a wireguard bandwidth reading is recorded
            best_uptime = None          # wireguard-specific uptime (matches mystnodes.com display)
            wg_uptime_found = False     # True once a wireguard uptime reading is recorded
            best_packet_loss = None     # wireguard-specific packet loss from monitoring agent
            wg_pl_found = False
            any_monitoring_failed = False

            for p in proposals:
                svc_type = p.get('service_type', 'unknown').lower()
                q = p.get('quality') or {}
                score = q.get('quality')       # float 0–3
                latency = q.get('latency')     # ms
                bw = q.get('bandwidth')        # Mbit/s (measured by Discovery monitoring agent)
                uptime_frac = q.get('uptime')  # hours (0–24) in the Discovery v3 API
                packet_loss = q.get('packetLoss')  # % packet loss measured by monitoring agent

                # Normalize to percentage (0–100).
                # Discovery returns uptime as hours in the 24 h window (0–24),
                # NOT as a 0–1 fraction as the quality-formula docs suggest.
                # Dividing by 24 converts to fraction, then ×100 for percent.
                # Guard: if value is already ≤1 treat as fraction (future-proof).
                uptime_pct = None
                if uptime_frac is not None:
                    if uptime_frac > 1:
                        uptime_pct = min(100.0, round(uptime_frac / 24.0 * 100, 1))
                    else:
                        uptime_pct = min(100.0, round(uptime_frac * 100, 1))
                mon_fail = p.get('monitoring_failed', False)

                svc_entry = {
                    'service_type':       p.get('service_type', 'unknown'),
                    'monitoring_failed':  mon_fail,
                    'quality_score':      round(score, 3) if score is not None else None,
                    'latency_ms':         round(latency, 1) if latency is not None else None,
                    'bandwidth_mbps':     round(bw, 1) if bw is not None else None,
                    'uptime_net_pct':     uptime_pct,
                    'packet_loss_pct':    round(packet_loss, 2) if packet_loss is not None else None,
                }
                # Exclude noop and monitoring from displayed services list
                # They are internal Mysterium services not relevant to earnings
                if svc_type not in ('noop', 'monitoring'):
                    services.append(svc_entry)

                if mon_fail:
                    any_monitoring_failed = True

                if score is not None and (best_quality is None or score > best_quality):
                    best_quality = score
                if latency is not None and latency > 0 and (best_latency is None or latency < best_latency):
                    best_latency = latency

                # Bandwidth: prefer wireguard proposal to match mystnodes.com display.
                # Taking the max across all service types inflates this figure because
                # data-scraping/dvpn proposals may reflect fast datacenter clients
                # rather than the actual line speed of the node.
                # Strategy: lock onto wireguard bandwidth on first wireguard proposal seen;
                # only fall back to other service types if no wireguard proposal exists.
                if bw is not None:
                    if svc_type == 'wireguard':
                        # Wireguard wins. If multiple wireguard entries exist, take highest.
                        if not wg_bw_found or bw > best_bandwidth:
                            best_bandwidth = bw
                            wg_bw_found = True
                    elif not wg_bw_found and best_bandwidth is None:
                        # Non-wireguard fallback: only if no wireguard proposal seen yet
                        best_bandwidth = bw

                # Uptime: prefer wireguard proposal to match mystnodes.com display.
                # Averaging all service types inflates the figure — data-scraping
                # and dvpn proposals may show 100% even when wireguard is degraded.
                # Strategy mirrors bandwidth: lock onto wireguard on first WG proposal;
                # fall back to other types only if no wireguard proposal exists.
                if uptime_pct is not None:
                    if svc_type == 'wireguard':
                        if not wg_uptime_found or uptime_pct > best_uptime:
                            best_uptime = uptime_pct
                            wg_uptime_found = True
                    elif not wg_uptime_found and best_uptime is None:
                        best_uptime = uptime_pct

                # Packet loss: prefer wireguard (same strategy as bandwidth and uptime)
                if packet_loss is not None:
                    if svc_type == 'wireguard':
                        if not wg_pl_found:
                            best_packet_loss = packet_loss
                            wg_pl_found = True
                    elif not wg_pl_found and best_packet_loss is None:
                        best_packet_loss = packet_loss

            return {
                'available': True,
                'quality_score':     round(best_quality, 2) if best_quality is not None else None,
                'latency_ms':        round(best_latency, 1) if best_latency is not None else None,
                'bandwidth_mbps':    round(best_bandwidth, 1) if best_bandwidth is not None else None,
                'uptime_24h_net':    round(best_uptime, 1) if best_uptime is not None else None,
                'packet_loss_net':   round(best_packet_loss, 2) if best_packet_loss is not None else None,
                'monitoring_failed': any_monitoring_failed,
                'services':          services,
                'error':             None,
            }

        except requests.exceptions.Timeout:
            empty['error'] = 'Discovery API timeout'
            return empty
        except Exception as e:
            empty['error'] = str(e)
            logger.debug(f"Discovery API error: {e}")
            return empty

    @staticmethod
    def _get_vnstat_traffic():
        """Get traffic data from vnstat — properly separated by interface type.

        CRITICAL: vnstat rx/tx on VPN tunnel interfaces (myst/wg/tun):
          - rx = bytes received by interface = packets written to TUN by wireguard-go
                = consumer requests entering the tunnel (SMALL)
          - tx = bytes transmitted by interface = packets kernel routes to TUN
                = content responses going back through tunnel to consumer (BIG)

        This matches psutil bytes_recv/bytes_sent on the same interfaces.

        Returns dict with separated nic/vpn data, or None if unavailable.
        """
        try:
            result = subprocess.run(
                ['vnstat', '--json'],
                capture_output=True, timeout=5, text=True
            )
            if result.returncode != 0:
                return None

            data = json.loads(result.stdout)
            interfaces = data.get('interfaces', [])
            if not interfaces:
                return None

            # Detect vnstat JSON version for unit handling
            # vnstat 2.x JSON: values in bytes. vnstat 1.x: KiB (but used --dumpdb, not --json)
            json_ver = data.get('jsonversion', '2')
            # If jsonversion=1, multiply by 1024 to convert KiB→bytes
            unit_mult = 1024 if json_ver == '1' else 1

            now = local_now()
            today_str = now.strftime('%Y-%m-%d')
            this_month = now.month
            this_year = now.year

            vpn_prefixes = ('myst', 'wg', 'tun')

            # Separate accumulators for physical NIC vs VPN interfaces
            nic_today_rx = 0
            nic_today_tx = 0
            nic_month_rx = 0
            nic_month_tx = 0
            nic_name = None
            nic_best = -1

            vpn_today_rx = 0
            vpn_today_tx = 0
            vpn_month_rx = 0
            vpn_month_tx = 0
            has_vpn_vnstat = False

            # Raw debug data for diagnostic endpoint
            raw_iface_data = []

            for iface in interfaces:
                iface_name = iface.get('name', '')
                is_vpn = any(iface_name.startswith(p) for p in vpn_prefixes)
                traffic = iface.get('traffic', {})

                iface_debug = {'name': iface_name, 'is_vpn': is_vpn}

                # ---- Today's traffic (validate date matches today) ----
                day_rx = 0
                day_tx = 0
                days = traffic.get('day', [])
                for day_entry in reversed(days):  # Search backwards for today
                    d = day_entry.get('date', {})
                    if (d.get('year') == this_year and d.get('month') == this_month
                            and d.get('day') == now.day):
                        day_rx = day_entry.get('rx', 0) * unit_mult
                        day_tx = day_entry.get('tx', 0) * unit_mult
                        break

                # ---- This month's traffic (validate month matches) ----
                mon_rx = 0
                mon_tx = 0
                months = traffic.get('month', [])
                for mon_entry in reversed(months):  # Search backwards for this month
                    d = mon_entry.get('date', {})
                    if d.get('year') == this_year and d.get('month') == this_month:
                        mon_rx = mon_entry.get('rx', 0) * unit_mult
                        mon_tx = mon_entry.get('tx', 0) * unit_mult
                        break

                iface_debug['today_rx'] = day_rx
                iface_debug['today_tx'] = day_tx
                iface_debug['month_rx'] = mon_rx
                iface_debug['month_tx'] = mon_tx
                raw_iface_data.append(iface_debug)

                if is_vpn:
                    vpn_today_rx += day_rx
                    vpn_today_tx += day_tx
                    vpn_month_rx += mon_rx
                    vpn_month_tx += mon_tx
                    if day_rx + day_tx + mon_rx + mon_tx > 0:
                        has_vpn_vnstat = True
                elif iface_name.startswith(_VIRTUAL_IFACE_PREFIXES):
                    # v1.4.89: tailscale0, docker0, bridges, veth, other tunnels.
                    # Their traffic also crosses the physical NIC, so adding it
                    # counted those bytes twice.
                    continue
                else:
                    # Physical NIC (eno1, eth0, wlan0, …)
                    nic_today_rx += day_rx
                    nic_today_tx += day_tx
                    nic_month_rx += mon_rx
                    nic_month_tx += mon_tx
                    # v1.4.89: name the NIC that carried the most this month, not the
                    # first one listed — that was an unplugged enp7s0 on a laptop on wifi.
                    if mon_rx + mon_tx > nic_best:
                        nic_best = mon_rx + mon_tx
                        nic_name = iface_name

            return {
                # Physical NIC only (eno1/eth0 — NOT including VPN interfaces)
                'nic_name': nic_name or 'eno1',
                'today_rx': nic_today_rx,
                'today_tx': nic_today_tx,
                'today_total': nic_today_rx + nic_today_tx,
                'month_rx': nic_month_rx,
                'month_tx': nic_month_tx,
                'month_total': nic_month_rx + nic_month_tx,
                # VPN-specific (myst/wg/tun interfaces)
                'vpn_today_rx': vpn_today_rx,
                'vpn_today_tx': vpn_today_tx,
                'vpn_today_total': vpn_today_rx + vpn_today_tx,
                'vpn_month_rx': vpn_month_rx,
                'vpn_month_tx': vpn_month_tx,
                'vpn_month_total': vpn_month_rx + vpn_month_tx,
                'has_vpn_vnstat': has_vpn_vnstat,
                # Raw data for diagnostics
                '_raw_interfaces': raw_iface_data,
                '_json_version': json_ver,
                '_unit_multiplier': unit_mult,
            }
        except FileNotFoundError:
            logger.debug("vnstat not installed, skipping")
            return None
        except Exception as e:
            logger.debug(f"vnstat query failed: {e}")
            return None

    @staticmethod
    def get_performance():
        """Get network performance — non-blocking.
        Ping runs in background thread.
        Node speed = VPN interface deltas (myst*).
        System speed = primary NIC deltas (total system throughput)."""
        try:
            # Launch ping in background if not already running
            if MetricsCollector._ping_thread is None:
                MetricsCollector._ping_thread = Thread(
                    target=MetricsCollector._ping_worker, daemon=True)
                MetricsCollector._ping_thread.start()

            now = time.time()

            # ---- Node speed (VPN interfaces only) ----
            vpn_rx, vpn_tx, _ = VpnTrafficSnapshot.get_snapshot()

            speed_in = 0.0
            speed_out = 0.0
            speed_total = 0.0

            if MetricsCollector._prev_vpn_rx is not None and MetricsCollector._prev_net_time is not None:
                elapsed = now - MetricsCollector._prev_net_time
                if elapsed > 0:
                    bytes_in_delta = vpn_rx - MetricsCollector._prev_vpn_rx
                    bytes_out_delta = vpn_tx - MetricsCollector._prev_vpn_tx
                    if bytes_in_delta >= 0 and bytes_out_delta >= 0:
                        speed_in = (bytes_in_delta / elapsed) / (1024 * 1024)
                        speed_out = (bytes_out_delta / elapsed) / (1024 * 1024)
                        speed_total = speed_in + speed_out

            MetricsCollector._prev_vpn_rx = vpn_rx
            MetricsCollector._prev_vpn_tx = vpn_tx
            MetricsCollector._prev_net_time = now

            # ---- System speed (primary NIC — total throughput) ----
            sys_speed_in = 0.0
            sys_speed_out = 0.0
            sys_speed_total = 0.0
            sys_nic_name = 'NIC'
            try:
                per_nic = psutil.net_io_counters(pernic=True)
                # Find primary NIC (not loopback, not VPN, has most traffic)
                best_nic = None
                best_total = 0
                for name, counters in per_nic.items():
                    if name.startswith(('myst',) + _VIRTUAL_IFACE_PREFIXES):
                        continue
                    total = counters.bytes_recv + counters.bytes_sent
                    if total > best_total:
                        best_total = total
                        best_nic = name

                if best_nic:
                    sys_nic_name = best_nic
                    counters = per_nic[best_nic]
                    sys_rx = counters.bytes_recv
                    sys_tx = counters.bytes_sent

                    if MetricsCollector._prev_sys_rx is not None and MetricsCollector._prev_sys_time is not None:
                        elapsed = now - MetricsCollector._prev_sys_time
                        if elapsed > 0:
                            rx_delta = sys_rx - MetricsCollector._prev_sys_rx
                            tx_delta = sys_tx - MetricsCollector._prev_sys_tx
                            if rx_delta >= 0 and tx_delta >= 0:
                                sys_speed_in = (rx_delta / elapsed) / (1024 * 1024)
                                sys_speed_out = (tx_delta / elapsed) / (1024 * 1024)
                                sys_speed_total = sys_speed_in + sys_speed_out

                    MetricsCollector._prev_sys_rx = sys_rx
                    MetricsCollector._prev_sys_tx = sys_tx
                    MetricsCollector._prev_sys_time = now
            except Exception:
                pass

            # Determine if node is idle (has tunnels but no real traffic)
            is_idle = speed_total < 0.001 and speed_total > 0  # < 1 KB/s but some traffic

            return {
                'latency': round(MetricsCollector._cached_latency, 2),
                'packet_loss': round(MetricsCollector._cached_packet_loss, 2),
                # Node speed (VPN tunnels only)
                'speed_in': round(speed_in, 6),
                'speed_out': round(speed_out, 6),
                'speed_total': round(speed_total, 6),
                # System speed (primary NIC — includes everything)
                'sys_speed_in': round(sys_speed_in, 6),
                'sys_speed_out': round(sys_speed_out, 6),
                'sys_speed_total': round(sys_speed_total, 6),
                'sys_nic': sys_nic_name,
                'idle': is_idle,
            }
        except Exception as e:
            logger.warning(f"Error fetching performance: {e}")

        return {'latency': 0.0, 'packet_loss': 0.0, 'speed_in': 0.0, 'speed_out': 0.0,
                'speed_total': 0.0, 'sys_speed_in': 0.0, 'sys_speed_out': 0.0,
                'sys_speed_total': 0.0, 'sys_nic': 'NIC', 'idle': False}

    @staticmethod
    def get_resources():
        """Get system resources — non-blocking.
        Uses cpu_percent(interval=0) which returns delta since last call (instant)."""
        try:
            # Prime the CPU counter on first call (returns 0.0)
            if not MetricsCollector._cpu_primed:
                psutil.cpu_percent(interval=0)
                MetricsCollector._cpu_primed = True

            # CPU temperature — collect ALL useful sensor readings
            cpu_temp = None
            cpu_temp_source = ''
            all_temps = []  # List of {'label': str, 'value': float, 'sensor': str}

            # Labels to skip (exact match, lowered)
            SKIP_EXACT = {'acpitz', 'package id 0', 'pch'}
            # Prefixes to skip (individual cores are redundant when CPU is shown)
            SKIP_PREFIX = ('core ',)
            # Sensor names to skip entirely
            SKIP_SENSORS = {'acpitz'}
            # Rename map for friendlier names
            RENAME_MAP = {'sodimm': 'RAM'}

            try:
                temps = psutil.sensors_temperatures()
                if temps:
                    for sensor_name, entries in temps.items():
                        if sensor_name.lower() in SKIP_SENSORS:
                            continue
                        # An NVMe drive reports Composite plus Sensor 1, Sensor 2 for the
                        # same drive; Composite is the drive's own temperature, so the
                        # numbered sensors only repeat it.
                        nvme_has_composite = sensor_name.lower().startswith('nvme') and \
                            any((e.label or '').lower() == 'composite' for e in entries)
                        for entry in entries:
                            label = entry.label or sensor_name
                            lbl_lower = label.lower()

                            # Skip useless/duplicate entries
                            if lbl_lower in SKIP_EXACT:
                                continue
                            if any(lbl_lower.startswith(p) for p in SKIP_PREFIX):
                                continue
                            if nvme_has_composite and lbl_lower.startswith('sensor '):
                                continue

                            # Rename for clarity
                            display_label = label
                            for key, rename in RENAME_MAP.items():
                                if key in lbl_lower:
                                    display_label = rename
                                    break

                            all_temps.append({
                                'label': display_label,
                                'value': round(entry.current, 1),
                                'sensor': sensor_name,
                            })

                            # Pick best CPU temp as primary
                            if lbl_lower in ('tctl', 'cpu') or \
                               (cpu_temp is None and sensor_name in ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal')):
                                cpu_temp = entry.current
                                cpu_temp_source = display_label

                    # An Intel machine whose only CPU sensor is coretemp reports it as
                    # "Package id 0", which is skipped above so it does not sit next to
                    # another CPU sensor (a Dell's dell_smm CPU, for one). With no other
                    # CPU sensor it is the CPU temperature; without this the sysfs
                    # fallback below took the first thermal zone (often acpitz, the
                    # board) as the CPU and listed every zone again.
                    if cpu_temp is None:
                        for entry in temps.get('coretemp', []):
                            if (entry.label or '').lower() == 'package id 0':
                                cpu_temp = entry.current
                                cpu_temp_source = 'CPU'
                                all_temps.append({
                                    'label': 'CPU',
                                    'value': round(entry.current, 1),
                                    'sensor': 'coretemp',
                                })
                                break
            except (AttributeError, OSError):
                pass

            # Fallback: sysfs thermal zones
            if cpu_temp is None:
                try:
                    for zone in sorted(Path('/sys/class/thermal/').glob('thermal_zone*')):
                        temp_file = zone / 'temp'
                        type_file = zone / 'type'
                        if temp_file.exists():
                            raw = int(temp_file.read_text().strip())
                            val = raw / 1000.0 if raw > 1000 else raw
                            try:
                                label = type_file.read_text().strip() if type_file.exists() else 'sysfs'
                            except OSError:
                                label = 'sysfs'
                            lbl_lower = label.lower()
                            if lbl_lower not in SKIP_EXACT and not any(lbl_lower.startswith(p) for p in SKIP_PREFIX):
                                all_temps.append({'label': label, 'value': round(val, 1), 'sensor': 'sysfs'})
                            if cpu_temp is None:
                                cpu_temp = val
                                cpu_temp_source = label
                except (OSError, ValueError):
                    pass

            resources_data = {
                'cpu': psutil.cpu_percent(interval=0),
                'ram': psutil.virtual_memory().percent,
                'disk': psutil.disk_usage('/').percent,
                'cpu_temp': round(cpu_temp, 1) if cpu_temp is not None else None,
                'cpu_temp_source': cpu_temp_source,
                'all_temps': all_temps,
            }
            if SystemMetricsDB:
                # Rate-limit: only write every 5 minutes (fast tier runs every ~3s)
                _now = time.time()
                if not hasattr(MetricsCollector, '_metrics_db_last') or _now - MetricsCollector._metrics_db_last >= 300:
                    try:
                        # Read performance and live_connections from the previous
                        # fast tier cycle — stored in _last_fast_data after each
                        # collect_all() run. This gives correct tunnel count, VPN
                        # speed, NIC speed and latency for the DB snapshot.
                        _perf = _last_fast_data.get('performance') or {}
                        _live = _last_fast_data.get('live_connections') or {}
                        _perf_ext = {
                            'tunnel_count':    _live.get('active'),
                            'speed_total':     _perf.get('speed_total'),
                            'sys_speed_total': _perf.get('sys_speed_total'),
                            'latency_ms':      _perf.get('latency_ms'),
                        }
                        # v1.4.5: this runs in the fast tier (~3s), but _local_node_id
                        # is only set once the slow tier (5 min) has reached the node.
                        # Every write before that landed with an empty node_id, and
                        # get_history() used to fold empty rows into every node's chart
                        # — so those orphans showed up under whichever node you opened.
                        # IDENTITY_FILE holds the last known identity across restarts.
                        _sm_node_id = _local_node_id
                        if not _sm_node_id:
                            try:
                                if IDENTITY_FILE.exists():
                                    _sm_node_id = IDENTITY_FILE.read_text().strip()
                            except Exception:
                                pass
                        if SystemMetricsDB.record(resources_data, node_id=_sm_node_id,
                                                  performance_data=_perf_ext) is False:
                            record_db_failure('SystemMetricsDB', 'write returned False')
                        else:
                            record_db_success('SystemMetricsDB')
                        MetricsCollector._metrics_db_last = _now
                    except Exception as e:
                        record_db_failure('SystemMetricsDB', e)
            return resources_data
        except Exception as e:
            logger.warning(f"Error fetching resources: {e}")

        return {'cpu': 0.0, 'ram': 0.0, 'disk': 0.0, 'cpu_temp': None, 'cpu_temp_source': '', 'all_temps': []}

    @staticmethod
    def get_firewall():
        """Get firewall status with actual rule details.
        Detects active firewall type: firewalld, ufw, nftables, iptables."""
        rules_list = []
        blocked_count = 0
        fw_status = 'unknown'
        fw_type = 'unknown'
        firewalld_rules = []  # firewalld-specific rules list

        # ── Detect active firewall type ──────────────────────────────────
        try:
            # firewalld
            r = subprocess.run(['systemctl', 'is-active', 'firewalld'],
                               capture_output=True, timeout=3, text=True)
            if r.returncode == 0 and r.stdout.strip() == 'active':
                fw_type = 'firewalld'
                fw_status = 'active'
                # Read firewalld rules via firewall-cmd --list-all
                # No sudoers entry covers firewall-cmd; read it as the toolkit user.
                for cmd in [['firewall-cmd', '--list-all']]:
                    try:
                        fd = subprocess.run(cmd, capture_output=True, timeout=5, text=True)
                        if fd.returncode == 0 and fd.stdout.strip():
                            for line in fd.stdout.split('\n'):
                                stripped = line.strip()
                                if not stripped:
                                    continue
                                # Parse key: value lines from firewall-cmd --list-all
                                firewalld_rules.append(stripped)
                                # Count DROP/REJECT equivalent rich rules
                                if 'reject' in stripped.lower() or 'drop' in stripped.lower():
                                    blocked_count += 1
                            break
                    except Exception:
                        continue
        except Exception:
            pass

        if fw_type == 'unknown':
            try:
                r = subprocess.run(['ufw', 'status'], capture_output=True, timeout=3, text=True)
                if r.returncode == 0 and ('active' in r.stdout.lower() or 'inactive' in r.stdout.lower()):
                    fw_type = 'ufw'
            except Exception:
                pass

        if fw_type == 'unknown':
            try:
                r = subprocess.run(['nft', 'list', 'ruleset'], capture_output=True, timeout=3, text=True)
                if r.returncode == 0 and r.stdout.strip():
                    fw_type = 'nftables'
            except Exception:
                pass

        if fw_type == 'unknown':
            try:
                r = subprocess.run(['iptables', '--version'], capture_output=True, timeout=3, text=True)
                if r.returncode == 0:
                    fw_type = 'iptables-nft' if 'nf_tables' in r.stdout else 'iptables-legacy'
            except Exception:
                pass

        # Detect correct binary: prefer whichever has actual rules
        iptables_binaries = []
        try:
            result = subprocess.run(['iptables', '--version'], capture_output=True, timeout=3, text=True)
            if result.returncode == 0 and 'legacy' in result.stdout:
                iptables_binaries = ['iptables']
            elif result.returncode == 0 and 'nf_tables' in result.stdout:
                iptables_binaries = ['iptables-legacy', 'iptables']
            else:
                iptables_binaries = ['iptables']
        except Exception:
            iptables_binaries = ['iptables']

        # Try each binary with sudo fallback, without --line-numbers for nftables compat
        found_rules = False
        for iptables_bin in iptables_binaries:
            if found_rules:
                break
            for cmd in [
                [_priv.ROOT, iptables_bin, '-w', '5', '-L', '-n', '-v'],
                [iptables_bin, '-w', '5', '-L', '-n', '-v'],
                [_priv.ROOT, iptables_bin, '-L', '-n', '-v'],
                [iptables_bin, '-L', '-n', '-v'],
                [_priv.ROOT, iptables_bin, '-L', '-n'],
                [iptables_bin, '-L', '-n'],
            ]:
                try:
                    result = _priv.run_read(cmd, timeout=5)
                    if result.returncode == 0 and result.stdout.strip():
                        fw_status = 'active'
                        current_chain = ''
                        for line in result.stdout.split('\n'):
                            stripped = line.strip()
                            if not stripped:
                                continue
                            # Skip legacy warning line
                            if stripped.startswith('#'):
                                continue
                            if stripped.startswith('Chain'):
                                parts = stripped.split()
                                current_chain = parts[1] if len(parts) > 1 else ''
                                continue
                            # Skip column header line
                            if stripped.startswith('num') or stripped.startswith('pkts'):
                                continue
                            # Parse actual rule
                            # With -v: pkts bytes target prot opt in out source destination [extra]
                            # Without -v: target prot opt source destination [extra]
                            parts = stripped.split()
                            if len(parts) >= 9:
                                # -v format (has pkts + bytes columns)
                                action = parts[2]
                                proto = parts[3]
                                source = parts[7]
                                dest = parts[8]
                                extra = ' '.join(parts[9:]) if len(parts) > 9 else ''
                            elif len(parts) >= 5:
                                # non-verbose format
                                action = parts[0]
                                proto = parts[1]
                                source = parts[3]
                                dest = parts[4]
                                extra = ' '.join(parts[5:]) if len(parts) > 5 else ''
                            else:
                                continue

                            is_blocked = action in ('DROP', 'REJECT')
                            if is_blocked:
                                blocked_count += 1

                            rules_list.append({
                                'chain': current_chain,
                                'target': action,
                                'proto': proto,
                                'src': source,
                                'dst': dest,
                                'details': extra,
                                'blocked': is_blocked,
                            })
                        found_rules = True
                        break  # Got results from this binary
                except (FileNotFoundError, OSError):
                    continue
                except Exception as e:
                    logger.warning(f"iptables error with {cmd[0]}: {e}")
                    continue

        # Also check ufw if available
        ufw_rules = []
        try:
            result = _priv.run_read([_priv.ROOT, 'ufw', 'status', 'verbose'], timeout=5)
            if result.returncode != 0:
                result = subprocess.run(
                    ['ufw', 'status', 'verbose'],
                    capture_output=True, timeout=5, text=True
                )
            if result.returncode == 0:
                in_rules = False
                for line in result.stdout.split('\n'):
                    stripped = line.strip()
                    if stripped.startswith('Status:'):
                        if 'active' in stripped.lower():
                            fw_status = 'active'
                        elif 'inactive' in stripped.lower():
                            fw_status = fw_status or 'inactive'
                    if stripped.startswith('--'):
                        in_rules = True
                        continue
                    if in_rules and stripped:
                        ufw_rules.append(stripped)
        except (FileNotFoundError, OSError):
            pass

        # nft fallback — Debian 12/13 uses nftables, iptables may show nothing
        if fw_status != 'active' or not rules_list:
            try:
                for nft_cmd in [[_priv.ROOT, 'nft', 'list', 'ruleset'], ['nft', 'list', 'ruleset']]:
                    nft_r = _priv.run_read(nft_cmd, timeout=5)
                    if nft_r.returncode == 0 and nft_r.stdout.strip():
                        fw_status = 'active'
                        for line in nft_r.stdout.split('\n'):
                            s = line.strip()
                            # Skip empty, comments, chain declarations and table declarations
                            if not s or s.startswith('#'):
                                continue
                            # Skip chain/table structure lines — not actual rules
                            if s.startswith('table ') or s.startswith('chain ') or s == '{' or s == '}':
                                continue
                            # Skip lines that are only chain jump references (e.g. "jump ufw-reject-input")
                            if s.startswith('type ') or s.startswith('hook ') or s.startswith('policy '):
                                # These are chain policy lines — count as rules but not blocked
                                continue
                            # Only count real action lines with counter
                            if 'counter' not in s:
                                continue
                            # Skip jump rules - they redirect to other chains, not real actions
                            if ' jump ' in s:
                                continue
                            if any(kw in s for kw in ('accept', 'drop', 'reject', 'masquerade')):
                                action = ('DROP' if ' drop' in s else
                                          'REJECT' if ' reject' in s else
                                          'MASQUERADE' if 'masquerade' in s else 'ACCEPT')
                                # ct state invalid drop is a normal system rule, not a user block
                                is_system_rule = 'ct state invalid' in s
                                is_blocked = action in ('DROP', 'REJECT') and not is_system_rule
                                if is_blocked:
                                    blocked_count += 1
                                rules_list.append({
                                    'chain': 'nft',
                                    'action': action,
                                    'protocol': 'all',
                                    'source': '0.0.0.0/0',
                                    'destination': '0.0.0.0/0',
                                    'extra': s[:80],
                                    'blocked': is_blocked,
                                })
                        break
            except Exception:
                pass

        # Detect legacy ports opened by older toolkit versions (1194/OpenVPN, 51820/WireGuard)
        # These are no longer needed — Mysterium uses WireGuard over UDP 10000-60000 only.
        legacy_ports_found = []
        LEGACY_PORTS = [('1194', 'udp'), ('1194', 'tcp'), ('51820', 'udp')]
        try:
            # Check ufw first
            ufw_status_r = _priv.run_read([_priv.ROOT, 'ufw', 'status'], timeout=3)
            if ufw_status_r.returncode != 0:
                ufw_status_r = subprocess.run(['ufw', 'status'],
                                              capture_output=True, timeout=3, text=True)
            if ufw_status_r.returncode == 0 and 'active' in ufw_status_r.stdout.lower():
                for port, proto in LEGACY_PORTS:
                    if f'{port}/{proto}' in ufw_status_r.stdout or f'{port} ' in ufw_status_r.stdout:
                        legacy_ports_found.append({'port': port, 'proto': proto, 'fw': 'ufw'})
        except Exception:
            pass
        try:
            # Check iptables-legacy INPUT rules for explicit legacy port allows
            for ipt in ['iptables-legacy', 'iptables']:
                for pfx in [[_priv.ROOT], []]:
                    try:
                        r = _priv.run_read(pfx + [ipt, '-L', 'INPUT', '-n'], timeout=5)
                        if r.returncode == 0:
                            for port, proto in LEGACY_PORTS:
                                if f'dpt:{port}' in r.stdout and proto in r.stdout:
                                    entry = {'port': port, 'proto': proto, 'fw': ipt}
                                    if entry not in legacy_ports_found:
                                        legacy_ports_found.append(entry)
                            break
                    except Exception:
                        continue
                else:
                    continue
                break
        except Exception:
            pass

        # ── fail2ban status ───────────────────────────────────────────────
        fail2ban = {'installed': False, 'running': False, 'jails': []}
        try:
            import shutil
            if shutil.which('fail2ban-client'):
                fail2ban['installed'] = True
                # Check if running
                _ping_ok = False
                _f2b_pfx = []
                for _pfx in [[], [_priv.ROOT]]:
                    try:
                        r = _priv.run_read(_pfx + ['fail2ban-client', 'ping'], timeout=3)
                        if r.returncode == 0 and 'pong' in r.stdout.lower():
                            _ping_ok = True
                            _f2b_pfx = _pfx
                            break
                    except Exception:
                        continue
                if _ping_ok:
                    fail2ban['running'] = True
                    # Get list of jails
                    r2 = _priv.run_read(_f2b_pfx + ['fail2ban-client', 'status'], timeout=5)
                    jail_names = []
                    if r2.returncode == 0:
                        for line in r2.stdout.splitlines():
                            if 'Jail list:' in line:
                                names = line.split(':', 1)[1].strip()
                                jail_names = [j.strip() for j in names.split(',') if j.strip()]
                    # Get per-jail stats
                    for jail in jail_names:
                        try:
                            r3 = _priv.run_read(_f2b_pfx + ['fail2ban-client', 'status', jail], timeout=5)
                            if r3.returncode == 0:
                                active_bans, total_bans, banned_ips = 0, 0, []
                                for line in r3.stdout.splitlines():
                                    if 'Currently banned:' in line:
                                        try: active_bans = int(line.split(':', 1)[1].strip())
                                        except: pass
                                    elif 'Total banned:' in line:
                                        try: total_bans = int(line.split(':', 1)[1].strip())
                                        except: pass
                                    elif 'Banned IP list:' in line:
                                        ips = line.split(':', 1)[1].strip()
                                        banned_ips = [ip.strip() for ip in ips.split() if ip.strip()]
                                fail2ban['jails'].append({
                                    'name': jail,
                                    'active_bans': active_bans,
                                    'total_bans': total_bans,
                                    'banned_ips': banned_ips[:50],
                                })
                        except Exception:
                            fail2ban['jails'].append({'name': jail, 'active_bans': 0, 'total_bans': 0, 'banned_ips': []})
        except Exception:
            pass

        # ── Tailscale detection ───────────────────────────────────────────
        tailscale = {'installed': False, 'running': False, 'ip': None, 'peers': 0}
        try:
            import shutil as _shutil
            if _shutil.which('tailscale'):
                tailscale['installed'] = True
                # Check status via tailscale status --json
                _ts = subprocess.run(
                    ['tailscale', 'status', '--json'],
                    capture_output=True, timeout=5, text=True
                )
                if _ts.returncode == 0 and _ts.stdout.strip():
                    import json as _json
                    _ts_data = _json.loads(_ts.stdout)
                    _backend = _ts_data.get('BackendState', '')
                    tailscale['running'] = _backend == 'Running'
                    # Get own Tailscale IP
                    _self = _ts_data.get('Self', {})
                    _addrs = _self.get('TailscaleIPs', [])
                    if _addrs:
                        tailscale['ip'] = _addrs[0]
                    # Count peers (excluding self)
                    _peers = _ts_data.get('Peer', {})
                    tailscale['peers'] = len(_peers) if isinstance(_peers, dict) else 0
        except Exception:
            pass

        return {
            'status': fw_status,
            'fw_type': fw_type,
            'rules': len(rules_list),
            'blocked': blocked_count,
            'rule_details': rules_list[:100],
            'ufw_rules': ufw_rules[:50],
            'firewalld_rules': firewalld_rules[:100],
            'legacy_ports': legacy_ports_found,
            'fail2ban': fail2ban,
            'tailscale': tailscale,
        }

    @staticmethod
    def get_logs(limit=50):
        """Get toolkit logs from backend.log — only toolkit entries, no system noise."""
        logs = []
        try:
            log_file = Path('logs/backend.log')
            if not log_file.exists():
                return []

            # Read last N lines efficiently without loading entire file
            with open(log_file, 'rb') as f:
                # Seek to end and read backwards to find last `limit` lines
                f.seek(0, 2)
                file_size = f.tell()
                chunk_size = min(32768, file_size)
                buffer = b''
                pos = file_size
                lines = []

                while pos > 0 and len(lines) < limit + 1:
                    read_size = min(chunk_size, pos)
                    pos -= read_size
                    f.seek(pos)
                    chunk = f.read(read_size)
                    buffer = chunk + buffer
                    lines = buffer.split(b'\n')

            # Take last `limit` non-empty lines
            raw_lines = [l.decode('utf-8', errors='replace') for l in lines if l.strip()][-limit:]

            for line in reversed(raw_lines):
                # Parse standard Python logging format:
                # "2026-04-08 12:34:56,789 INFO module:line message"
                # or Flask/werkzeug: "192.168.1.1 - - [08/Apr/2026 12:34:56] ..."
                timestamp = ''
                message = line
                level = 'INFO'

                # Try: "YYYY-MM-DD HH:MM:SS,mmm LEVEL ..."
                import re as _re
                m = _re.match(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[,.]?\d*\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+(.*)', line)
                if m:
                    timestamp = m.group(1)
                    level = m.group(2)
                    message = m.group(3)
                else:
                    # Try werkzeug: "[08/Apr/2026 12:34:56] ..."
                    m2 = _re.match(r'.*\[(\d{2}/\w+/\d{4} \d{2}:\d{2}:\d{2})\]\s*(.*)', line)
                    if m2:
                        timestamp = m2.group(1)
                        message = m2.group(2)

                # Skip very verbose debug lines
                if level == 'DEBUG':
                    continue

                logs.append({
                    'timestamp': timestamp,
                    'message':   message,
                    'level':     level,
                })

            return logs
        except Exception as e:
            logger.warning(f"Error reading backend.log: {e}")
            return []

    # Per-interface traffic history for speed calculation
    _prev_iface_stats = {}   # {iface_name: {'rx': bytes, 'tx': bytes, 'time': timestamp}}
    _wg_handshake_ages = {}  # {iface_name: seconds since the latest handshake} (v1.4.75)

    _wg_hs_read = None   # (time, myst interfaces, output) of the last `wg show` read

    @staticmethod
    def _wg_recent_handshake_ifaces(max_age=180):
        """Return the set of WireGuard interfaces whose peer handshaked within
        max_age seconds — i.e. genuinely connected consumers — or None if
        `sudo wg show` is unavailable (no sudoers entry, wg not installed) so
        the caller can fall back to byte-based detection.

        WireGuard renegotiates a handshake roughly every 2 minutes while a peer
        is connected, so a recent handshake is the true 'tunnel is live' signal —
        more accurate than byte deltas, which miss connected-but-idle consumers
        and over-count interfaces kept warm only by keepalives.
        """
        try:
            # v1.4.89: read at most every WG_HANDSHAKE_READ_SECS, and at once when a
            # myst interface comes or goes. This ran every collection cycle (3 s):
            # each read is a sudo call, and sudo writes its session lines to the
            # journal — about 1,200 calls and 3,600 journal lines an hour, a load on
            # a Pi's SD card. Handshakes renew about every 2 minutes, so a 30-second
            # old reading changes nothing in what the dashboard shows.
            now = time.time()
            try:
                ifaces = tuple(sorted(n for n in psutil.net_io_counters(pernic=True)
                                      if n.startswith(MetricsCollector.VPN_IFACE_PREFIXES)))
            except Exception:
                ifaces = None
            cached = MetricsCollector._wg_hs_read
            if cached and ifaces == cached[1] and now - cached[0] < WG_HANDSHAKE_READ_SECS:
                out = cached[2]
            else:
                r = _priv.run_read([_priv.ROOT, 'wg', 'show', 'all', 'latest-handshakes'], timeout=5)
                out = r.stdout if r.returncode == 0 and r.stdout.strip() else None
                MetricsCollector._wg_hs_read = (now, ifaces, out)
            if not out:
                return None
            active = set()
            ages = {}
            for line in out.splitlines():
                parts = line.split('\t')
                if len(parts) < 3:
                    parts = line.split()
                if len(parts) < 3:
                    continue
                iface = parts[0]
                try:
                    ts = int(parts[-1])
                except (ValueError, TypeError):
                    continue
                if ts > 0:
                    # v1.4.75: keep the age per tunnel for the dashboard. "idle"
                    # alone read as a ghost to operators; a handshake seconds old
                    # shows the consumer is there and simply quiet.
                    age = max(0, int(now - ts))
                    ages[iface] = min(age, ages.get(iface, age))
                    if age <= max_age:
                        active.add(iface)
            MetricsCollector._wg_handshake_ages = ages
            return active
        except Exception:
            return None

    @staticmethod
    def get_live_connections():
        """Get REAL-TIME active connections from VPN interfaces + services.

        Each myst*/wg*/tun* network interface is one consumer tunnel (Mysterium
        creates a separate WireGuard interface per consumer). Liveness is taken
        from the WireGuard handshake recency via `sudo wg show` when available
        (the true connected-consumer signal), falling back to per-interface
        traffic from psutil when wg/sudo is not accessible.

        NOTE on in/out perspective for PROVIDER dashboard:
        - Consumer downloads content → data flows OUT of node → node tx_bytes
        - Consumer uploads/requests → data flows IN to node → node rx_bytes
        We label from the CONSUMER perspective (what they're doing through our node):
        - "download" = node tx_bytes (we send to consumer)
        - "upload"   = node rx_bytes (we receive from consumer)
        """
        live = []
        now = time.time()
        # True liveness signal: WireGuard handshake recency (falls back to None when
        # `sudo wg show` is unavailable, e.g. wg not in sudoers yet on older installs).
        MetricsCollector._wg_handshake_ages = {}
        hs_active = MetricsCollector._wg_recent_handshake_ifaces()
        hs_ages = MetricsCollector._wg_handshake_ages if hs_active is not None else {}

        try:
            per_nic = psutil.net_io_counters(pernic=True)
            vpn_ifaces = {name: counters for name, counters in per_nic.items()
                          if any(name.startswith(p) for p in MetricsCollector.VPN_IFACE_PREFIXES)}

            for iface_name, counters in sorted(vpn_ifaces.items()):
                rx = counters.bytes_recv    # From consumer (their uploads/requests)
                tx = counters.bytes_sent    # To consumer (their downloads/content)
                total = rx + tx

                # Calculate per-interface speed (delta since last sample)
                speed_down = 0.0  # Consumer download speed (our tx delta)
                speed_up = 0.0    # Consumer upload speed (our rx delta)
                prev = MetricsCollector._prev_iface_stats.get(iface_name)
                last_active = prev.get('last_active', 0) if prev else 0
                if prev:
                    elapsed = now - prev['time']
                    if elapsed > 0:
                        tx_delta = tx - prev['tx']
                        rx_delta = rx - prev['rx']
                        if tx_delta >= 0:
                            speed_down = (tx_delta / elapsed) / (1024 * 1024)  # MB/s
                        if rx_delta >= 0:
                            speed_up = (rx_delta / elapsed) / (1024 * 1024)
                        # Only count meaningful traffic as "recent activity" — WireGuard
                        # keepalives (~32 bytes/25s) on idle but still-connected peers would
                        # otherwise keep every tunnel "active" forever. 2 KB/interval is far
                        # above keepalive level but low enough to include slow real consumers.
                        if (tx_delta + rx_delta) > 2048:
                            last_active = now

                # Update history
                MetricsCollector._prev_iface_stats[iface_name] = {
                    'rx': rx, 'tx': tx, 'time': now, 'last_active': last_active
                }

                # F1: a tunnel counts as "active" only if it carried traffic in the last
                # 5 minutes — not merely if it ever had traffic since boot. Mysterium keeps
                # a pool of myst* interfaces that linger after a session closes, which made
                # "Tunnels (N)" wildly overcount vs the live consumer count.
                # Prefer WireGuard handshake recency (true connected-consumer signal).
                # Fall back to recent meaningful traffic when `wg show` is unavailable.
                if hs_active is not None:
                    is_active = iface_name in hs_active
                else:
                    is_active = bool(total > 0 and last_active and (now - last_active) <= 300)
                has_speed = (speed_down + speed_up) > 0.0001  # > 0.1 KB/s

                # Try to get interface uptime from /sys
                duration = '—'
                iface_age = 0.0
                try:
                    carrier_path = Path(f'/sys/class/net/{iface_name}/carrier')
                    if carrier_path.exists():
                        # Use file creation time as proxy for interface age
                        stat = Path(f'/sys/class/net/{iface_name}').stat()
                        iface_age = now - stat.st_ctime
                        h = int(iface_age // 3600)
                        m = int((iface_age % 3600) // 60)
                        duration = f"{h}h {m}m" if h > 0 else f"{m}m"
                except Exception:
                    pass

                # Idle tunnel (option B): a connected tunnel (recent handshake) that has
                # carried no meaningful traffic in the last 60 seconds. This reflects what
                # "idle" actually means for an operator — connected right now, but quiet at
                # this moment — and is consistent for every tunnel regardless of history:
                # a consumer that moved GB earlier but is quiet now becomes idle, and a
                # low-traffic tunnel that bursts stops being idle during the burst. Using a
                # 60s window (via last_active, which only advances on >2 KB/interval real
                # traffic, never on keepalives) avoids per-refresh flicker. The old
                # lifetime-average test is gone — it wrongly kept high-volume tunnels from
                # ever going idle and pinned low-volume ones as permanently idle.
                idle_quiet = (last_active == 0) or ((now - last_active) > 60)
                is_idle = bool(is_active and iface_age > 900 and idle_quiet and not has_speed)

                live.append({
                    'interface': iface_name,
                    'is_active': is_active,
                    'has_speed': has_speed,
                    'is_idle': is_idle,
                    # Consumer perspective: download = our tx, upload = our rx
                    'download_mb': round(tx / (1024 * 1024), 2),
                    'upload_mb': round(rx / (1024 * 1024), 2),
                    'total_mb': round(total / (1024 * 1024), 2),
                    'speed_down': round(speed_down, 4),  # Consumer download MB/s
                    'speed_up': round(speed_up, 4),       # Consumer upload MB/s
                    'speed_total': round(speed_down + speed_up, 4),
                    'duration': duration,
                    # Seconds since the peer's latest WireGuard handshake, None when
                    # unknown (no wg access) or never (v1.4.75).
                    'handshake_age_s': hs_ages.get(iface_name),
                    # Raw bytes for advanced use
                    'rx_bytes': rx,
                    'tx_bytes': tx,
                })

            # v1.4.75: count today's VPN bytes per interface, every fast cycle.
            _today = local_today()
            VpnDayCounter.observe(
                {n: (c.bytes_recv, c.bytes_sent) for n, c in vpn_ifaces.items()},
                _today, seed=lambda: TrafficDB.get_vpn_bytes(_today))
        except Exception as e:
            logger.warning(f"Error reading VPN interfaces: {e}")

        # Clean stale interfaces from speed history
        current_ifaces = {c['interface'] for c in live}
        stale = [k for k in MetricsCollector._prev_iface_stats if k not in current_ifaces]
        for k in stale:
            del MetricsCollector._prev_iface_stats[k]

        # Service connection count — use tunnel count as ground truth
        # (TequilAPI connection_count is often 0 even with active tunnels)
        api_svc_connections = 0
        for svc in TequilaCache.get_all_services():
            api_svc_connections += int(svc.get('connection_count',
                                           svc.get('connections_count', 0)))

        # Sort: active with speed first, then by total traffic desc
        live.sort(key=lambda p: (not p['has_speed'], not p['is_active'], -p['total_mb']))
        active_count = sum(1 for p in live if p['is_active'])
        with_speed = sum(1 for p in live if p['has_speed'])
        MetricsCollector._live_tunnels = {'active': active_count, 'at': time.time()}

        return {
            'peers': live,
            'active': active_count,
            'transferring': with_speed,
            'total': len(live),
            'handshake': hs_active is not None,
            'svc_connections': max(api_svc_connections, active_count),
        }

    @staticmethod
    def collect_all():
        """Collect metrics using tiered caching to minimize TequilAPI load.

        FAST  (every cycle ~10s): performance, live_connections, resources — psutil only, 0 HTTP calls
        MEDIUM (every 60s): bandwidth, services, sessions, clients — 3 HTTP calls via TequilaCache
        SLOW  (every 5min): earnings, node_status — 3 HTTP calls (identity/healthcheck)

        Old system: 17 HTTP requests every 5 seconds = 204/min = 12,240/hour
        New system: ~4 HTTP requests every 60 seconds = 4/min = 240/hour (98% reduction)
        """
        global last_update_time, _tier_medium_cache, _tier_medium_last
        global _tier_slow_cache, _tier_slow_last
        now = time.time()
        last_update_time = now

        # ---- FAST TIER (every cycle) — psutil only ----
        fast = {
            'performance': MetricsCollector.get_performance(),
            'live_connections': MetricsCollector.get_live_connections(),
            'resources': MetricsCollector.get_resources(),
        }

        # Store fast tier snapshot so get_resources() DB write can read
        # performance and live_connections from the same cycle.
        global _last_fast_data
        _last_fast_data = fast

        # ---- MEDIUM TIER (every 60s) — TequilaCache refresh ----
        if now - _tier_medium_last >= TIER_MEDIUM_INTERVAL or not _tier_medium_cache:
            try:
                # Auto-register any new myst* interfaces with vnstat
                MetricsCollector._ensure_vnstat_interfaces()

                headers = MetricsCollector.get_tequilapi_headers()
                TequilaCache.refresh(headers)  # 2 HTTP calls per node: /services, /sessions
                _sessions_now = MetricsCollector.get_sessions()
                _tier_medium_cache = {
                    'bandwidth': MetricsCollector.get_bandwidth(),
                    'services': MetricsCollector.get_services(),
                    'sessions': _sessions_now,
                    'clients': MetricsCollector.get_clients(_sessions_now),
                    'firewall': MetricsCollector._get_firewall_cached(),
                }
                _tier_medium_last = now
                logger.debug("Medium tier refreshed (TequilaCache)")

                # Detect a settle (auto OR manual) promptly: read the node's own
                # unsettled earnings on the medium tier and compare to the last value.
                # Unsettled only ever DROPS on a settle (otherwise it climbs with
                # accrual), so a meaningful drop means a settle happened → force the
                # slow tier to re-poll identity earnings on the next loop instead of
                # waiting up to the full slow-tier interval (10 min). One cheap identity
                # read per minute; fires the refresh only on a real drop.
                global _last_medium_unsettled
                try:
                    _e = MetricsCollector._get_identity_earnings(headers)
                    _cur_unsettled = float(_e.get('unsettled', 0) or 0)
                    if (_e.get('reachable')
                            and _last_medium_unsettled is not None
                            and _cur_unsettled < _last_medium_unsettled - 0.5):
                        _tier_slow_last = 0
                        _polygonscan_cache['timestamp'] = 0
                        logger.info(f"Settle detected (unsettled {_last_medium_unsettled:.2f} "
                                    f"→ {_cur_unsettled:.2f} MYST) — forcing earnings refresh")
                    if _e.get('reachable'):
                        _last_medium_unsettled = _cur_unsettled
                except Exception as _se:
                    logger.warning(f"settle-detect skipped: {_se}")
            except Exception as e:
                logger.warning(f"Medium tier error: {e}")

        # ---- LIVENESS (every 30s) — one /healthcheck, forces the slow tier on a change ----
        global _live_check_last, _live_last_ok
        if now - _live_check_last >= LIVE_CHECK_INTERVAL:
            _live_check_last = now
            _alive = MetricsCollector.node_alive()
            if _live_last_ok is not None and _alive != _live_last_ok:
                logger.info(f"Node {'came back' if _alive else 'stopped answering'} — refreshing node status now")
                _tier_slow_last = 0
                _tier_medium_last = 0
            _live_last_ok = _alive

        # ---- SLOW TIER (every 5min) — blockchain/identity ----
        if now - _tier_slow_last >= TIER_SLOW_INTERVAL or not _tier_slow_cache:
            try:
                node_status_data = MetricsCollector.get_node_status()
                earnings_data    = MetricsCollector.get_earnings()

                # Record online ping for uptime tracking if node is reachable
                identity = node_status_data.get('identity', '') or earnings_data.get('wallet_address', '')
                global _local_node_id
                if identity:
                    _local_node_id = identity
                    # v1.4.5: one-shot per process. Snapshots written before the
                    # identity was known carry an empty node_id, and get_history()
                    # no longer matches those (it used to fold them into every
                    # node's chart). Claim them once so the existing history stays
                    # visible; the method refuses if the table is mixed.
                    global _sysmetrics_backfilled
                    if not _sysmetrics_backfilled and SystemMetricsDB:
                        _sysmetrics_backfilled = True
                        try:
                            SystemMetricsDB.backfill_node_id(identity)
                        except Exception as _bf_e:
                            logger.warning(f"SystemMetricsDB backfill skipped: {_bf_e}")
                if node_status_data.get('status') == 'online':
                    MetricsCollector.record_uptime_ping(identity=identity)

                # Fetch quality from Discovery API (external, public — no auth)
                # Use identity from node status (most reliable) or fall back to earnings wallet
                wallet = identity or earnings_data.get('wallet_address', '')
                global _discovery_cache, _discovery_last, _discovery_wallet
                # Reset cache if wallet changed (node identity changed)
                if wallet and wallet != _discovery_wallet:
                    _discovery_cache = {}
                    _discovery_last = 0
                    _discovery_wallet = wallet
                if now - _discovery_last >= TIER_DISCOVERY_INTERVAL or not _discovery_cache:
                    quality_data  = MetricsCollector.get_node_quality(wallet)
                    uptime_stats  = MetricsCollector.compute_uptime_stats()
                    quality_data['uptime_24h_local'] = uptime_stats['uptime_24h']
                    quality_data['uptime_30d_local'] = uptime_stats['uptime_30d']
                    quality_data['tracking_since']   = uptime_stats['tracking_since']
                    quality_data['tracking_days']    = uptime_stats['tracking_days']
                    _discovery_cache = quality_data
                    _discovery_last  = now

                    if QualityDB and quality_data.get('available'):
                        try:
                            nat_type = node_status_data.get('nat_type', '') if node_status_data else ''
                            # record() swallows its own exceptions and returns
                            # False, so the return value is the only signal here.
                            if QualityDB.record(quality_data, node_id=identity,
                                                wallet_address=wallet, nat_type=nat_type):
                                record_db_success('QualityDB')
                            else:
                                record_db_failure('QualityDB', 'write returned False')
                        except Exception as e:
                            record_db_failure('QualityDB', e)

                    # Periodic country backfill — use ALL sessions in SessionStore, not just page 1
                    # This catches countries from sessions that were on later pages
                    try:
                        all_known = TequilaCache.get_all_sessions() if hasattr(TequilaCache, 'get_all_sessions') else []
                        # Also include from SessionStore directly
                        for node_url in NODE_API_URLS:
                            store_sessions = list(SessionStore._sessions.values()) if hasattr(SessionStore, '_sessions') else []
                            all_with_country = [s for s in store_sessions if s.get('consumer_country') and s.get('id')]
                            if all_with_country:
                                updated = SessionDB.backfill_countries(all_with_country)
                                if updated:
                                    logger.info(f"Slow tier country backfill: {updated} rows updated")
                    except Exception as _bf_e:
                        logger.debug(f"Periodic country backfill: {_bf_e}")

                # Build earnings chart data for CLI (lightweight — just reads from cache)
                try:
                    EarningsDeltaTracker._load()
                    snaps = EarningsDeltaTracker._snapshots
                    from datetime import date as _date
                    today_str = local_today()
                    cutoff_90 = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
                    daily_map_cli = {}
                    for s in snaps:
                        if s.get('time', '') < cutoff_90:
                            continue
                        # Use TOOLKIT_TZ for date bucketing (same as /earnings/chart endpoint)
                        try:
                            _t = datetime.fromisoformat(str(s['time']).replace('Z', '+00:00'))
                            if _t.tzinfo is None:
                                _t = _t.replace(tzinfo=timezone.utc)
                            day = _t.astimezone(TOOLKIT_TZ).strftime('%Y-%m-%d')
                        except Exception:
                            day = s.get('time', '')[:10]
                        lt  = float(s.get('lifetime', 0) or 0)
                        if day not in daily_map_cli:
                            daily_map_cli[day] = {'first': lt, 'last': lt, 'date': day}
                        else:
                            daily_map_cli[day]['last'] = lt
                    dlist = sorted(daily_map_cli.values(), key=lambda x: x['date'])
                    daily_cli = []
                    MAX_J = 20.0
                    for i, d in enumerate(dlist):
                        earned = 0.0
                        if i > 0:
                            prev = dlist[i-1]['last']
                            delta = d['last'] - prev
                            if 0 < delta <= MAX_J:
                                earned = round(delta, 4)
                        daily_cli.append({'date': d['date'], 'earned': earned})
                    SessionEarnings.add_to_days(daily_cli, snaps)
                    earnings_chart_data = {'daily': daily_cli[-30:]}
                except Exception:
                    earnings_chart_data = {'daily': []}

                # ── TrafficDB: import vnstat history + record today's snapshot ──
                try:
                    raw_vnstat = MetricsCollector._get_vnstat_traffic()
                    if raw_vnstat:
                        # One-time import of all historical vnstat month data
                        global _traffic_history_imported
                        if not _traffic_history_imported:
                            vnstat_raw_json = None
                            try:
                                import subprocess as _sp
                                r = _sp.run(['vnstat', '--json'], capture_output=True, timeout=5, text=True)
                                if r.returncode == 0:
                                    vnstat_raw_json = json.loads(r.stdout)
                            except Exception:
                                pass
                            if vnstat_raw_json:
                                TrafficDB.import_vnstat_history(vnstat_raw_json)
                            _traffic_history_imported = True

                        # Record today's VPN + NIC snapshot (MB)
                        MB = 1024 * 1024
                        today_str = local_today()

                        vpn_rx_bytes = raw_vnstat.get('vpn_today_rx', 0)
                        vpn_tx_bytes = raw_vnstat.get('vpn_today_tx', 0)

                        # Fallback: if vnstat doesn't track myst* interfaces, use
                        # what the fast tier counted per interface (v1.4.75 —
                        # see VpnDayCounter for why a baseline was not enough).
                        _psutil_vpn_source = False
                        if vpn_rx_bytes == 0 and vpn_tx_bytes == 0:
                            _counted = VpnDayCounter.totals(today_str)
                            if _counted is not None:
                                vpn_rx_bytes, vpn_tx_bytes = _counted
                                _psutil_vpn_source = True

                        TrafficDB.upsert_day(
                            today_str,
                            vpn_rx_mb = vpn_rx_bytes / MB,
                            vpn_tx_mb = vpn_tx_bytes / MB,
                            nic_rx_mb = raw_vnstat.get('today_rx', 0) / MB,
                            nic_tx_mb = raw_vnstat.get('today_tx', 0) / MB,
                            source    = 'vnstat_daily',
                        )
                        if _psutil_vpn_source:
                            logger.debug(f"TrafficDB: VPN bytes from psutil baseline (vnstat has no myst* data)")
                except Exception as _tdb_e:
                    logger.warning(f"TrafficDB snapshot error: {_tdb_e}")

                _tier_slow_cache = {
                    'nodeStatus':     node_status_data,
                    'earnings':       earnings_data,
                    'systemHealth':   MetricsCollector._get_health_cached(),
                    'runtimeEnv':     RUNTIME_ENV,
                    'nodeQuality':    _discovery_cache,
                    'earnings_chart': earnings_chart_data,
                }
                _tier_slow_last = now

                # G1: keep the permanent daily rollup current (last 3 days) BEFORE pruning,
                # so lifetime totals are captured and survive any later session prune.
                try:
                    RollupDB.refresh_recent(days=3)
                except Exception as _roll_e:
                    logger.warning(f"RollupDB refresh skipped: {_roll_e}")

                # Daily retention prune — runs once per calendar day
                # Keeps databases within configured retention windows silently
                try:
                    _prune_old_data()
                except Exception as _prune_e:
                    logger.warning(f"Retention prune skipped: {_prune_e}")

                # Daily data-integrity log — runs once per calendar day, independent
                # of prune/retention. Append-only evidence of session/consumer counts.
                try:
                    _write_daily_integrity_log()
                except Exception as _log_e:
                    logger.warning(f"Integrity log skipped: {_log_e}")

                # Conntrack scales with the tunnel count. v1.4.93: the CPU governor
                # is no longer adjusted here: its opt-in setting went with the CPU
                # governor subsystem.
                try:
                    if system_health:
                        _active = fast.get('live_connections', {}).get('active', 0) or 0
                        _tunnels = fast.get('live_connections', {}).get('peers', [])
                        _tunnel_count = len(_tunnels) if isinstance(_tunnels, list) else int(_active)
                        system_health.ConntrackHealth.fix(tunnel_count=int(_tunnel_count))
                except Exception as _ct_e:
                    logger.debug(f'Conntrack adjust error: {_ct_e}')

                logger.debug("Slow tier refreshed (earnings/health/quality)")
            except Exception as e:
                logger.warning(f"Slow tier error: {e}")

        # Merge all tiers
        result = {'timestamp': datetime.now().isoformat()}
        result.update(fast)
        result.update(_tier_medium_cache)
        result.update(_tier_slow_cache)
        # v1.4.47: nodeStatus comes from the slow tier (every ten minutes), so its
        # uptime was a string up to ten minutes old — the fleet showed "Uptime 2m"
        # for a node up seven. The node's start time is kept fresh by
        # _node_process_start_iso() (healthcheck, 30 s cache), so the uptime is
        # recomputed from it on every cycle. Only from a live healthcheck answer:
        # a cached or fallback start time is not good enough to overwrite with.
        try:
            _ns = result.get('nodeStatus')
            _st = _node_start_state.get('start')
            if (isinstance(_ns, dict) and _ns.get('status') == 'online' and _st is not None
                    and str(_node_start_state.get('source', '')) in ('healthcheck_pid', 'healthcheck_uptime')):
                _up = max(0, int((datetime.now(timezone.utc) - _st).total_seconds()))
                result['nodeStatus'] = {**_ns, 'uptime': f'{_up // 3600}h{(_up % 3600) // 60}m{_up % 60}s'}
        except Exception as _up_e:
            logger.debug(f'Uptime refresh skipped: {_up_e}')
        # v1.4.61: the same for the Service health check. The scan runs with the
        # slow tier, so its "Uptime" read 0h20m for a node up 43 minutes. The scan
        # now stores the process start time with the check; the text is redone
        # here from it. Status is left to the next scan.
        try:
            result['systemHealth'] = _refresh_health_uptime(result.get('systemHealth'))
        except Exception as _hu_e:
            logger.debug(f'Health uptime refresh skipped: {_hu_e}')
        # Ensure nodeQuality always present with safe defaults
        if 'nodeQuality' not in result:
            result['nodeQuality'] = {
                'available': False, 'quality_score': None, 'latency_ms': None,
                'bandwidth_mbps': None, 'uptime_24h_net': None,
                'uptime_24h_local': None, 'uptime_30d_local': None,
                'tracking_since': None, 'tracking_days': 0,
                'monitoring_failed': None,
                'packet_loss_net': None,
                'services': [], 'error': 'Not yet fetched',
            }
        # v1.4.47: the poll carries recent sessions, not the node's whole history.
        # sessions.items held every session the node still reports — on one Pi
        # 13.9 MB of JSON in a 14 MB payload, sent on every dashboard poll,
        # rendered row by row in History, and deep-copied every three seconds into
        # a 200-deep history under the lock every request waits on: 2.0 GB of
        # memory and a login page that hung until the service was restarted.
        # Active and just-closed sessions are always kept; of the rest the newest
        # SESSION_ITEMS_IN_POLL. Everything older is in the archive below History,
        # which pages through SessionDB and shows what is not in this list.
        try:
            _ss = result.get('sessions')
            _items = _ss.get('items') if isinstance(_ss, dict) else None
            if isinstance(_items, list) and len(_items) > SESSION_ITEMS_IN_POLL:
                _keep = [x for x in _items if x.get('is_active') or x.get('recently_closed')]
                _rest = [x for x in _items if not (x.get('is_active') or x.get('recently_closed'))]
                _rest.sort(key=lambda x: str(x.get('started') or x.get('created_at') or ''), reverse=True)
                _keep += _rest[:SESSION_ITEMS_IN_POLL]
                result['sessions'] = {**_ss, 'items': _keep, 'items_in_store': len(_items),
                                      'items_truncated': len(_items) - len(_keep)}
        except Exception as _cap_e:
            logger.warning(f'Session list cap skipped: {_cap_e}')
        result['logs'] = MetricsCollector._get_logs_cached()
        result['nodeConnected'] = node_status['connected']
        return result

    # Health scan cache — runs every 5 minutes, not every collection cycle
    _health_cache = {'overall': 'unknown', 'subsystems': []}
    _health_last_scan = 0
    HEALTH_SCAN_INTERVAL = 300  # 5 minutes

    @staticmethod
    def _get_health_cached():
        now = time.time()
        if system_health and (now - MetricsCollector._health_last_scan > MetricsCollector.HEALTH_SCAN_INTERVAL):
            try:
                MetricsCollector._health_cache = _with_node_config_health(system_health.scan_all())
                MetricsCollector._health_last_scan = now
            except Exception as e:
                logger.warning(f"Health scan error: {e}")
        return MetricsCollector._health_cache

    # Cached firewall — iptables/nft every 5 min, not every 5 seconds
    _firewall_cache = None
    _firewall_last_scan = 0
    FIREWALL_SCAN_INTERVAL = 60  # 1 minute — moved to medium tier

    @staticmethod
    def _get_firewall_cached():
        now = time.time()
        if (MetricsCollector._firewall_cache is None or
                now - MetricsCollector._firewall_last_scan >= MetricsCollector.FIREWALL_SCAN_INTERVAL):
            MetricsCollector._firewall_cache = MetricsCollector.get_firewall()
            MetricsCollector._firewall_last_scan = now
        return MetricsCollector._firewall_cache

    # Payment errors — journalctl, hourly. v1.4.42.
    #
    # The node tears a session down when hermes answers with a cause it does not
    # recognise: hermes_caller.go reports it as "could not unmarshal error body:
    # received unknown error:" even though the JSON parsed fine and only the
    # `cause` was unknown, invoice_tracker.go retries ten times a second, and
    # session_manager.go then kills the session. Measured over 24h on three
    # nodes: 9.9% of promise requests on the busiest one, 17 sessions lost; 0%
    # on the quietest. Nothing surfaced any of it — the operator saw a quiet
    # earnings day and went looking for a broken toolkit.
    #
    # Read-only and bounded: --since 24h, --grep so journalctl filters instead of
    # Python (a full read of a busy node's journal was 209 MB and 14s), a line
    # cap, and a cache. Falls back to a bounded plain read where journalctl was
    # compiled without pattern matching.
    #
    # v1.4.71: the cache is five minutes, not an hour. With the hourly cache and a
    # dashboard that fetched the card once per page load, the "last 24h" figures
    # could be hours old without saying so; the answer now carries counted_at.
    _payment_errors_cache = None
    _payment_errors_last_scan = 0
    PAYMENT_ERRORS_INTERVAL = 300
    # v1.4.75: the node colours its log fields, also in the journal. With the
    # codes left in, error="..." did not match (there are codes between 'error='
    # and the quote) and the raw rest of the line reached the dashboard.
    _ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')

    # v1.4.71: why a "Payment engine error" line ended the session, in the order
    # the checks run. The first two are the node refusing a consumer that did not
    # pay; they never involve Hermes. 'first invoice' used to fall under "other".
    @staticmethod
    def _payment_error_kind(line):
        _l = line.lower()
        if 'did not get paid' in _l:           # consumer stopped paying a critical invoice
            return 'unpaid'
        if 'first invoice' in _l:              # no answer to the first invoice
            return 'first_invoice'
        if 'hermes' in _l or 'promise' in _l:  # Hermes refused or failed the promise
            return 'hermes'
        return 'other'

    @staticmethod
    def _payment_error_cause(line):
        """The node's error text from 'error="…"', unescaped and shortened."""
        m = re.search(r'error="((?:[^"\\]|\\.)*)"', line)
        cause = m.group(1).replace('\\"', '"') if m else line.split('Payment engine error', 1)[-1]
        return cause.strip()[:120]

    @staticmethod
    def get_payment_errors():
        # v1.4.61: the teardowns are split by cause. Every "Payment engine error"
        # used to be presented as a Hermes problem ("N sessions ended early, after
        # M hermes replies…"), also when M was 0 and the node had simply cut off
        # a consumer that stopped paying — which it does to protect the operator,
        # and which every public node sees.
        result = {'available': False, 'window_hours': 24, 'unknown_cause': 0,
                  'sessions_lost': 0, 'ended_unpaid': 0, 'ended_first_invoice': 0,
                  'ended_hermes': 0, 'ended_other': 0, 'other_causes': [],
                  'unknown_empty': 0, 'unknown_timeout': 0, 'unknown_other': 0,
                  'counted_at': int(time.time()), 'note': ''}
        try:
            import subprocess
            base = ['journalctl', '-u', 'mysterium-node', '--since', '24 hours ago',
                    '--no-pager', '-o', 'cat']
            pattern = 'unknown hermes error encountered|Payment engine error'
            rc_out = subprocess.run(base + ['--grep', pattern],
                                    capture_output=True, text=True, timeout=20)
            out = rc_out.stdout or ''
            if rc_out.returncode != 0 and 'pattern matching' in (rc_out.stderr or ''):
                # Older journalctl: read bounded and filter here.
                rc_out = subprocess.run(base + ['-n', '200000'],
                                        capture_output=True, text=True, timeout=20)
                out = rc_out.stdout or ''
            if rc_out.returncode != 0 and not out:
                result['note'] = (rc_out.stderr or 'journal not readable').strip()[:120]
                return result
            out = MetricsCollector._ANSI_RE.sub('', out)
            result['available'] = True
            result['unknown_cause'] = out.count('unknown hermes error encountered')
            result['sessions_lost'] = out.count('Payment engine error')
            # v1.4.76: what the "unknown hermes error" retries were. The node logs
            # every Hermes answer it has no case for under that one line: an empty
            # error body from Hermes, but also a request that timed out. Counted on
            # 10 Nov 2026 on one node: 20 empty, 1 timeout, all in one hour.
            for _line in out.splitlines():
                if 'unknown hermes error encountered' in _line:
                    _l = _line.lower()
                    if 'could not unmarshal error body' in _l:
                        result['unknown_empty'] += 1
                    elif 'timeout' in _l or 'deadline exceeded' in _l:
                        result['unknown_timeout'] += 1
                    else:
                        result['unknown_other'] += 1
                    continue
                if 'Payment engine error' not in _line:
                    continue
                _kind = MetricsCollector._payment_error_kind(_line)
                result['ended_' + _kind] += 1
                if _kind == 'other':
                    _cause = MetricsCollector._payment_error_cause(_line)
                    if _cause and _cause not in result['other_causes'] and len(result['other_causes']) < 5:
                        result['other_causes'].append(_cause)
        except Exception as e:
            result['note'] = str(e)[:120]
        return result

    @staticmethod
    def get_payment_errors_cached():
        now = time.time()
        if (MetricsCollector._payment_errors_cache is None or
                now - MetricsCollector._payment_errors_last_scan >= MetricsCollector.PAYMENT_ERRORS_INTERVAL):
            MetricsCollector._payment_errors_cache = MetricsCollector.get_payment_errors()
            MetricsCollector._payment_errors_last_scan = now
        return MetricsCollector._payment_errors_cache

    # Cached logs — journalctl every 60s
    _logs_cache = []
    _logs_last_scan = 0
    LOGS_SCAN_INTERVAL = 60

    @staticmethod
    def _get_logs_cached():
        now = time.time()
        if (not MetricsCollector._logs_cache or
                now - MetricsCollector._logs_last_scan >= MetricsCollector.LOGS_SCAN_INTERVAL):
            MetricsCollector._logs_cache = MetricsCollector.get_logs()
            MetricsCollector._logs_last_scan = now
        return MetricsCollector._logs_cache


# ============ BACKGROUND COLLECTION ============

# Per-node metrics for multi-node mode
_per_node_metrics = {}  # {node_id: {timestamp, status, earnings, sessions, ...}}
_per_node_lock = Lock()
# v1.4.67: when each node's page was last polled by a browser (time.time()).
# A node polled within FLEET_DETAIL_WINDOW gets the full light poll with its
# session lists; every other node gets the summary poll.
_fleet_node_viewed = {}
_fleet_detail_inflight = set()   # node ids with a page-triggered full poll running


def _fleet_detail_wanted(node_id):
    """True while someone has this node's session lists open (v1.4.68: the
    sessions panel, not just the page)."""
    return time.time() - _fleet_node_viewed.get(node_id, 0) < FLEET_DETAIL_WINDOW


def _session_lists_wanted():
    """v1.4.68: False when the caller sent ?lists=0.

    The dashboard sends it while its Tunnels & Sessions panel is closed: the three
    session lists were 80-85% of every /metrics and /fleet/node answer and nothing
    outside that panel reads them. Default is True, so the CLI (which reads
    observed_active) and any older dashboard get the full answer as before."""
    return request.args.get('lists', '1').strip().lower() not in ('0', 'false', 'no')


def _without_session_lists(payload):
    """A shallow copy of a /metrics or fleet node payload without the three session
    lists, marked sessions.lists_omitted so the dashboard can tell 'not sent' from
    'empty'. Nothing is deep-copied here; the caller copies the result."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    ss = out.get('sessions')
    if isinstance(ss, dict):
        out['sessions'] = {k: v for k, v in ss.items() if k not in SESSION_LISTS_NOT_IN_SUMMARY}
        out['sessions']['lists_omitted'] = True
    return out


_fleet_aggregate = {}  # Aggregated view across all nodes
_fleet_lock = Lock()


def _is_local_toolkit_url(url):
    """True only when url is this toolkit: a loopback host on this toolkit's own port.

    Until v1.4.58 any localhost / 127.0.0.1 URL counted, whatever its port (the
    port check after the first loop was never reached). A node reached through
    an SSH tunnel or a second toolkit on this machine (localhost:5001) was then
    read from this toolkit's own metrics and showed the master's data under its
    name. A URL without a port means 80 or 443, not this toolkit."""
    if not url:
        return False
    try:
        p = urlparse(str(url).strip())
        if (p.hostname or '').lower() not in ('localhost', '127.0.0.1', '::1', '0.0.0.0'):
            return False
        port = p.port or (443 if p.scheme == 'https' else 80)
        return port == int(PORT)
    except (ValueError, TypeError):
        return False


# Heavy fleet-peer data (earnings_history, traffic_history, db_stats, logs) is slow-
# changing — at most once per real day (earnings_snapshots only gains a new row roughly
# every 10 min; the archive/traffic/log tail don't need more than daily freshness for a
# fleet overview). Cached here per node and refreshed once per calendar day, instead of
# being re-fetched in full on every ~poll of a remote node (v1.3.7 and earlier: every
# ~3 seconds, unbounded payload growth as earnings_snapshots accumulates over the node's
# lifetime — measured as tens of MB/min per node, worse over time).
_node_heavy_cache = {}       # {node_id: {'date': 'YYYY-MM-DD', 'earnings_history', 'traffic_history', 'db_stats', 'logs', 'uptime_stats'}}
_node_heavy_cache_lock = Lock()

_NODE_HEAVY_DEFAULTS = {'date': '', 'earnings_history': [], 'traffic_history': {}, 'db_stats': {}, 'logs': [], 'uptime_stats': {}}


_tls_warned = set()
# ── Live sessions from the node's own memory (v1.4.55) ───────────────────────
# TequilAPI /sessions is the node's stored list: a row is written when a session
# starts and when it closes cleanly, so a consumer that vanishes leaves a row on
# "New" for good — indistinguishable there from a live multi-day session. The
# node's in-memory list (core/state/state.go) drops a session the moment it ends,
# however it ends, and is served as /events/state (SSE). One listener per local
# node keeps it here. The node publishes on change only, with no keepalive, so the
# read times out after a quiet spell and reconnects (a new connection always gets
# the full state first); a quiet list stays valid, a failing connection does not.
LIVE_SESSIONS_READ_TIMEOUT = 300
LIVE_SESSIONS_MAX_AGE = 600
_LIVE_SESSIONS = {}          # node url -> {'connected', 'ready', 'by_id', 'at', 'error'}
_live_sessions_lock = Lock()


def _parse_sse_line(line):
    """`data: {...}` -> dict; comments, other fields and bad JSON -> None."""
    if not isinstance(line, str) or not line.startswith('data:'):
        return None
    try:
        evt = json.loads(line[5:].strip())
    except ValueError:
        return None
    return evt if isinstance(evt, dict) else None


def _apply_state_event(node_url, evt):
    """Take the session list from a state-change event. An event without a
    sessions list changes nothing — it is not a statement that none are live."""
    if evt.get('type') != 'state-change':
        return
    sessions = (evt.get('payload') or {}).get('sessions')
    if not isinstance(sessions, list):
        return
    by_id = {s['id']: s for s in sessions if isinstance(s, dict) and s.get('id')}
    with _live_sessions_lock:
        st = _LIVE_SESSIONS.setdefault(node_url, {})
        st.update(ready=True, by_id=by_id, at=time.time())


def _live_sessions_view(node_urls):
    """{session id: live session} across these nodes, or None when the live list
    cannot be trusted for every one of them (never received, or the connection
    has failed and the last list is older than LIVE_SESSIONS_MAX_AGE)."""
    out = {}
    now = time.time()
    with _live_sessions_lock:
        for url in node_urls:
            st = _LIVE_SESSIONS.get(url)
            if not st or not st.get('ready'):
                return None
            if not st.get('connected') and now - st.get('at', 0) > LIVE_SESSIONS_MAX_AGE:
                return None
            out.update(st.get('by_id') or {})
    return out


def _live_consumer_sessions():
    """{session id: live provider session} for the consumer lists (v1.4.69), {} when
    the live list is unavailable. Internal service types are left out, as everywhere
    else in the consumer figures."""
    live = _live_sessions_view(NODE_API_URLS) or {}
    return {sid: s for sid, s in live.items()
            if (s.get('direction') or 'Provided') == 'Provided'
            and (s.get('service_type') or '').lower() not in MetricsCollector.INTERNAL_SERVICE_TYPES}


# v1.4.69: how often the live tokens are written into the session archive.
LIVE_TOKENS_STORE_SECS = 60
_live_tokens_stored_at = {'t': 0.0}


def _store_live_totals(now=None):
    """Write live tokens and bytes into the archive at most every
    LIVE_TOKENS_STORE_SECS (see SessionDB.raise_live_totals). Called from the
    metrics loop, so a quiet node is covered too."""
    now = time.time() if now is None else now
    if now - _live_tokens_stored_at['t'] < LIVE_TOKENS_STORE_SECS:
        return None
    _live_tokens_stored_at['t'] = now
    live = _live_consumer_sessions()
    if not live:
        return 0
    return SessionDB.raise_live_totals(list(live.values()))


def _live_session_listener(node_url):
    """Keep _LIVE_SESSIONS[node_url] current from the node's /events/state."""
    backoff = 5
    last_err = None
    while True:
        quiet = False
        try:
            with requests.get(f'{node_url}/events/state', auth=(NODE_USERNAME, NODE_PASSWORD),
                              stream=True, timeout=(10, LIVE_SESSIONS_READ_TIMEOUT)) as r:
                if r.status_code != 200:
                    raise RuntimeError(f'/events/state answered HTTP {r.status_code}')
                with _live_sessions_lock:
                    _LIVE_SESSIONS.setdefault(node_url, {}).update(connected=True, error='')
                if last_err:
                    logger.info(f'Live session list from {node_url} restored')
                last_err = None
                backoff = 5
                # chunk_size=None: hand over each chunk as it arrives. The default
                # (512 bytes) holds a short event in the buffer until more data
                # comes — and the node only sends on change. The node (Go) sends
                # SSE with chunked transfer encoding, one event per flush.
                for raw in r.iter_lines(chunk_size=None, decode_unicode=True):
                    evt = _parse_sse_line(raw)
                    if evt:
                        _apply_state_event(node_url, evt)
            err = 'stream closed by the node'
        except Exception as e:
            err = f'{type(e).__name__}: {str(e)[:120]}'
            # No event for LIVE_SESSIONS_READ_TIMEOUT: the node had nothing to say.
            # Reconnect at once and keep the list — the new connection resends it.
            quiet = 'timed out' in str(e).lower()
        with _live_sessions_lock:
            st = _LIVE_SESSIONS.setdefault(node_url, {})
            st['connected'] = False
            if not quiet:
                st['error'] = err
        if quiet:
            continue
        if err != last_err:
            logger.warning(f'Live session list from {node_url} unavailable ({err}) — '
                           f'active sessions fall back to the stored list until it returns')
            last_err = err
        time.sleep(backoff)
        backoff = min(backoff * 2, 60)


def _start_live_session_listeners():
    # v1.4.89: not without a local node — the listener reconnected to a node
    # that is not there every minute, with a warning each time.
    if NO_LOCAL_NODE:
        return
    for url in NODE_API_URLS:
        Thread(target=_live_session_listener, args=(url,), daemon=True,
               name=f'live-sessions-{url}').start()


_scheme_hint = {}          # node id -> URL on the other scheme that answered, or None (v1.4.53)
_scheme_hint_checked = {}  # node id -> epoch of the last check


def _cert_info(pem):
    """Fingerprint, names and expiry of one PEM certificate, or None if it is not one.

    Standard library only — cryptography is not a toolkit dependency. The names
    come from ssl's certificate decoder; if that is unavailable the fingerprint
    is still returned and `sans` is empty."""
    if not isinstance(pem, str) or '-----BEGIN CERTIFICATE-----' not in pem:
        return None
    try:
        der = ssl.PEM_cert_to_DER_cert(pem.strip() + '\n')
    except Exception:
        return None
    fp = hashlib.sha256(der).hexdigest().upper()
    info = {'fingerprint': ':'.join(fp[i:i + 2] for i in range(0, 64, 2)), 'sans': [], 'not_after': None}
    tmp = None
    try:
        with tempfile.NamedTemporaryFile('w', suffix='.pem', delete=False) as f:
            f.write(pem)
            tmp = f.name
        decoded = ssl._ssl._test_decode_cert(tmp)
        info['sans'] = [v for _, v in decoded.get('subjectAltName', ())]
        info['not_after'] = decoded.get('notAfter')
    except Exception:
        pass
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return info


def _cert_covers(sans, host):
    """Whether a certificate with these names is valid for `host` — the same
    check requests makes when a certificate is pinned (IP exact, DNS
    case-insensitive, a leading '*.' matching one label)."""
    if not host:
        return False
    host = host.strip('[]').lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    for name in sans or []:
        n = str(name).lower()
        if ip is not None:
            try:
                if ipaddress.ip_address(n) == ip:
                    return True
            except ValueError:
                continue
        elif n == host:
            return True
        elif n.startswith('*.') and host.count('.') == n.count('.') and host.endswith(n[1:]):
            return True
    return False


def _other_scheme_answers(url, timeout=4):
    """If a toolkit does not answer on the scheme in `url`, check the other one.

    Returns the corrected base URL when GET /api/version answers there (200 or
    401 — a toolkit either way), else None. Certificates are not checked here:
    this only finds out which scheme the node speaks, nothing is sent but the
    request line. A node switched to HTTPS used to drop out of the fleet as
    "unreachable" until someone edited nodes.json (v1.4.53)."""
    u = str(url or '')
    if u.lower().startswith('http://'):
        alt = 'https://' + u[7:]
    elif u.lower().startswith('https://'):
        alt = 'http://' + u[8:]
    else:
        return None
    try:
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        r = requests.get(alt.rstrip('/') + '/api/version', timeout=timeout, verify=False)
        if r.status_code in (200, 401):
            return alt
    except Exception:
        pass
    return None


def _apply_scheme_hint(node_entry, node_data):
    """Replace the error of a node that is not online with "now answers on HTTPS"
    when that is what the last scheme check found. Applied after collection, so
    the TequilAPI fallback's own failure does not overwrite it (v1.4.53)."""
    alt = _scheme_hint.get(node_entry.get('id'))
    if alt and isinstance(node_data, dict) and node_data.get('status') != 'online':
        node_data['error'] = (f'This node now answers on {alt.split(":")[0].upper()} — '
                              f'edit it in the fleet settings and use {alt}')
    return node_data


def _peer_verify(node_entry):
    """Return the value for requests' verify= parameter for this peer (v1.4.0).

    http://           -> True  (no TLS in play, value is irrelevant)
    tls_verify: false -> False (encrypted but NOT authenticated — see warning)
    tls_cert set      -> path to the pinned certificate
    otherwise         -> True  (normal CA validation, for real certificates)

    Pinning a self-signed certificate is stronger than CA validation: the
    connection is bound to that one certificate rather than to any certificate
    a public authority happens to sign.
    """
    url = node_entry.get('toolkit_url', '')
    if not url.startswith('https://'):
        return True

    node_id = node_entry.get('id', '?')

    if node_entry.get('tls_verify') is False:
        if node_id not in _tls_warned:
            logger.warning(
                f"Node {node_id}: tls_verify is false — traffic is encrypted but the "
                f"certificate is not checked, so a man-in-the-middle attack is possible. "
                f"Use only on a network you trust."
            )
            _tls_warned.add(node_id)
        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
        return False

    cert = node_entry.get('tls_cert')
    if cert:
        if Path(cert).exists():
            return str(cert)
        if node_id not in _tls_warned:
            logger.warning(
                f"Node {node_id}: tls_cert '{cert}' not found — falling back to "
                f"certificate authority validation, which will fail for a self-signed "
                f"certificate. Copy the peer's cert.pem to that path."
            )
            _tls_warned.add(node_id)

    return True


def _get_node_heavy_data(node_id, toolkit_url, headers, verify=True):
    """Return this node's heavy peer data, refreshed at most once per calendar day.

    On cache miss or a new day, does ONE extra full (non-light) /peer/data fetch and
    caches the heavy fields; every other poll this calendar day reuses the cached copy
    with zero extra network cost. Falls back to the last-known cache (even if stale) on
    a fetch failure, rather than showing nothing.
    """
    today = local_today()
    with _node_heavy_cache_lock:
        cached = _node_heavy_cache.get(node_id)
    if cached and cached.get('date') == today:
        return cached
    try:
        resp = requests.get(f'{toolkit_url}/peer/data', headers=headers, timeout=15,
                            verify=verify)
        if resp.status_code == 200:
            data = resp.json()
            fresh = {
                'date': today,
                'earnings_history': data.get('earnings_history', []),
                'traffic_history':  data.get('traffic_history', {}),
                'db_stats':         data.get('db_stats', {}),
                'logs':             data.get('logs', []),
                'uptime_stats':     data.get('uptime_stats', {}),
            }
            with _node_heavy_cache_lock:
                _node_heavy_cache[node_id] = fresh
            return fresh
    except Exception as e:
        logger.debug(f"Heavy peer data refresh failed for {node_id}: {e}")
    return cached or dict(_NODE_HEAVY_DEFAULTS)


def _collect_single_node(node_entry, detail=True):
    """Collect metrics for a single remote node.

    Three modes:
    1. LOCAL mode: toolkit_url points to this instance → read directly from metrics_cache
    2. PEER mode: node_entry has 'toolkit_url' → fetch from /peer/data (rich data)
    3. TEQUILA mode: fallback via TequilAPI (live only)

    detail=False (v1.4.67) asks a peer for the summary poll, without the session
    lists. The result carries 'detail': whether the session lists are in it.
    """
    node_id     = node_entry['id']
    label       = node_entry.get('label', node_id)
    tequila_url = node_entry['url']
    toolkit_url = node_entry.get('toolkit_url')

    result = {
        'node_id':   node_id,
        'label':     label,
        'url':       tequila_url,
        'toolkit_url': toolkit_url,
        'timestamp': datetime.now().isoformat(),
        'status':    'offline',
        'uptime':    '0s',
        'version':   'unknown',
        'error':     None,
        'peer_mode': False,
        # Local and TequilAPI modes always carry their session lists; the peer
        # branch below sets this from the answer it got.
        'detail':    True,
    }

    # ── LOCAL MODE: toolkit_url points to this instance ────────────────────────
    # Read directly from metrics_cache — no HTTP call, no self-referential loop,
    # data is always fresh and never shows as offline due to startup timing.
    if toolkit_url and _is_local_toolkit_url(toolkit_url):
        try:
            with metrics_lock:
                cache = copy.deepcopy(metrics_cache)
            if cache:
                ns = cache.get('nodeStatus', {})
                earnings = cache.get('earnings', {})
                result.update({
                    'peer_mode':    True,
                    'status':       ns.get('status', 'unknown'),
                    'service_state': ns.get('service_state', ''),
                    'uptime':       ns.get('uptime', '0s'),
                    'version':      ns.get('version', APP_VERSION),
                    'earnings':     earnings,
                    'sessions':     cache.get('sessions', {}),
                    'services':     cache.get('services', {}),
                    'resources':    cache.get('resources', {}),
                    'performance':  cache.get('performance', {}),
                    'firewall':     cache.get('firewall', {}),
                    'systemHealth': cache.get('systemHealth', {}),
                    'node_quality': cache.get('nodeQuality', {}),
                    # nodeStatus stores these as nat_type and public_ip (see the
                    # dict built in MetricsCollector). Reading 'nat' and 'ip' here
                    # returned the default on every call: the fleet master reads
                    # its own data through this path, so no node acting as master
                    # ever showed its NAT type or IP, while real peers went through
                    # the branch below that reads both spellings and worked fine.
                    # Two paths for one payload, one of them updated.
                    'nat':          ns.get('nat_type', ns.get('nat', '')),
                    'ip':           ns.get('public_ip', ns.get('ip', '')),
                    'identity':     ns.get('identity', earnings.get('wallet_address', '')),
                    'uptime_stats': cache.get('nodeQuality', {}),
                    'db_stats':     {},
                    'traffic':      cache.get('bandwidth', {}),
                    'live_connections': cache.get('live_connections', {}),
                })
                return result
        except Exception as e:
            result['error'] = f'Local cache read failed: {str(e)[:60]}'
            # Fall through to peer/tequila mode

    # ── PEER MODE: toolkit-to-toolkit ─────────────────────────────────────────
    if toolkit_url:
        try:
            # Build auth header for remote toolkit
            api_key  = node_entry.get('toolkit_api_key', '')
            username = node_entry.get('toolkit_username', '')
            password = node_entry.get('toolkit_password', '')
            headers  = {}
            if api_key:
                headers['Authorization'] = f'Bearer {api_key}'
            elif username and password:
                import base64 as b64
                creds = b64.b64encode(f'{username}:{password}'.encode()).decode()
                headers['Authorization'] = f'Basic {creds}'

            verify = _peer_verify(node_entry)
            # v1.4.67: the summary poll unless someone has this node's page open.
            # A peer older than v1.4.67 ignores 'summary' and sends the full light
            # poll; its answer then has no 'summary': True and counts as detail.
            _poll_url = f'{toolkit_url}/peer/data?light=1' + ('' if detail else '&summary=1')
            resp = requests.get(_poll_url, headers=headers, timeout=10,
                                verify=verify)
            if resp.status_code == 200:
                data = resp.json()
                ns   = data.get('node_status', {})
                heavy = _get_node_heavy_data(node_id, toolkit_url, headers, verify)
                result.update({
                    'detail':           not data.get('summary', False),
                    'peer_mode':        True,
                    'status':           ns.get('status', 'unknown'),
                    # Peers before v1.4.95 do not send it; their stopped node shows Offline.
                    'service_state':    ns.get('service_state', ''),
                    'uptime':           ns.get('uptime', '0s'),
                    'version':          data.get('version', 'unknown'),
                    # Peers older than v1.4.29 do not send this; those nodes fall
                    # back to the master's own version, as before.
                    'toolkit_version':  data.get('toolkit_version', ''),
                    'toolkit_update':   data.get('toolkit_update'),
                    'earnings':         data.get('earnings', {}),
                    'sessions':         data.get('sessions', {}),
                    'services':         data.get('services', {}),
                    'resources':        data.get('resources', {}),
                    'performance':      data.get('performance', {}),
                    'node_quality':     data.get('node_quality', {}),
                    'live_connections': data.get('live_connections', {}),
                    'clients':          data.get('clients', {}),
                    'firewall':         data.get('firewall', {}),
                    'systemHealth':     data.get('systemHealth', {}),
                    'uptime_stats':     data.get('uptime_stats', {}) or heavy.get('uptime_stats', {}),
                    'db_stats':         heavy.get('db_stats', {}),
                    'earnings_history': heavy.get('earnings_history', []),
                    'traffic':          data.get('bandwidth', {}),
                    'traffic_history':  heavy.get('traffic_history', {}),
                    'analytics':        data.get('analytics', {}),
                    'logs':             heavy.get('logs', []),
                    'nat':              ns.get('nat_type', ns.get('nat', '')),
                    'ip':               ns.get('public_ip', ns.get('ip', '')),
                    'identity':         ns.get('identity', ''),
                    'wallet':           data.get('earnings', {}).get('wallet_address', ''),
                })
                return result
            else:
                result['error'] = f'Peer API HTTP {resp.status_code}'
                # Fall through to TequilAPI fallback
        except Exception as e:
            result['error'] = f'Peer connection failed: {str(e)[:60]}'
            # v1.4.53: a node that switched to HTTPS (or back) answers on the
            # other scheme. Checked here at most once per ten minutes per node (a
            # hanging node already costs a timeout); _apply_scheme_hint() puts it
            # in the error once the TequilAPI fallback has had its turn.
            if isinstance(e, requests.exceptions.ConnectionError):
                _now = time.time()
                _last = _scheme_hint_checked.get(node_id, 0)
                if _now - _last >= 600:
                    _scheme_hint_checked[node_id] = _now
                    _scheme_hint[node_id] = _other_scheme_answers(toolkit_url, timeout=3)
            # Fall through to TequilAPI fallback

    # ── TEQUILA MODE: direct TequilAPI ────────────────────────────────────────
    if not node_entry.get('url'):
        # Peer-only node (no TequilAPI address): nothing to fall back to. Keep the
        # peer error, which says what went wrong (v1.4.53).
        return result
    username = node_entry.get('username', NODE_USERNAME)
    password = node_entry.get('password', NODE_PASSWORD)
    headers  = {}
    if username and password:
        import base64 as b64
        creds = b64.b64encode(f'{username}:{password}'.encode()).decode()
        headers['Authorization'] = f'Basic {creds}'

    # Healthcheck
    try:
        resp = requests.get(f'{tequila_url}/healthcheck', headers=headers, timeout=8)
        if resp.status_code == 200:
            d = resp.json()
            result['status']  = 'online'
            result['uptime']  = d.get('uptime', '0s')
            result['version'] = d.get('version', 'unknown')
        else:
            result['error'] = f'HTTP {resp.status_code}'
            return result
    except Exception as e:
        result['error'] = str(e)[:60]
        return result

    # Start of the node process, for the orphan rule below. Unknown means no
    # session is marked orphaned — hiding a live session is the worse mistake.
    _fb_node_start = None
    try:
        _fb_node_start = datetime.now(timezone.utc) - timedelta(
            seconds=_parse_go_duration(result.get('uptime')))
    except (ValueError, TypeError):
        pass

    # Identity + Earnings
    earnings = {'balance': 0, 'unsettled': 0, 'lifetime': 0, 'wallet_address': ''}
    try:
        resp = requests.get(f'{tequila_url}/identities', headers=headers, timeout=5)
        if resp.status_code == 200:
            identities = resp.json().get('identities', [])
            if identities:
                identity_id = identities[0].get('id', '')
                earnings['wallet_address'] = identity_id
                resp2 = requests.get(f'{tequila_url}/identities/{identity_id}', headers=headers, timeout=5)
                if resp2.status_code == 200:
                    d = resp2.json()
                    bt  = d.get('balance_tokens', {})
                    et  = d.get('earnings_tokens', {})
                    ett = d.get('earnings_total_tokens', {})
                    if isinstance(bt,  dict): earnings['balance']   = float(bt.get('ether', 0))
                    if isinstance(et,  dict): earnings['unsettled'] = float(et.get('ether', 0))
                    if isinstance(ett, dict): earnings['lifetime']  = float(ett.get('ether', 0))
    except Exception:
        pass
    result['earnings'] = earnings

    # Sessions
    sessions_data = {'items': [], 'active_items': [], 'total': 0, 'active': 0,
                     'unique_consumers': 0, 'session_total': 0,
                     'country_breakdown': [], 'lifetime_totals': {'sessions': 0, 'earnings_myst': 0, 'data_gb': 0}}
    try:
        resp = requests.get(f'{tequila_url}/sessions', headers=headers, timeout=8)
        if resp.status_code == 200:
            raw = resp.json()
            sess_list = raw.get('items', []) if isinstance(raw, dict) else raw
            if isinstance(sess_list, list):
                total_tokens = 0.0
                total_data_mb = 0.0
                consumers = set()
                active = 0
                items = []
                active_items = []
                country_map = {}
                for s in sess_list:
                    st = (s.get('service_type') or 'unknown').lower()
                    if st in MetricsCollector.INTERNAL_SERVICE_TYPES:
                        continue
                    is_active = s.get('status', '').lower() not in ('completed', 'closed', '')
                    tokens    = int(s.get('tokens', 0))
                    myst_val  = tokens / 1e18
                    b_in      = int(s.get(_NODE_IN_FIELD, 0))
                    b_out     = int(s.get(_NODE_OUT_FIELD, 0))
                    data_mb   = (b_in + b_out) / (1024 * 1024)
                    # v1.4.47: orphan rule, the same one the local path uses since
                    # v1.4.38. A session is left behind only when it started before
                    # the node process did — a provider session lives in the node's
                    # memory and cannot outlive it. The earlier rule here ("New, 0
                    # bytes, 0 tokens, older than 4 hours") is the v1.3.12 rule, dropped
                    # since because the node writes bytes and tokens only at
                    # session close, so live multi-day B2B sessions look exactly like
                    # that and were hidden.
                    if is_active and _fb_node_start is not None:
                        started_raw = s.get('created_at', s.get('started_at', ''))
                        if started_raw:
                            try:
                                st = datetime.fromisoformat(started_raw.replace('Z', '+00:00'))
                                if st.tzinfo is None:
                                    st = st.replace(tzinfo=timezone.utc)
                                if st < _fb_node_start:
                                    is_active = False
                            except (ValueError, TypeError):
                                pass
                    total_tokens  += myst_val
                    total_data_mb += data_mb
                    cid = s.get('consumer_id', 'unknown')
                    cc  = s.get('consumer_country', '') or ''
                    consumers.add(cid)
                    # Country breakdown
                    if cc:
                        if cc not in country_map:
                            country_map[cc] = {'country': cc, 'sessions': 0, 'earnings_myst': 0.0, 'total_data_mb': 0.0}
                        country_map[cc]['sessions']      += 1
                        country_map[cc]['earnings_myst'] += myst_val
                        country_map[cc]['total_data_mb']  += data_mb
                    item = {
                        'id':               s.get('id', ''),
                        'consumer_id':      cid,
                        'consumer_country': cc,
                        'service_type':     s.get('service_type', 'unknown'),
                        'is_active':        is_active,
                        'earnings_myst':    round(myst_val, 8),
                        'data_out':         round(b_out / (1024 * 1024), 2),
                        'data_in':          round(b_in  / (1024 * 1024), 2),
                        'data_total':       round(data_mb, 2),
                        'duration':         s.get('duration', '—'),
                        'started':          s.get('created_at', s.get('started_at', '')),
                    }
                    if is_active:
                        active += 1
                        active_items.append(item)
                    items.append(item)
                country_list = sorted(country_map.values(), key=lambda x: -x['sessions'])
                sessions_data.update({
                    'total':            len(items),
                    'active':           active,
                    'active_items':     active_items,
                    'unique_consumers': len(consumers),
                    'session_total':    round(total_tokens, 4),
                    'items':            items[:50],
                    'country_breakdown': country_list[:20],
                    'lifetime_totals':  {
                        'sessions':      len(items),
                        'earnings_myst': round(total_tokens, 6),
                        'data_gb':       round(total_data_mb / 1024, 3),
                    },
                })
    except Exception:
        pass
    result['sessions'] = sessions_data

    # Services
    services_data = {'active': 0, 'total': 0}
    try:
        resp = requests.get(f'{tequila_url}/services', headers=headers, timeout=5)
        if resp.status_code == 200:
            svc_list = resp.json() if isinstance(resp.json(), list) else []
            services_data['total']  = len(svc_list)
            services_data['active'] = sum(1 for s in svc_list if s.get('status', '').lower() in ('running', 'active'))
    except Exception:
        pass
    result['services'] = services_data

    return result




def _fleet_nodes_for_ui(nodes):
    """The per-node fields the fleet cards read, nothing else (v1.4.58).

    /metrics carried every node's full record — uptime_stats, db_stats,
    resources, all of sessions, earnings and node_quality — on every 3-second
    dashboard poll: 188 KB with 100 nodes, almost all of it never read by the
    fleet view. The node view gets its data from the node through the proxy, and
    /fleet still returns the full records."""
    keep = ('id', 'label', 'status', 'uptime', 'version', 'nat', 'toolkit_url', 'peer_mode',
            'toolkit_version', 'toolkit_update', 'error', 'wallet', 'identity', 'ip',
            'service_state')
    out = []
    for n in nodes:
        e, s, q = n.get('earnings') or {}, n.get('sessions') or {}, n.get('node_quality') or {}
        slim = {k: n.get(k) for k in keep}
        slim['earnings'] = {'daily': e.get('daily'), 'unsettled': e.get('unsettled')}
        slim['sessions'] = {'active': s.get('active')}
        # v1.4.86: the quality score too, so a drop shows on the fleet page.
        slim['node_quality'] = {'uptime_24h_local': q.get('uptime_24h_local'),
                                'uptime_24h_net': q.get('uptime_24h_net'),
                                'quality_score': q.get('quality_score'),
                                'monitoring_failed': q.get('monitoring_failed')}
        out.append(slim)
    return out


def _empty_fleet_aggregate():
    """The fleet view of a toolkit that watches nodes but has none yet (v1.4.87)."""
    return {
        'fleet_mode': True, 'fleet_nodes': 0, 'fleet_online': 0, 'fleet_offline': 0,
        'fleet_earnings': {'balance': 0, 'unsettled': 0, 'lifetime': 0,
                           'session_total': 0, 'lifetime_archived': 0},
        'fleet_sessions': {'total': 0, 'active': 0, 'unique_consumers': 0, 'archived_total': 0},
        'fleet_services': {'active': 0, 'total': 0},
        'nodes': [],
        'timestamp': datetime.now().isoformat(),
    }


def _build_fleet_aggregate():
    """Build an aggregate view from all per-node metrics."""
    with _per_node_lock:
        nodes = list(_per_node_metrics.values())
    # The order of nodes.json, not of who answered first: with parallel polling
    # (v1.4.58) the dict above is ordered by the quickest node after a restart.
    # A node no longer in nodes.json goes last.
    _order = {e.get('id'): i for i, e in enumerate(_node_registry)}
    nodes.sort(key=lambda n: _order.get(n.get('node_id'), len(_order)))   # per-node records carry node_id

    if not nodes:
        return {}

    agg = {
        'fleet_mode':    True,
        'fleet_nodes':   len(nodes),
        'fleet_online':  sum(1 for n in nodes if n.get('status') == 'online'),
        'fleet_offline': sum(1 for n in nodes if n.get('status') != 'online'),
        'fleet_earnings': {
            'balance':       sum(n.get('earnings', {}).get('balance', 0) for n in nodes),
            'unsettled':     sum(n.get('earnings', {}).get('unsettled', 0) for n in nodes),
            'lifetime':      sum(n.get('earnings', {}).get('lifetime', 0) for n in nodes),
            'session_total': sum(n.get('sessions', {}).get('session_total', 0) for n in nodes),
            # Peer mode: use richer archive data if available
            'lifetime_archived': sum(
                n.get('db_stats', {}).get('total_myst', 0) for n in nodes if n.get('peer_mode')
            ),
        },
        'fleet_sessions': {
            'total':            sum(n.get('sessions', {}).get('total', 0) for n in nodes),
            'active':           sum(n.get('sessions', {}).get('active', 0) for n in nodes),
            'unique_consumers': sum(n.get('sessions', {}).get('unique_consumers', 0) for n in nodes),
            # Peer mode: sessions archive total
            'archived_total':   sum(
                n.get('db_stats', {}).get('total', 0) for n in nodes if n.get('peer_mode')
            ),
        },
        'fleet_services': {
            'active': sum(n.get('services', {}).get('active', 0) for n in nodes),
            'total':  sum(n.get('services', {}).get('total', 0) for n in nodes),
        },
        'nodes': [{
            'id':          n.get('node_id'),
            'label':       n.get('label'),
            'url':         n.get('url'),
            'toolkit_url': n.get('toolkit_url'),
            'peer_mode':   n.get('peer_mode', False),
            'status':      n.get('status'),
            'service_state': n.get('service_state', ''),
            'uptime':      n.get('uptime'),
            'version':     n.get('version'),
            # The toolkit release on that node, so the UI can tell which of them
            # is behind instead of asking only whether the master is.
            'toolkit_version': n.get('toolkit_version', ''),
            'toolkit_update': n.get('toolkit_update'),
            'nat':         n.get('nat', n.get('node_status', {}).get('nat', '')),
            'ip':          n.get('ip', n.get('node_status', {}).get('ip', '')),
            'identity':    n.get('identity', n.get('earnings', {}).get('wallet_address', '')),
            'error':       n.get('error'),
            'earnings':    n.get('earnings', {}),
            'sessions':    {k: v for k, v in n.get('sessions', {}).items() if k != 'items'},
            'services':    n.get('services', {}),
            'wallet':      n.get('earnings', {}).get('wallet_address', ''),
            # Rich peer data
            'uptime_stats':     n.get('uptime_stats', {}),
            'db_stats':         n.get('db_stats', {}),
            'node_quality':     n.get('node_quality', {}),
            'resources':        n.get('resources', {}),
        } for n in nodes],
        'shared_ip_groups': _shared_public_ip_groups(nodes),
        'timestamp': datetime.now().isoformat(),
    }
    return agg


def _shared_public_ip_groups(nodes):
    """Online nodes that report the same public IP (v1.4.89).

    Mysterium accepts one node per public IP; the others may show as offline and
    earn no rewards. The IP is the one each node reports itself (its
    /connection/ip, the address the internet sees) — never a Tailscale or LAN
    address, which differ per machine even when they share one router."""
    by_ip = {}
    for n in nodes:
        ip = str(n.get('ip') or n.get('node_status', {}).get('ip') or '').strip()
        if not ip or n.get('status') != 'online':
            continue
        by_ip.setdefault(ip, []).append(n.get('label') or n.get('node_id') or '?')
    return [{'ip': ip, 'nodes': labels} for ip, labels in by_ip.items() if len(labels) > 1]


def _shared_ip_with(node_id):
    """Labels of the other online nodes on this node's public IP (v1.4.90)."""
    with _per_node_lock:
        others = [n for k, n in _per_node_metrics.items() if k != node_id]
        me = _per_node_metrics.get(node_id)
    if not me:
        return []
    marker = '\x00self'
    for g in _shared_public_ip_groups([{**me, 'label': marker}, *others]):
        if marker in g['nodes']:
            return [x for x in g['nodes'] if x != marker]
    return []


def _fleet_forget_removed():
    """Drop cached data of nodes no longer in the registry and rebuild the aggregate.

    v1.4.78: the fleet view is built from _per_node_metrics, which was filled by
    the collector and never pruned. A node removed from nodes.json kept its card
    and kept counting in the fleet totals until the toolkit restarted."""
    keep = {e.get('id') for e in _node_registry}
    with _per_node_lock:
        gone = [k for k in _per_node_metrics if k not in keep]
        for k in gone:
            _per_node_metrics.pop(k, None)
    for k in [k for k in _fleet_node_viewed if k not in keep]:
        _fleet_node_viewed.pop(k, None)
    _fleet_detail_inflight.difference_update(set(_fleet_detail_inflight) - keep)
    with _node_heavy_cache_lock:
        for k in [k for k in _node_heavy_cache if k not in keep]:
            _node_heavy_cache.pop(k, None)
    agg = _build_fleet_aggregate()
    with _fleet_lock:
        _fleet_aggregate.clear()
        _fleet_aggregate.update(agg)
    if gone:
        logger.info(f"Fleet: dropped cached data of removed node(s): {', '.join(map(str, gone))}")


def _fleet_poll_node(node_entry, detail):
    """Poll one fleet node and store the result; returns it, or None on an error.

    Used by the collector for every node each round, and by /fleet/node/<id>
    when a page opens on a node whose stored data is a summary (v1.4.67)."""
    try:
        node_data = _apply_scheme_hint(node_entry, _collect_single_node(node_entry, detail=detail))
        with _per_node_lock:
            # v1.4.78: a poll that was running when the node was removed must not
            # put it back in the cache.
            if not any(e.get('id') == node_entry['id'] for e in _node_registry):
                return None
            prev = _per_node_metrics.get(node_entry['id'])
            # A round that started before the page opened brings a summary; it
            # must not wipe the session lists the page has just been given.
            # Keep the previous lists until the next round fetches fresh ones.
            if (not node_data.get('detail') and prev and prev.get('detail')
                    and _fleet_detail_wanted(node_entry['id'])
                    and isinstance(node_data.get('sessions'), dict)
                    and isinstance(prev.get('sessions'), dict)):
                kept = {k: prev['sessions'][k] for k in SESSION_LISTS_NOT_IN_SUMMARY
                        if k in prev['sessions']}
                node_data['sessions'] = {**node_data['sessions'], **kept}
                node_data['detail'] = True
            _per_node_metrics[node_entry['id']] = node_data
        return node_data
    except Exception as e:
        logger.warning(f"Error collecting {node_entry['id']}: {e}")
        return None


def multi_node_background_collector():
    """Background collector for multi-node mode — staggered to avoid bursts.

    v1.3.8: uses FLEET_POLL_INTERVAL (default 60s), not UPDATE_INTERVAL — see that
    constant's comment for why they're separate. Combined with the light/heavy split
    in _collect_single_node (light poll every cycle, full/heavy data cached once a day),
    this is the fix for the fleet peer-polling bandwidth cost.
    """
    logger.info(f"Multi-node collector started: {len(_node_registry)} nodes, "
                f"{FLEET_POLL_WORKERS} parallel workers, a round every {FLEET_POLL_INTERVAL}s")
    pool = ThreadPoolExecutor(max_workers=FLEET_POLL_WORKERS, thread_name_prefix='fleet-poll')

    def _poll_one(node_entry):
        # One node per task: a slow or failing node occupies only its own worker.
        _fleet_poll_node(node_entry, _fleet_detail_wanted(node_entry['id']))
    cycle = 0
    _last_nodes_check = 0.0
    while True:
        try:
            # Hot-reload nodes.json if changed.
            # v1.4.5: this was `cycle % 30`, which counts POLL ROUNDS, not seconds.
            # One round lasts FLEET_POLL_INTERVAL, so with the default 10s the
            # documented "within 30s" was really five minutes, and longer at higher
            # intervals — which is why edits to nodes.json appeared to need a
            # restart. Thirty seconds of wall clock, as documented.
            _now_chk = time.time()
            if _now_chk - _last_nodes_check >= 30:
                _last_nodes_check = _now_chk
                if _check_nodes_json_changed():
                    reload_node_registry()
                    log_result(f"nodes.json reloaded: {len(_node_registry)} nodes")

            # v1.4.58: all nodes in parallel; the round ends when every node has
            # answered or timed out, then the aggregate is built from all of them.
            for fut in [pool.submit(_poll_one, entry) for entry in list(_node_registry)]:
                fut.result()
            # Build aggregate
            agg = _build_fleet_aggregate()
            with _fleet_lock:
                _fleet_aggregate.clear()
                _fleet_aggregate.update(agg)

            cycle += 1
        except Exception as e:
            logger.error(f"Multi-node collection error: {e}")

        time.sleep(FLEET_POLL_INTERVAL)


_fleet_collector_lock = Lock()
_fleet_collector_started = False


def _ensure_fleet_collector(reason=''):
    """Start the fleet collector once, from whichever path brings a fleet up
    (startup, the nodes.json watcher, Restore fleet). Returns True if it started
    it now. v1.4.59: one guard instead of a flag local to the watcher, so a
    restore and the watcher can never run two collectors side by side."""
    global _fleet_collector_started
    with _fleet_collector_lock:
        if _fleet_collector_started or not MULTI_NODE_MODE:
            return False
        _fleet_collector_started = True
    Thread(target=multi_node_background_collector, daemon=True, name='fleet-collector').start()
    if reason:
        log_result(f"Fleet collector started — {reason} ({len(_node_registry)} nodes)")
    return True


def background_collector():
    """Background thread for metric collection — tiered caching.
    Single-node mode only. Multi-node uses multi_node_background_collector."""
    logger.info(f"Background collector started (interval={UPDATE_INTERVAL}s, "
                f"medium_tier={TIER_MEDIUM_INTERVAL}s, slow_tier={TIER_SLOW_INTERVAL}s)")
    _last_nodes_check = 0.0
    _fleet_started = False
    while True:
        try:
            # v1.4.5: the nodes.json watcher used to live only in the fleet
            # collector, which does not run when the fleet is empty. Adding the
            # first node to nodes.json therefore did nothing until a restart —
            # exactly the case where hot-reload matters most. Watch here too, and
            # bring the fleet collector up when nodes appear.
            _now_chk = time.time()
            if not _fleet_started and _now_chk - _last_nodes_check >= 30:
                _last_nodes_check = _now_chk
                if _fleet_collector_started:
                    _fleet_started = True        # brought up by Restore fleet
                elif _check_nodes_json_changed() and reload_node_registry():
                    _fleet_started = True
                    _ensure_fleet_collector('nodes.json gained nodes')
        except Exception as e:
            logger.warning(f"nodes.json watch error: {e}")

        try:
            metrics = MetricsCollector.collect_all()
            _ss = metrics.get('sessions') if isinstance(metrics.get('sessions'), dict) else {}
            _summary = copy.deepcopy({
                'timestamp':   metrics.get('timestamp'),
                'resources':   metrics.get('resources'),
                'performance': metrics.get('performance'),
                'sessions_active': _ss.get('active'),
                'clients':     metrics.get('clients'),
                'nodeStatus':  {k: (metrics.get('nodeStatus') or {}).get(k)
                                for k in ('status', 'uptime', 'version')},
            })
            with metrics_lock:
                metrics_cache.clear()
                metrics_cache.update(metrics)
                metrics_history.append(_summary)
            logger.debug(f"Metrics collected at {metrics['timestamp']}")
        except Exception as e:
            logger.error(f"Collection error: {e}")

        # v1.4.69: keep the archive's tokens up with live sessions (see
        # SessionDB.raise_live_totals). A failed write is logged there.
        try:
            _store_live_totals()
        except Exception as e:
            logger.warning(f"Live session totals not stored: {e}")

        time.sleep(UPDATE_INTERVAL)


def _setup_mysterium_forward_chain():
    """Deduplicate Mysterium's FORWARD rules in-place (no custom chain).

    Mysterium adds FORWARD rules per consumer session but doesn't always clean
    them up on disconnect. This removes duplicates in-place, keeping the first
    occurrence of each unique rule.

    Does NOT create a custom chain — the Mysterium node manages its own chains.
    Skipped on nftables/ufw systems (they manage rules correctly).
    Safe: only touches 10.182.x.x FORWARD rule duplicates.
    """
    try:
        ipt_bin = None
        for candidate in ['iptables-legacy', 'iptables']:
            try:
                r = subprocess.run(['which', candidate], capture_output=True, timeout=3, text=True)
                if r.returncode == 0:
                    ipt_bin = candidate.strip()
                    break
            except Exception:
                pass
        if not ipt_bin:
            return

        # Skip on nftables systems
        try:
            nft = subprocess.run(['nft', 'list', 'ruleset'], capture_output=True, timeout=3, text=True)
            if nft.returncode == 0 and 'table' in nft.stdout and len(nft.stdout) > 50:
                return
        except Exception:
            pass
        try:
            ver = subprocess.run([ipt_bin, '--version'], capture_output=True, timeout=3, text=True)
            if ver.returncode == 0 and 'nf_tables' in ver.stdout:
                return
        except Exception:
            pass

        def _ipt(*args):
            argv = [ipt_bin] + list(args)
            rc, out, _ = _priv.firewall(argv, timeout=5)
            return rc == 0, out

        # Read current FORWARD rules
        ok, output = _ipt('-L', 'FORWARD', '-n', '--line-numbers')
        if not ok:
            return

        # Find duplicate 10.182.x.x rules — keep first, delete rest
        seen_sigs = set()
        to_delete = []  # line numbers to delete (collect all first)
        for line in output.split('\n'):
            parts = line.split()
            if not parts or not parts[0].isdigit():
                continue
            line_num = int(parts[0])
            rule_str = ' '.join(parts[1:])
            if '10.182.' not in rule_str:
                continue
            if rule_str in seen_sigs:
                to_delete.append(line_num)
            else:
                seen_sigs.add(rule_str)

        if not to_delete:
            return

        # Delete in reverse order to avoid line number shifting
        removed = 0
        for line_num in sorted(to_delete, reverse=True):
            ok2, _ = _ipt('-D', 'FORWARD', str(line_num))
            if ok2:
                removed += 1

        if removed:
            logger.info(f"Firewall: removed {removed} duplicate Mysterium FORWARD rules (in-place dedup)")

    except Exception as e:
        logger.warning(f"_setup_mysterium_forward_chain failed (non-fatal): {e}")


def start_collector():
    """Start the appropriate background collector thread(s).
    Also launches a one-time startup thread to fetch full session history (all pages)."""
    global _fleet_collector_started

    # Consolidate Mysterium's duplicate FORWARD rules into a dedicated chain.
    # Runs only on iptables systems — skipped on nftables/ufw.
    try:
        _setup_mysterium_forward_chain()
    except Exception as e:
        logger.warning(f"Firewall chain setup skipped: {e}")

    # Pre-load earnings snapshot history immediately at startup (main thread).
    # Without this, the first get_deltas() call from the background loop returns
    # source='sessions' (building) because _snapshots is empty until _load() runs.
    # This causes weekly/monthly to show 'building' for up to 10 minutes after restart.
    try:
        EarningsDB.init()
        EarningsDeltaTracker._load(force=True)
        logger.info(f"EarningsDeltaTracker: pre-loaded {len(EarningsDeltaTracker._snapshots)} snapshots at startup")
    except Exception as e:
        logger.warning(f"EarningsDeltaTracker pre-load failed: {e}")

    # G1: build the permanent daily rollup from existing sessions on first start
    # (idempotent — only runs when the rollup table is empty).
    try:
        # The v1.4.4 tokens migration clears the rollup itself when it runs, so this
        # only has to fill an empty table.
        RollupDB.backfill_if_empty()
    except Exception as e:
        logger.warning(f"RollupDB startup backfill failed: {e}")

    # Pre-load firewall and system health at startup so peer/data has them immediately
    # without waiting 10 minutes for the first slow tier cycle
    try:
        global _tier_slow_cache
        _tier_slow_cache['firewall']     = MetricsCollector.get_firewall()
        _tier_slow_cache['systemHealth'] = MetricsCollector._get_health_cached()
        logger.info("Pre-loaded firewall and system health at startup")
    except Exception as e:
        logger.warning(f"Startup pre-load of firewall/health failed: {e}")

    def _startup_session_fetch():
        """Fetch all pages of session history once at startup. Runs in background.
        After loading, backfills consumer_country into SessionDB for older entries.
        If a delete lock exists (user deleted data), skip writing back to DB so the
        delete has a permanent effect across restarts."""
        try:
            headers = MetricsCollector.get_tequilapi_headers()
            for node_url in NODE_API_URLS:
                logger.info(f"SessionStore: starting full history fetch for {node_url} ...")
                SessionStore.fetch_all_pages(node_url, headers)
            # After all pages loaded, backfill consumer_country for archive entries
            # that were saved before country tracking was added
            try:
                live_sessions = MetricsCollector.get_sessions()
                live_items = live_sessions.get('items', []) if live_sessions else []
                live_with_country = [s for s in live_items if s.get('consumer_country') and s.get('id')]
                if live_with_country:
                    SessionDB.backfill_countries(live_with_country)
                    logger.info(f"Country backfill: updated from {len(live_with_country)} live sessions")
            except Exception as be:
                logger.debug(f"Country backfill failed: {be}")
        except Exception as e:
            logger.error(f"SessionStore startup fetch error: {e}")

    # The startup session fetch reads this machine's own node; a toolkit set up
    # without one (local_node: false) has none to read (v1.4.89).
    if not NO_LOCAL_NODE:
        startup_thread = Thread(target=_startup_session_fetch, daemon=True, name='session-history-fetch')
        startup_thread.start()

    if MULTI_NODE_MODE:
        # Multi-node: run fleet collector AND local single-node collector
        fleet_thread = Thread(target=multi_node_background_collector, daemon=True)
        with _fleet_collector_lock:
            _fleet_collector_started = True   # v1.4.59: see _ensure_fleet_collector
        fleet_thread.start()
        # Also run local single-node for psutil data (CPU/RAM/tunnels)
        local_thread = Thread(target=background_collector, daemon=True)
        local_thread.start()
        logger.info("Started fleet collector + local collector + session history fetch")
        return fleet_thread
    else:
        collector_thread = Thread(target=background_collector, daemon=True)
        collector_thread.start()
        return collector_thread


# ============ API ENDPOINTS ============

@app.route('/config/setup.json', methods=['GET'])
def serve_setup_config():
    """Serve minimal safe config to the frontend.
    Only exposes auth method — never passwords, API keys or node credentials.
    Safe to call from remote — contains no sensitive data."""
    cfg_path = Path('config/setup.json')
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text())
            # Only expose auth method and port — never passwords, keys, node credentials
            safe = {
                'dashboard_auth_method': data.get('dashboard_auth_method', 'apikey'),
                'dashboard_port':        data.get('dashboard_port', 5000),
            }
            return jsonify(safe), 200
        except Exception as e:
            logger.warning(f"Could not read setup.json: {e}")
            return jsonify({'error': 'Config unreadable'}), 500
    else:
        return jsonify({'error': 'No config found — run setup wizard first'}), 404


_AUTOUPDATE_TIMER = 'mysterium-toolkit-update.timer'


def _autoupdate_state():
    """Report the state of the auto-update timer.

    The timer runs update.sh whenever the VERSION on this install's branch differs
    from the local one, so it can pull and restart without anyone asking. Until now
    the only way to turn that off was systemctl on the command line, and the
    dashboard gave no indication that automatic updates were happening at all.
    """
    state = {'supported': True, 'status': 'unknown', 'enabled': False,
             'active': False, 'next_run': '', 'message': ''}

    if not shutil.which('systemctl'):
        state.update(supported=False, status='no_systemd',
                     message='No systemd on this system — automatic updates are not available. '
                             'Run ./update.sh manually.')
        return state

    if not Path(f'/etc/systemd/system/{_AUTOUPDATE_TIMER}').exists():
        state.update(status='not_installed',
                     message='The auto-update timer is not installed. Run setup or update.sh once to create it.')
        return state

    def _run(args):
        try:
            r = subprocess.run(['systemctl'] + args, capture_output=True, text=True, timeout=5)
            return (r.stdout or '').strip(), r.returncode
        except Exception:
            return '', 1

    enabled, _ = _run(['is-enabled', _AUTOUPDATE_TIMER])
    active, _ = _run(['is-active', _AUTOUPDATE_TIMER])
    state['enabled'] = (enabled == 'enabled')
    state['active'] = (active == 'active')

    if state['enabled'] and state['active']:
        out, _ = _run(['list-timers', _AUTOUPDATE_TIMER, '--no-pager', '--no-legend'])
        if out:
            state['next_run'] = ' '.join(out.split()[:3])
        state.update(status='enabled',
                     message='Automatic updates are on — the toolkit updates itself when a new '
                             'version appears on this branch.')
    else:
        state.update(status='disabled',
                     message='Automatic updates are off — run ./update.sh to update manually.')
    return state


@app.route('/api/autoupdate', methods=['GET'])
@require_auth
def autoupdate_status():
    return jsonify(_autoupdate_state()), 200


@app.route('/api/autoupdate', methods=['POST'])
@require_auth
def autoupdate_toggle():
    """Enable or disable the auto-update timer. Body: {"enabled": true|false}"""
    # v1.4.4: this required is_local_request(), which only trusts loopback and
    # RFC1918. Anyone reaching the dashboard over Tailscale (100.64.0.0/10) or a
    # published address got a 403 and the button did nothing, with no log entry
    # either. @require_auth is the right gate here: an API key already permits
    # restarting the node and changing payment settings through the fleet proxy,
    # so toggling a timer is not the sensitive part. Widening is_local_request()
    # was the alternative and would have handed every route's auth bypass to any
    # CGNAT address, which is a far bigger change than this button warrants.
    body = request.get_json(silent=True) or {}
    if 'enabled' not in body:
        return jsonify({'error': "Body must contain 'enabled'"}), 400
    want = bool(body['enabled'])

    current = _autoupdate_state()
    if not current['supported']:
        return jsonify({'error': current['message'], **current}), 400
    if current['status'] == 'not_installed':
        return jsonify({'error': current['message'], **current}), 400

    args = ['enable', '--now', _AUTOUPDATE_TIMER] if want else ['disable', '--now', _AUTOUPDATE_TIMER]
    errors = []
    ok = False
    # Through the helper, which runs systemctl as root.
    _rc, _out, _err = _priv.run('systemctl', 'enable-now' if want else 'disable-now',
                                _AUTOUPDATE_TIMER, timeout=15)
    ok = _rc == 0
    if not ok:
        errors.append((_err or _out or '').strip()[:120])

    new_state = _autoupdate_state()
    if not ok and new_state['enabled'] != want:
        logger.warning(f"autoupdate toggle to {want} failed: {errors}")
        return jsonify({'error': 'Could not change the timer — check sudoers permissions',
                        'detail': errors[:2], **new_state}), 500

    logger.info(f"Auto-update timer {'enabled' if want else 'disabled'} from the dashboard")
    return jsonify({'success': True, **new_state}), 200


@app.route('/api/database-health', methods=['GET'])
@require_auth
def database_health():
    """Report whether each database file is actually writable (v1.4.2).

    Checking the files directly catches the failure that motivated this endpoint:
    a sudo migration left backend/databases/ owned by root while the service ran
    as a normal user, so three databases silently stopped recording for six weeks.
    The database modules catch their own exceptions and return False, so a caller
    that only watches for exceptions never learns anything — but an unwritable
    file is visible from the filesystem regardless.
    """
    db_dir = Path(__file__).parent / 'databases'
    databases = []
    problems = 0

    try:
        service_uid = os.getuid()
    except Exception:
        service_uid = None

    for db_file in sorted(db_dir.glob('*.db')):
        entry = {'name': db_file.name, 'writable': False,
                 'size_bytes': 0, 'last_modified': None, 'error': None}
        try:
            st = db_file.stat()
            entry['size_bytes'] = st.st_size
            entry['last_modified'] = datetime.fromtimestamp(
                st.st_mtime, timezone.utc).isoformat()
            entry['writable'] = os.access(db_file, os.W_OK)
            if not entry['writable']:
                problems += 1
                entry['error'] = (
                    f"not writable by the service user (uid {service_uid}); "
                    f"file is owned by uid {st.st_uid}. "
                    f"Fix with: sudo chown -R $USER:$USER backend/"
                )
        except Exception as e:
            problems += 1
            entry['error'] = str(e)[:200]
        databases.append(entry)

    # The directory itself must be writable too — SQLite creates journal and WAL
    # files alongside the database.
    dir_writable = os.access(db_dir, os.W_OK) if db_dir.exists() else False
    if not dir_writable:
        problems += 1

    with _db_write_lock:
        failures = {k: dict(v) for k, v in _db_write_failures.items()}

    # v1.4.4: sessions still holding the pre-v1.4.4 clamp value. These are corrected
    # automatically once the node serves that session again; sessions the node has
    # already forgotten keep the truncated amount permanently.
    clamped = None
    try:
        sess_db = db_dir / 'sessions_history.db'
        if sess_db.exists():
            c = sqlite3.connect(str(sess_db), timeout=5)
            clamped = c.execute(
                "SELECT COUNT(*) FROM sessions "
                "WHERE CAST(tokens AS TEXT) = '9223372036854775807'"
            ).fetchone()[0]
            c.close()
    except Exception:
        pass

    return jsonify({
        'healthy': problems == 0 and not failures,
        'directory': str(db_dir),
        'directory_writable': dir_writable,
        'databases': databases,
        'write_failures': failures,
        'clamped_token_rows': clamped,
        'problem_count': problems + len(failures),
    }), 200


@app.route('/api/payment-errors', methods=['GET'])
@require_auth
def get_payment_errors():
    """Hermes causes the node did not recognise, and the sessions they cost.

    v1.4.42. Read-only: it counts two lines in the node's own journal over the
    last 24 hours. Nothing here can fix them — the cause is in the node's
    payment code and the answers come from hermes — but an operator who sees
    "17 sessions lost today" knows to look there instead of at the toolkit.
    """
    return jsonify(MetricsCollector.get_payment_errors_cached()), 200


@app.route('/api/version', methods=['GET'])
def get_version():
    """Return toolkit version — no auth required."""
    return jsonify({'version': APP_VERSION}), 200


def _current_branch():
    """Return the git branch this install is on, defaulting to 'main' (v1.4.0)."""
    cached = getattr(_current_branch, '_cache', None)
    if cached:
        return cached
    branch = 'main'
    try:
        out = subprocess.run(['git', 'rev-parse', '--abbrev-ref', 'HEAD'],
                             capture_output=True, text=True, timeout=5,
                             cwd=str(Path(__file__).resolve().parent.parent))
        name = (out.stdout or '').strip()
        # Detached HEAD reports 'HEAD'; fall back to main in that case.
        if out.returncode == 0 and name and name != 'HEAD':
            branch = name
    except Exception:
        pass
    _current_branch._cache = branch
    return branch


_TOOLKIT_UPDATE = {'result': None, 'at': 0.0, 'refreshing': False}
_TOOLKIT_UPDATE_LOCK = Lock()


# v1.4.68: the branches an operator may choose on the dashboard. update.sh and the
# auto-update wrapper accept exactly these two words and nothing else, because the
# choice is read from config/setup.json by a script that runs as root.
UPDATE_BRANCHES = ('main', 'dev')


def _wanted_branch():
    """The branch chosen on this install's dashboard (setup.json 'update_branch'),
    or None. Read from disk each time: update.sh may have switched meanwhile."""
    try:
        b = json.loads(setup_config_path.read_text()).get('update_branch')
    except Exception:
        return None
    return b if b in UPDATE_BRANCHES else None


def _branch_version(branch):
    """VERSION of a branch on GitHub, or None when it cannot be read."""
    import urllib.request as _ur
    url = (f'https://raw.githubusercontent.com/IanJohnsons/mysterium-toolkit/'
           f'{branch}/VERSION')
    req = _ur.Request(url, headers={'User-Agent': 'mysterium-toolkit'})
    with _ur.urlopen(req, timeout=5) as resp:
        return resp.read().decode().strip() or None


def _toolkit_update_fetch():
    """Read the VERSION file of the branch this install follows and compare.

    v1.4.68: when a different branch was chosen on the dashboard, that branch is
    the one compared. The switch is offered as an update even at the same version
    number (the code differs), but never when the chosen branch is behind what
    runs now — that would be a downgrade, and nothing checks that older code can
    read a database a newer version already migrated. update.sh refuses it too."""
    current = _current_branch()
    wanted = _wanted_branch()
    pending = bool(wanted and wanted != current)
    target = wanted if pending else current
    base = {'current': APP_VERSION, 'branch': current, 'target_branch': target,
            'switch_pending': pending, 'switch_blocked': False}
    try:
        latest = _branch_version(target)
        newer = _version_newer(latest, APP_VERSION)
        if pending:
            blocked = _version_newer(APP_VERSION, latest) or not _parse_node_version(latest)
            return {**base, 'latest': latest, 'switch_blocked': blocked,
                    'up_to_date': blocked, 'update_available': not blocked}
        return {**base, 'latest': latest, 'up_to_date': not newer, 'update_available': newer}
    except Exception as e:
        return {**base, 'latest': None, 'up_to_date': True,
                'update_available': False, 'error': str(e)[:80]}


def _toolkit_update_status(block=True):
    """This install's update status for its own branch, cached five minutes.

    v1.4.58: one function for /api/update-check and the fleet peer data, and
    compared as versions (an install ahead of its branch's VERSION file is not
    told to "update" back). block=False (the peer path, polled by a fleet master)
    never waits on GitHub: a stale cache refreshes in the background and the last
    known answer — or None before the first one — is returned."""
    with _TOOLKIT_UPDATE_LOCK:
        res, age = _TOOLKIT_UPDATE['result'], time.time() - _TOOLKIT_UPDATE['at']
        fresh = res is not None and age < 300
        if fresh:
            return dict(res)
        if not block:
            if not _TOOLKIT_UPDATE['refreshing']:
                _TOOLKIT_UPDATE['refreshing'] = True
                Thread(target=_toolkit_update_refresh, daemon=True, name='toolkit-update-check').start()
            return dict(res) if res else None
    return _toolkit_update_refresh()


def _toolkit_update_refresh():
    result = _toolkit_update_fetch()
    with _TOOLKIT_UPDATE_LOCK:
        _TOOLKIT_UPDATE.update(result=result, at=time.time(), refreshing=False)
    return dict(result)


@app.route('/api/update-check', methods=['GET'])
def check_for_update():
    """Check if a newer version is available on GitHub, for the branch this
    install is checked out on — cached 5 minutes. No auth token required.

    v1.4.0: the branch used to be hardcoded to main. An install running a test
    branch then permanently reported an update, because main carries a different
    version number. Reading the branch from git keeps testing quiet without having
    to disable the auto-update timer.

    v1.4.85: ?refresh=1 skips the five-minute cache, at most once per 30 seconds.
    A fleet master that sees a new version asks every node to look again, so the
    "update available" tag appears on all cards together instead of one by one.
    """
    if request.args.get('refresh') == '1':
        with _TOOLKIT_UPDATE_LOCK:
            age = time.time() - _TOOLKIT_UPDATE['at']
        if age >= 30:
            return jsonify(_toolkit_update_refresh()), 200
    return jsonify(_toolkit_update_status()), 200


_BRANCH_VERSIONS = {'result': None, 'at': 0.0}


def _tracked_changes():
    """Files with local changes git tracks (they would block a checkout), or None
    when git could not be asked."""
    try:
        out = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'],
                             capture_output=True, text=True, timeout=10,
                             cwd=str(Path(__file__).resolve().parent.parent))
    except Exception as e:
        logger.warning(f'toolkit/branch: git status failed: {e}')
        return None
    if out.returncode != 0:
        logger.warning(f'toolkit/branch: git status exit {out.returncode}: {out.stderr.strip()[:120]}')
        return None
    return [ln[3:] for ln in out.stdout.splitlines() if ln.strip()]


@app.route('/toolkit/branch', methods=['GET', 'POST'])
@require_auth
def toolkit_branch():
    """The branch this install follows for updates (v1.4.68).

    GET: the branch checked out now, the one chosen (if any), and the VERSION of
    each choosable branch on GitHub (cached 5 minutes).

    POST {"branch": "main"|"dev"}: records the choice in setup.json and changes
    nothing else. The switch itself happens in update.sh, at the next update (the
    Update button or the hourly timer): it fetches the branch, checks it out as the
    operator and installs it like any update. A git checkout from here would change
    the VERSION file under a running process, and the timer compares that file —
    it would then report "already on" and never install the code that is on disk.

    Refused: a branch behind the running version (a downgrade, see
    _toolkit_update_fetch), a branch whose VERSION cannot be read, and local
    changes to tracked files (they would block the checkout).

    Deliberately not in the fleet proxy allow-list: an install's branch is chosen
    on that install's own dashboard, not by a fleet master."""
    current = _current_branch()
    if request.method == 'GET':
        now = time.time()
        if _BRANCH_VERSIONS['result'] is None or now - _BRANCH_VERSIONS['at'] > 300:
            versions = {}
            for b in UPDATE_BRANCHES:
                try:
                    versions[b] = _branch_version(b)
                except Exception as e:
                    logger.warning(f'toolkit/branch: VERSION of {b} not readable: {e}')
                    versions[b] = None
            _BRANCH_VERSIONS.update(result=versions, at=now)
        changes = _tracked_changes()
        return jsonify({'current': current, 'wanted': _wanted_branch(),
                        'running': APP_VERSION, 'branches': list(UPDATE_BRANCHES),
                        'versions': dict(_BRANCH_VERSIONS['result']),
                        'local_changes': changes}), 200

    body = request.get_json(silent=True) or {}
    branch = str(body.get('branch', '')).strip()
    if branch not in UPDATE_BRANCHES:
        return jsonify({'ok': False, 'error': f'branch must be one of: {", ".join(UPDATE_BRANCHES)}'}), 400
    if branch != current:
        try:
            target_version = _branch_version(branch)
        except Exception as e:
            return jsonify({'ok': False, 'error': f'Could not read the VERSION of {branch} on GitHub '
                                                  f'({str(e)[:80]}) — nothing was changed.'}), 503
        if not _parse_node_version(target_version):
            return jsonify({'ok': False, 'error': f'The VERSION of {branch} is not a version number '
                                                  f'({target_version!r}) — nothing was changed.'}), 503
        if _version_newer(APP_VERSION, target_version):
            return jsonify({'ok': False, 'error': (
                f'{branch} is at v{target_version} and this install runs v{APP_VERSION}. '
                f'Switching would install older code over data a newer version may already '
                f'have changed. Choose {branch} again once it reaches v{APP_VERSION}.')}), 409
        changes = _tracked_changes()
        if changes is None:
            return jsonify({'ok': False, 'error': 'git status could not be read in the install '
                                                  'directory — nothing was changed.'}), 500
        if changes:
            return jsonify({'ok': False, 'error': (
                'Local changes to tracked files would block the switch: '
                + ', '.join(changes[:5]) + (' …' if len(changes) > 5 else '')
                + '. Inspect them with git status --short.')}), 409

    def _set(d):
        if branch == current:
            # Back to the branch already checked out: no switch is pending.
            if 'update_branch' not in d:
                return False
            d.pop('update_branch', None)
        else:
            if d.get('update_branch') == branch:
                return False
            d['update_branch'] = branch
    try:
        _update_setup_json(_set)
    except Exception as e:
        logger.error(f'toolkit/branch: could not write setup.json: {e}')
        return jsonify({'ok': False, 'error': f'Could not save the choice: {e}'}), 500
    with _TOOLKIT_UPDATE_LOCK:
        _TOOLKIT_UPDATE['at'] = 0.0          # the next update check reads the new target
    log_result(f'Update branch: {branch} chosen on the dashboard (checked out: {current})')
    if branch == current:
        msg = f'This install stays on {branch}; no switch is pending.'
    else:
        msg = (f'Saved. The next update switches this install from {current} to {branch} '
               f'and restarts the toolkit — use the update button, or leave it to the hourly '
               f'auto-update if that is on.')
    return jsonify({'ok': True, 'current': current, 'wanted': None if branch == current else branch,
                    'message': msg}), 200


def _parse_node_version(v):
    """'1.39.7', 'v1.39.7', '1.39.7+fix6221', '1.40.0-beta.1' ->
    (major, minor, patch, pre-release or None, build metadata or None), or None."""
    m = re.match(r'^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$',
                 str(v or '').strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5))


def _version_newer(latest, current):
    """True only when `latest` is a newer release than `current` (v1.4.54).

    Semver order: numbers compared as numbers, build metadata (+fix6221)
    ignored, a pre-release ranked below its release. Anything unparseable
    answers False — no update is offered on a guess. Until v1.4.54 this was
    `latest != current` as text: "1.39.7" differed from "1.39.7+fix6221" (an
    install button over a fork build) and from "1.40.0-beta.1" (a downgrade)."""
    lp, cp = _parse_node_version(latest), _parse_node_version(current)
    if not lp or not cp:
        return False
    if lp[:3] != cp[:3]:
        return lp[:3] > cp[:3]
    return cp[3] is not None and lp[3] is None


_node_exec_cache = {'t': 0.0, 'val': None}


def _node_custom_build():
    """The node is running a build other than the packaged release, or None.

    Recognised three ways (v1.4.54; only the first existed in v1.4.47):
      drop_in          the unit's ExecStart points somewhere other than /usr/bin/myst
      version_tag      the node reports build metadata, e.g. 1.39.7+fix6221
      replaced_binary  dpkg -V says /usr/bin/myst differs from the installed package
    The VPS ran its fork copied over /usr/bin/myst, which only the last two see.
    Without systemd or dpkg (Docker, a node started by hand) those checks say
    nothing either way. Cached five minutes."""
    now = time.time()
    if now - _node_exec_cache['t'] < 300:
        return _node_exec_cache['val']
    val = None
    try:
        r = subprocess.run(['systemctl', 'show', 'mysterium-node', '-p', 'ExecStart', '--value'],
                           capture_output=True, text=True, timeout=5)
        m = re.search(r'path=([^ ;]+)', r.stdout or '')
        if r.returncode == 0 and m and m.group(1) not in ('/usr/bin/myst',):
            val = {'binary': m.group(1), 'reason': 'drop_in'}
    except Exception as e:
        logger.debug(f'Node ExecStart not readable: {e}')
    if val is None:
        with metrics_lock:
            live = metrics_cache.get('nodeStatus', {}).get('version', '')
        live = str(live or '').strip().lstrip('v')
        # v1.4.75: dpkg -V first. A binary copied over /usr/bin/myst is what the
        # next start runs too, so it must not be mistaken for a pending restart.
        replaced = False
        try:
            r = subprocess.run(['dpkg', '-V', 'myst'], capture_output=True, text=True, timeout=15)
            # dpkg -V prints one line per file that differs; '5' in the flags
            # column is a changed checksum.
            for line in (r.stdout or '').splitlines():
                if line.rstrip().endswith(' /usr/bin/myst') and '5' in line[:9]:
                    replaced = True
                    break
        except Exception as e:
            logger.debug(f'dpkg -V myst not available: {e}')
        parsed = _parse_node_version(live)
        package = ((_apt_myst_state_cached() or {}).get('installed_full') or '') if not replaced else ''
        if replaced:
            val = {'binary': '/usr/bin/myst', 'reason': 'replaced_binary'}
        elif _restart_pending(live, package):
            val = {'binary': '/usr/bin/myst', 'reason': 'pending_restart',
                   'version': live, 'package': package}
        elif parsed and parsed[4]:
            val = {'binary': '/usr/bin/myst', 'reason': 'version_tag', 'version': live}
    _node_exec_cache.update(t=now, val=val)
    return val


def _restart_pending(running, package):
    """True only when the running node is certainly not the installed package.

    v1.4.75. After a drop-in is removed, ExecStart points at /usr/bin/myst again
    but the old process keeps running until the next start; the card then called
    the official package "a custom build in /usr/bin/myst". Said only when it is
    certain: the x.y.z versions differ, or the package is a PPA build
    (1.39.7+build123+noble) while the process reports its own build tag. A fork
    package against a fork process (1.39.7+fix6221 vs 1.39.7+fix6221.pricecheck)
    cannot be compared reliably — the binary's version string is not the
    package's — so that says nothing."""
    if not running or not package:
        return False
    run_p, pkg_p = _parse_node_version(running), _parse_node_version(_deb_version_short(package))
    if not run_p or not pkg_p:
        return False
    if run_p[:3] != pkg_p[:3]:
        return True
    return bool(re.match(r'^\d+\.\d+\.\d+\+build\d+', package)) and '+' in running


def _custom_build_note(cb):
    """What installing the official release would do on this custom build."""
    if cb.get('reason') == 'pending_restart':
        return (f'The node process still runs {cb["version"]}; the installed package is '
                f'{cb["package"]}. The next node start runs the package. Nothing to install.')
    if cb.get('reason') == 'drop_in':
        return (f'This node runs {cb["binary"]}, not the packaged /usr/bin/myst. Installing the '
                f'official release would replace /usr/bin/myst only; the node would restart on the '
                f'same binary. Update that build the way it was installed.')
    what = f'a custom build ({cb["version"]})' if cb.get('version') else 'a custom build'
    return (f'This node runs {what} in /usr/bin/myst. '
            f'Installing the official release would overwrite it. '
            f'Update that build the way it was installed.')


def _with_custom_build(result):
    """Mark an update-check result for a node running a custom binary."""
    cb = _node_custom_build()
    result['custom_build'] = cb
    if cb:
        result['update_available'] = False
        result['pending_release'] = False
        result['custom_build_note'] = _custom_build_note(cb)
    return result


@app.route('/api/node-update-check', methods=['GET'])
def check_node_update():
    """Check if a newer Mysterium node version is available on GitHub.
    Follows the GitHub releases/latest redirect to extract the tag — no token needed.
    Cached 1 hour. Compares against live node version from nodeStatus.
    """
    _cache = getattr(check_node_update, '_cache', None)
    _cache_time = getattr(check_node_update, '_cache_time', 0)

    now = time.time()
    if _cache is not None and now - _cache_time < 3600:
        # Only the GitHub answer is worth caching for an hour. Everything derived
        # from the node's own state has to be recomputed, or the block describes a
        # machine as it was up to an hour ago.
        #
        # v1.4.8: this used to hand back `current` and `update_available` straight
        # from the cache, so a node that had just been updated to the latest
        # release still carried "↑ 1.39.3 available" next to "Version: 1.39.3" —
        # the update button appeared to have done nothing. The comparison costs
        # nothing; only the network call is expensive.
        fresh = dict(_cache)
        updater_state = _node_self_updater_state()
        fresh['self_updater'] = updater_state
        fresh['self_updating'] = updater_state['state'] == 'on'
        fresh['apt'] = _apt_myst_state_cached()

        with metrics_lock:
            live = metrics_cache.get('nodeStatus', {}).get('version', 'unknown')
        live_n = str(live or '').strip().lstrip('v')
        latest_c = fresh.get('latest')
        fresh['current'] = live_n or 'unknown'
        if latest_c and live_n and live_n != 'unknown':
            newer = _version_newer(latest_c, live_n)
            fresh['update_available'] = newer and fresh.get('_assets_ready') is not False
            fresh['pending_release'] = newer and fresh.get('_assets_ready') is False
        return jsonify(_with_custom_build(fresh)), 200

    latest = None
    try:
        import urllib.request as _ur
        req = _ur.Request(
            'https://github.com/mysteriumnetwork/node/releases/latest',
            headers={'User-Agent': 'mysterium-toolkit'}
        )
        # Don't follow redirect — we just want the Location header
        opener = _ur.build_opener(_ur.HTTPRedirectHandler())
        class _NoFollow(_ur.HTTPRedirectHandler):
            def redirect_request(self, *a, **kw): return None
        no_follow = _ur.build_opener(_NoFollow())
        try:
            no_follow.open(req, timeout=5)
        except Exception as redirect_exc:
            # urllib raises on redirect — extract URL from exception
            loc = getattr(redirect_exc, 'headers', {})
            if hasattr(loc, 'get'):
                url = loc.get('Location', '')
            else:
                url = str(redirect_exc)
            if '/tag/' in url:
                latest = url.split('/tag/')[-1].strip()
    except Exception:
        pass

    # Fallback: direct API call (may be rate-limited without token)
    # v1.4.6: also record whether the release actually carries installable files.
    # A tag on its own is not an available update: 1.39.0 was tagged on 13 August
    # 2026 with zero assets and was not in the PPA either, so the dashboard offered
    # an update that neither `apt` nor node_installer.py could deliver — the installer
    # answers "No .deb found for arch=..." and the operator is left guessing.
    assets_ready = None
    if not latest or assets_ready is None:
        try:
            import urllib.request as _ur2
            req2 = _ur2.Request(
                'https://api.github.com/repos/mysteriumnetwork/node/releases/latest',
                headers={'User-Agent': 'mysterium-toolkit', 'Accept': 'application/vnd.github.v3+json'}
            )
            with _ur2.urlopen(req2, timeout=5) as resp:
                import json as _json
                data = _json.loads(resp.read())
                if not latest:
                    latest = data.get('tag_name', '').lstrip('v')
                _assets = data.get('assets') or []
                assets_ready = any(a.get('name', '').endswith('.deb') for a in _assets)
        except Exception:
            pass

    # Get current node version from live cache
    with metrics_lock:
        current = metrics_cache.get('nodeStatus', {}).get('version', 'unknown')

    def _norm(v):
        """Normalize version string for comparison: strip leading v, whitespace."""
        return str(v or '').strip().lstrip('v')

    current_n = _norm(current)
    latest_n  = _norm(latest) if latest else None

    update_available = bool(
        latest_n and current_n and
        current_n != 'unknown' and
        _version_newer(latest_n, current_n) and
        assets_ready is not False
    )
    # When the tag is newer but nothing is published yet, say that rather than
    # offering a button that cannot work.
    pending_release = bool(
        latest_n and current_n and
        current_n != 'unknown' and
        _version_newer(latest_n, current_n) and
        assets_ready is False
    )

    updater_state = _node_self_updater_state()
    result = {
        'current':          current_n or 'unknown',
        'latest':           latest_n,
        'update_available': update_available,
        'pending_release':  pending_release,
        # Kept for a fleet master proxying a node still on v1.4.6.
        'self_updating':    updater_state['state'] == 'on',
        'self_updater':     updater_state,
        'apt':              _apt_myst_state_cached(),
        # Carried so the cache-hit path above can redo the comparison rather than
        # replaying an hour-old verdict. Underscored: it is bookkeeping, not part
        # of the answer the UI reads.
        '_assets_ready':    assets_ready,
    }
    if not latest_n:
        result['error'] = 'Could not fetch latest version from GitHub'

    check_node_update._cache      = result
    check_node_update._cache_time = now
    return jsonify(_with_custom_build(dict(result))), 200


@app.route('/api/node-update', methods=['POST'])
@require_auth
def node_update():
    """Install a Mysterium node release from GitHub, bypassing APT.

    v1.4.8. The node's own updater only accepts packages from the Mysterium PPA,
    and the PPA can trail the GitHub tags. This is the deliberate override for an
    operator who does not want to wait.

    The GitHub .deb carries the plain version (bin/package_debian --version, e.g.
    1.39.8); the PPA build of the same release carries a build suffix
    (1.39.8+build<N>+<suite>) and dpkg ranks it higher. With myst-updater on, the
    updater therefore installs the same release again once the PPA has it, and
    restarts the node a second time.

    Works for every node in the fleet, not only this machine. The earlier
    is_local_request() gate here came from a wrong picture of how the fleet works:
    it assumed sudo would have to travel between machines. It does not. The master
    proxies the request to the remote toolkit, and that toolkit runs sudo locally,
    against the NOPASSWD entry its own setup.sh wrote. /system/update — the toolkit
    self-update, which is no less invasive — has always worked exactly this way,
    behind @require_auth and nothing else.

    Distribution-agnostic: this route adds no repository, a .deb and dpkg are
    enough, whatever the distribution calls itself.

    The request carries a version number and nothing else — no URL, no file name.
    bin/node_update.sh derives the rest and verifies the SHA256 that GitHub
    publishes per asset before it hands anything to dpkg.
    """
    payload = request.get_json(silent=True) or {}
    version = str(payload.get('version', '')).strip().lstrip('v')
    import re as _re
    if not _re.match(r'^\d+\.\d+\.\d+$', version):
        return jsonify({'ok': False, 'error': 'Invalid version'}), 400

    # v1.4.47: never overwrite around a custom build. The .deb replaces
    # /usr/bin/myst; a unit that starts another binary keeps running that one, so
    # the install would only restart the node and change nothing it runs.
    cb = _node_custom_build()
    if cb:
        return jsonify({'ok': False, 'custom_build': cb,
                        'error': _custom_build_note(cb) + ' Nothing was installed.',
                        'reason': cb.get('reason')}), 409

    script = Path(__file__).parent.parent / 'bin' / 'node_update.sh'
    if not script.exists():
        return jsonify({'ok': False, 'error': 'bin/node_update.sh is missing'}), 500

    try:
        # Invoked directly, not via `sudo bash <script>`: the sudoers entry names
        # this script by path, and bash itself is not in sudoers (since v1.4.64
        # nothing is but the helper and the two update scripts). update.sh sets
        # the executable bit, which a file
        # copied by hand out of a download would otherwise be missing.
        proc = subprocess.run(
            ['sudo', '-n', str(script), version],
            capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        logger.error("Node update to %s timed out after 10 minutes", version)
        return jsonify({'ok': False, 'error': 'Update timed out after 10 minutes'}), 504
    except Exception as e:
        logger.error("Node update to %s could not start: %s", version, e)
        return jsonify({'ok': False, 'error': f'Could not start the update: {e}'}), 500

    # The script reports one JSON object. If it did not, something went wrong
    # before it could — a sudo refusal being the likeliest — and that must be said
    # out loud rather than reported as a generic failure.
    try:
        result = json.loads((proc.stdout or '').strip().split('\n')[-1])
    except Exception:
        detail = (proc.stderr or proc.stdout or '').strip()[-300:]
        if 'password is required' in detail or 'sudo:' in detail:
            detail = ('sudo refused. Re-run ./update.sh on this machine so the '
                      'sudoers entry for node_update.sh is written.')
        logger.error("Node update to %s produced no result: %s", version, detail)
        return jsonify({'ok': False, 'error': detail or 'The update produced no result'}), 500

    if result.get('ok'):
        logger.info("Node updated to %s (%s, verified: %s)",
                    result.get('installed'), result.get('arch'), result.get('verified'))
        # The installed version has changed, so the cached answer is stale.
        check_node_update._cache_time = 0
        _apt_myst_state_cached._time = 0
    else:
        logger.error("Node update to %s failed at stage '%s': %s",
                     version, result.get('stage'), result.get('error'))

    return jsonify(result), 200 if result.get('ok') else 500


@app.route('/system/update', methods=['POST'])
@require_auth
def system_update():
    """Trigger a toolkit self-update.
    Root installs (VPS): runs full update.sh (pip, npm build, restart).
    Non-root installs: update.sh re-runs itself through sudo (v1.4.64; sudoers
    names it), so the same full update runs.
    """
    import subprocess
    try:
        toolkit_dir = str(Path(__file__).parent.parent)
        update_script = str(Path(toolkit_dir) / 'update.sh')

        # Always use logs/update.log — always writable by toolkit user, never /tmp
        logs_dir = Path(toolkit_dir) / 'logs'
        logs_dir.mkdir(exist_ok=True)
        log_file = str(logs_dir / 'update.log')

        # Clean up stale /tmp log files left by older versions (may be root-owned)
        for _stale in ['/tmp/mysterium-toolkit-update.log', '/tmp/myst-toolkit-update.log']:
            try:
                _sp = Path(_stale)
                if _sp.exists() and os.access(_stale, os.W_OK):
                    _sp.unlink()
            except Exception:
                pass

        env = os.environ.copy()
        real_home = env.get('HOME', '')
        if not real_home or real_home == '/':
            try:
                import pwd
                real_home = pwd.getpwuid(os.getuid()).pw_dir
            except Exception:
                real_home = '/root' if os.getuid() == 0 else f'/home/{os.environ.get("USER", "root")}'
        env['HOME'] = real_home

        for candidate in [f'{real_home}/.ssh/github_key', f'{real_home}/.ssh/id_ed25519', f'{real_home}/.ssh/id_rsa']:
            if Path(candidate).exists():
                # v1.4.89: accept-new trusts a host key the first time and refuses a
                # changed one; "no" accepted any key, also a changed one.
                env['GIT_SSH_COMMAND'] = f'ssh -i {candidate} -o StrictHostKeyChecking=accept-new -o BatchMode=yes'
                break

        env['PATH'] = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:' + env.get('PATH', '')

        with open(log_file, 'w') as lf:
            lf.write(f'[toolkit] Update triggered at {time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())}\n')

        is_root = os.getuid() == 0

        # v1.4.89: a non-root install starts the auto-update service through the
        # helper. It used `systemd-run --scope --user`, which needs the user's
        # own systemd session; a system service has none, so the call failed and
        # nothing checked it — the button said "Update started" and only the log's
        # first line appeared. The auto-update service is the unit the hourly
        # timer starts: it runs update.sh in its own cgroup, so stopping this
        # service does not stop the update.
        if not is_root and shutil.which('systemctl'):
            rc, _out, err = _priv.run('update-start', timeout=15)
            with open(log_file, 'a') as lf:
                if rc == 0:
                    lf.write('[toolkit] Started mysterium-toolkit-update.service — its output is in '
                             'the journal: journalctl -u mysterium-toolkit-update -n 50\n')
                else:
                    lf.write(f'[toolkit] Could not start the update: {err.strip() or "rc=" + str(rc)}\n')
            if rc != 0:
                logger.warning(f"system/update: helper update-start failed rc={rc}: {err.strip()[:200]}")
                return jsonify({'success': False,
                                'error': (err.strip() or f'helper returned {rc}')
                                         + ' — run ./update.sh on this machine'}), 200
            logger.info("system/update: started mysterium-toolkit-update.service")
            return jsonify({'success': True, 'message': 'Update started — toolkit will restart shortly'}), 200

        # v1.4.89: no separate container path. It ran only `git pull` and then
        # killed the backend — no Python packages, no frontend build, no helper —
        # and the toolkit has no container image of its own. Inside a container
        # with systemd the paths above and below work as on any machine.
        if is_root:
            # Root install (VPS): run full update.sh — handles git pull, pip, npm build, restart
            cmd = f'sleep 1 && cd {toolkit_dir} && bash {update_script} >> {log_file} 2>&1'
        else:
            # Non-root: run update.sh as the operator. Since v1.4.64 it re-runs
            # itself through `sudo -n` (sudoers names it), and does git, pip and
            # npm as the operator again (_as_user), with their SSH key.
            cmd = f'sleep 1 && cd {toolkit_dir} && bash {update_script} >> {log_file} 2>&1'

        # Use systemd-run --scope to run update.sh in its own cgroup.
        # Without this, update.sh inherits the mysterium-toolkit service cgroup.
        # When systemctl stop mysterium-toolkit is called inside update.sh,
        # systemd kills ALL processes in the cgroup (KillMode=control-group default),
        # including update.sh itself — causing the update to abort at the restart step.
        # A user install without systemd (handled above when it has systemd)
        # starts update.sh directly, in a session of its own.
        try:
            if not is_root:
                raise RuntimeError('no systemd scope for a user install')
            launcher = ['systemd-run', '--scope', '-u', 'mysterium-toolkit-update',
                        'bash', '-c', cmd]
            subprocess.Popen(launcher, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            # Fallback if systemd-run is unavailable
            subprocess.Popen(['bash', '-c', cmd], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        logger.info(f"system/update: launched ({'root' if is_root else 'non-root git pull+restart'})")
        return jsonify({'success': True, 'message': 'Update started — toolkit will restart shortly'}), 200
    except Exception as e:
        logger.error(f"system/update error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 200
@app.route('/system/update/status', methods=['GET'])
@require_auth
def system_update_status():
    """Return last lines of the update log so the UI can show progress."""
    try:
        toolkit_dir = str(Path(__file__).parent.parent)
        log_file = Path(toolkit_dir) / 'logs' / 'update.log'
        if not log_file.exists():
            return jsonify({'log': 'No update log found.', 'done': True}), 200
        content = log_file.read_text(errors='replace')
        lines = content.strip().split('\n')
        # Return last 30 lines
        recent = '\n'.join(lines[-30:])
        # Detect if done (restart line or error)
        # v1.4.70: a run refused because another update holds the lock is done too.
        done = any(x in content for x in ['✓ Backend restarted', 'failed to restart', 'git pull failed',
                                          '✓ Done', 'Another update is already running'])
        return jsonify({'log': recent, 'done': done}), 200
    except Exception as e:
        return jsonify({'log': str(e), 'done': True}), 200


# v1.4.66: the decorator was lost in v1.0.10, so /health answered 404 while a
# lightweight node still names it in its own index answer.
@app.route('/health', methods=['GET'])
def health():
    """Health check - no auth required"""
    with metrics_lock:
        has_cache = bool(metrics_cache)

    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat(),
        'node_connected': node_status['connected'],
        # node_error left out: the route answers without credentials, and the
        # error text can carry internal addresses.
        'has_metrics': has_cache
    }), 200


@app.route('/status', methods=['GET'])
@require_auth
def get_status():
    """Node status"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('nodeStatus', {})), 200


@app.route('/earnings', methods=['GET'])
@require_auth
def get_earnings():
    """MYST earnings"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('earnings', {})), 200


@app.route('/bandwidth', methods=['GET'])
@require_auth
def get_bandwidth():
    """Bandwidth metrics"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('bandwidth', {})), 200


@app.route('/clients', methods=['GET'])
@require_auth
def get_clients():
    """Connected clients"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('clients', {})), 200


@app.route('/performance', methods=['GET'])
@require_auth
def get_performance():
    """Performance metrics"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('performance', {})), 200


@app.route('/resources', methods=['GET'])
@require_auth
def get_resources():
    """System resources"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('resources', {})), 200


@app.route('/firewall', methods=['GET'])
@require_auth
def get_firewall():
    """Firewall status"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('firewall', {})), 200


@app.route('/firewall/remove-legacy-ports', methods=['POST'])
@require_auth
def remove_legacy_ports():
    """Remove ports 1194 (OpenVPN) and 51820 (WireGuard standard) from firewall.
    These were opened by older toolkit setup versions but are not needed by Mysterium node.
    Mysterium uses WireGuard over UDP 10000-60000 via NAT hole punching only.
    """
    try:
        removed = []
        errors = []
        LEGACY = [('1194', 'udp'), ('1194', 'tcp'), ('51820', 'udp')]

        def _run(*args):
            argv = list(args)
            return _priv.firewall(argv, timeout=5)[0] == 0

        # Try ufw first
        ufw_active = False
        try:
            r = _priv.run_read([_priv.ROOT, 'ufw', 'status'], timeout=3)
            if r.returncode != 0:
                r = subprocess.run(['ufw', 'status'], capture_output=True, timeout=3, text=True)
            ufw_active = r.returncode == 0 and 'active' in r.stdout.lower()
        except Exception:
            pass

        if ufw_active:
            for port, proto in LEGACY:
                if _run('ufw', 'delete', 'allow', f'{port}/{proto}'):
                    removed.append(f'{port}/{proto} (ufw)')
                if _run('ufw', 'delete', 'allow', f'{port}'):
                    removed.append(f'{port} (ufw)')

        # Try iptables-legacy
        for ipt in ['iptables-legacy', 'iptables']:
            try:
                r = subprocess.run(['which', ipt], capture_output=True, timeout=3, text=True)
                if r.returncode != 0:
                    continue
                for port, proto in LEGACY:
                    # Check and delete all matching INPUT rules
                    for _ in range(10):
                        _lst = [ipt, '-L', 'INPUT', '-n', '--line-numbers']
                        ok, output = (True, _priv.firewall(_lst,
                                                           timeout=5)[1]), None
                        found = False
                        for line in ok[1].split('\n'):
                            parts = line.split()
                            if not parts or not parts[0].isdigit():
                                continue
                            if f'dpt:{port}' in line and proto in line:
                                _run(ipt, '-D', 'INPUT', parts[0])
                                removed.append(f'{port}/{proto} ({ipt})')
                                found = True
                                break
                        if not found:
                            break
            except Exception as e:
                errors.append(str(e))

        # Invalidate firewall cache
        with metrics_lock:
            if 'firewall' in metrics_cache:
                del metrics_cache['firewall']

        if not removed:
            return jsonify({'ok': True, 'removed': [], 'message': 'No legacy ports found — firewall is already clean'}), 200

        return jsonify({
            'ok': True,
            'removed': removed,
            'message': f"Removed legacy ports: {', '.join(removed)}",
        }), 200
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/cleanup', methods=['POST'])
@require_auth
def firewall_cleanup():
    """Clean up Mysterium FORWARD rule duplicates.

    1. If a MYSTERIUM-FORWARD chain exists (created by older toolkit versions):
       migrate its rules back to FORWARD, remove the jump rule, delete the chain.
    2. Deduplicate 10.182.x.x FORWARD rules in-place — keep first, remove rest.

    This restores correct Mysterium-managed state and removes accumulated duplicates.
    Safe: only touches 10.182.x.x FORWARD rules and the MYSTERIUM-FORWARD chain.
    """
    try:
        ipt_bin = None
        for candidate in ['iptables-legacy', 'iptables']:
            try:
                r = subprocess.run(['which', candidate], capture_output=True, timeout=3, text=True)
                if r.returncode == 0:
                    ipt_bin = candidate.strip()
                    break
            except Exception:
                pass

        if not ipt_bin:
            return jsonify({'ok': False, 'error': 'iptables not found'}), 200

        def _ipt(*args):
            argv = [ipt_bin] + list(args)
            rc, out, _ = _priv.firewall(argv, timeout=5)
            return rc == 0, out

        actions = []

        # Step 1: Migrate MYSTERIUM-FORWARD chain back if it exists (old toolkit versions created this)
        chain_exists, _ = _ipt('-L', 'MYSTERIUM-FORWARD', '-n')
        if chain_exists:
            # Read rules from MYSTERIUM-FORWARD chain
            ok, mf_output = _ipt('-L', 'MYSTERIUM-FORWARD', '-n')
            migrated = 0
            if ok:
                for line in mf_output.split('\n'):
                    parts = line.split()
                    if not parts or parts[0] in ('Chain', 'target', ''):
                        continue
                    # Re-add rules to FORWARD chain
                    if len(parts) >= 4:
                        src = parts[2] if parts[2] != '0.0.0.0/0' else None
                        dst = parts[3] if len(parts) > 3 and parts[3] != '0.0.0.0/0' else None
                        if src and '10.182.' in src:
                            ok2, _ = _ipt('-A', 'FORWARD', '-s', src, '-j', 'ACCEPT')
                            if ok2: migrated += 1
                        elif dst and '10.182.' in dst:
                            ok2, _ = _ipt('-A', 'FORWARD', '-d', dst, '-j', 'ACCEPT')
                            if ok2: migrated += 1

            # Remove jump rule from FORWARD → MYSTERIUM-FORWARD
            _ipt('-D', 'FORWARD', '-j', 'MYSTERIUM-FORWARD')
            # Flush and delete the chain
            _ipt('-F', 'MYSTERIUM-FORWARD')
            _ipt('-X', 'MYSTERIUM-FORWARD')
            actions.append(f'Removed MYSTERIUM-FORWARD chain (migrated {migrated} rules back to FORWARD)')
            logger.info(f"firewall/cleanup: removed MYSTERIUM-FORWARD chain, migrated {migrated} rules back")

        # Step 2: Read current FORWARD rules and deduplicate 10.182.x.x entries in-place
        ok, output = _ipt('-L', 'FORWARD', '-n', '--line-numbers')
        if not ok:
            return jsonify({'ok': False, 'error': 'Cannot read FORWARD rules — check sudo permissions'}), 200

        seen_sigs = set()
        to_delete = []
        for line in output.split('\n'):
            parts = line.split()
            if not parts or not parts[0].isdigit():
                continue
            line_num = int(parts[0])
            rule_str = ' '.join(parts[1:])
            if '10.182.' not in rule_str:
                continue
            if rule_str in seen_sigs:
                to_delete.append(line_num)
            else:
                seen_sigs.add(rule_str)

        removed = 0
        for line_num in sorted(to_delete, reverse=True):
            ok2, _ = _ipt('-D', 'FORWARD', str(line_num))
            if ok2:
                removed += 1

        if removed:
            actions.append(f'Removed {removed} duplicate FORWARD rules (in-place dedup)')
            logger.info(f"firewall/cleanup: removed {removed} duplicate FORWARD rules")

        if not actions:
            return jsonify({'ok': True, 'removed': 0, 'message': 'No issues found — firewall is clean'}), 200

        return jsonify({
            'ok': True,
            'removed': removed,
            'actions': actions,
            'message': f"Cleanup complete: {'; '.join(actions)}",
        }), 200

    except Exception as e:
        logger.error(f"firewall/cleanup error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/fail2ban/unban', methods=['POST'])
@require_auth
def fail2ban_unban():
    """Unban an IP from a specific fail2ban jail."""
    try:
        data = request.get_json() or {}
        jail = data.get('jail', '').strip()
        ip   = data.get('ip', '').strip()
        if not jail or not ip:
            return jsonify({'ok': False, 'error': 'jail and ip required'}), 200
        # Basic validation
        import re as _re
        if not _re.match(r'^[\w\-]+$', jail):
            return jsonify({'ok': False, 'error': 'invalid jail name'}), 200
        if not _re.match(r'^[\d\.:a-fA-F]+$', ip):
            return jsonify({'ok': False, 'error': 'invalid IP address'}), 200
        _cmd = ['fail2ban-client', 'set', jail, 'unbanip', ip]
        if _priv.run('f2b-set', jail, 'unbanip', ip, timeout=5)[0] == 0:
            logger.info(f"fail2ban: unbanned {ip} from {jail}")
            return jsonify({'ok': True, 'message': f'Unbanned {ip} from {jail}'}), 200
        return jsonify({'ok': False, 'error': 'fail2ban-client unban failed'}), 200
    except Exception as e:
        logger.error(f"fail2ban/unban error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 200


# fail2ban reads jail.d/*.conf alphabetically and merges them per key, not per
# section: a later file overrides only the keys it sets and leaves the rest. That
# is why the toolkit's own `backend` and `logpath` survive another product's
# `[DEFAULT] backend = systemd` — an explicit key in the jail always beats a
# default. But `port` does not survive a later file that sets it, and one node
# ended up with 4050 and 4449 in its dashboard jail because of exactly that. A
# ban there blocks TequilAPI and the node UI, and 4050 is where a fleet master
# queries the node.
#
# Hence the zz- prefix: it sorts after sg-, serverguardian.conf and anything
# else likely to share this directory. It is a race that a file named zzz- would
# win, but the alternative is editing another product's files, which is exactly
# what we object to when it is done to us.
TOOLKIT_JAIL_FILE   = '/etc/fail2ban/jail.d/zz-mysterium-toolkit.conf'
# Written by versions up to v1.4.17. Removed when the new file is written, but
# only when it still carries the toolkit's own header — see _f2b_cleanup_legacy_file.
TOOLKIT_JAIL_FILE_LEGACY = '/etc/fail2ban/jail.d/mysterium-toolkit.conf'
TOOLKIT_JAIL_LOCAL  = '/etc/fail2ban/jail.local'                     # legacy — only read to clean up the old managed block on migration
TOOLKIT_FILTER_FILE = '/etc/fail2ban/filter.d/mysterium-dashboard.conf'
TOOLKIT_BLOCK_START = '# --- Mysterium Toolkit managed jails ---'
TOOLKIT_BLOCK_END   = '# --- End Mysterium Toolkit ---'
# Jails the toolkit is allowed to create/modify. NEVER touch sshd, recidive or any
# other system jail — the toolkit only protects its own dashboard port.
TOOLKIT_JAIL_NAMES  = {'mysterium-dashboard'}


def _f2b_get_toolkit_jail_names():
    """Return the set of jail names in the toolkit's standalone jail.d file.
    The whole file is toolkit-owned, so every section in it is a toolkit jail."""
    import re as _re
    if not os.path.exists(TOOLKIT_JAIL_FILE):
        return set()
    try:
        raw = open(TOOLKIT_JAIL_FILE).read()
    except Exception:
        return set()
    return set(_re.findall(r'^\[([^\]]+)\]', raw, _re.MULTILINE))


def _f2b_cleanup_legacy_jail_local():
    """Migration: remove the old toolkit-managed block from jail.local.

    Earlier versions wrote toolkit jails into a delimited block inside
    /etc/fail2ban/jail.local. We now use a standalone jail.d file, so the old
    block must be stripped to avoid duplicate jail definitions. User content
    outside the block is preserved untouched. Safe to call repeatedly."""
    if not os.path.exists(TOOLKIT_JAIL_LOCAL):
        return
    try:
        raw = open(TOOLKIT_JAIL_LOCAL).read()
    except Exception:
        return
    if TOOLKIT_BLOCK_START not in raw or TOOLKIT_BLOCK_END not in raw:
        return  # nothing to migrate
    try:
        bi = raw.index(TOOLKIT_BLOCK_START)
        ei = raw.index(TOOLKIT_BLOCK_END) + len(TOOLKIT_BLOCK_END)
        cleaned = (raw[:bi].rstrip('\n') + '\n' + raw[ei:].lstrip('\n')).strip() + '\n'
        if not cleaned.strip():
            cleaned = ''  # file had only our block — leave it empty
        # The helper strips the block itself.
        if _priv.run('f2b-jail-local-strip', timeout=5)[0] == 0:
            logger.info('fail2ban: migrated — removed legacy toolkit block from jail.local')
            return
    except Exception as e:
        logger.warning(f'jail.local migration skipped: {e}')


def _f2b_read_conf(path):
    """Parse a fail2ban conf file into {jail_name: {key: value}}."""
    import configparser
    cp = configparser.ConfigParser(strict=False)
    try:
        cp.read(path)
    except Exception:
        return {}
    result = {}
    for section in cp.sections():
        result[section] = dict(cp[section])
    return result


def _f2b_effective_defaults():
    """Merge every [DEFAULT] section fail2ban reads, in its own order.

    fail2ban does not treat [DEFAULT] as file-local: it merges the sections from
    jail.conf, jail.d/*.conf (alphabetically) and jail.local, and a jail inherits
    the result unless it sets the key itself. That is how one tool's [DEFAULT]
    reaches into another tool's jail, so any judgement about a jail has to be
    made against the merged values rather than the file the jail lives in.
    """
    import configparser
    import glob as _glob
    merged = {}
    for fpath in (['/etc/fail2ban/jail.conf']
                  + sorted(_glob.glob('/etc/fail2ban/jail.d/*.conf'))
                  + ['/etc/fail2ban/jail.local']):
        if not os.path.exists(fpath):
            continue
        # configparser keeps [DEFAULT] out of sections() and in defaults(), so
        # reading it through _f2b_read_conf() would always come back empty — and
        # would look like it worked, because configparser silently copies the
        # defaults of a file into that same file's sections. That hides the case
        # this function exists for: one file's [DEFAULT] reaching another file's
        # jail, which is exactly what fail2ban does.
        cp = configparser.ConfigParser(strict=False)
        try:
            cp.read(fpath)
        except Exception:
            continue
        if cp.defaults():
            merged.update(dict(cp.defaults()))
    return merged


def _f2b_find_foreign_jail(jail_name):
    """Locate a jail definition that is NOT in the toolkit's own file.

    Returns (path, values) or (None, {}). Used to tell "our jail is missing"
    apart from "someone else took our jail name over", which need opposite
    advice: recreating our file in the second case produces two definitions of
    one jail, and fail2ban reads jail.d alphabetically, so the other tool's file
    keeps winning while the toolkit reports success.

    When several files define the same jail, the last one wins — that is the one
    whose values fail2ban actually applies, so that is the one reported. The full
    list is returned separately because two files defining one jail is itself
    worth saying out loud.
    """
    import glob as _glob
    winner, vals, all_files = None, {}, []
    for fpath in sorted(_glob.glob('/etc/fail2ban/jail.d/*.conf')) + ['/etc/fail2ban/jail.local']:
        if fpath == TOOLKIT_JAIL_FILE or not os.path.exists(fpath):
            continue
        try:
            data = _f2b_read_conf(fpath)
        except Exception:
            continue
        if jail_name in data:
            all_files.append(fpath)
            winner = fpath
            vals.update(data[jail_name])
    return winner, vals, all_files


def _f2b_health():
    """Distinguish between fail2ban failure modes (v1.4.2).

    _f2b_all_jails() returns an empty dict when fail2ban-client fails, which is
    indistinguishable from a working install with no jails. On one node fail2ban
    was dead for six hours and the toolkit jail had never been written at all,
    and the dashboard showed the same empty list it shows when everything is fine.

    Returns a status of: not_installed, not_running, filter_missing,
    jail_missing, jail_foreign, jail_not_loaded, or ok.
    """
    filter_path = Path('/etc/fail2ban/filter.d/mysterium-dashboard.conf')
    jail_path = Path('/etc/fail2ban/jail.d/mysterium-toolkit.conf')

    result = {
        'status': 'unknown', 'healthy': False, 'message': '',
        'service_running': False,
        'filter_exists': filter_path.exists(),
        'jail_file_exists': jail_path.exists(),
        'jail_loaded': False,
        'active_jails': [],
    }

    if not shutil.which('fail2ban-client'):
        result.update(status='not_installed',
                      message='fail2ban is not installed — the dashboard has no brute-force protection')
        return result

    out, rc = None, 1
    for pfx in ([], [_priv.ROOT]):
        try:
            r = _priv.run_read(pfx + ['fail2ban-client', 'status'], timeout=5)
            rc, out = r.returncode, (r.stdout or '') + (r.stderr or '')
            if rc == 0:
                break
        except Exception as e:
            out = str(e)

    if rc != 0:
        result.update(
            status='not_running',
            message='fail2ban is installed but not running — the dashboard is unprotected. '
                    'Check: sudo systemctl status fail2ban')
        if out and 'socket' in out.lower():
            result['detail'] = 'fail2ban-client cannot reach the server socket'
        return result

    result['service_running'] = True
    for line in out.splitlines():
        if 'Jail list:' in line:
            result['active_jails'] = [n.strip() for n in
                                      line.split(':', 1)[1].strip().split(',') if n.strip()]
            break

    result['jail_loaded'] = 'mysterium-dashboard' in result['active_jails']

    # A filter that cannot match anything is worse than a missing one: the jail
    # loads, reports zero bans, and looks like working protection.
    if result['filter_exists']:
        try:
            _f = filter_path.read_text()
            if 'Auth failed from' not in _f:
                result.update(
                    status='filter_outdated', healthy=False,
                    message='The fail2ban filter is the pre-v1.4.4 version, which matches a '
                            'web-server access log the dashboard no longer produces. The jail '
                            'is loaded but detects nothing. Run ./update.sh to replace it.')
                return result
        except Exception:
            pass

    if not result['filter_exists']:
        result.update(status='filter_missing',
                      message='The mysterium-dashboard filter is missing, so fail2ban skips the jail. '
                              'Re-run setup with sudo to recreate it.')
    elif not result['jail_file_exists'] and result['jail_loaded']:
        # Our file is gone but the jail runs, so another tool defines it.
        #
        # Until v1.4.18 this only reported the situation, on the reasoning that
        # writing our file back would create two definitions of one jail and the
        # other file would keep winning. That reasoning was half right. fail2ban
        # merges jail.d per key, not per section: an explicit `backend` and
        # `logpath` in our file beat another product's `[DEFAULT]`, and only the
        # keys the later file also sets — `port`, in practice — are lost. With
        # the zz- prefix even that one is ours again.
        #
        # So the file is written back rather than described. A node operator who
        # has never heard of the other product still gets a working jail, which
        # is the whole point of the button being in this dashboard.
        fpath, vals, all_files = _f2b_find_foreign_jail('mysterium-dashboard')
        defaults = _f2b_effective_defaults()
        owner = os.path.basename(fpath) if fpath else 'an unknown file'
        result['foreign_jail_file'] = fpath or ''
        result['foreign_jail_files'] = all_files
        problems = []

        # The node's own ports must never end up in a dashboard brute-force jail.
        # A ban then blocks TequilAPI and the node UI for that address, and 4050
        # is exactly where a fleet master queries the node.
        port_raw = (vals.get('port') or '')
        ports = {p.strip() for p in port_raw.replace(',', ' ').split() if p.strip()}
        node_ports = sorted(ports & {'4050', '4449'})
        if node_ports:
            problems.append(
                'it covers Mysterium port(s) ' + ', '.join(node_ports) +
                ' — a ban there blocks TequilAPI and the node UI, not just the dashboard')

        # Where the jail reads from is decided by the merged [DEFAULT] unless the
        # jail sets `backend` itself, so checking the jail's own lines is not
        # enough. A systemd backend needs a journalmatch; a file backend needs a
        # logpath. Either one missing leaves a jail that loads, reports zero bans
        # and protects nothing.
        backend = (vals.get('backend') or defaults.get('backend') or 'auto').strip().lower()
        result['effective_backend'] = backend
        if backend == 'systemd':
            if not (vals.get('journalmatch') or defaults.get('journalmatch') or '').strip():
                problems.append(
                    'it runs on the systemd backend with no journalmatch, so it monitors '
                    'nothing at all — and the toolkit writes its auth failures to '
                    'logs/backend.log, not to the journal')
        elif not (vals.get('logpath') or defaults.get('logpath') or '').strip():
            problems.append('it sets no logpath on a file backend, so it has nothing to read')

        if len(all_files) > 1:
            problems.append(
                'it is defined in ' + str(len(all_files)) + ' files (' +
                ', '.join(os.path.basename(f) for f in all_files) +
                ') — the alphabetically last one wins')

        result.update(
            status='jail_foreign', healthy=False,
            message=f'The mysterium-dashboard jail is defined by {owner}, not by the toolkit. '
                    'Settings changed here have no effect on it.'
                    + (' Problems: ' + '; '.join(problems) + '.' if problems else ''))
        result['recommendation'] = (
            f'Use Repair in the Security tab to write the toolkit jail file. It takes '
            f'back backend, logpath and port; {owner} keeps whatever other keys it sets.')
        result['repairable'] = True
    elif not result['jail_file_exists']:
        result.update(status='jail_missing',
                      message='The toolkit jail file is missing, so nothing enforces the '
                              'dashboard rules.')
        result['recommendation'] = 'Use Repair in the Security tab to write it back.'
        result['repairable'] = True
    elif not result['jail_loaded']:
        result.update(status='jail_not_loaded',
                      message='The jail files exist but fail2ban has not loaded the jail. '
                              'Check: sudo journalctl -u fail2ban -n 20')
    else:
        result.update(status='ok', healthy=True,
                      message='fail2ban is running and the mysterium-dashboard jail is active')

    return result


def _f2b_default_jail():
    """The jail definition the toolkit owns.

    One place, so the installer, the repair route and any future caller cannot
    drift apart. `backend` is written explicitly on purpose — fail2ban hands a
    jail the merged `[DEFAULT]` for every key the jail does not set itself, and
    another product writing `backend = systemd` there silently moves this jail
    from the log file to the journal, where the toolkit writes nothing.
    """
    return [{
        'name':     'mysterium-dashboard',
        'enabled':  True,
        'port':     str(PORT),
        'filter':   'mysterium-dashboard',
        'logpath':  str(Path(__file__).parent.parent / 'logs' / 'backend.log'),
        'maxretry': 5,
        'bantime':  86400,
        'findtime': 600,
    }]


@app.route('/firewall/fail2ban/repair', methods=['POST'])
@require_auth
def fail2ban_repair():
    """Write the toolkit's jail file back and reload fail2ban.

    This is the button behind a jail_missing or jail_foreign status. It writes
    only the toolkit's own file: no other product's config is touched, and no
    system jail is created. What it takes back is backend, logpath and port —
    the three keys that decide whether the jail reads anything at all.
    """
    if not FAIL2BAN_MANAGED:
        return jsonify({
            'ok': False,
            'error': 'fail2ban_managed is disabled — the toolkit is read-only for fail2ban',
        }), 200
    if not shutil.which('fail2ban-client'):
        return jsonify({'ok': False, 'error': 'fail2ban is not installed'}), 200
    try:
        written = _f2b_write_toolkit_conf(_f2b_default_jail())
        if not written:
            return jsonify({'ok': False,
                            'error': 'Could not write the jail file — check sudo access'}), 200
        reloaded = _f2b_reload()
        health = _f2b_health()
        return jsonify({
            'ok': True,
            'reloaded': reloaded,
            'jail_file': TOOLKIT_JAIL_FILE,
            'status': health.get('status'),
            'message': health.get('message'),
            # A reload that fails leaves the file correct and the daemon stale,
            # which is worth saying rather than reporting a clean success.
            'note': None if reloaded else 'File written, but fail2ban did not reload — '
                                          'restart it to apply.',
        }), 200
    except Exception as e:
        logger.error(f'fail2ban repair failed: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


def _f2b_all_jails():
    """Return all jails using fail2ban-client as primary source (works on all distros)."""
    import glob as _glob, os as _os
    jails = {}

    # PRIMARY: get active jail list from fail2ban-client
    jail_names = []
    used_pfx = []
    for pfx in [[], [_priv.ROOT]]:
        try:
            r = _priv.run_read(pfx + ['fail2ban-client', 'status'], timeout=5)
            if r.returncode == 0:
                for line in r.stdout.splitlines():
                    if 'Jail list:' in line:
                        names = line.split(':', 1)[1].strip()
                        jail_names = [n.strip() for n in names.split(',') if n.strip()]
                        used_pfx = pfx
                        break
                if jail_names:
                    break
        except Exception:
            continue

    # Get live settings per jail (separate from status to avoid exception cascade)
    for jname in jail_names:
        maxretry, bantime, findtime = 5, 3600, 600
        for setting, default, target in [('maxretry',5,'maxretry'),('bantime',3600,'bantime'),('findtime',600,'findtime')]:
            try:
                rs = _priv.run_read(used_pfx + ['fail2ban-client', 'get', jname, setting], timeout=3)
                if rs.returncode == 0:
                    v = int(rs.stdout.strip())
                    if target == 'maxretry': maxretry = v
                    elif target == 'bantime': bantime = v
                    elif target == 'findtime': findtime = v
            except Exception:
                pass
        jails[jname] = {
            'name': jname,
            'source_file': 'active',
            'is_toolkit': False,
            'enabled': True,
            'maxretry': maxretry,
            'bantime': bantime,
            'findtime': findtime,
            'port': '',
            'logpath': '',
            'filter': jname,
        }

    # SECONDARY: read config files to mark toolkit-managed jails and find non-active ones
    _toolkit_names = _f2b_get_toolkit_jail_names()
    config_files = (
        ['/etc/fail2ban/jail.conf']
        + sorted(_glob.glob('/etc/fail2ban/jail.d/*.conf'))
        + ['/etc/fail2ban/jail.local']
    )
    for fpath in config_files:
        if not _os.path.exists(fpath):
            continue
        try:
            data = _f2b_read_conf(fpath)
        except Exception:
            continue
        for name, vals in data.items():
            if name == 'DEFAULT':
                continue
            is_toolkit = fpath == TOOLKIT_JAIL_FILE and name in _toolkit_names
            if name in jails:
                if is_toolkit:
                    jails[name]['is_toolkit'] = True
                    jails[name]['source_file'] = fpath
                    # Restore port/logpath/filter saved in toolkit conf
                    for _k in ('port', 'logpath', 'filter'):
                        if vals.get(_k):
                            jails[name][_k] = vals[_k]
                    # Apply numeric overrides from toolkit conf
                    for _k in ('maxretry', 'bantime', 'findtime'):
                        if _k in vals:
                            try: jails[name][_k] = int(vals[_k])
                            except (ValueError, TypeError): pass
            else:
                try:
                    enabled_val = vals.get('enabled', 'false')
                    jails[name] = {
                        'name': name,
                        'source_file': fpath,
                        'is_toolkit': is_toolkit,
                        'enabled': enabled_val.strip().lower() == 'true',
                        'maxretry': int(vals.get('maxretry', 5)),
                        'bantime': int(vals.get('bantime', 3600)),
                        'findtime': int(vals.get('findtime', 600)),
                        'port': vals.get('port', ''),
                        'logpath': vals.get('logpath', ''),
                        'filter': vals.get('filter', name),
                    }
                except Exception:
                    pass

    return list(jails.values())


def _f2b_cleanup_legacy_file():
    """Remove the pre-v1.4.18 jail file once the new one is written.

    The file moved from mysterium-toolkit.conf to zz-mysterium-toolkit.conf so it
    sorts after other products' files and keeps its `port` key. Leaving the old
    one behind is not harmful — the new file wins — but two files describing one
    jail is the kind of thing nobody untangles a year later.

    Only removed when it still carries the header the toolkit writes itself. A
    file without that header was edited by hand, and deleting someone's hand-made
    config because the filename matches is not ours to do.
    """
    old = Path(TOOLKIT_JAIL_FILE_LEGACY)
    try:
        if not old.exists():
            return
        head = old.read_text(errors='ignore')[:200]
        if 'Mysterium Toolkit — managed jail file' not in head:
            logger.info(f'{old} exists but has no toolkit header — left in place')
            return
        if _priv.run('remove', str(old), timeout=5)[0] == 0:
            logger.info(f'Removed legacy jail file {old}')
            return
        logger.warning(f'Could not remove legacy jail file {old} — '
                       f'both files now define the same jail; the new one wins')
    except Exception as e:
        logger.warning(f'Legacy jail file cleanup failed: {e}')


# Every value below lands verbatim in a file fail2ban reads as root. A newline in
# any of them adds a line of the sender's choosing, and a jail line can replace an
# action's command (`action = x[actionban="..."]`), which fail2ban then runs as
# root. Until v1.4.51 only the jail name was checked. The patterns match what the
# dashboard itself sends; nothing else is accepted.
_F2B_PORT_RE    = re.compile(r'^[A-Za-z0-9][A-Za-z0-9,:\-]{0,99}$')
_F2B_FILTER_RE  = re.compile(r'^[A-Za-z0-9_\-]{1,64}$')
_F2B_LOGPATH_RE = re.compile(r'^/[A-Za-z0-9_./*\-]{1,254}$')
_F2B_INT_LIMITS = {
    'maxretry': (1, 1000),
    'bantime':  (1, 315360000),   # ten years; -1 (permanent) is allowed separately
    'findtime': (1, 315360000),
}


def _f2b_validate_jail(jail):
    """Return (clean_jail, None) or (None, error). Never raises.

    Integers must be real ints (not bool, not strings) inside their range;
    bantime may also be -1. port, filter and logpath must match their patterns,
    and logpath must be absolute without a '..' segment. Empty port or logpath
    means "not set" and is written as nothing, as before.
    """
    if not isinstance(jail, dict):
        return None, 'jail must be an object'
    clean = dict(jail)
    for key, (lo, hi) in _F2B_INT_LIMITS.items():
        if key not in jail:
            continue
        v = jail[key]
        if isinstance(v, bool) or not isinstance(v, int):
            return None, f'{key} must be a whole number'
        if key == 'bantime' and v == -1:
            continue
        if not lo <= v <= hi:
            return None, f'{key} must be between {lo} and {hi}' + (' or -1' if key == 'bantime' else '')
    for key, pattern in (('port', _F2B_PORT_RE), ('filter', _F2B_FILTER_RE), ('logpath', _F2B_LOGPATH_RE)):
        v = jail.get(key)
        if v in (None, ''):
            continue
        if not isinstance(v, str) or not pattern.match(v):
            return None, f'{key} contains characters fail2ban config does not allow here'
        if key == 'logpath' and '..' in v.split('/'):
            return None, 'logpath may not contain ".."'
    return clean, None


def _f2b_write_toolkit_conf(jails_data):
    """Write toolkit jails to the standalone jail.d file.

    This file is fully toolkit-owned (isolated from the user's jail.local), so we
    write it wholesale — no block markers, no user content to preserve. This avoids
    any conflict with an existing jail.local. Does nothing when fail2ban_managed is
    disabled — the toolkit is read-only then.
    """
    if not FAIL2BAN_MANAGED:
        logger.info('fail2ban_managed=false — skipping jail.d write')
        return True

    # Clean up any legacy block left in jail.local by older versions.
    _f2b_cleanup_legacy_jail_local()
    # …and the pre-v1.4.18 file this one replaced.
    _f2b_cleanup_legacy_file()

    # Only toolkit-owned jails may be written — never system jails (sshd, recidive…).
    safe_jails = [j for j in jails_data if isinstance(j, dict) and j.get('name') in TOOLKIT_JAIL_NAMES]

    # Second check, whoever the caller is: one bad value refuses the whole file,
    # because a half-written jail file is as wrong as a poisoned one.
    for jail in safe_jails:
        _clean, _err = _f2b_validate_jail(jail)
        if _err:
            logger.error(f"fail2ban: refusing to write jail {jail.get('name')!r}: {_err}")
            return False

    # The helper builds the file from these values and nothing else — a jail
    # file can name an action, and fail2ban runs actions as root. It always
    # writes `backend` explicitly: fail2ban merges every [DEFAULT] it finds, so
    # another tool writing `backend = systemd` there once left this jail reading
    # no file at all, at zero bans with 22 failed logins in backend.log.

    if not safe_jails:
        _args = ['none']
    elif len(safe_jails) == 1:
        _j = safe_jails[0]
        _args = ['true' if _j.get('enabled', True) else 'false',
                 _j.get('port') or '-',
                 _j.get('filter') or _j['name'],
                 'systemd' if _j.get('backend_type') == 'systemd' else 'auto',
                 _j.get('logpath') or '-',
                 _j.get('maxretry', 5), _j.get('bantime', 3600), _j.get('findtime', 600)]
    else:
        # Only one toolkit jail exists (TOOLKIT_JAIL_NAMES); two entries for it
        # are a caller error, not something to write.
        logger.error(f'fail2ban: refusing to write {len(safe_jails)} toolkit jails — expected one')
        return False
    return _priv.run('f2b-jail-write', *_args, timeout=5)[0] == 0

def _f2b_apply_live(jails_data):
    """Apply jail settings to the running fail2ban daemon.

    `fail2ban-client set` takes effect instantly, without a reload. What it will
    accept is limited, and that limit matters: bantime, maxretry and findtime go
    through, `addlogpath` is accepted but does nothing while the jail runs on the
    systemd backend, and `backend` cannot be read or set at all — fail2ban answers
    "no get action or not yet implemented". Tested against Fail2Ban v1.1.0.

    So this is a fast path for the tunables, not a repair mechanism. Anything
    structural — backend, logpath, port — only changes by writing the file and
    reloading.

    Failures used to be discarded silently, which meant a jail could ignore every
    setting the dashboard showed with nothing to indicate it. They are collected
    and returned now.
    """
    failures = []
    for jail in jails_data:
        name = jail.get('name', '')
        if not name:
            continue
        params = [
            ('bantime',  str(jail.get('bantime',  3600))),
            ('maxretry', str(jail.get('maxretry', 5))),
            ('findtime', str(jail.get('findtime', 600))),
        ]
        for param, val in params:
            applied = False
            last = ''
            _cmd = ['fail2ban-client', 'set', name, param, val]
            _rc, _out, _err = _priv.run('f2b-set', name, param, val, timeout=5)
            if _rc == 0:
                applied = True
            else:
                last = (_err or _out or '').strip()[:80]
            if not applied:
                failures.append(f'{name}.{param}: {last or "failed"}')
    if failures:
        logger.warning('fail2ban live apply did not take effect for: '
                       + '; '.join(failures))
    return failures


def _f2b_reload():
    return _priv.run('f2b', 'reload', timeout=10)[0] == 0


@app.route('/firewall/fail2ban/jails', methods=['GET'])
@require_auth
def fail2ban_get_jails():
    """Return all fail2ban jails with source, editability and active ban info."""
    try:
        import shutil
        if not shutil.which('fail2ban-client'):
            return jsonify({'ok': False, 'error': 'fail2ban not installed'}), 200
        # Only toolkit-managed jails are listed: the toolkit does not edit another
        # product's config and showing rows it cannot change would invite people
        # to try. But reporting an empty list as "no jails configured" was its own
        # kind of wrong — one VPS ran eleven jails, including one named
        # mysterium-dashboard, while this screen said none existed. The count of
        # what is deliberately not shown goes back with the list.
        _all_jails = _f2b_all_jails()
        jails = [j for j in _all_jails if j.get('is_toolkit', False)]
        _external = [j.get('name', '') for j in _all_jails if not j.get('is_toolkit', False)]
        # Check if running
        running = False
        try:
            running = False
            for _pfx in [[], [_priv.ROOT]]:
                try:
                    rp = _priv.run_read(_pfx + ['fail2ban-client', 'ping'], timeout=3)
                    if rp.returncode == 0 and 'pong' in rp.stdout.lower():
                        running = True
                        break
                except Exception:
                    continue
        except Exception:
            pass
        # Enrich with live ban data if running
        # Enrich with live ban data if running
        for jail in jails:
            if running:
                try:
                    _status_out = None
                    for _spfx in [[], [_priv.ROOT]]:
                        rs = _priv.run_read(_spfx + ['fail2ban-client', 'status', jail['name']], timeout=5)
                        if rs.returncode == 0:
                            _status_out = rs.stdout
                            break
                    if _status_out:
                        active_bans, total_bans, banned_ips = 0, 0, []
                        currently_failed, total_failed = 0, 0
                        for line in _status_out.splitlines():
                            if 'Currently banned:' in line:
                                try: active_bans = int(line.split(':', 1)[1].strip())
                                except: pass
                            elif 'Total banned:' in line:
                                try: total_bans = int(line.split(':', 1)[1].strip())
                                except: pass
                            elif 'Banned IP list:' in line:
                                ips = line.split(':', 1)[1].strip()
                                banned_ips = [ip.strip() for ip in ips.split() if ip.strip()]
                            elif 'Currently failed:' in line:
                                try: currently_failed = int(line.split(':', 1)[1].strip())
                                except: pass
                            elif 'Total failed:' in line:
                                try: total_failed = int(line.split(':', 1)[1].strip())
                                except: pass
                            elif 'File list:' in line:
                                fl = line.split(':', 1)[1].strip()
                                if fl and not jail.get('logpath'):
                                    jail['logpath'] = fl
                                if not jail.get('backend_type'):
                                    jail['backend_type'] = 'file'
                            elif 'Journal matches:' in line:
                                jail['backend_type'] = 'systemd'
                        jail['active_bans'] = active_bans
                        jail['total_bans'] = total_bans
                        jail['banned_ips'] = banned_ips[:50]
                        jail['currently_failed'] = currently_failed
                        jail['total_failed'] = total_failed
                    else:
                        jail['active_bans'] = 0; jail['total_bans'] = 0; jail['banned_ips'] = []
                        jail['currently_failed'] = 0; jail['total_failed'] = 0
                except Exception:
                    jail['active_bans'] = 0; jail['total_bans'] = 0; jail['banned_ips'] = []
                    jail['currently_failed'] = 0; jail['total_failed'] = 0
            else:
                jail['active_bans'] = 0; jail['total_bans'] = 0; jail['banned_ips'] = []
                jail['currently_failed'] = 0; jail['total_failed'] = 0
        _health = _f2b_health()
        return jsonify({
            'ok': True,
            'jails': jails,
            'running': running,
            # What the screen is not showing, so an empty list can say why.
            'external_jails': _external,
            'jail_file': TOOLKIT_JAIL_FILE,
            'status': _health.get('status'),
            'repairable': bool(_health.get('repairable')),
        }), 200
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/fail2ban/jails', methods=['POST'])
@require_auth
def fail2ban_save_jails():
    """Save toolkit jails config and reload fail2ban."""
    try:
        data = request.get_json() or {}
        jails = data.get('jails', [])
        if not isinstance(jails, list):
            return jsonify({'ok': False, 'error': 'jails must be a list'}), 200
        # Validate: name format AND toolkit ownership. The toolkit may only manage
        # its own jails — never sshd, recidive or any system jail.
        import re as _re
        for j in jails:
            if not isinstance(j, dict):
                return jsonify({'ok': False, 'error': 'Each jail must be an object'}), 200
            name = j.get('name', '')
            if not _re.match(r'^[\w\-]+$', name):
                return jsonify({'ok': False, 'error': f'Invalid jail name: {name}'}), 200
            if name not in TOOLKIT_JAIL_NAMES:
                return jsonify({'ok': False, 'error': f'Refusing to manage non-toolkit jail: {name}'}), 200
            # Every field ends up in a file fail2ban reads as root (see
            # _f2b_validate_jail). Checked here so the dashboard gets a clear
            # answer; the writer checks again.
            _clean, _err = _f2b_validate_jail(j)
            if _err:
                logger.warning(f"fail2ban: rejected jail {name!r} from {request.remote_addr}: {_err}")
                return jsonify({'ok': False, 'error': f'{name}: {_err}'}), 200
        ok = _f2b_write_toolkit_conf(jails)
        if not ok:
            return jsonify({'ok': False, 'error': 'Could not write jail config — check sudo permissions'}), 200
        # Apply immediately to running daemon (no reload delay or reload failure risk)
        _f2b_apply_live(jails)
        _f2b_reload()
        logger.info(f"fail2ban: saved {len(jails)} toolkit jails")
        return jsonify({'ok': True, 'message': f'Saved {len(jails)} jails and reloaded fail2ban'}), 200
    except Exception as e:
        logger.error(f"fail2ban/jails save error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/system/fail2ban/install', methods=['POST'])
@require_auth
def fail2ban_install():
    """Install fail2ban and configure basic jails."""
    try:
        import shutil
        if shutil.which('fail2ban-client'):
            return jsonify({'ok': True, 'message': 'fail2ban already installed'}), 200

        # Install
        _cmd = ['apt-get', 'install', '-y', '-qq', 'fail2ban']
        if _priv.run('pkg-install', 'fail2ban', timeout=120)[0] != 0:
            return jsonify({'ok': False, 'error': 'apt-get install failed — check permissions'}), 200

        toolkit_dir = str(Path(__file__).parent.parent)
        f2b_conf   = TOOLKIT_JAIL_FILE  # /etc/fail2ban/jail.local
        f2b_filter = TOOLKIT_FILTER_FILE

        # Write filter file
        # v1.4.4: matches the application's own log line instead of a web-server
        # access log — cheroot writes none, which left the jail blind.
        filter_content = ('[Definition]\n'
                          'failregex = ^.*Auth failed from <HOST>\\s.*$\n'
                          'ignoreregex =\n')
        _priv.run('f2b-filter-write', timeout=5)   # the helper writes the same filter
        # Migration: strip the old toolkit block from jail.local (older versions
        # wrote there). We now use the standalone jail.d file instead.
        _f2b_cleanup_legacy_jail_local()

        # Write the toolkit jail. Only mysterium-dashboard is created — it protects
        # the toolkit's own dashboard port and exists nowhere else. The toolkit
        # never creates or rebuilds sshd/recidive or any system jail.
        _install_jails = [
            {'name': 'mysterium-dashboard', 'enabled': True, 'port': str(PORT),
             'filter': 'mysterium-dashboard', 'logpath': f'{toolkit_dir}/logs/backend.log',
             'maxretry': 5, 'bantime': 86400, 'findtime': 600},
        ]
        _f2b_write_toolkit_conf(_install_jails)

        for _act in ('enable', 'start'):
            _cmd = ['systemctl', _act, 'fail2ban']
            _priv.run('systemctl', _act, 'fail2ban', timeout=15)

        logger.info('fail2ban installed and configured')
        return jsonify({'ok': True, 'message': 'fail2ban installed and started'}), 200
    except Exception as e:
        logger.error(f'fail2ban install error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 200



@app.route('/firewall/fail2ban/reload', methods=['POST'])
@require_auth
def fail2ban_reload():
    """Reload fail2ban configuration."""
    try:
        ok = _f2b_reload()
        return jsonify({'ok': ok, 'message': 'fail2ban reloaded' if ok else 'reload failed'}), 200
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/fail2ban/start', methods=['POST'])
@require_auth
def fail2ban_start():
    """Start fail2ban service."""
    try:
        # Try fail2ban-client first (in sudoers NOPASSWD), fall back to systemctl
        for _hargs, _cmd in ((('f2b', 'start'), ['fail2ban-client', 'start']),
                             (('systemctl', 'start', 'fail2ban'), ['systemctl', 'start', 'fail2ban'])):
            if _priv.run(*_hargs, timeout=15)[0] == 0:
                return jsonify({'ok': True, 'message': 'fail2ban started'}), 200
        return jsonify({'ok': False, 'error': 'Could not start fail2ban'}), 200
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/fail2ban/stop', methods=['POST'])
@require_auth
def fail2ban_stop():
    """Stop fail2ban service."""
    try:
        # Try fail2ban-client first (in sudoers NOPASSWD), fall back to systemctl
        for _hargs, _cmd in ((('f2b', 'stop'), ['fail2ban-client', 'stop']),
                             (('systemctl', 'stop', 'fail2ban'), ['systemctl', 'stop', 'fail2ban'])):
            if _priv.run(*_hargs, timeout=15)[0] == 0:
                return jsonify({'ok': True, 'message': 'fail2ban stopped'}), 200
        return jsonify({'ok': False, 'error': 'Could not stop fail2ban'}), 200
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/ufw/add', methods=['POST'])
@require_auth
def ufw_add_rule():
    """Add a UFW rule. Body: {rule: 'allow 80/tcp'} or {port: '80', proto: 'tcp', action: 'allow'} or {action: 'deny', from: '2.57.122.0/24'}"""
    try:
        import re as _re
        data = request.get_json() or {}
        rule = data.get('rule', '').strip()
        if not rule:
            port    = data.get('port', '').strip()
            proto   = data.get('proto', 'tcp').strip()
            action  = data.get('action', 'allow').strip()
            from_ip = data.get('from', '').strip()
            if from_ip:
                rule = f"{action} from {from_ip}"
            else:
                rule = f"{action} {port}/{proto}" if proto else f"{action} {port}"
        # Validate — allow optional 'from <ip/cidr>' suffix
        if not _re.match(r'^(allow|deny|reject|limit)\s(from\s)?[\w/:,\.\-]+$', rule):
            return jsonify({'ok': False, 'error': f'Invalid rule: {rule}'}), 200
        _cmd = ['ufw'] + rule.split()
        if _priv.firewall(_cmd)[0] == 0:
            logger.info(f"UFW: added rule '{rule}'")
            return jsonify({'ok': True, 'message': f'Rule added: {rule}'}), 200
        return jsonify({'ok': False, 'error': 'ufw command failed — check sudo permissions'}), 200
    except Exception as e:
        logger.error(f"ufw/add error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 200


@app.route('/firewall/ufw/delete', methods=['POST'])
@require_auth
def ufw_delete_rule():
    """Delete a UFW rule by number, rule string, or from-IP block."""
    try:
        import re as _re
        data = request.get_json() or {}
        rule_num = data.get('num', '').strip()
        rule_str = data.get('rule', '').strip()
        from_ip  = data.get('from', '').strip()
        action   = data.get('action', 'deny').strip()
        if rule_num:
            if not _re.match(r'^\d+$', rule_num):
                return jsonify({'ok': False, 'error': 'Invalid rule number'}), 200
            cmd = ['ufw', '--force', 'delete', rule_num]
        elif from_ip:
            if not _re.match(r'^[\d\.a-fA-F:/]+$', from_ip):
                return jsonify({'ok': False, 'error': f'Invalid from IP: {from_ip}'}), 200
            rule_str = f"{action} from {from_ip}"
            cmd = ['ufw', '--force', 'delete'] + rule_str.split()
        elif rule_str:
            if not _re.match(r'^(allow|deny|reject|limit)\s(from\s)?[\w/:,\.\-]+$', rule_str):
                return jsonify({'ok': False, 'error': f'Invalid rule: {rule_str}'}), 200
            cmd = ['ufw', '--force', 'delete'] + rule_str.split()
        else:
            return jsonify({'ok': False, 'error': 'rule or num required'}), 200
        if _priv.firewall(cmd)[0] == 0:
            logger.info(f"UFW: deleted rule '{rule_str or rule_num}'")
            return jsonify({'ok': True, 'message': 'Rule deleted'}), 200
        return jsonify({'ok': False, 'error': 'ufw delete failed'}), 200
    except Exception as e:
        logger.error(f"ufw/delete error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 200


@require_auth
def get_live_sessions():
    """Fetch active sessions directly from TequilAPI (status=New) in realtime.
    Isolated from the main metrics pipeline — safe, no side effects.
    Returns processed active session list for the Active tab.
    """
    try:
        headers = MetricsCollector.get_tequilapi_headers()
        live = []
        internal_types = MetricsCollector.INTERNAL_SERVICE_TYPES
        for node_url in NODE_API_URLS:
            try:
                resp = requests.get(
                    f'{node_url}/sessions',
                    params={'page': 1, 'page_size': 100, 'status': 'New'},
                    headers=headers, timeout=5,
                )
                if resp.status_code == 200:
                    items = resp.json().get('items', [])
                    for s in items:
                        stype = s.get('service_type', '')
                        if stype in internal_types:
                            continue
                        cid = s.get('consumer_id', '')
                        b_in = int(s.get('bytes_received', 0))
                        b_out = int(s.get('bytes_sent', 0))
                        tokens = int(s.get('tokens', 0))
                        live.append({
                            'id': s.get('id', ''),
                            'consumer_id': cid,
                            'consumer_id_short': f'{cid[:6]}…{cid[-4:]}' if len(cid) > 10 else cid,
                            'service_type': stype,
                            'status': s.get('status', 'New'),
                            'is_active': True,
                            'bytes_received': b_in,
                            'bytes_sent': b_out,
                            'tokens': tokens,
                            'earnings_myst': tokens / 1e18 if tokens else 0.0,
                            'data_total': round((b_in + b_out) / (1024 * 1024), 2),
                            'started_at': s.get('created_at', s.get('started_at', '')),
                            'consumer_country': s.get('consumer_country', ''),
                        })
            except Exception as e:
                logger.debug(f"sessions/live fetch error for {node_url}: {e}")

        unique_consumers = len({s['consumer_id'] for s in live if s['consumer_id']})
        return jsonify({
            'items': live,
            'count': len(live),
            'unique_consumers': unique_consumers,
        }), 200
    except Exception as e:
        return jsonify({'items': [], 'count': 0, 'unique_consumers': 0, 'error': str(e)}), 200


@app.route('/sessions', methods=['GET'])
@require_auth
def get_sessions():
    """Individual session details"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('sessions', {})), 200


@app.route('/services', methods=['GET'])
@require_auth
def get_services():
    """Running node services"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify(data.get('services', {})), 200


@app.route('/logs', methods=['GET'])
@require_auth
def get_logs():
    """System logs"""
    limit = request.args.get('limit', 50, type=int)
    limit = min(max(limit, 1), 500)  # Clamp between 1-500
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    logs = data.get('logs', [])[:limit]
    return jsonify({'logs': logs}), 200


@app.route('/metrics', methods=['GET'])
@require_auth
def get_all_metrics():
    """All metrics — includes fleet aggregate if multi-node mode active.

    ?lists=0 (v1.4.68): without sessions.items, active_items and observed_active
    — see _session_lists_wanted."""
    want_lists = _session_lists_wanted()
    with metrics_lock:
        data = copy.deepcopy(metrics_cache if want_lists
                             else _without_session_lists(metrics_cache))
    # Inject fleet data if multi-node mode
    if MULTI_NODE_MODE:
        with _fleet_lock:
            fleet = {k: copy.deepcopy(v) for k, v in _fleet_aggregate.items() if k != 'nodes'}
            fleet['nodes'] = _fleet_nodes_for_ui(_fleet_aggregate.get('nodes') or [])
        if not fleet.get('fleet_mode') and NO_LOCAL_NODE:
            fleet = _empty_fleet_aggregate()
        fleet['local_node'] = not NO_LOCAL_NODE
        # v1.4.85: is this master's own node one of the fleet nodes? A first remote
        # node switches the master into fleet mode, and its own node then vanished
        # from view until the operator added it by hand. None = cannot tell (no
        # local node, or a fleet node that reports no identity yet).
        _self_id = str((data.get('nodeStatus') or {}).get('identity')
                       or _identity_cache.get('address') or '').lower()
        _ids = [str(n.get('identity') or '').lower() for n in fleet['nodes']]
        if not _self_id:
            fleet['self_in_fleet'] = None
        elif _self_id in _ids:
            fleet['self_in_fleet'] = True
        else:
            fleet['self_in_fleet'] = None if '' in _ids else False
        data['fleet'] = fleet
    else:
        # v1.4.59: a fleet lost by a reinstall — the dashboard offers it back.
        _restore = _fleet_restore_info()
        if _restore:
            data['fleet_restore'] = {k: _restore[k] for k in ('nodes', 'labels', 'saved_at')}
    return jsonify(data), 200

@app.route('/fast', methods=['GET'])
@require_auth
def get_fast_metrics():
    """Fast-tier metrics only — psutil data: resources, performance, live_connections.
    Safe to poll every 3 seconds. No TequilAPI or blockchain calls."""""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    return jsonify({
        'resources':       data.get('resources', {}),
        'performance':     data.get('performance', {}),
        'live_connections': data.get('live_connections', {}),
        'nodeQuality':     data.get('nodeQuality', {}),
        'nodeConnected':   data.get('nodeConnected', False),
        'timestamp':       data.get('timestamp', ''),
    }), 200


@app.route('/fleet', methods=['GET'])
@require_auth
def get_fleet():
    """Fleet overview — aggregate metrics across all nodes.
    Only available when nodes.json is configured."""
    if not MULTI_NODE_MODE:
        return jsonify({'error': 'Multi-node mode not active. Create a nodes.json file to enable.'}), 404
    with _fleet_lock:
        data = copy.deepcopy(_fleet_aggregate)
    return jsonify(data), 200


@app.route('/fleet/node/<node_id>', methods=['GET'])
@require_auth
def get_fleet_node(node_id):
    """Per-node metrics for a specific node in the fleet.

    v1.4.67: each call marks the node as viewed, so the collector polls it with
    its session lists for the next FLEET_DETAIL_WINDOW seconds. When the stored
    data is still a summary (the page has just opened), the full poll is done
    right here, waiting at most FLEET_DETAIL_WAIT seconds; a slower node answers
    with the summary now and the lists on the next page poll.

    v1.4.68: with ?lists=0 (the dashboard's sessions panel is closed) the node is
    not marked viewed, no full poll is started and the answer leaves the three
    session lists out. The master then fetches a node's lists from the peer only
    while someone has them open, not for every open node page."""
    if not MULTI_NODE_MODE:
        return jsonify({'error': 'Multi-node mode not active'}), 404
    want_lists = _session_lists_wanted()
    if want_lists:
        _fleet_node_viewed[node_id] = time.time()
    with _per_node_lock:
        node_data = _per_node_metrics.get(node_id)
    if not node_data:
        return jsonify({'error': f'Node {node_id} not found'}), 404
    # v1.4.90: the node page says so too when this node shares its public IP.
    _shares = _shared_ip_with(node_id)
    if not want_lists:
        return jsonify({**copy.deepcopy(_without_session_lists(node_data)),
                        'shared_ip_with': _shares}), 200
    if not node_data.get('detail', True):
        entry = next((e for e in list(_node_registry) if e.get('id') == node_id), None)
        with _per_node_lock:
            # One full poll per node at a time: a slow node must not gain a new
            # thread on every page poll while the first is still waiting.
            start = entry is not None and node_id not in _fleet_detail_inflight
            if start:
                _fleet_detail_inflight.add(node_id)
        if start:
            def _run(e=entry):
                try:
                    _fleet_poll_node(e, True)
                finally:
                    with _per_node_lock:
                        _fleet_detail_inflight.discard(node_id)
            t = Thread(target=_run, daemon=True, name=f'fleet-detail-{node_id}')
            t.start()
            t.join(FLEET_DETAIL_WAIT)
            if t.is_alive():
                logger.info(f'Fleet: full poll for {node_id} still running after '
                            f'{FLEET_DETAIL_WAIT}s; serving its summary for now')
            with _per_node_lock:
                node_data = _per_node_metrics.get(node_id, node_data)
    return jsonify({**copy.deepcopy(node_data), 'shared_ip_with': _shares}), 200


@app.route('/fleet/restore', methods=['POST'])
@require_auth
def restore_fleet():
    """Put the fleet safety copy back as config/nodes.json and start the fleet (v1.4.59).

    Refused while a fleet is loaded: the copy is only for an install that lost
    its nodes.json. An existing but unusable nodes.json is kept next to it as
    nodes.json.unusable-<timestamp>, never overwritten silently."""
    if MULTI_NODE_MODE:
        return jsonify({'success': False, 'error': 'A fleet is already loaded — nothing to restore'}), 409
    info = _fleet_restore_info()
    if not info:
        return jsonify({'success': False, 'error': f'No usable fleet copy at {_FLEET_BACKUP_FILE}'}), 404
    target = Path('config/nodes.json')
    try:
        raw = _FLEET_BACKUP_FILE.read_bytes()
        json.loads(raw)   # parsed above already; guards a change in between
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            aside = target.with_name(f'nodes.json.unusable-{datetime.now().strftime("%Y%m%d-%H%M%S")}')
            target.rename(aside)
            logger.warning(f"Fleet restore: existing unusable {target} moved to {aside}")
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix='.nodes.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw)
            os.chmod(tmp, 0o600)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except Exception as e:
        logger.error(f"Fleet restore failed: {e}")
        return jsonify({'success': False, 'error': f'Restore failed: {e}'}), 500

    certs_restored, certs_missing = _fleet_restore_certs(json.loads(raw))
    if certs_missing:
        logger.warning(f"Fleet restore: pinned certificate(s) not in the safety copy: "
                       f"{', '.join(certs_missing)} — fetch them again in the fleet form")
    if not reload_node_registry():
        logger.error(f"Fleet restore: {target} written but no usable nodes loaded from it")
        return jsonify({'success': False, 'error': 'The copy was written but no usable nodes were loaded — see the log'}), 500
    _ensure_fleet_collector('restored from safety copy')
    logger.info(f"Fleet restored from {_FLEET_BACKUP_FILE}: {len(_node_registry)} nodes, "
                f"{certs_restored} pinned certificate(s)")
    return jsonify({'success': True, 'nodes': len(_node_registry),
                    'certs_restored': certs_restored, 'certs_missing': certs_missing}), 200


@app.route('/fleet/config', methods=['GET'])
@require_auth
def get_fleet_config():
    """Read current nodes.json config for the fleet manager UI.

    v1.4.5: API keys are NOT returned. The fleet manager only needs to know that
    a key exists and which one it is; sending the key itself to the browser on
    every form open is a needless copy of a credential. Each node gets
    `has_api_key` plus `api_key_hint` (last six characters) instead, and the
    POST route treats a missing key as "leave unchanged".
    """
    config_path = _nodes_json_path or Path('config/nodes.json')
    try:
        if config_path.exists():
            with open(config_path) as f:
                data = json.load(f)
            nodes = data if isinstance(data, list) else data.get('nodes', [])
        else:
            nodes = []
        safe = []
        for n in nodes:
            n2 = {k: v for k, v in n.items() if k not in ('toolkit_api_key', 'toolkit_password')}
            key = n.get('toolkit_api_key') or ''
            n2['has_api_key']  = bool(key)
            n2['api_key_hint'] = key[-6:] if len(key) > 6 else ('•' * len(key))
            # v1.4.89: a peer that logs in with a username and password — its
            # password stays on the master, like the API key.
            n2['has_password'] = bool(n.get('toolkit_password'))
            safe.append(n2)
        return jsonify({'nodes': safe, 'path': str(config_path)}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/fleet/config', methods=['POST'])
@require_auth
def save_fleet_config():
    """Write nodes.json and hot-reload the fleet registry.

    v1.4.5 — two guards, both added after a fleet edit wiped entries from
    nodes.json:

    1. A node whose `toolkit_api_key` is absent or empty keeps the key already
       on disk, matched by `id`. The GET route no longer hands out keys, so an
       edit that only changes a label arrives here without one — that must mean
       "unchanged", not "clear it". A key is only required for a node that has
       none stored yet.
    2. Saving an empty list while nodes exist on disk is refused unless the
       caller passes confirm_empty. A save that silently empties the fleet is
       never what the operator meant, and until now nothing stopped it.
    """
    try:
        body = request.get_json() or {}
        nodes = body.get('nodes', [])
        confirm_empty = bool(body.get('confirm_empty'))

        config_path = _nodes_json_path or Path('config/nodes.json')

        existing = []
        try:
            if config_path.exists():
                with open(config_path) as f:
                    _d = json.load(f)
                existing = _d if isinstance(_d, list) else _d.get('nodes', [])
        except Exception as e:
            logger.warning(f"save_fleet_config: could not read existing nodes.json: {e}")

        # v1.4.77: every node already configured must be in the new list or be
        # named in remove_ids. Add Node used to send [...loadedList, newNode];
        # when that list had not loaded, the save replaced nodes.json and its
        # safety copy with the one new node. A node is "kept" when its id or its
        # toolkit_url appears in the new list — an edit may change either, not both.
        remove_ids = {str(x) for x in (body.get('remove_ids') or []) if x}
        if not (confirm_empty and not nodes):
            _new_ids  = {n.get('id') for n in nodes if isinstance(n, dict) and n.get('id')}
            _new_urls = {n.get('toolkit_url') for n in nodes if isinstance(n, dict) and n.get('toolkit_url')}
            missing = [n for n in existing
                       if isinstance(n, dict)
                       and n.get('id') not in _new_ids
                       and n.get('toolkit_url') not in _new_urls
                       and str(n.get('id') or '') not in remove_ids
                       and str(n.get('toolkit_url') or '') not in remove_ids]
            if missing:
                names = [n.get('label') or n.get('id') or n.get('toolkit_url') or '?' for n in missing]
                logger.warning(f"save_fleet_config: refused — would drop {len(missing)} node(s): {', '.join(names)}")
                return jsonify({
                    'error': f'Not saved: {len(missing)} configured node(s) would be removed '
                             f'({", ".join(names)}). The fleet list may not have loaded — '
                             f'close and reopen, then try again.',
                    'missing': names,
                }), 409

        by_id  = {n.get('id'): n for n in existing if n.get('id')}
        by_url = {n.get('toolkit_url'): n for n in existing if n.get('toolkit_url')}

        for i, n in enumerate(nodes):
            if not n.get('toolkit_url'):
                return jsonify({'error': f'Node {i+1} missing toolkit_url'}), 400
            # Auto-generate id if missing
            if not n.get('id'):
                import re as _re
                base = _re.sub(r'[^a-z0-9]', '-', (n.get('label', f'node{i}')).lower())
                n['id'] = base.strip('-') or f'node{i}'

            # v1.4.85: "Add this toolkit's own node" sends self: true. This toolkit
            # fills in its own API key and pins its own certificate, so neither has
            # to pass through the browser.
            if n.pop('self', False):
                if not API_KEY:
                    return jsonify({'error': 'This toolkit has no API key to reach itself with.'}), 400
                n['toolkit_api_key'] = API_KEY
                if str(n.get('toolkit_url', '')).lower().startswith('https://') and not n.get('tls_cert_pem'):
                    try:
                        n['tls_cert_pem'] = Path(TLS_CERT).read_text()
                    except Exception as e:
                        return jsonify({'error': f'Could not read this toolkit\'s certificate: {e}'}), 500
            # v1.4.89: a peer can log in with a username and password instead of
            # an API key (toolkits set up with userpass). An empty password on an
            # edit means "unchanged", as for the key.
            prev = by_id.get(n.get('id')) or by_url.get(n.get('toolkit_url'))
            n.pop('has_password', None)
            if n.get('toolkit_username') and not n.get('toolkit_password'):
                prev_pw = (prev or {}).get('toolkit_password') or ''
                if prev_pw and (prev or {}).get('toolkit_username') == n.get('toolkit_username'):
                    n['toolkit_password'] = prev_pw
            uses_password = bool(n.get('toolkit_username') and n.get('toolkit_password'))
            if not uses_password:
                n.pop('toolkit_username', None)
                n.pop('toolkit_password', None)
            if not n.get('toolkit_api_key') and not uses_password:
                prev_key = (prev or {}).get('toolkit_api_key') or ''
                if prev_key:
                    n['toolkit_api_key'] = prev_key
                else:
                    return jsonify({'error': f'Node {i+1}: give its toolkit API key, or the '
                                             f'username and password it logs in with'}), 400

            # v1.4.53: a certificate fetched in the Add/Edit form arrives as
            # tls_cert_pem. It is checked, written to config/tls/peers/<id>.pem
            # and pinned — the step operators used to do by copying cert.pem by hand.
            _pem = n.pop('tls_cert_pem', None)
            if _pem:
                if not str(n.get('toolkit_url', '')).lower().startswith('https://'):
                    return jsonify({'error': f'Node {i+1}: a certificate can only be pinned for an https:// address'}), 400
                if not _cert_info(_pem):
                    return jsonify({'error': f'Node {i+1}: the certificate to pin is not a valid PEM certificate'}), 400
                _safe = re.sub(r'[^A-Za-z0-9_-]', '-', str(n['id']))[:64] or f'node{i}'
                _peer_dir = Path('config/tls/peers')
                _peer_dir.mkdir(parents=True, exist_ok=True)
                _peer_file = _peer_dir / f'{_safe}.pem'
                _peer_file.write_text(_pem.strip() + '\n')
                n['tls_cert'] = str(_peer_file)
                n['tls_verify'] = True
                logger.info(f"Node {n['id']}: pinned certificate {_cert_info(_pem)['fingerprint'][:23]}… "
                            f"at {_peer_file}")
            # The node's TequilAPI has no TLS. An https:// value here is always
            # wrong and takes the node out of the fleet — correct it rather than
            # storing something that cannot work.
            _u = n.get('url') or ''
            if _u.lower().startswith('https://'):
                n['url'] = 'http://' + _u[8:]
                logger.warning(f"Node {n.get('id')}: TequilAPI url was https — corrected to http "
                               f"(the node API does not serve TLS)")

        # v1.4.89: node ids must be unique — the id names the node in every
        # route, its pinned certificate and its cached data. Two nodes with the
        # same label used to get the same id, and one hid the other.
        _seen_ids = set()
        for n in nodes:
            if n['id'] in _seen_ids:
                return jsonify({'error': f'Two nodes have the id "{n["id"]}" — give this node another name.'}), 400
            _seen_ids.add(n['id'])

        config_path.parent.mkdir(parents=True, exist_ok=True)
        # v1.4.89: written to a temporary file with mode 0600 and moved into
        # place. nodes.json holds every node's API key or password; a new file
        # used to get the default 0644, readable for every user of the machine.
        fd, tmp = tempfile.mkstemp(dir=str(config_path.parent), prefix='.nodes.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump({'nodes': nodes}, f, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, config_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        # v1.4.59: every save updates the safety copy — an emptied fleet too, so
        # a fleet removed on purpose is not offered back after a reinstall.
        _fleet_backup_save(config_path)

        # v1.4.66: start the collector now. A toolkit without a fleet so far left
        # it to the nodes.json watcher, up to 30 seconds later.
        if reload_node_registry():
            _ensure_fleet_collector('fleet saved')
        elif not nodes:
            # v1.4.78: the last node was removed. The registry kept the old list and
            # the dashboard stayed in fleet mode until a restart; end it now, as a
            # restart with an empty nodes.json would.
            global _node_registry, MULTI_NODE_MODE
            _node_registry = []
            # v1.4.87: a toolkit without a node of its own has no single-node
            # view to go back to; it stays in the (empty) fleet view.
            MULTI_NODE_MODE = NO_LOCAL_NODE
            _fleet_forget_removed()
            logger.info("Fleet emptied — " + ("no nodes left" if NO_LOCAL_NODE else "back to single-node mode"))
        return jsonify({'success': True, 'nodes': len(nodes), 'path': str(config_path)}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/fleet/probe', methods=['POST'])
@require_auth
def probe_fleet_node():
    """Test connection to a toolkit URL and auto-discover node info.
    Body: {toolkit_url, toolkit_api_key}
    Returns: node identity, version, label, status
    """
    try:
        body = request.get_json() or {}
        toolkit_url = body.get('toolkit_url', '').rstrip('/')
        api_key = body.get('toolkit_api_key', '')
        username = (body.get('toolkit_username') or '').strip()
        password = body.get('toolkit_password') or ''

        if not toolkit_url:
            return jsonify({'success': False, 'error': 'toolkit_url required'}), 400

        # v1.4.5: when editing an existing node the key field is intentionally left
        # empty (the key never leaves the server), so fall back to the one already
        # stored for this node — otherwise Test Connection would answer 401 for a
        # node that is configured perfectly well.
        if not api_key and not (username and password):
            try:
                _cp = _nodes_json_path or Path('config/nodes.json')
                if _cp.exists():
                    with open(_cp) as _f:
                        _d = json.load(_f)
                    _nodes = _d if isinstance(_d, list) else _d.get('nodes', [])
                    _nid = body.get('node_id')
                    _match = next((n for n in _nodes if _nid and n.get('id') == _nid), None) \
                             or next((n for n in _nodes if n.get('toolkit_url', '').rstrip('/') == toolkit_url), None)
                    if _match:
                        api_key = _match.get('toolkit_api_key', '') or ''
                        if not password and _match.get('toolkit_username') == username:
                            password = _match.get('toolkit_password', '') or ''
            except Exception as _e:
                logger.warning(f"probe: could not read stored key: {_e}")

        headers = {}
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        elif username and password:
            # v1.4.89: a peer that logs in with a username and password.
            import base64 as _b64
            headers['Authorization'] = 'Basic ' + _b64.b64encode(f'{username}:{password}'.encode()).decode()

        # v1.4.4+: probing an https:// node used to fail with an SSL error that the UI
        # reported as "cannot reach node", because verify defaulted to CA validation
        # and toolkit certificates are self-signed. Honour the same tls_cert /
        # tls_verify fields the fleet collector uses.
        verify = _peer_verify({'id': 'probe', 'toolkit_url': toolkit_url,
                               'tls_cert': body.get('tls_cert'),
                               'tls_verify': body.get('tls_verify', True)})

        # Reachability test.
        # v1.4.5: this used to request /health, which does not exist — the probe
        # answered "Toolkit returned HTTP 404" for nodes the fleet collector was
        # polling successfully at that very moment. Use /api/version, which needs
        # no auth and is the cheapest proof that a toolkit is listening; the key is
        # then verified against /peer/data below, the same endpoint the collector
        # uses, so a wrong key still surfaces as 401 rather than as a false success.
        try:
            health = requests.get(f'{toolkit_url}/api/version', headers=headers, timeout=6, verify=verify)
            if health.status_code == 401:
                return jsonify({'success': False, 'error': 'Invalid API key — authentication failed'}), 200
            if health.status_code == 404:
                return jsonify({'success': False,
                                'error': f'{toolkit_url} answered, but does not look like a toolkit '
                                         f'backend (no /api/version). Check the port — the toolkit '
                                         f'listens on 5000, the node API on 4050.'}), 200
            if health.status_code != 200:
                return jsonify({'success': False, 'error': f'Toolkit returned HTTP {health.status_code}'}), 200
        except requests.exceptions.SSLError as e:
            # Must come before ConnectionError: SSLError subclasses it, so the
            # broader handler would swallow this and report an unreachable node
            # when the real problem is an unverified certificate — a completely
            # different fix for the operator.
            alt = _other_scheme_answers(toolkit_url)
            if alt and alt.startswith('http://'):
                return jsonify({'success': False, 'suggest_url': alt,
                                'error': f'This node answers over plain HTTP, not HTTPS. Use {alt}'}), 200
            if 'mismatch' in str(e).lower() or "doesn't match" in str(e).lower():
                msg = ('The certificate is valid, but not for this address — it does not list '
                       f'{urlparse(toolkit_url).hostname}. Pinning cannot work on this address until '
                       'that node generates a certificate that includes it (start.sh → Security → TLS). '
                       'On a Tailscale address, skipping verification is safe meanwhile.')
            else:
                msg = ('This node\'s certificate is self-signed and not pinned yet. Use "Fetch '
                       'certificate" to pin it after comparing the fingerprint, or skip verification '
                       'if you trust the network.')
            return jsonify({'success': False, 'error': msg, 'detail': str(e)[:160], 'tls_error': True}), 200
        except requests.exceptions.Timeout:
            return jsonify({'success': False, 'error': f'Connection timed out — node may be offline'}), 200
        except requests.exceptions.ConnectionError:
            alt = _other_scheme_answers(toolkit_url)
            if alt:
                return jsonify({'success': False, 'suggest_url': alt,
                                'error': f'This node answers on {alt.split(":")[0].upper()}, not on the address given. Use {alt}'}), 200
            return jsonify({'success': False, 'error': f'Cannot reach {toolkit_url} — check the address and that this machine reaches it over your LAN or Tailscale'}), 200

        # Fetch peer/data for node info
        node_info = {}
        try:
            peer = requests.get(f'{toolkit_url}/peer/data', headers=headers, timeout=8, verify=verify)
            if peer.status_code == 200:
                data = peer.json()
                ns = data.get('node_status', {})
                earnings = data.get('earnings', {})
                node_info = {
                    'identity': ns.get('identity') or earnings.get('wallet_address', ''),
                    'version':  ns.get('version', ''),
                    'status':   ns.get('status', 'unknown'),
                    # Same key mismatch as above: 'nat' is never written.
                    'nat':      ns.get('nat_type', ns.get('nat', '')),
                    'ip':       ns.get('public_ip', ns.get('ip', '')),
                }
        except Exception:
            pass

        # Try /metrics as fallback
        if not node_info.get('identity'):
            try:
                m = requests.get(f'{toolkit_url}/metrics', headers=headers, timeout=6, verify=verify)
                if m.status_code == 200:
                    md = m.json()
                    ns2 = md.get('nodeStatus', {})
                    node_info['identity'] = ns2.get('identity', '')
                    node_info['version']  = ns2.get('version', '')
                    node_info['status']   = ns2.get('status', 'unknown')
            except Exception:
                pass

        # Auto-generate label from IP + version
        ip = node_info.get('ip', '')
        ver = node_info.get('version', '')
        identity = node_info.get('identity', '')
        short_id = f'{identity[:6]}…{identity[-4:]}' if len(identity) > 10 else identity
        suggested_label = ip or short_id or 'Remote Node'
        if ver:
            suggested_label += f' (v{ver})'

        return jsonify({
            'success':         True,
            'suggested_label': suggested_label,
            'identity':        identity,
            'version':         ver,
            'status':          node_info.get('status', 'unknown'),
            'nat':             node_info.get('nat', ''),
            'ip':              ip,
        }), 200

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500



@app.route('/fleet/fetch-cert', methods=['POST'])
@require_auth
def fleet_fetch_cert():
    """Fetch the certificate an https:// node presents, for pinning (v1.4.53).

    Nothing is trusted or stored here: the certificate is returned with its
    SHA-256 fingerprint, the names it is valid for, and whether those include
    the host in the URL — which pinning needs, since requests checks the address
    against the certificate. The operator compares the fingerprint with the one
    on that node's Toolkit card; the form stores the certificate on save."""
    try:
        from urllib.parse import urlparse
        body = request.get_json(silent=True) or {}
        url = str(body.get('toolkit_url') or '').strip()
        parsed = urlparse(url)
        if parsed.scheme != 'https' or not parsed.hostname:
            return jsonify({'success': False, 'error': 'an https:// toolkit address is required'}), 400
        port = parsed.port or 443
        try:
            pem = ssl.get_server_certificate((parsed.hostname, port), timeout=8)
        except TypeError:   # Python < 3.10 has no timeout argument
            pem = ssl.get_server_certificate((parsed.hostname, port))
        info = _cert_info(pem)
        if not info:
            return jsonify({'success': False, 'error': 'the node did not present a readable certificate'}), 200
        covers = _cert_covers(info['sans'], parsed.hostname)
        return jsonify({
            'success':     True,
            'pem':         pem,
            'fingerprint': info['fingerprint'],
            'sans':        info['sans'],
            'not_after':   info['not_after'],
            'host':        parsed.hostname,
            'covers_host': covers,
        }), 200
    except (ConnectionError, OSError, ssl.SSLError) as e:
        return jsonify({'success': False, 'error': f'could not fetch the certificate: {type(e).__name__}: {str(e)[:120]}'}), 200


@app.route('/fleet/node/<node_id>/proxy/<path:endpoint>', methods=['GET', 'POST'])
@require_auth
def fleet_node_proxy(node_id, endpoint):
    """Proxy health fix/scan/persist/unpersist requests to a remote fleet node.
    The frontend sends health fix requests to the central backend.
    The central backend forwards them to the correct remote node using the stored API key.
    This way the API key never leaves the server side.
    Only allowed endpoints: system-health/fix, system-health/persist,
    system-health/unpersist, system-health/scan, earnings/chart,
    traffic/history, settle/history, sessions/archive,
    node/restart, node/settle, node/test, firewall/cleanup,
    services (stop/start).
    """
    ALLOWED = {
        'system-health/fix', 'system-health/persist',
        'system-health/unpersist', 'system-health/scan',
        'earnings/chart', 'settle/history',
        'node/restart', 'node/settle', 'node/test',
        # v1.4.95: start works while the node is down — it goes to the remote
        # toolkit, which starts the node through systemd or Docker on its machine.
        'node/start', 'node/stop',
        'node/config/current', 'node/config/set', 'node/config/reset',
        'node/config/restore-default',
        'firewall', 'firewall/cleanup',
        'firewall/fail2ban/unban', 'firewall/fail2ban/jails',
        'firewall/fail2ban/reload',
        'firewall/fail2ban/repair', 'firewall/fail2ban/start', 'firewall/fail2ban/stop',
        'firewall/ufw/add', 'firewall/ufw/delete',
        'system/fail2ban/install',
        'data/stats', 'data/delete', 'data/retention', 'data/integrity-log',
        'data/quality/history', 'data/system/history',
        'analytics/service-split', 'analytics/earnings-efficiency',
        'system/update', 'system/update/status', 'api/update-check',
        # v1.4.8: the node version block is bound to the node being viewed, so its
        # data has to come from that node — and so does the install itself. The
        # remote toolkit runs sudo on its own machine, exactly as /system/update
        # does; nothing has to cross the fleet except the request.
        'api/node-update-check', 'api/node-update',
        'services/wireguard-mode',
        # Both of these are node-bound and both were reached through
        # getNodeAwareUrl() by cards that were never added here, so the proxy
        # answered 403 on every fleet node while the card sat empty behind a
        # silent catch. Found by comparing every node-aware fetch in
        # Dashboard.jsx against this set rather than one card at a time.
        'services',
        'sessions/db/stats',
        'sessions/by-wallet',
        'consumers/top',
        'export/sessions',
        'firewall/remove-legacy-ports',
        # v1.4.71: the payment errors card counts the journal of the node being
        # viewed. It fetched from the master and showed the master's count on
        # every fleet node's page.
        'api/payment-errors',
        # v1.4.85: the fleet master can set the update branch of every node. The
        # node's own route still decides: only 'main' or 'dev', never a branch
        # behind the running version, never over local changes — and update.sh,
        # which acts on the choice as root, accepts those two words and nothing
        # else. Whoever is logged in on the master can already update and restart
        # every node through this proxy.
        'toolkit/branch',
    }
    endpoint_base = endpoint.split('?')[0]
    if (endpoint_base not in ALLOWED
            and not endpoint_base.startswith('traffic/history')
            and not endpoint_base.startswith('sessions/archive')
            and not endpoint_base.startswith('services/')):
        return jsonify({'error': f'Proxy not allowed for endpoint: {endpoint}'}), 403

    node_entry = next((n for n in _node_registry if n['id'] == node_id), None)
    if not node_entry:
        return jsonify({'error': f'Node {node_id!r} not in registry'}), 404

    toolkit_url = node_entry.get('toolkit_url', '')
    if not toolkit_url:
        return jsonify({'error': 'No toolkit_url configured for this node'}), 400

    api_key  = node_entry.get('toolkit_api_key', '')
    username = node_entry.get('toolkit_username', '')
    password = node_entry.get('toolkit_password', '')
    headers  = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'
    elif username and password:
        import base64 as _b64
        creds = _b64.b64encode(f'{username}:{password}'.encode()).decode()
        headers['Authorization'] = f'Basic {creds}'

    try:
        body = request.get_data() or b'{}'
        # Forward query params (e.g. ?range=month&limit=50&offset=0)
        query_string = request.query_string.decode('utf-8')
        target_url = f'{toolkit_url}/{endpoint}'
        if query_string:
            target_url = f'{target_url}?{query_string}'
        resp = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            data=body,
            timeout=30,
            # v1.4.6: this call had no verify= at all, while every other peer request
            # goes through _peer_verify() to pin the self-signed certificate. An https
            # node with a pinned cert therefore worked for the collector and failed
            # here, and the card reported 502 with no indication that TLS was the cause.
            verify=_peer_verify(node_entry),
        )
        # Forward non-JSON responses (e.g. CSV/TXT file downloads) raw, preserving the
        # content type and download filename. Only JSON bodies are re-serialized.
        ctype = resp.headers.get('Content-Type', '')
        if 'application/json' not in ctype.lower():
            from flask import Response as _Resp
            passthrough = {}
            if resp.headers.get('Content-Disposition'):
                passthrough['Content-Disposition'] = resp.headers['Content-Disposition']
            return _Resp(resp.content, status=resp.status_code,
                         mimetype=(ctype.split(';')[0] or 'application/octet-stream'),
                         headers=passthrough)
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({'error': f'Proxy request failed: {str(e)[:80]}'}), 502


# ── MYST token price cache ───────────────────────────────────────────────────
_myst_price_cache = {'usd': None, 'eur': None, 'fetched_at': 0}
_myst_price_lock  = Lock()
MYST_PRICE_TTL    = 300  # 5 minutes


@app.route('/myst-price', methods=['GET'])
@require_auth
def get_myst_price():
    """Live MYST token price in USD and EUR. No API key required.

    Sources — both completely free, no registration:
      USD: CoinPaprika public API (api.coinpaprika.com)
      EUR: Frankfurter ECB exchange rates (api.frankfurter.dev) applied to USD price

    Returns {usd, eur, cached, stale?} — never errors, returns nulls on failure.
    """
    now = time.time()
    with _myst_price_lock:
        if now - _myst_price_cache['fetched_at'] < MYST_PRICE_TTL:
            return jsonify({
                'usd': _myst_price_cache['usd'],
                'eur': _myst_price_cache['eur'],
                'source': 'coinpaprika',
                'cached': True,
            }), 200

    try:
        # Step 1: MYST/USD from CoinPaprika — free public API, no key needed
        resp = requests.get(
            'https://api.coinpaprika.com/v1/tickers/myst-mysterium',
            timeout=6,
        )
        resp.raise_for_status()
        usd = float(resp.json()['quotes']['USD']['price'])

        # Step 2: USD→EUR rate from Frankfurter (ECB data) — free, no key needed.
        # The old api.frankfurter.app host now 301-redirects; api.frankfurter.dev/v1 is current.
        eur = None
        try:
            fx = requests.get(
                'https://api.frankfurter.dev/v1/latest',
                params={'from': 'USD', 'to': 'EUR'},
                timeout=5,
            )
            fx.raise_for_status()
            eur_rate = float(fx.json()['rates']['EUR'])
            eur = round(usd * eur_rate, 6)
        except Exception:
            pass  # EUR unavailable — USD still shown

        usd = round(usd, 6)
        with _myst_price_lock:
            _myst_price_cache.update({'usd': usd, 'eur': eur, 'fetched_at': time.time()})
        return jsonify({'usd': usd, 'eur': eur, 'source': 'coinpaprika', 'cached': False}), 200

    except Exception as e:
        logger.warning(f'MYST price fetch failed: {e}')
        with _myst_price_lock:
            if _myst_price_cache['usd'] is not None:
                return jsonify({
                    'usd': _myst_price_cache['usd'],
                    'eur': _myst_price_cache['eur'],
                    'source': 'coinpaprika',
                    'cached': True,
                    'stale': True,
                }), 200
        return jsonify({'usd': None, 'eur': None, 'error': str(e)}), 200


@app.route('/history', methods=['GET'])
@require_auth
def get_history():
    """Recent per-cycle summaries (v1.4.47: summaries, not full metrics copies)."""
    limit = request.args.get('limit', 100, type=int)
    limit = min(max(limit, 1), 1000)  # Clamp between 1-1000
    with metrics_lock:
        history = list(metrics_history)[-limit:]
    return jsonify({'history': history}), 200


@app.route('/earnings/chart', methods=['GET'])
@require_auth
def get_earnings_chart():
    """Return earnings snapshot history for charting.

    Aggregates hourly snapshots into daily buckets.
    Corrupt snapshots (from rate-limited sessions where session_total was
    stored as lifetime) are detected and removed before aggregation.
    A snapshot is corrupt when lifetime makes an unrealistically large jump
    (>20 MYST between consecutive hourly snapshots — impossible in normal
    operation where the node earns ~0.5-2 MYST/day).
    """
    try:
        # Read from EarningsDB SQLite — no time limit, full history
        EarningsDB.init()
        raw_rows = EarningsDB.get_all_for_chart()  # all time, no cutoff

        if not raw_rows:
            # Fallback to in-memory cache if DB empty
            EarningsDeltaTracker._load(force=True)
            raw_rows = EarningsDeltaTracker._snapshots

        if not raw_rows:
            return jsonify({'daily': [], 'snapshots': [], 'days': 0}), 200

        # Parse timestamps
        parsed = []
        for s in raw_rows:
            try:
                t = datetime.fromisoformat(str(s['time']).replace('Z', '+00:00'))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                parsed.append({
                    't':        t,
                    'lifetime': float(s.get('lifetime', 0) or 0),
                    'source':   s.get('source', 'unknown'),
                })
            except Exception:
                pass

        if not parsed:
            return jsonify({'daily': [], 'snapshots': [], 'days': 0}), 200

        clean = sorted(parsed, key=lambda x: x['t'])

        # Filter out snapshots where lifetime went backwards — these are corrupt
        # entries caused by node restarts, settlements gone wrong, or DB migration
        # issues. A lifetime value that is lower than the previous one is impossible
        # in normal operation and causes inflated daily delta calculations.
        validated = []
        prev_lt = None
        for entry in clean:
            # Drop snapshots where lifetime goes backwards (impossible — monotonic),
            # OR jumps forward by an absurd amount (> 50 MYST between consecutive
            # snapshots). No node earns 50 MYST in one snapshot interval, so such a
            # jump is a corrupt reading (wrong-node/fleet bleed) and would otherwise
            # render as one giant daily bar. Matches the write-side guard in record().
            if prev_lt is None or (prev_lt - 0.001) <= entry['lifetime'] <= (prev_lt + 50):
                validated.append(entry)
                prev_lt = entry['lifetime']
        clean = validated


        # ── Daily aggregation ───────────────────────────────────────────
        from collections import OrderedDict
        daily_map = OrderedDict()
        for entry in clean:
            # Use TOOLKIT_TZ for date bucketing so bars align with local midnight,
            # not UTC midnight. Without this, Belgium (UTC+2) sees the first 2h of
            # each local day attributed to the previous bar.
            day = entry['t'].astimezone(TOOLKIT_TZ).strftime('%Y-%m-%d')
            if day not in daily_map:
                daily_map[day] = {'first': entry['lifetime'], 'last': entry['lifetime'], 'date': day}
            else:
                daily_map[day]['last'] = entry['lifetime']

        # Fill gaps: ensure every calendar day between oldest and newest is present
        # Days without a snapshot get earned=0 and carry forward the last known lifetime
        if daily_map:
            from datetime import date as _date
            oldest_d = _date.fromisoformat(list(daily_map.keys())[0])
            newest_d = datetime.now(TOOLKIT_TZ).date()  # local date — matches bucketing above
            filled_map = OrderedDict()
            last_lifetime = list(daily_map.values())[0]['first']
            cur = oldest_d
            while cur <= newest_d:
                day_str = cur.isoformat()
                if day_str in daily_map:
                    filled_map[day_str] = daily_map[day_str]
                    last_lifetime = daily_map[day_str]['last']
                else:
                    # Gap day — no snapshot, carry forward last known lifetime
                    filled_map[day_str] = {'first': last_lifetime, 'last': last_lifetime, 'date': day_str, 'gap': True}
                cur = _date.fromordinal(cur.toordinal() + 1)
            daily_map = filled_map

        days_list = list(daily_map.values())
        daily_out = []
        last_real_lifetime = None
        for i, d in enumerate(days_list):
            if d.get('gap'):
                earned = 0.0
            else:
                if last_real_lifetime is not None:
                    earned = max(0.0, round(d['last'] - last_real_lifetime, 4))
                else:
                    # First real snapshot day — earned = delta within that day itself
                    # (last - first of that day), not forced to 0 anymore
                    earned = max(0.0, round(d['last'] - d['first'], 4))
                last_real_lifetime = d['last']
            daily_out.append({
                'date':     d['date'],
                'earned':   earned,
                'lifetime': round(d['last'], 4),
                'gap':      d.get('gap', False),
            })

        # v1.4.91: days whose total stood still while sessions were paid.
        SessionEarnings.add_to_days(daily_out, raw_rows)

        # days = total calendar span (oldest to newest), regardless of gaps
        calendar_span = ((_date.fromisoformat(daily_out[-1]['date']) - _date.fromisoformat(daily_out[0]['date'])).days + 1) if daily_out else 0

        step = max(1, len(clean) // 200)  # Max 200 points for charting
        raw = [{'time': e['t'].isoformat(), 'lifetime': round(e['lifetime'], 4)}
               for e in clean[::step]]

        return jsonify({
            'daily':     daily_out,
            'snapshots': raw,
            'days':      calendar_span,
            'oldest':    daily_out[0]['date'] if daily_out else None,
            'newest':    daily_out[-1]['date'] if daily_out else None,
            # v1.4.90: the day in the node's timezone. The browser compared with the
            # UTC date, which is still yesterday after midnight east of Greenwich.
            'today':     local_today(),
        }), 200

    except Exception as e:
        logger.warning(f'earnings/chart error: {e}')
        return jsonify({'daily': [], 'snapshots': [], 'days': 0, 'error': str(e)}), 200


@app.route('/traffic/history', methods=['GET'])
@require_auth
def get_traffic_history():
    """Return traffic history from SQLite for charting.

    Query params:
      range = '3month' | 'year' | 'all'  (default: all)

    Data source strategy:
      - SQLite daily_traffic rows are the primary source (vnstat_daily snapshots).
      - vnstat_month_import rows fill months BEFORE the toolkit existed.
      - For any month that has both monthly-import and daily rows, daily rows win
        UNLESS the daily rows only cover a partial month — in that case we keep
        the monthly import so the total isn't understated.
      - Period totals are summed from the resulting de-duplicated rows.
    """
    try:
        rng = request.args.get('range', 'all')
        if rng == '7d':
            rows = TrafficDB.get_range(days_back=7)
        elif rng == '30d':
            rows = TrafficDB.get_range(days_back=30)
        elif rng == '90d' or rng == '3month':
            rows = TrafficDB.get_range(months_back=3)
        elif rng == '1y' or rng == 'year':
            rows = TrafficDB.get_range(months_back=12)
        else:
            rows = TrafficDB.get_range()

        totals = TrafficDB.get_totals()

        # Supplement: for the CURRENT month, replace SQLite partial-daily total
        # with the live vnstat monthly total (which is always complete).
        # This fixes the "3 Months < Month" anomaly caused by partial daily coverage.
        try:
            vnstat = MetricsCollector._get_vnstat_traffic()
            if vnstat:
                from datetime import date as _date
                today = _date.today()
                this_month = today.strftime('%Y-%m')
                MB = 1024 * 1024

                live_vpn_rx = vnstat.get('vpn_month_rx', 0) / MB
                live_vpn_tx = vnstat.get('vpn_month_tx', 0) / MB
                live_nic_rx = vnstat.get('month_rx', 0) / MB
                live_nic_tx = vnstat.get('month_tx', 0) / MB

                # Remove all rows for the current month from the SQLite result
                rows = [r for r in rows
                        if not r['date'].startswith(this_month)]

                # Inject a synthetic "current month total" row
                rows.append({
                    'date':       f"{this_month}-01",
                    'vpn_rx_mb':  round(live_vpn_rx, 2),
                    'vpn_tx_mb':  round(live_vpn_tx, 2),
                    'nic_rx_mb':  round(live_nic_rx, 2),
                    'nic_tx_mb':  round(live_nic_tx, 2),
                    'source':     'vnstat_live_month',
                })
                rows.sort(key=lambda r: r['date'])
        except Exception as _e:
            logger.debug(f"traffic/history live supplement failed: {_e}")

        # Compute period totals from final rows
        period_vpn_rx = sum(r['vpn_rx_mb'] for r in rows)
        period_vpn_tx = sum(r['vpn_tx_mb'] for r in rows)
        period_nic_rx = sum(r['nic_rx_mb'] for r in rows)
        period_nic_tx = sum(r['nic_tx_mb'] for r in rows)

        return jsonify({
            'rows':             rows,
            'range':            rng,
            'period_vpn_rx':    round(period_vpn_rx, 2),
            'period_vpn_tx':    round(period_vpn_tx, 2),
            'period_vpn_total': round(period_vpn_rx + period_vpn_tx, 2),
            'period_nic_rx':    round(period_nic_rx, 2),
            'period_nic_tx':    round(period_nic_tx, 2),
            'period_nic_total': round(period_nic_rx + period_nic_tx, 2),
            'alltime':          totals,
        }), 200
    except Exception as e:
        logger.warning(f'traffic/history error: {e}')
        return jsonify({'rows': [], 'error': str(e)}), 200


@app.route('/sessions/archive', methods=['GET'])
@require_auth
def get_sessions_archive():
    """Return sessions from SessionDB (persistent SQLite archive).
    These include sessions from before node restarts — the full history.
    The frontend uses this to fill the History tab with sessions not in
    the live TequilAPI store (which resets on each node daemon restart).

    Query params:
      limit  (int, default 200, max 500)
      offset (int, default 0)
      service_type (str, optional filter)
    """
    try:
        limit  = min(int(request.args.get('limit', 200)), 500)
        offset = int(request.args.get('offset', 0))
        svc    = request.args.get('service_type', None)
        search = (request.args.get('search', '') or '').strip()

        rows = SessionDB.get_range(limit=limit, offset=offset, service_type=svc,
                                   search=(search or None))
        stats = SessionDB.get_stats()
        # When a search is active, total/has_more must reflect the filtered set.
        total = SessionDB.count(service_type=svc, search=search) if search else stats.get('total', 0)

        # Normalize rows to match the live session format the frontend expects
        out = []
        for r in rows:
            tokens = int(r.get('tokens', 0) or 0)
            b_sent = int(r.get(_NODE_OUT_FIELD, 0) or 0)   # sent by this node
            b_recv = int(r.get(_NODE_IN_FIELD, 0) or 0)    # received by this node
            started = r.get('started_at', '') or ''
            started_fmt = ''
            if started:
                try:
                    from datetime import timezone as _tz
                    st = datetime.fromisoformat(started.replace('Z', '+00:00'))
                    if st.tzinfo is None:
                        st = st.replace(tzinfo=_tz.utc)
                    started_fmt = st.strftime('%d/%m/%Y, %H:%M:%S')
                except Exception:
                    started_fmt = started[:16]

            dur_secs = int(r.get('duration_secs', 0) or 0)
            h = dur_secs // 3600
            m = (dur_secs % 3600) // 60
            s = dur_secs % 60
            duration_str = f"{h:02d}:{m:02d}:{s:02d}" if dur_secs > 0 else '—'

            out.append({
                'id':               r.get('id', ''),
                'consumer_id':      r.get('consumer_id', ''),
                'consumer_country': r.get('consumer_country', ''),
                'service_type':     r.get('service_type', 'unknown'),
                'status':           r.get('status', 'completed'),
                'started':          started,
                'started_fmt':      started_fmt,
                'duration':         duration_str,
                'duration_secs':    dur_secs,
                'data_in':          round(b_recv / (1024 * 1024), 2),
                'data_out':         round(b_sent / (1024 * 1024), 2),
                'data_total':       round((b_sent + b_recv) / (1024 * 1024), 2),
                'tokens':           tokens,
                'earnings_myst':    round(tokens / 1e18, 8),
                'is_paid':          tokens > 0,
                'is_active':        False,
                'bytes_pending':    False,
                'source':           'archive',  # distinguish from live sessions
            })

        return jsonify({
            'items':       out,
            'total':       total,
            'offset':      offset,
            'limit':       limit,
            'has_more':    (offset + len(out)) < total,
            'stats':       stats,
        }), 200

    except Exception as e:
        logger.warning(f'sessions/archive error: {e}')
        return jsonify({'items': [], 'total': 0, 'error': str(e)}), 200


@app.route('/export/sessions', methods=['GET'])
@require_auth
def export_sessions():
    """Export archived sessions as CSV or TXT (read-only, from sessions_history.db).

    Query params:
      format   csv | txt   (default csv)
      days     30 | 90 | 0  (0 = all history; default 30)
      wallet   optional consumer_id (0x...) exact-match filter
      service  optional service_type filter

    Uses frozen tokens from the session archive so settled earnings are accurate.
    Read-only — touches no databases and makes no node calls.
    """
    try:
        from flask import Response
        import csv as _csv, io as _io

        fmt = (request.args.get('format', 'csv') or 'csv').lower()
        if fmt not in ('csv', 'txt'):
            fmt = 'csv'
        try:
            days = int(request.args.get('days', 30))
        except (TypeError, ValueError):
            days = 30
        wallet  = (request.args.get('wallet', '') or '').strip()
        service = (request.args.get('service', '') or '').strip()

        clauses, params = [], []
        if days and days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
            clauses.append("started_at >= ?"); params.append(cutoff)
        if wallet:
            clauses.append("consumer_id = ?"); params.append(wallet)
        if service:
            clauses.append("service_type = ?"); params.append(service)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""

        rows = []
        try:
            with SessionDB._lock:
                conn = SessionDB._conn()
                rows = [dict(r) for r in conn.execute(
                    f"SELECT id, started_at, consumer_id, consumer_country, service_type, "
                    f"bytes_sent, bytes_received, tokens, status FROM sessions{where} "
                    f"ORDER BY started_at DESC", params).fetchall()]
                conn.close()
        except Exception as e:
            return jsonify({'error': f'export query failed: {e}'}), 200

        tot_earn = sum(int(r.get('tokens', 0) or 0) for r in rows) / 1e18
        tot_out  = sum(int(r.get(_NODE_OUT_FIELD, 0) or 0) for r in rows) / (1024 * 1024)
        tot_in   = sum(int(r.get(_NODE_IN_FIELD, 0) or 0) for r in rows) / (1024 * 1024)

        period_label = 'all' if not days or days <= 0 else f'last-{days}d'
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
        fname = f"mysterium_sessions_{period_label}_{stamp}.{fmt}"

        if fmt == 'csv':
            buf = _io.StringIO()
            w = _csv.writer(buf)
            w.writerow(['session_id', 'started_at', 'consumer_wallet', 'country', 'service_type',
                        'data_out_mb', 'data_in_mb', 'earned_myst', 'status'])
            for r in rows:
                w.writerow([
                    r.get('id', ''), r.get('started_at', ''), r.get('consumer_id', ''),
                    r.get('consumer_country', '') or '', r.get('service_type', '') or '',
                    round(int(r.get(_NODE_OUT_FIELD, 0) or 0) / (1024 * 1024), 3),
                    round(int(r.get(_NODE_IN_FIELD, 0) or 0) / (1024 * 1024), 3),
                    round(int(r.get('tokens', 0) or 0) / 1e18, 6),
                    r.get('status', '') or '',
                ])
            body, mime = buf.getvalue(), 'text/csv'
        else:
            L = []
            L.append("Mysterium Node Toolkit — session export")
            _flt = (f" · wallet={wallet}" if wallet else "") + (f" · service={service}" if service else "")
            L.append(f"Period: {period_label}{_flt}")
            L.append(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
            L.append(f"Sessions: {len(rows)} · Earned: {tot_earn:.6f} MYST · "
                     f"Out: {tot_out:.2f} MB · In: {tot_in:.2f} MB")
            L.append("-" * 104)
            L.append(f"{'started_at':<20} {'wallet':<14} {'cc':<3} {'service':<14} "
                     f"{'out_mb':>10} {'in_mb':>10} {'MYST':>12} status")
            for r in rows:
                L.append(
                    f"{(r.get('started_at', '') or '')[:19]:<20} "
                    f"{(r.get('consumer_id', '') or '')[:12]:<14} "
                    f"{(r.get('consumer_country', '') or '')[:3]:<3} "
                    f"{(r.get('service_type', '') or '')[:14]:<14} "
                    f"{int(r.get(_NODE_OUT_FIELD, 0) or 0) / (1024 * 1024):>10.2f} "
                    f"{int(r.get(_NODE_IN_FIELD, 0) or 0) / (1024 * 1024):>10.2f} "
                    f"{int(r.get('tokens', 0) or 0) / 1e18:>12.6f} {r.get('status', '') or ''}"
                )
            body, mime = "\n".join(L) + "\n", 'text/plain'

        return Response(body, mimetype=mime,
                        headers={'Content-Disposition': f'attachment; filename="{fname}"'})
    except Exception as e:
        logger.warning(f'export/sessions error: {e}')
        return jsonify({'error': str(e)}), 200


@app.route('/consumers/top', methods=['GET'])
@require_auth
def consumers_top():
    """On-demand consumer list for the Consumers tab — no longer sent on every poll.

    Until v1.3.7, the full consumer array (top_consumers, unbounded — 1000+ entries on
    an active node) was embedded in EVERY /metrics response (default poll: every 5s),
    regardless of whether the Consumers tab was even open. That shipped a large,
    repeated, mostly-unused JSON payload over the network on every single poll — real,
    measured bandwidth waste (confirmed via nethogs on a live node). It is now computed
    only when this endpoint is called, which the frontend does when the Consumers tab
    is opened — the same on-demand pattern used for wallet history.

    Read from sessions_history.db, plus the node's live sessions (v1.4.69). Until
    v1.4.69 this read the archive only, while its docstring promised results identical
    to the inline list: a live session's archived row holds 0 tokens and 0 bytes (the
    node writes them at close), so the biggest consumer of the moment — 16.55 MYST on
    a 170-hour session — sat under "No traffic", and active_sessions was never set, so
    every consumer showed as offline. Live tokens and bytes now count when they are
    larger, a live session not yet archived is added, and each live session marks its
    consumer as connected.
    """
    try:
        rows = SessionDB.get_range(limit=50000, offset=0)
    except Exception as e:
        return jsonify({'top_consumers': [], 'unique_consumers': 0,
                         'paying_consumers': 0, 'unpaid_consumers': 0, 'unpaid_mb': 0.0,
                         'test_consumers': 0, 'no_traffic_consumers': 0,
                         'error': str(e)}), 200

    consumer_map = {}

    def _add(cid, country, data_mb, earnings, started, svc, is_live=False):
        if cid not in consumer_map:
            consumer_map[cid] = {
                'consumer_id': cid, 'consumer_country': country or '',
                'sessions': 0, 'active_sessions': 0,
                'total_data_mb': 0, 'total_earnings': 0,
                'last_seen': '', '_service_types': set(),
            }
        c = consumer_map[cid]
        c['sessions'] += 1
        if is_live:
            c['active_sessions'] += 1
        c['total_data_mb'] += data_mb
        c['total_earnings'] += earnings
        if country and not c['consumer_country']:
            c['consumer_country'] = country
        if svc:
            c['_service_types'].add(svc)
        if started and started > c['last_seen']:
            c['last_seen'] = started

    live = _live_consumer_sessions()

    def _live_figures(ls):
        try:
            mb = (int(ls.get('bytes_sent') or 0) + int(ls.get('bytes_received') or 0)) / (1024 * 1024)
            return mb, int(ls.get('tokens') or 0) / 1e18
        except (TypeError, ValueError):
            return 0.0, 0.0

    for row in rows:
        cid = row.get('consumer_id', '') or 'unknown'
        data_mb = ((row.get('bytes_sent', 0) or 0) + (row.get('bytes_received', 0) or 0)) / (1024 * 1024)
        # tokens is TEXT since v1.4.4 — convert before arithmetic
        earn = _tokens_to_myst(row.get('tokens'))
        ls = live.pop(row.get('id'), None)
        if ls is not None:
            l_mb, l_earn = _live_figures(ls)
            data_mb, earn = max(data_mb, l_mb), max(earn, l_earn)
        _add(cid, row.get('consumer_country', '') or '', data_mb, earn,
             row.get('started_at', '') or '', row.get('service_type', '') or '',
             is_live=ls is not None)

    # Live sessions the archive has not stored yet.
    for ls in live.values():
        l_mb, l_earn = _live_figures(ls)
        _add(ls.get('consumer_id') or 'unknown',
             ls.get('consumer_country', '') or '', l_mb, l_earn,
             ls.get('created_at', '') or '', ls.get('service_type', '') or '', is_live=True)

    for c in consumer_map.values():
        c['service_types'] = sorted(c.pop('_service_types', set()))

    top_consumers = sorted(consumer_map.values(),
                            key=lambda c: (-c['total_earnings'], -c['total_data_mb']))

    # v1.4.57: the same payment class as the session list (see _payment_class).
    for c in top_consumers:
        c['payment_class'] = _payment_class(c['total_earnings'], c['total_data_mb'])
    return jsonify({
        'top_consumers': top_consumers,
        'unique_consumers': len(consumer_map),
        **_payment_summary(top_consumers),
    }), 200


@app.route('/sessions/by-wallet', methods=['GET'])
@require_auth
def sessions_by_wallet():
    """Return all archived sessions for one consumer wallet, for in-UI display.

    Query params:
      wallet   consumer_id (0x...) exact-match — required
      limit    max rows to return (default 500, cap 2000)

    Read-only from sessions_history.db. Complements /export/sessions (which returns a
    downloadable CSV/TXT); this returns JSON with a per-wallet summary so the dashboard
    can show a wallet's full history inline (audit view — who used the node and when).
    """
    try:
        wallet = (request.args.get('wallet', '') or '').strip()
        if not wallet:
            return jsonify({'error': 'wallet parameter required', 'items': [], 'summary': {}}), 200
        try:
            limit = min(max(int(request.args.get('limit', 500)), 1), 2000)
        except (TypeError, ValueError):
            limit = 500

        rows = []
        try:
            with SessionDB._lock:
                conn = SessionDB._conn()
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, started_at, consumer_id, consumer_country, service_type, "
                    "bytes_sent, bytes_received, tokens, status, first_seen, last_seen "
                    "FROM sessions WHERE consumer_id = ? "
                    "ORDER BY started_at DESC LIMIT ?", (wallet, limit)).fetchall()]
                conn.close()
        except Exception as e:
            return jsonify({'error': f'query failed: {e}', 'items': [], 'summary': {}}), 200

        items = []
        tot_out = tot_in = 0
        tot_tokens = 0
        by_service = {}
        for r in rows:
            b_out = int(r.get(_NODE_OUT_FIELD, 0) or 0)
            b_in  = int(r.get(_NODE_IN_FIELD, 0) or 0)
            tok   = int(r.get('tokens', 0) or 0)
            tot_out += b_out; tot_in += b_in; tot_tokens += tok
            svc = r.get('service_type', '') or ''
            by_service[svc] = by_service.get(svc, 0) + 1
            items.append({
                'id':               r.get('id', ''),
                'started':          r.get('started_at', ''),
                'consumer_id':      r.get('consumer_id', ''),
                'consumer_country': r.get('consumer_country', '') or '',
                'service_type':     svc,
                'data_out':         round(b_out / (1024 * 1024), 2),
                'data_in':          round(b_in / (1024 * 1024), 2),
                'data_total':       round((b_out + b_in) / (1024 * 1024), 2),
                'earnings_myst':    round(tok / 1e18, 8),
                'status':           r.get('status', '') or '',
            })

        # v1.4.57: the same payment class as the consumer list (see _payment_class).
        total_data_mb = (tot_out + tot_in) / (1024 * 1024)
        earnings_myst = tot_tokens / 1e18

        summary = {
            'wallet':          wallet,
            'sessions':        len(items),
            'data_out_mb':     round(tot_out / (1024 * 1024), 2),
            'data_in_mb':      round(tot_in / (1024 * 1024), 2),
            'data_total_mb':   round(total_data_mb, 2),
            'earnings_myst':   round(earnings_myst, 8),
            'by_service':      by_service,
            'first_session':   items[-1]['started'] if items else '',
            'last_session':    items[0]['started'] if items else '',
            'payment_class':   _payment_class(earnings_myst, total_data_mb),
        }
        return jsonify({'items': items, 'summary': summary}), 200
    except Exception as e:
        logger.warning(f'sessions/by-wallet error: {e}')
        return jsonify({'error': str(e), 'items': [], 'summary': {}}), 200


@app.route('/sessions/db/stats', methods=['GET'])
@require_auth
def get_session_db_stats():
    """Return SessionDB summary stats for display in Analytics card."""
    try:
        stats = SessionDB.get_stats()
        return jsonify(stats), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 200


@app.route('/services/<service_id>/stop', methods=['POST'])
@require_auth
def stop_service(service_id):
    """Stop a running service via TequilAPI DELETE /services/{id}.
    Accepts optional service_type in body to resolve stale UUIDs and handle linked services.
    scraping <-> quic_scraping are always stopped together.
    """
    LINKED = {'scraping': 'quic_scraping', 'quic_scraping': 'scraping'}
    INTERNAL_TYPES = {'monitoring', 'noop'}
    try:
        body = request.get_json() or {}
        service_type = body.get('service_type', '')
        if service_type in INTERNAL_TYPES:
            return jsonify({'success': False, 'error': f'{service_type} is node-managed and cannot be toggled'}), 200
        headers = MetricsCollector.get_tequilapi_headers()
        for node_url in NODE_API_URLS:
            try:
                # Fetch current running services to resolve fresh UUIDs
                current = {}
                try:
                    sr = requests.get(f'{node_url}/services', headers=headers, timeout=5)
                    if sr.status_code == 200:
                        for s in sr.json():
                            current[s.get('type', '')] = s.get('id', '')
                except Exception:
                    pass

                # Resolve UUID: use fresh one if available, fall back to passed service_id
                target_id = current.get(service_type, service_id) if service_type else service_id

                def do_stop(sid):
                    r = requests.delete(f'{node_url}/services/{sid}', headers=headers, timeout=10)
                    ok = r.status_code in (200, 202, 204)
                    if not ok:
                        try:
                            err_body = r.json()
                            err_msg = err_body.get('message') or err_body.get('error') or str(r.status_code)
                        except Exception:
                            err_msg = f'HTTP {r.status_code}'
                        logger.warning(f"stop_service {sid}: TequilAPI returned {r.status_code}: {err_msg}")
                        return ok, err_msg
                    return ok, None

                ok, err_msg = do_stop(target_id)

                # Stop linked service if applicable (scraping <-> quic_scraping)
                if service_type in LINKED:
                    linked_type = LINKED[service_type]
                    linked_id = current.get(linked_type)
                    if linked_id:
                        do_stop(linked_id)

                if ok:
                    # The node rewrites active-services itself on every stop.
                    return jsonify({'success': True, 'message': f'Service stopped'}), 200
                else:
                    return jsonify({'success': False, 'error': err_msg or f'Stop failed for {target_id}'}), 200
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 200
        return jsonify({'success': False, 'error': 'No node available'}), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 200


@app.route('/services/start', methods=['POST'])
@require_auth
def start_service():
    """Start a service via TequilAPI POST /services.
    Body: {service_type: 'wireguard'|'dvpn'|'data_transfer'|'scraping'}
    Automatically fetches provider identity from TequilAPI.
    scraping <-> quic_scraping are always started together.

    NOTE: access_policies are NOT sent in the payload — the node reads them
    from its own config (wireguard.access-policies, access-policy.list flags).
    Public (wireguard) is switched through /services/wireguard-mode.
    """
    LINKED = {'scraping': 'quic_scraping', 'quic_scraping': 'scraping'}
    INTERNAL_TYPES = {'monitoring', 'noop'}
    try:
        body = request.get_json() or {}
        service_type = body.get('service_type', '')
        if not service_type:
            return jsonify({'success': False, 'error': 'service_type required'}), 200
        if service_type in INTERNAL_TYPES:
            return jsonify({'success': False, 'error': f'{service_type} is node-managed and cannot be toggled'}), 200

        headers = MetricsCollector.get_tequilapi_headers()
        headers['Content-Type'] = 'application/json'

        for node_url in NODE_API_URLS:
            try:
                # Get provider identity first
                provider_id = None
                try:
                    id_resp = requests.get(f'{node_url}/identities', headers=headers, timeout=5)
                    if id_resp.status_code == 200:
                        ids = id_resp.json().get('identities', [])
                        if ids:
                            provider_id = ids[0]['id']
                except Exception:
                    pass

                def do_start(stype):
                    # Payload: only type + provider_id.
                    # access_policies are node-config level, not per-request.
                    payload = {'type': stype}
                    if provider_id:
                        payload['provider_id'] = provider_id
                    r = requests.post(f'{node_url}/services', headers=headers, json=payload, timeout=10)
                    ok = r.status_code in (200, 201)
                    if not ok:
                        try:
                            err_body = r.json()
                            err_msg = err_body.get('message') or err_body.get('error') or str(r.status_code)
                        except Exception:
                            err_msg = f'HTTP {r.status_code}'
                        logger.warning(f"start_service {stype}: TequilAPI returned {r.status_code}: {err_msg}")
                        return ok, err_msg
                    return ok, None

                ok, err_msg = do_start(service_type)

                # Start linked service if applicable (scraping <-> quic_scraping)
                if service_type in LINKED:
                    do_start(LINKED[service_type])

                if ok:
                    # The node adds it to active-services itself on every start.
                    return jsonify({'success': True, 'message': f'Service {service_type} started'}), 200
                else:
                    return jsonify({'success': False, 'error': err_msg or f'Start failed for {service_type}'}), 200
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 200

        return jsonify({'success': False, 'error': 'No node available'}), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 200


# ── Public (wireguard) access mode — v1.4.62 ──────────────────────────────────
#
# Everything here goes through TequilAPI routes that exist in the node
# (checked against node 1.39.x source):
#   GET    /services                 running services; the policy the Public
#                                    service actually enforces is in
#                                    proposal.access_policies = [{id, source}]
#   DELETE /services/{id}            stop; the node itself then rewrites
#                                    active-services, so it stays off after
#                                    a node restart
#   POST   /services                 start with an explicit access_policies
#                                    list; the node adds it to active-services
#   GET    /config                   merged config (defaults + user + CLI)
#   POST   /config/user              persist wireguard.access-policies
# There is no POST /config — that was the HTTP 404. The node reads the access
# policy only when a service starts, so a policy change means a service restart,
# and that drops the Public sessions that are active at that moment.

_WG_VERIFIED_POLICY = 'mysterium'
_WG_MODE_LOCK = Lock()


def _wg_err_text(resp):
    try:
        body = resp.json()
        msg = body.get('message') or body.get('error') or ''
        if isinstance(msg, dict):
            msg = msg.get('message') or str(msg)
        if msg:
            return f'HTTP {resp.status_code}: {msg}'
    except Exception:
        pass
    return f'HTTP {resp.status_code}'


def _wg_find_service(node_url, headers):
    """The wireguard service entry from GET /services, or None. Raises on API failure."""
    r = requests.get(f'{node_url}/services', headers=headers, timeout=5)
    if r.status_code != 200:
        raise RuntimeError(f'GET /services failed: {_wg_err_text(r)}')
    for svc in (r.json() or []):
        if isinstance(svc, dict) and svc.get('type') == 'wireguard':
            return svc
    return None


def _wg_policy_ids(svc):
    """Sorted access-policy ids the running service enforces ([] = open)."""
    pols = ((svc or {}).get('proposal') or {}).get('access_policies') or []
    ids = set()
    for p in pols:
        if isinstance(p, dict) and str(p.get('id') or '').strip():
            ids.add(str(p['id']).strip())
    return sorted(ids)


def _wg_mode_for_ids(ids):
    if not ids:
        return 'open'
    if ids == [_WG_VERIFIED_POLICY]:
        return 'verified'
    return 'custom'


def _wg_ids_for_mode(mode):
    return [_WG_VERIFIED_POLICY] if mode == 'verified' else []


def _wg_cfg_value(data, key):
    """Read a dotted key from the node's nested config map (also accepts flat keys)."""
    if not isinstance(data, dict):
        return None
    if key in data:
        return data[key]
    node = data
    for seg in key.split('.'):
        if not isinstance(node, dict) or seg not in node:
            return None
        node = node[seg]
    return node


def _wg_split_ids(raw):
    if isinstance(raw, (list, tuple)):
        parts = [str(x) for x in raw]
    else:
        parts = str(raw or '').split(',')
    return sorted({p.strip() for p in parts if p.strip()})


def _wg_restart_state(node_url, headers):
    """What the node will use for Public after a node restart, and where it comes from.

    Mirrors the node's own getPolicies(): wireguard.access-policies, and when
    that is empty, access-policy.list. Returns None when the config can't be read,
    else {'ids', 'key', 'list_ids'} — key is the setting the ids come from (None
    when neither is set), list_ids what access-policy.list holds.
    """
    try:
        r = requests.get(f'{node_url}/config', headers=headers, timeout=5)
        if r.status_code != 200:
            return None
        data = (r.json() or {}).get('data') or {}
    except Exception:
        return None
    wg_ids = _wg_split_ids(_wg_cfg_value(data, 'wireguard.access-policies'))
    list_ids = _wg_split_ids(_wg_cfg_value(data, 'access-policy.list'))
    if wg_ids:
        return {'ids': wg_ids, 'key': 'wireguard.access-policies', 'list_ids': list_ids}
    return {'ids': list_ids, 'key': 'access-policy.list' if list_ids else None, 'list_ids': list_ids}


def _wg_restart_saveable(state, live_mode):
    """Whether storing live_mode through wireguard.access-policies would make a node
    restart keep it. Open cannot override a non-empty access-policy.list: the node
    falls back to that list whenever wireguard.access-policies is empty."""
    if not state or live_mode not in ('open', 'verified'):
        return False
    return live_mode == 'verified' or not state['list_ids']


def _wg_restart_note(state, live_mode):
    """Text when the node would come back in another mode after a restart, else ''."""
    if state is None or live_mode == 'off':
        return ''
    restart_mode = _wg_mode_for_ids(state['ids'])
    if restart_mode == live_mode:
        return ''
    shown = ','.join(state['ids']) if state['ids'] else 'none'
    note = (f'After a node restart Public would start as {restart_mode} '
            f'({state["key"]} = {shown} in the node config')
    if state['key'] == 'access-policy.list':
        note += '; the node uses it when wireguard.access-policies is empty'
    note += ').'
    if not _wg_restart_saveable(state, live_mode):
        note += (' Saving from here cannot change that: access-policy.list is a general '
                 'node setting the toolkit does not change.')
    return note


def _wg_provider_id(node_url, headers, svc):
    if svc and svc.get('provider_id'):
        return svc['provider_id']
    try:
        r = requests.get(f'{node_url}/identities', headers=headers, timeout=5)
        if r.status_code == 200:
            ids = (r.json() or {}).get('identities') or []
            if ids:
                return ids[0].get('id') or None
    except Exception:
        pass
    return None


def _wg_wait(node_url, headers, want_ids=None, want_gone=False, timeout=12.0):
    """Poll GET /services until the wireguard service is gone, or runs with want_ids.

    Returns (ok, svc_or_None).
    """
    deadline = time.time() + timeout
    svc = None
    while True:
        try:
            svc = _wg_find_service(node_url, headers)
        except Exception:
            svc = None
        if want_gone and svc is None:
            return True, None
        if (not want_gone and svc is not None and svc.get('status') == 'Running'
                and _wg_policy_ids(svc) == want_ids):
            return True, svc
        if time.time() >= deadline:
            return False, svc
        time.sleep(0.5)


def _wg_persist_policy(node_url, headers, mode):
    """Write wireguard.access-policies through POST /config/user. Returns error text or ''."""
    value = _WG_VERIFIED_POLICY if mode == 'verified' else None   # None = remove the key
    try:
        r = requests.post(f'{node_url}/config/user',
                          headers={**headers, 'Content-Type': 'application/json'},
                          json={'data': {'wireguard.access-policies': value}}, timeout=10)
        if r.status_code not in (200, 201, 202, 204):
            return f'Config write failed: {_wg_err_text(r)}'
    except Exception as e:
        return f'Config write failed: {e}'
    return ''


@app.route('/services/wireguard-mode', methods=['GET'])
@require_auth
def get_wireguard_mode():
    """Current Public mode, read from the service the node is actually running.

    mode: 'off' (not running), 'open' (no access policy), 'verified'
    (policy 'mysterium'), or 'custom' (any other policy list).
    """
    try:
        headers = MetricsCollector.get_tequilapi_headers()
        for node_url in NODE_API_URLS:
            try:
                svc = _wg_find_service(node_url, headers)
                running = bool(svc) and svc.get('status') == 'Running'
                ids = _wg_policy_ids(svc) if running else []
                mode = _wg_mode_for_ids(ids) if running else 'off'
                restart = _wg_restart_state(node_url, headers)
                return jsonify({
                    'success': True, 'mode': mode,
                    'wg_running': running, 'wg_id': (svc or {}).get('id'),
                    'wg_status': (svc or {}).get('status'),
                    'policies': ids,
                    'restart_policies': restart['ids'] if restart else None,
                    'restart_note': _wg_restart_note(restart, mode),
                    'restart_saveable': bool(_wg_restart_note(restart, mode))
                                        and _wg_restart_saveable(restart, mode),
                }), 200
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 200
        return jsonify({'success': False, 'error': 'No node available'}), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 200


@app.route('/services/wireguard-mode', methods=['POST'])
@require_auth
def set_wireguard_mode():
    """Set Public to 'open', 'verified' or 'off', and only report success once
    GET /services shows the service in that state."""
    body = request.get_json(silent=True) or {}
    mode = str(body.get('mode', '')).lower()
    if mode not in ('open', 'verified', 'off'):
        return jsonify({'success': False, 'error': "mode must be 'open', 'verified', or 'off'"}), 200
    if not _WG_MODE_LOCK.acquire(blocking=False):
        return jsonify({'success': False, 'error': 'A Public mode change is already running'}), 200
    try:
        headers = MetricsCollector.get_tequilapi_headers()
        for node_url in NODE_API_URLS:
            # v1.4.69: every change is logged with the mode it replaced. When the
            # effect of Verified on paying Public consumers had to be measured, no
            # machine could say when its mode had changed.
            before = '?'
            try:
                _svc = _wg_find_service(node_url, headers)
                _run = bool(_svc) and _svc.get('status') == 'Running'
                before = _wg_mode_for_ids(_wg_policy_ids(_svc)) if _run else 'off'
            except Exception:
                pass
            try:
                resp = _wg_apply_mode(node_url, headers, mode)
            except Exception as e:
                logger.warning(f'wireguard-mode {mode}: {e}')
                log_result(f'Public mode change {before} -> {mode} failed: {e}')
                return jsonify({'success': False, 'error': str(e)}), 200
            try:
                d = resp[0].get_json(silent=True) or {}
            except Exception:
                d = {}
            if d.get('success'):
                log_result(f'Public mode: {before} -> {mode} (set from the dashboard)')
            else:
                log_result(f'Public mode change {before} -> {mode} failed: {d.get("error", "unknown")}')
            return resp
        return jsonify({'success': False, 'error': 'No node available'}), 200
    finally:
        _WG_MODE_LOCK.release()


def _wg_apply_mode(node_url, headers, mode):
    svc = _wg_find_service(node_url, headers)
    running = bool(svc) and svc.get('status') == 'Running'

    if mode == 'off':
        if not svc:
            return jsonify({'success': True, 'mode': 'off', 'message': 'Public was already off.'}), 200
        dr = requests.delete(f'{node_url}/services/{svc.get("id")}', headers=headers, timeout=10)
        if dr.status_code not in (200, 202, 204):
            return jsonify({'success': False, 'error': f'Stop failed: {_wg_err_text(dr)}'}), 200
        ok, _ = _wg_wait(node_url, headers, want_gone=True)
        if not ok:
            return jsonify({'success': False,
                            'error': 'Stop was accepted but the node still lists the Public service.'}), 200
        return jsonify({'success': True, 'mode': 'off',
                        'message': 'Public stopped. The node keeps it off after a restart.'}), 200

    want_ids = _wg_ids_for_mode(mode)

    # 1. Persist the policy, so a node restart starts Public in the same mode.
    persist_err = _wg_persist_policy(node_url, headers, mode)

    # 2. Already running with the right policy: nothing to restart.
    if running and _wg_policy_ids(svc) == want_ids:
        restart_note = _wg_restart_note(_wg_restart_state(node_url, headers), mode)
        # v1.4.63: this is also the "save to config" path of the card — the
        # service already runs in this mode, so only the config is written.
        msg = f'Public is {mode}.'
        if persist_err or restart_note:
            msg += ' ' + (persist_err or restart_note)
        else:
            msg += ' Stored in the node config — a node restart keeps it. Nothing was restarted.'
        return jsonify({'success': True, 'mode': mode, 'message': msg,
                        'warning': persist_err or restart_note or None}), 200

    provider_id = _wg_provider_id(node_url, headers, svc)
    if not provider_id:
        return jsonify({'success': False, 'error': 'No provider identity found on the node.'}), 200

    # 3. The node reads the policy only at service start: stop, then start with it.
    #    ignore_user_config on the stop keeps wireguard in active-services, so if
    #    the start below fails, a node restart still brings Public back.
    if svc:
        dr = requests.delete(f'{node_url}/services/{svc.get("id")}?ignore_user_config=true',
                             headers=headers, timeout=10)
        if dr.status_code not in (200, 202, 204):
            return jsonify({'success': False, 'error': f'Stop failed: {_wg_err_text(dr)}'}), 200
        _wg_wait(node_url, headers, want_gone=True, timeout=10)

    payload = {'provider_id': provider_id, 'type': 'wireguard',
               'access_policies': {'ids': want_ids}}
    deadline = time.time() + 15
    while True:
        pr = requests.post(f'{node_url}/services',
                           headers={**headers, 'Content-Type': 'application/json'},
                           json=payload, timeout=15)
        if pr.status_code in (200, 201):
            break
        # 422 = the old instance is still shutting down; give it a moment.
        if pr.status_code == 422 and time.time() < deadline:
            time.sleep(1)
            continue
        state = 'Public is now OFF' if svc else 'Public was not started'
        return jsonify({'success': False,
                        'error': f'{state} — start failed: {_wg_err_text(pr)}'}), 200

    ok, new_svc = _wg_wait(node_url, headers, want_ids=want_ids)
    if not ok:
        seen = (f'{(new_svc or {}).get("status")}, policy '
                f'{",".join(_wg_policy_ids(new_svc)) or "none"}') if new_svc else 'not listed'
        return jsonify({'success': False,
                        'error': f'Start was accepted but the node does not show Public as {mode} ({seen}).'}), 200

    restart_note = _wg_restart_note(_wg_restart_state(node_url, headers), mode)
    label = 'verified consumers only' if mode == 'verified' else 'open to everyone'
    msg = f'Public restarted as {mode} — {label}.'
    warning = persist_err or restart_note
    if warning:
        msg += ' ' + warning
    return jsonify({'success': True, 'mode': mode, 'message': msg, 'warning': warning or None}), 200


@app.route('/analytics/service-split', methods=['GET'])
@require_auth
def get_service_split():
    """Return per-day service type breakdown for stacked bar chart (Feature 2).
    Query param: days (default 90)
    Returns: [{date, service_type, earnings_myst, sessions, data_mb}, ...]
    """
    try:
        days = request.args.get('days', 90, type=int)
        node_id = request.args.get('node_id')
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

        SessionDB.init()
        conn = SessionDB._conn()
        q = """
            SELECT
                started_at,
                service_type,
                COALESCE(tokens, 0) AS tokens,
                COALESCE(bytes_sent, 0) + COALESCE(bytes_received, 0) AS total_bytes
            FROM sessions
            WHERE started_at >= ?
              AND service_type NOT IN ('monitoring', 'noop', '')
              -- tokens is TEXT (wei exceeds SQLite's 64-bit INTEGER). In SQLite
              -- TEXT sorts above INTEGER, so `tokens > 0` is true even for '0'
              -- and the filter let through exactly what it meant to exclude.
              AND CAST(tokens AS REAL) > 0
        """
        params = [cutoff]
        if node_id:
            q += " AND provider_id = ?"
            params.append(node_id)
        rows = conn.execute(q, params).fetchall()
        conn.close()

        # Bucket by local date (TOOLKIT_TZ) — same as earnings chart
        from collections import defaultdict
        day_type_map = defaultdict(lambda: {'sessions': 0, 'earnings_myst': 0.0, 'data_mb': 0.0})
        for r in rows:
            try:
                t = datetime.fromisoformat(str(r[0]).replace('Z', '+00:00'))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                day = t.astimezone(TOOLKIT_TZ).strftime('%Y-%m-%d')
            except Exception:
                day = str(r[0])[:10]
            key = (day, 'scraping' if r[1] == 'quic_scraping' else r[1])
            day_type_map[key]['sessions']      += 1
            day_type_map[key]['earnings_myst'] += float(r[2]) / 1e18
            day_type_map[key]['data_mb']       += float(r[3]) / (1024 * 1024)

        result = sorted([
            {'date': k[0], 'service_type': k[1],
             'sessions': v['sessions'],
             'earnings_myst': round(v['earnings_myst'], 6),
             'data_mb': round(v['data_mb'], 2)}
            for k, v in day_type_map.items()
        ], key=lambda x: x['date'])

        return jsonify({'data': result, 'days': days}), 200
    except Exception as e:
        logger.error(f'service-split error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/analytics/earnings-efficiency', methods=['GET'])
@require_auth
def get_earnings_efficiency():
    """Return per-day MYST/GB timeseries, both combined and per service type.
    Returns: {data: [{date, earnings_myst, data_mb, myst_per_gb}],
              by_type: {service_type: [{date, myst_per_gb, earnings_myst, data_mb}]}}
    """
    try:
        days = request.args.get('days', 90, type=int)
        node_id = request.args.get('node_id')
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

        SessionDB.init()
        conn = SessionDB._conn()

        # Combined query (all service types)
        q_combined = """
            SELECT
                started_at,
                COALESCE(tokens, 0) AS tokens,
                COALESCE(bytes_sent, 0) + COALESCE(bytes_received, 0) AS total_bytes,
                COALESCE(duration_secs, 0) AS duration_secs
            FROM sessions
            WHERE started_at >= ?
              AND service_type NOT IN ('monitoring', 'noop', '')
              -- tokens is TEXT (wei exceeds SQLite's 64-bit INTEGER). In SQLite
              -- TEXT sorts above INTEGER, so `tokens > 0` is true even for '0'
              -- and the filter let through exactly what it meant to exclude.
              AND CAST(tokens AS REAL) > 0
              AND (bytes_sent > 0 OR bytes_received > 0)
        """
        params = [cutoff]
        if node_id:
            q_combined += " AND provider_id = ?"
            params.append(node_id)

        # Per-service-type query
        q_typed = """
            SELECT
                started_at,
                COALESCE(tokens, 0) AS tokens,
                COALESCE(bytes_sent, 0) + COALESCE(bytes_received, 0) AS total_bytes,
                COALESCE(service_type, 'unknown') AS service_type,
                COALESCE(duration_secs, 0) AS duration_secs
            FROM sessions
            WHERE started_at >= ?
              AND service_type NOT IN ('monitoring', 'noop', '')
              -- tokens is TEXT (wei exceeds SQLite's 64-bit INTEGER). In SQLite
              -- TEXT sorts above INTEGER, so `tokens > 0` is true even for '0'
              -- and the filter let through exactly what it meant to exclude.
              AND CAST(tokens AS REAL) > 0
              AND (bytes_sent > 0 OR bytes_received > 0)
        """
        params_typed = [cutoff]
        if node_id:
            q_typed += " AND provider_id = ?"
            params_typed.append(node_id)

        rows_combined = conn.execute(q_combined, params).fetchall()
        rows_typed = conn.execute(q_typed, params_typed).fetchall()
        conn.close()

        # Merge quic_scraping into scraping
        def norm_svc(s):
            return 'scraping' if s == 'quic_scraping' else s

        from collections import defaultdict

        # Combined daily buckets
        prices = PriceCache.get(MetricsCollector.get_tequilapi_headers())
        day_map = defaultdict(lambda: {'earnings_myst': 0.0, 'data_mb': 0.0, 'hours': 0.0})
        for r in rows_combined:
            try:
                t = datetime.fromisoformat(str(r[0]).replace('Z', '+00:00'))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                day = t.astimezone(TOOLKIT_TZ).strftime('%Y-%m-%d')
            except Exception:
                day = str(r[0])[:10]
            day_map[day]['earnings_myst'] += float(r[1]) / 1e18
            day_map[day]['data_mb']       += float(r[2]) / (1024 * 1024)
            day_map[day]['hours']         += float(r[3] or 0) / 3600.0

        # Per-service-type daily buckets
        type_day_map = defaultdict(lambda: defaultdict(lambda: {'earnings_myst': 0.0, 'data_mb': 0.0, 'hours': 0.0}))
        for r in rows_typed:
            try:
                t = datetime.fromisoformat(str(r[0]).replace('Z', '+00:00'))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=timezone.utc)
                day = t.astimezone(TOOLKIT_TZ).strftime('%Y-%m-%d')
            except Exception:
                day = str(r[0])[:10]
            svc = norm_svc(r[3])
            type_day_map[svc][day]['earnings_myst'] += float(r[1]) / 1e18
            type_day_map[svc][day]['data_mb']       += float(r[2]) / (1024 * 1024)
            type_day_map[svc][day]['hours']         += float(r[4] or 0) / 3600.0


        def _split(v, svc):
            """Separate the time component from the data component of a day's earnings.

            Mysterium pays per GiB and per hour for the same session. Dividing the
            total by bytes hands the hourly component to the data, which on a
            long-running low-traffic service is most of the figure: a 300-hour
            scraping session moving 0.15 GiB reported 1.01 MYST/GiB against an
            advertised 0.093.

            Uses today's hourly rate on historical sessions, which is an
            approximation — prices track the exchange rate. It is a much smaller
            error than the one it replaces, but the numbers are current pricing
            applied to past sessions, not what was actually paid at the time.

            Without a price the split cannot be made, and reporting a guess would
            be worse than reporting nothing: data_myst_per_gib comes back None so
            the UI can say the rate is unavailable instead of drawing a wrong bar.
            """
            gib = v['data_mb'] / 1024.0
            total = v['earnings_myst']
            per_hour = (prices.get(svc) or {}).get('per_hour')
            if per_hour is None:
                return {'time_myst': None, 'data_myst': None,
                        'data_myst_per_gib': None, 'pct_from_time': None}
            time_myst = v['hours'] * per_hour
            # Clamped: rounding and a stale rate can push the time component past
            # the total, and a negative data share would be nonsense on a chart.
            time_myst = min(time_myst, total)
            data_myst = max(0.0, total - time_myst)
            return {
                'time_myst': round(time_myst, 6),
                'data_myst': round(data_myst, 6),
                'data_myst_per_gib': round(data_myst / gib, 6) if gib > 0 else None,
                'pct_from_time': round(time_myst / total * 100, 1) if total > 0 else None,
            }

        # Build combined result
        result = []
        for day in sorted(day_map.keys()):
            v = day_map[day]
            data_gb = v['data_mb'] / 1024 if v['data_mb'] else 0
            myst_per_gb = round(v['earnings_myst'] / data_gb, 6) if data_gb > 0 else None
            # 'wireguard' as the reference rate: the hourly price is identical
            # across service types on every node measured, so the combined split
            # does not depend on which one is used.
            entry = {'date': day, 'earnings_myst': round(v['earnings_myst'], 6),
                     'data_mb': round(v['data_mb'], 2), 'myst_per_gb': myst_per_gb,
                     'hours': round(v['hours'], 2)}
            entry.update(_split(v, 'wireguard'))
            result.append(entry)

        # Build per-service-type result
        all_days = sorted(day_map.keys())
        by_type = {}
        for svc, day_data in type_day_map.items():
            svc_result = []
            for day in all_days:
                v = day_data.get(day, {'earnings_myst': 0.0, 'data_mb': 0.0, 'hours': 0.0})
                data_gb = v['data_mb'] / 1024 if v['data_mb'] else 0
                myst_per_gb = round(v['earnings_myst'] / data_gb, 6) if data_gb > 0 else None
                if myst_per_gb is not None:
                    entry = {'date': day, 'myst_per_gb': myst_per_gb,
                             'earnings_myst': round(v['earnings_myst'], 6),
                             'data_mb': round(v['data_mb'], 2),
                             'hours': round(v.get('hours', 0.0), 2)}
                    entry.update(_split(v, svc))
                    svc_result.append(entry)
            # Noise floor: days with negligible data (a few hundred KB) divide a tiny
            # earnings figure by a near-zero GB value, producing a meaningless MYST/GB
            # ratio that collapses the chart line into a sharp V-drop. Clamp each day's
            # ratio up to the 10th percentile of this service's own real days. No day is
            # removed (low-earning nodes keep every data point); only genuine
            # divide-by-near-zero noise is lifted into the real range.
            if len(svc_result) >= 5:
                ratios = sorted(p['myst_per_gb'] for p in svc_result)
                floor = ratios[max(0, int(len(ratios) * 0.10) - 1)]
                for p in svc_result:
                    if p['myst_per_gb'] < floor:
                        p['myst_per_gb'] = floor
            if svc_result:
                by_type[svc] = svc_result

        return jsonify({'data': result, 'by_type': by_type, 'days': days,
                        'prices': prices,
                        'price_basis': 'current' if prices else 'unavailable'}), 200
    except Exception as e:
        logger.error(f'earnings-efficiency error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/settle/history', methods=['GET'])
@require_auth
def get_settle_history():
    """Return settlement history from TequilAPI + on-chain wallet balance from Polygonscan.

    TequilAPI GET /settle/history returns:
      items[]: { settled_at, amount (wei), beneficiary, tx_hash, error, hermes_id, provider_id }

    On-chain wallet balance fetched from Polygonscan free API (no key needed).
    MYST token contract on Polygon: 0x1379e8886a944d2d9d440b3d88df536aea08d9f3
    """
    try:
        headers = MetricsCollector.get_tequilapi_headers()
        settlements = []
        beneficiary = None
        wallet_balance_myst = None
        wallet_error = None
        _live_api_key = ''

        for node_url in NODE_API_URLS:
            try:
                # v1.4.84: stop at the node's total_pages. The node never answers
                # with an empty page: a page past the last returns the last page
                # again (go-paginator clamps Page() to PageNums()), so waiting for
                # an empty page collected the last page up to 20 times — one node
                # showed 6068 MYST settled against 1813 MYST ever earned.
                page = 1
                prev_page_sig = None
                while True:
                    resp = requests.get(
                        f'{node_url}/transactor/settle/history',
                        headers=headers, timeout=8,
                        params={'page_size': 50, 'page': page}
                    )
                    if resp.status_code != 200:
                        break
                    data = resp.json()
                    items = data.get('items', data if isinstance(data, list) else [])
                    if not items:
                        break
                    # A node without total_pages: stop when a page repeats.
                    page_sig = tuple((str(i.get('tx_hash') or i.get('txHash') or ''),
                                      str(i.get('settled_at') or i.get('settledAt') or ''),
                                      str(i.get('amount')), str(i.get('hermes_id') or ''))
                                     for i in items if isinstance(i, dict))
                    if page_sig == prev_page_sig:
                        break
                    prev_page_sig = page_sig
                    for item in items:
                        raw_amount = item.get('amount', 0) or 0
                        try:
                            # TequilAPI may return amount as:
                            #   int/float in wei (large number like 5000000000000000000)
                            #   int/float already in MYST (small number like 5.0)
                            #   dict with 'ether' key: {"ether": "5.0", "wei": "5000000000000000000"}
                            #   string representation of any of the above
                            if isinstance(raw_amount, dict):
                                if 'ether' in raw_amount:
                                    myst_amt = round(float(raw_amount['ether']), 6)
                                elif 'wei' in raw_amount:
                                    myst_amt = round(int(raw_amount['wei']) / 1e18, 6)
                                else:
                                    myst_amt = 0.0
                            else:
                                # Mysterium settle/history returns wei (a large integer).
                                # Distinguish wei from an already-MYST value reliably:
                                # any real settlement in wei is >= ~1e15 (0.001 MYST), while
                                # a MYST-denominated value is small (< 1e6). Threshold 1e12
                                # cleanly separates the two and avoids inflating tiny amounts.
                                try:
                                    amt_f = float(str(raw_amount))
                                except (TypeError, ValueError):
                                    amt_f = 0.0
                                myst_amt = round(amt_f / 1e18, 6) if amt_f >= 1e12 else round(amt_f, 6)
                        except Exception:
                            myst_amt = 0.0

                        tx_hash  = item.get('tx_hash', '')  or item.get('txHash', '')
                        settled_at = item.get('settled_at', '') or item.get('settledAt', '')
                        ben      = item.get('beneficiary', '') or item.get('Beneficiary', '')
                        if page == 1 and len(settlements) == 0:
                            logger.info(f"settle/history sample item keys={list(item.keys())} amount_raw={repr(raw_amount)} myst_amt={myst_amt}")
                        if ben and not beneficiary:
                            beneficiary = ben

                        settlements.append({
                            'settled_at':    settled_at[:19].replace('T', ' ') if settled_at else '—',
                            'amount_myst':   myst_amt,
                            'beneficiary':   ben,
                            'tx_hash':       tx_hash,
                            'polygonscan_url': f'https://polygonscan.com/tx/{tx_hash}' if tx_hash else None,
                            'error':         item.get('error', '') or '',
                        })

                    total_pages = data.get('total_pages') if isinstance(data, dict) else None
                    if isinstance(total_pages, int) and page >= total_pages:
                        break
                    page += 1
                    if page > 20:  # safety cap — max 1000 settlements
                        break
                break
            except Exception as e:
                logger.warning(f'settle/history fetch error from {node_url}: {e}')

        # Sort newest first
        settlements.sort(key=lambda x: x.get('settled_at', ''), reverse=True)

        # Fallback: use beneficiary from setup.json if not found in settlement history
        if not beneficiary:
            beneficiary = setup_config.get('beneficiary_address', '')

        # On-chain MYST balance and transfers, from the background cache (v1.4.85).
        # setup.json is re-read on every call so a new key works without a restart.
        MYST_CONTRACT = MYST_POLYGON_CONTRACT
        onchain_txs = []
        onchain_error = None        # why the transfer list is old or missing, for the card
        onchain_as_of = None        # unix time of the list shown
        wallet_refreshing = False
        if beneficiary:
            try:
                _live_cfg = json.loads(setup_config_path.read_text()) if setup_config_path.exists() else {}
                _live_api_key = _live_cfg.get('polygonscan_api_key', '')
            except Exception:
                _live_api_key = setup_config.get('polygonscan_api_key', '')
            if not _live_api_key:
                wallet_error = 'no_key'
            else:
                _wallet_kick(beneficiary, _live_api_key)
                wallet_refreshing = _wallet_refresh['running']
                if _polygonscan_cache['address'] == beneficiary:
                    wallet_balance_myst = _polygonscan_cache['balance']
                if wallet_balance_myst is None and not wallet_refreshing:
                    wallet_error = _wallet_refresh['balance_error']
                if _onchain_tx_cache['address'] == beneficiary and _onchain_tx_cache['txs'] is not None:
                    onchain_txs = list(_onchain_tx_cache['txs'])
                    onchain_as_of = _onchain_tx_cache['at']
                if not wallet_refreshing:
                    onchain_error = _wallet_refresh['tx_error']

        total_settled = round(sum(s['amount_myst'] for s in settlements if not s['error']), 6)

        total_onchain = round(sum(t['amount_myst'] for t in onchain_txs if t['direction'] == 'in'), 6)

        # Known Hermes contract addresses (chain 1 + chain 2)
        HERMES_ADDRESSES = {
            '0x80ed28d84792d8b153bf2f25f0c4b7a1381de4ab',  # Hermes chain 2 (Polygon)
            '0xa62a2a75949d25e17c6f08a7818e7be97c18a8d2',  # Hermes chain 1 (Ethereum)
        }
        # Known MystNodes reward pool distributor (global address, same for every node).
        # The monthly reward pool pays out from this address around the 1st of each month.
        REWARD_ADDRESSES = {
            '0xb7832939438e166a84cf97fe037179ce38691f72',  # MystNodes monthly reward pool
        }
        # Rewards = incoming transfers from the known MystNodes reward pool only.
        # Previously this matched any incoming non-Hermes transfer, which wrongly counted
        # unrelated incoming MYST (e.g. a one-off transfer from a Mysterium admin wallet to
        # help a node operator get started) as a reward. Restricting to the known reward
        # pool address keeps the total accurate.
        rewards_txs = [
            t for t in onchain_txs
            if t['direction'] == 'in'
            and t.get('from', '').lower() in REWARD_ADDRESSES
        ]
        total_rewards = round(sum(t['amount_myst'] for t in rewards_txs), 6)

        return jsonify({
            'settlements':      settlements,
            'total_settled':    total_settled,
            'count':            len(settlements),
            'onchain_txs':      onchain_txs,
            'total_onchain':    total_onchain,
            'onchain_count':    len(onchain_txs),
            'rewards_txs':      rewards_txs,
            'total_rewards':    total_rewards,
            'beneficiary':      beneficiary or '',
            'wallet_balance':   wallet_balance_myst,
            'wallet_error':     wallet_error if wallet_balance_myst is None else None,
            'onchain_error':    onchain_error,
            'onchain_as_of':    onchain_as_of,
            'wallet_refreshing': wallet_refreshing,
            'polygonscan_wallet': f'https://polygonscan.com/token/{MYST_CONTRACT}?a={beneficiary}' if beneficiary else None,
        }), 200

    except Exception as e:
        logger.warning(f'settle/history error: {e}')
        return jsonify({'settlements': [], 'error': str(e)}), 200


@app.route('/system-health', methods=['GET'])
@require_auth
def get_system_health():
    """System health scan results"""
    with metrics_lock:
        data = copy.deepcopy(metrics_cache)
    health = data.get('systemHealth', {'overall': 'unknown', 'subsystems': []})
    # When the toolkit detects a Docker host (Docker daemon reachable), add a context note
    # so users know kernel tuning applies to the host, not the Mysterium container.
    if RUNTIME_ENV.get('type') == 'docker_host':
        health['docker_note'] = ('Mysterium node runs in Docker. Kernel tuning and conntrack '
                                 'results reflect the host system, not the container.')
    return jsonify(health), 200


@app.route('/system-health/fix', methods=['POST'])
@require_auth
def fix_system_health():
    """Run system health fixes. POST body: {"subsystem": "all"} or {"subsystem": "conntrack"}"""
    if not system_health:
        return jsonify({'error': 'System health module not available'}), 500

    body = request.get_json(silent=True) or {}
    subsystem = body.get('subsystem', 'all')

    # Cooldown: prevent hammering fixes — 30s per subsystem, 60s for "all"
    now = time.time()
    cooldown_key = f'fix_{subsystem}'
    last_fix = getattr(fix_system_health, '_cooldowns', {}).get(cooldown_key, 0)
    cooldown = 60 if subsystem == 'all' else 30
    if now - last_fix < cooldown:
        remaining = int(cooldown - (now - last_fix))
        return jsonify({'error': f'Fix cooldown active — wait {remaining}s before retrying', 'cooldown': remaining}), 429

    if not hasattr(fix_system_health, '_cooldowns'):
        fix_system_health._cooldowns = {}
    fix_system_health._cooldowns[cooldown_key] = now

    if subsystem == 'all':
        result = system_health.fix_all()
    else:
        result = system_health.fix_one(subsystem)

    return jsonify(result), 200


@app.route('/system-health/persist', methods=['POST'])
@require_auth
def persist_system_health():
    """Lock health settings to survive reboots.
    POST body: {} → persist all,  {"subsystem": "conntrack"} → persist one.
    """
    if not system_health:
        return jsonify({'error': 'System health module not available'}), 500
    body = request.get_json(silent=True) or {}
    subsystem = body.get('subsystem', 'all')
    if subsystem and subsystem != 'all':
        result = system_health.persist_one(subsystem)
    else:
        result = system_health.persist_all()
    return jsonify(result), 200


@app.route('/system-health/unpersist', methods=['POST'])
@require_auth
def unpersist_system_health():
    """Remove persisted health settings, revert to defaults on reboot.
    POST body: {} → unpersist all,  {"subsystem": "conntrack"} → unpersist one.
    """
    if not system_health:
        return jsonify({'error': 'System health module not available'}), 500
    body = request.get_json(silent=True) or {}
    subsystem = body.get('subsystem', 'all')
    if subsystem and subsystem != 'all':
        result = system_health.unpersist_one(subsystem)
    else:
        result = system_health.unpersist_all()
    return jsonify(result), 200


@app.route('/system-health/scan', methods=['POST'])
@require_auth
def force_health_scan():
    """Force an immediate health scan (resets the cache timer)."""
    if not system_health:
        return jsonify({'error': 'System health module not available'}), 500
    try:
        result = _with_node_config_health(system_health.scan_all())
        # Push directly into cache so next GET reflects it — and into the
        # collector's own cache. Until v1.4.53 only metrics_cache was set and the
        # timer reset to 0; the next poll then wrote the collector's old
        # _health_cache back, so a manual scan showed for one poll and the
        # previous results returned for up to five minutes.
        with metrics_lock:
            metrics_cache['systemHealth'] = result
        MetricsCollector._health_cache = result
        MetricsCollector._health_last_scan = time.time()
        # Every poll rebuilds metrics from the slow tier's cache; without this the
        # scan was replaced by the slow tier's copy until its next cycle.
        _tier_slow_cache['systemHealth'] = result
        return jsonify(result), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============ NODE CONTROL ENDPOINTS ============


def _invalidate_metric_cache():
    """Force both polling tiers to refresh on next cycle.
    Call after any operation that changes node state (restart, config apply)."""
    global _tier_slow_last, _tier_medium_last
    _tier_slow_last = 0
    _tier_medium_last = 0


def _node_port_holder(port=4050):
    """Who is listening on the TequilAPI port, and is it the systemd unit?

    Returns (pid, cmdline, owned_by_systemd) or (None, '', False).

    A node started outside systemd holds this port perfectly well, and the unit
    then fails on every start with "address already in use". systemd retries
    every five seconds forever: one Pi reached 2147 attempts over two days while
    the node itself ran fine, and the dashboard reported Process ok / systemd
    active the whole time.
    """
    try:
        for conn in psutil.net_connections(kind='tcp'):
            if not conn.laddr or conn.laddr.port != port or conn.status != 'LISTEN':
                continue
            if not conn.pid:
                return None, '', False
            try:
                proc = psutil.Process(conn.pid)
                cmd = ' '.join(proc.cmdline())
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                return conn.pid, '', False
            # A process systemd started sits in the unit's cgroup.
            owned = False
            try:
                cgroup = Path(f'/proc/{conn.pid}/cgroup').read_text()
                owned = 'mysterium-node.service' in cgroup
            except Exception:
                pass
            return conn.pid, cmd, owned
    except Exception as e:
        logger.warning(f'Could not determine who holds port {port}: {e}')
    return None, '', False


def _node_answers(timeout=3):
    """True when TequilAPI responds — the only proof a node is actually up."""
    for node_url in NODE_API_URLS:
        try:
            r = requests.get(f'{node_url}/healthcheck',
                             headers=MetricsCollector.get_tequilapi_headers(),
                             timeout=timeout)
            if r.status_code == 200:
                return True
        except Exception:
            continue
    return False


def _port_listening(port=4050):
    """True when anything listens on the port, whoever owns it."""
    try:
        return any(c.laddr and c.laddr.port == port and c.status == 'LISTEN'
                   for c in psutil.net_connections(kind='tcp'))
    except Exception:
        return False


def _node_docker_containers(running_only):
    """Names of Docker containers that run a Mysterium node: the usual names
    first, then any container whose image is a myst image. [] without Docker."""
    try:
        r = subprocess.run(['docker', 'ps', '--format', '{{.Names}} {{.Image}} {{.State}}']
                           + ([] if running_only else ['-a']),
                           capture_output=True, timeout=10, text=True)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    named, by_image = [], []
    for line in r.stdout.strip().splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        if parts[0] in ('myst', 'mysterium', 'mysterium-node', 'myst-node'):
            named.append(parts[0])
        elif 'myst' in parts[1].lower():
            by_image.append(parts[0])
    return named + by_image


def _node_service_state():
    """'stopped' when the node's systemd unit or Docker container exists and is
    not running and nothing listens on its TequilAPI port; 'running' when it runs; '' when it
    cannot tell (no unit, no container) or the node is failing rather than stopped.

    A stopped node and a broken one both stop answering TequilAPI. Only a node
    that was stopped on purpose shows as Stopped; a unit that failed or is in
    systemd's restart loop stays Offline, because that needs looking at.
    """
    ports = set()
    for url in NODE_API_URLS:
        try:
            ports.add(int(url.rsplit(':', 1)[1].split('/')[0]))
        except (IndexError, ValueError):
            ports.add(4050)
    if any(_port_listening(p) for p in (ports or {4050})):
        return 'running'
    try:
        r = subprocess.run(['systemctl', 'show', '-p', 'LoadState', '-p', 'ActiveState',
                            'mysterium-node'], capture_output=True, timeout=5, text=True)
        props = dict(l.split('=', 1) for l in r.stdout.splitlines() if '=' in l)
        if props.get('LoadState') == 'loaded':
            state = props.get('ActiveState', '')
            if state == 'inactive':
                return 'stopped'
            if state == 'active':
                return 'running'
            return ''
    except Exception:
        pass
    try:
        r = subprocess.run(['docker', 'ps', '-a', '--format', '{{.Names}} {{.Image}} {{.State}}'],
                           capture_output=True, timeout=10, text=True)
        if r.returncode == 0:
            for line in r.stdout.strip().splitlines():
                parts = line.split()
                if len(parts) >= 3 and (parts[0] in ('myst', 'mysterium', 'mysterium-node', 'myst-node')
                                        or 'myst' in parts[1].lower()):
                    if parts[2] == 'running':
                        return 'running'
                    if parts[2] in ('exited', 'created'):
                        return 'stopped'
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return ''


def _refused_foreign_node():
    """The 409 answer when port 4050 is held by a node systemd did not start."""
    _pid, _cmd, _owned = _node_port_holder()
    if _pid and not _owned and 'myst' in _cmd:
        return jsonify({
            'success': False,
            'error': 'refused',
            'message': (f'A Mysterium node (PID {_pid}) is listening on 4050 and systemd did '
                        f'not start it, so the service cannot stop or start it.'),
            'holder_pid': _pid,
            'holder_cmd': _cmd[:200],
            'remedy': ('Stop that process yourself, or run the node under systemd only: '
                       'sudo systemctl stop mysterium-node; kill the manual process; '
                       'sudo systemctl start mysterium-node'),
        }), 409
    return None


@app.route('/node/stop', methods=['POST'])
@require_auth
def stop_node():
    """Stop the Mysterium node: systemd (through the helper), then Docker.

    Only stops it. Whether the node starts again at boot is left as the install
    set it; the toolkit does not enable or disable the unit.
    """
    try:
        refused = _refused_foreign_node()
        if refused:
            return refused
        method = None
        _rc, _, _ = _priv.run('systemctl', 'stop', 'mysterium-node', timeout=60)
        if _rc == 0:
            method = 'systemctl'
        else:
            for name in _node_docker_containers(running_only=True):
                r = subprocess.run(['docker', 'stop', name], capture_output=True,
                                   timeout=90, text=True)
                if r.returncode == 0:
                    method = f'docker ({name})'
                    break
        if not method:
            return jsonify({
                'success': False,
                'error': 'no_method',
                'message': ('Could not stop the node: no systemd unit or Docker container '
                            'the toolkit may control. Run ./update.sh on this machine '
                            'to install the toolkit helper, or stop it by hand: '
                            'sudo systemctl stop mysterium-node | docker stop myst'),
            }), 500
        _invalidate_metric_cache()
        for _ in range(10):              # up to ~20 s
            if not _node_answers(timeout=2):
                return jsonify({'success': True, 'method': method,
                                'message': f'Node stopped ({method}).'}), 200
            time.sleep(2)
        return jsonify({'success': False, 'method': method, 'error': 'still_answering',
                        'message': (f'The stop was accepted ({method}) but the node still '
                                    'answers after 20 seconds. Check: journalctl -u mysterium-node -n 30')}), 200
    except Exception as e:
        logger.error(f"Node stop error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/node/start', methods=['POST'])
@require_auth
def start_node():
    """Start the Mysterium node: systemd (through the helper), then Docker.

    Works while the node is down: it goes to systemd or Docker on this machine,
    never to the node's own API.
    """
    try:
        if _node_answers(timeout=2):
            return jsonify({'success': True, 'method': 'none',
                            'message': 'The node is already running.'}), 200
        refused = _refused_foreign_node()
        if refused:
            return refused
        method = None
        _rc, _, _ = _priv.run('systemctl', 'start', 'mysterium-node', timeout=60)
        if _rc == 0:
            method = 'systemctl'
        else:
            for name in _node_docker_containers(running_only=False):
                r = subprocess.run(['docker', 'start', name], capture_output=True,
                                   timeout=90, text=True)
                if r.returncode == 0:
                    method = f'docker ({name})'
                    break
        if not method:
            return jsonify({
                'success': False,
                'error': 'no_method',
                'message': ('Could not start the node: no systemd unit or Docker container '
                            'the toolkit may control. Run ./update.sh on this machine '
                            'to install the toolkit helper, or start it by hand: '
                            'sudo systemctl start mysterium-node | docker start myst'),
            }), 500
        _invalidate_metric_cache()
        # systemctl returns once systemd accepts the job; only TequilAPI answering
        # means the node runs (see restart_node).
        for _ in range(12):              # up to ~30 s
            time.sleep(2.5)
            if _node_answers():
                return jsonify({'success': True, 'method': method,
                                'message': f'Node started ({method}).'}), 200
        return jsonify({'success': False, 'method': method, 'error': 'no_response',
                        'message': (f'The start was accepted ({method}) but the node did not '
                                    'answer within 30 seconds. Check: journalctl -u mysterium-node -n 30')}), 200
    except Exception as e:
        logger.error(f"Node start error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/node/restart', methods=['POST'])
@require_auth
def restart_node():
    """Restart the Mysterium node service.
    Tries systemctl first (most common), then service, then docker, then TequilAPI stop/start.
    """
    actions = []
    try:
        # Refuse when the port is held by a node systemd did not start.
        # `systemctl restart` on that machine cannot succeed — it kills nothing
        # (the unit owns no process) and the new one dies on bind. What it does
        # start is a five-second retry loop that runs until someone notices.
        # This button caused exactly that on two machines this week, and reported
        # success both times.
        _pid, _cmd, _owned = _node_port_holder()
        if _pid and not _owned and 'myst' in _cmd:
            return jsonify({
                'success': False,
                'error': 'refused',
                'message': (f'A Mysterium node (PID {_pid}) is already listening on 4050 and '
                            f'systemd did not start it. Restarting the service would fail on '
                            f'every attempt and leave systemd retrying every five seconds.'),
                'holder_pid': _pid,
                'holder_cmd': _cmd[:200],
                'remedy': ('Stop that process first, or run the node under systemd only: '
                           'sudo systemctl stop mysterium-node; kill the manual process; '
                           'sudo systemctl start mysterium-node'),
            }), 409

        # Strategy 1: systemctl (most common — bare-metal/VM installs)
        _rc, _, _ = _priv.run('systemctl', 'restart', 'mysterium-node', timeout=30)
        if _rc == 0:
            actions.append('Restarted via systemctl')
            # systemctl returns 0 once systemd accepts the job, not once the node
            # runs. A unit that dies on bind and enters auto-restart returns 0
            # too. Waiting for TequilAPI is the only answer that means anything.
            _invalidate_metric_cache()
            for _ in range(12):          # up to ~30s
                time.sleep(2.5)
                if _node_answers():
                    actions.append('Node answered on TequilAPI')
                    return jsonify({'success': True, 'method': 'systemctl',
                                    'actions': actions}), 200
            _state = subprocess.run(['systemctl', 'is-active', 'mysterium-node'],
                                    capture_output=True, timeout=5, text=True)
            return jsonify({
                'success': False,
                'method': 'systemctl',
                'actions': actions,
                'error': 'no_response',
                'message': ('systemd accepted the restart but the node did not answer within '
                            f'30 seconds (unit is "{(_state.stdout or "").strip() or "unknown"}"). '
                            'Check: journalctl -u mysterium-node -n 30'),
            }), 200

        # Strategy 2: service command
        result = subprocess.run(
            ['sudo', '-n', 'service', 'mysterium-node', 'restart'],
            capture_output=True, timeout=30, text=True
        )
        if result.returncode == 0:
            actions.append('Restarted via service command')
            time.sleep(5)
            _invalidate_metric_cache()
            return jsonify({'success': True, 'method': 'service', 'actions': actions}), 200

        # Strategy 3: Docker — find and restart the myst container
        for container_name in ('myst', 'mysterium', 'mysterium-node', 'myst-node'):
            result = subprocess.run(
                ['docker', 'restart', container_name],
                capture_output=True, timeout=60, text=True
            )
            if result.returncode == 0:
                actions.append(f'Restarted Docker container: {container_name}')
                time.sleep(8)
                _invalidate_metric_cache()
                return jsonify({'success': True, 'method': 'docker', 'actions': actions}), 200

        # Strategy 3b: Docker — find by image name
        try:
            ps_result = subprocess.run(
                ['docker', 'ps', '--format', '{{.ID}} {{.Image}}'],
                capture_output=True, timeout=10, text=True
            )
            if ps_result.returncode == 0:
                for line in ps_result.stdout.strip().split('\n'):
                    parts = line.split()
                    if len(parts) >= 2 and 'myst' in parts[1].lower():
                        container_id = parts[0]
                        result = subprocess.run(
                            ['docker', 'restart', container_id],
                            capture_output=True, timeout=60, text=True
                        )
                        if result.returncode == 0:
                            actions.append(f'Restarted Docker container: {container_id} ({parts[1]})')
                            time.sleep(8)
                            _invalidate_metric_cache()
                            return jsonify({'success': True, 'method': 'docker', 'actions': actions}), 200
        except FileNotFoundError:
            # Docker CLI not available — note it so the final error is informative
            actions.append('docker_unavailable')

        # Strategy 4: docker-compose
        for compose_cmd in (['docker-compose', 'restart'], ['docker', 'compose', 'restart']):
            try:
                result = subprocess.run(
                    compose_cmd,
                    capture_output=True, timeout=60, text=True
                )
                if result.returncode == 0:
                    actions.append(f'Restarted via {" ".join(compose_cmd)}')
                    return jsonify({'success': True, 'method': 'docker-compose', 'actions': actions}), 200
            except FileNotFoundError:
                continue

        # Strategy 5: TequilAPI stop (node auto-restarts via systemd/docker)
        headers = MetricsCollector.get_tequilapi_headers()
        for node_url in NODE_API_URLS:
            try:
                resp = requests.post(f'{node_url}/stop', headers=headers, timeout=10)
                if resp.status_code in (200, 202):
                    actions.append(f'Sent stop to {node_url}')
                    time.sleep(3)
                    # Node should restart itself via systemd after stop
            except Exception:
                pass

        if actions and 'docker_unavailable' not in actions:
            return jsonify({'success': True, 'method': 'tequilapi', 'actions': actions}), 200

        docker_hint = ''
        if 'docker_unavailable' in actions:
            docker_hint = ('Docker node detected but docker CLI is not accessible.\n'
                           'Fix: mount the Docker socket — add -v /var/run/docker.sock:/var/run/docker.sock '
                           'when starting the toolkit container.\n'
                           'Or restart manually: docker restart myst\n')
        clean_actions = [a for a in actions if a != 'docker_unavailable']

        return jsonify({
            'success': False,
            'error': 'Could not restart — sudo permission required',
            'actions': clean_actions,
            'hint': (docker_hint +
                     'Fix: run ./update.sh on this machine — it installs the toolkit helper '
                     'and the sudoers entry the restart goes through.\n'
                     'Or manually: sudo systemctl restart mysterium-node\n'
                     'For Docker: docker restart myst | docker-compose restart')
        }), 500

    except Exception as e:
        logger.error(f"Node restart error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/node/test', methods=['POST'])
@require_auth
def test_node():
    """Real-time node reachability test via Discovery API — bypasses cache.
    Fleet: pass {toolkit_url} to test a remote node via its toolkit backend.
    Local: no body needed — uses cached identity.
    """
    try:
        from datetime import datetime as _dt
        body = request.get_json() or {}
        target_toolkit_url = body.get('toolkit_url', None)

        wallet = ''
        try:
            if target_toolkit_url:
                # Fleet mode — fetch identity from remote toolkit peer/data
                _tk_headers = {}
                _reg_entry = next((n for n in _node_registry
                    if n.get('toolkit_url', '').rstrip('/') == target_toolkit_url.rstrip('/')), None)
                if _reg_entry and _reg_entry.get('toolkit_api_key'):
                    _tk_headers['Authorization'] = f"Bearer {_reg_entry['toolkit_api_key']}"
                try:
                    _pd = requests.get(f'{target_toolkit_url.rstrip("/")}/peer/data',
                                       headers=_tk_headers, timeout=6)
                    if _pd.status_code == 200:
                        _pd_data = _pd.json()
                        wallet = (_pd_data.get('node_status') or {}).get('identity', '') or                                  (_pd_data.get('earnings') or {}).get('wallet_address', '')
                except Exception:
                    pass
            else:
                # Local node — use cached identity
                if _identity_cache.get('address'):
                    wallet = _identity_cache['address']
                else:
                    headers = MetricsCollector.get_tequilapi_headers()
                    for node_url in NODE_API_URLS:
                        id_resp = requests.get(f'{node_url}/identities', headers=headers, timeout=5)
                        if id_resp.status_code == 200:
                            ids = id_resp.json().get('identities', [])
                            if ids:
                                wallet = ids[0]['id']
                                _identity_cache['address'] = wallet
                                _identity_cache['ts'] = time.time()
                                break
        except Exception:
            pass

        if not wallet:
            return jsonify({'visible': False, 'error': 'Node identity not available'}), 400

        result = MetricsCollector.get_node_quality(wallet)  # always fresh — not cached
        ts = _dt.now().isoformat(timespec='seconds')

        if not result.get('available'):
            # Fallback: check if node is at least locally reachable via TequilAPI
            node_reachable = False
            try:
                hc_resp = requests.get(
                    f'{NODE_API_URL}/healthcheck',
                    headers=MetricsCollector.get_tequilapi_headers(), timeout=3
                )
                node_reachable = hc_resp.status_code == 200
            except Exception:
                pass

            error_msg = result.get('error') or 'Node not found in Discovery network'
            if node_reachable:
                error_msg += ' — node is online locally but not yet indexed by Discovery (can take 10-15 min after start or reclaim)'

            return jsonify({
                'visible': False,
                'node_online': node_reachable,
                'error': error_msg,
                'timestamp': ts,
            }), 200

        services_out = [
            {
                'service_type':      s.get('service_type'),
                'monitoring_failed': s.get('monitoring_failed'),
                'quality_score':     s.get('quality_score'),
                'uptime_net_pct':    s.get('uptime_net_pct'),
                'latency_ms':        s.get('latency_ms'),
                'bandwidth_mbps':    s.get('bandwidth_mbps'),
            }
            for s in result.get('services', [])
        ]

        return jsonify({
            'visible':        True,
            'monitoring_ok':  not result.get('monitoring_failed', True),
            'quality_score':  result.get('quality_score'),
            'uptime_24h_net': result.get('uptime_24h_net'),
            'latency_ms':     result.get('latency_ms'),
            'bandwidth_mbps': result.get('bandwidth_mbps'),
            'services':       services_out,
            'error':          None,
            'timestamp':      ts,
        }), 200

    except Exception as e:
        logger.error(f'node/test error: {e}')
        return jsonify({'visible': False, 'error': str(e)}), 500


def _classify_settle_response(status, body):
    """Inspect a settle response and return a user-facing (error, hint) tuple when
    the node/Hermes rejected the settlement, or None when it looks accepted.

    The node can return HTTP 200/202 while the underlying Hermes settle was refused
    (the rejection text lands in the body), so the status code alone is not enough.
    Most common rejection: 'Limit exceeded' — a Hermes rate limit after recent
    settlements. The earnings are safe; the node retries automatically once the
    window clears, so the user should NOT keep clicking Settle.
    """
    b = (body or '').lower()
    if 'limit exceeded' in b:
        return ('Hermes settlement limit reached — too many settlements in a short window.',
                'Your earnings are safe and stay recorded as unsettled. The node settles '
                'automatically once the limit window clears (usually within a few hours). '
                'No need to click Settle again.')
    if 'nothing to settle' in b:
        return ('Nothing to settle for this provider right now.', None)
    if 'insufficient' in b:
        return ('Settlement failed: insufficient funds to cover the on-chain fee.',
                'The node needs a little MYST/native gas to pay the settlement fee.')
    # NOTE: a generic non-2xx (e.g. 404 for an unsupported endpoint variant) is NOT
    # treated as a definitive failure here — the caller falls through to the next
    # variant/node and only surfaces an error if every attempt fails.
    return None


@app.route('/node/settle', methods=['POST'])
@require_auth
def settle_earnings():
    """Trigger MYST earnings settlement via TequilAPI transactor.
    Moves unsettled earnings into the payment channel (settled balance)."""
    try:
        headers = MetricsCollector.get_tequilapi_headers()

        # Fetch identity — single call gives us address, unsettled balance AND hermes_id.
        # hermes_id is REQUIRED in the settle body. Wrong/missing hermes_id gives:
        # "nothing to settle for the given provider".
        identity_address = None
        unsettled        = 0.0
        hermes_id        = None

        for node_url in NODE_API_URLS:
            try:
                # Step 1: get identity address
                resp = requests.get(f'{node_url}/identities', headers=headers, timeout=5)
                if resp.status_code != 200:
                    continue
                identities = resp.json().get('identities', [])
                if not identities:
                    continue
                identity_address = identities[0].get('id', '')
                if not identity_address:
                    continue

                # Step 2: get full identity details (unsettled + hermes_id in one call)
                resp2 = requests.get(
                    f'{node_url}/identities/{identity_address}',
                    headers=headers, timeout=5,
                )
                if resp2.status_code == 200:
                    idata = resp2.json()
                    et = idata.get('earnings_tokens', {})
                    if isinstance(et, dict) and 'ether' in et:
                        unsettled = float(et['ether'])
                    elif 'earnings' in idata:
                        unsettled = MetricsCollector._wei_to_myst(idata['earnings'])
                    hermes_id = idata.get('hermes_id', '')
                    logger.info(
                        f'Settle: id={identity_address[:10]}… '
                        f'unsettled={round(unsettled,4)} hermes={hermes_id}'
                    )
                break
            except Exception as ex:
                logger.warning(f'Settle identity fetch error ({node_url}): {ex}')
                continue

        if not identity_address:
            return jsonify({'success': False, 'error': 'Could not find node identity'}), 500

        if unsettled <= 0:
            return jsonify({
                'success': False,
                'error': 'No unsettled earnings to settle',
                'unsettled': 0.0,
            }), 400

        # Trigger settlement — try all known TequilAPI endpoint variants in order.
        # Mysterium node v1.37.x: POST /transactor/settle/sync
        # The body MUST include hermes_id (the Hermes smart contract address).
        # Without it the node returns: "nothing to settle for the given provider".
        # hermes_id is fetched above from GET /identities/{id}.
        if not hermes_id:
            # Fallback: known Mysterium mainnet Hermes contract address
            hermes_id = '0x80Ed28d84792d8b153bf2F25F0C4B7a1381dE4ab'
            logger.warning(f'Settle: hermes_id not in identity response, using fallback: {hermes_id}')

        settle_data = {
            'provider_id': identity_address,
            'hermes_id':   hermes_id,
        }

        def _bust_balance_caches():
            # Force the next poll to re-fetch the on-chain balance / earnings.
            global _tier_slow_last
            _polygonscan_cache['timestamp'] = 0
            _tier_slow_last = 0

        # Endpoint variants tried in order, per node.
        # /transactor/settle/sync blocks until the on-chain settlement is processed —
        # the official Mysterium SDK calls it with the HTTP timeout DISABLED because it
        # is a slow on-chain operation. We use a generous read timeout and, crucially,
        # treat a READ timeout as "accepted, settling on-chain" (NOT an error): the node
        # received the request and the settlement completes shortly after.
        # (connect, read) timeouts separate "node down" (connect) from "node busy" (read).
        settle_variants = [
            ('transactor/settle/sync',  (5, 130), 'sync'),
            ('transactor/settle/async', (5, 30),  'async'),
        ]

        last_status  = None
        last_body    = ''
        reached_node = False

        for node_url in NODE_API_URLS:
            for endpoint, tout, variant in settle_variants:
                url = f'{node_url}/{endpoint}'
                try:
                    resp = requests.post(url, headers=headers,
                                         json=settle_data, timeout=tout)
                    reached_node = True
                    last_status  = resp.status_code
                    last_body    = resp.text[:300]
                    logger.info(f'Settle attempt [{variant}] -> {resp.status_code}: {url}')

                    # A 2xx does not guarantee the settle succeeded — Hermes can refuse
                    # (e.g. rate limit) with the reason in the body. Check before claiming success.
                    rejected = _classify_settle_response(resp.status_code, resp.text)
                    if rejected is not None:
                        err_msg, hint = rejected
                        logger.warning(f'Settle rejected [{variant}]: {err_msg} (body: {resp.text[:160]})')
                        payload = {'success': False, 'error': err_msg, 'unsettled': round(unsettled, 4)}
                        if hint:
                            payload['hint'] = hint
                        return jsonify(payload), 200

                    if resp.status_code in (200, 202):
                        _bust_balance_caches()
                        label = 'queued' if variant == 'async' else 'initiated'
                        return jsonify({
                            'success':  True,
                            'identity': identity_address,
                            'amount':   round(unsettled, 4),
                            'message':  f'Settlement {label} for {round(unsettled, 4)} MYST',
                            'variant':  variant,
                            'pending':  False,
                        }), 200
                    # Non-2xx (e.g. 404 unsupported variant) -> try next variant / node.
                except requests.exceptions.ReadTimeout:
                    # Node accepted the request but is still settling on-chain. This is
                    # the normal case for a sync settle on a slow Hermes / Polygon round
                    # trip — NOT a failure. The settlement completes shortly after.
                    logger.info(f'Settle [{variant}] read-timeout (settling on-chain): {url}')
                    _bust_balance_caches()
                    return jsonify({
                        'success':  True,
                        'identity': identity_address,
                        'amount':   round(unsettled, 4),
                        'message':  f'Settlement of {round(unsettled, 4)} MYST is processing on-chain',
                        'pending':  True,
                        'hint':     'Balance updates within a few minutes — see Settlement History.',
                    }), 200
                except requests.exceptions.ConnectTimeout:
                    logger.warning(f'Settle [{variant}] connect-timeout (node unreachable): {url}')
                    break  # this node is unreachable -> move to the next node
                except Exception as e:
                    logger.error(f'Settle error [{variant}] {url}: {e}')
                    continue

        if reached_node:
            return jsonify({
                'success': False,
                'error': (f'Settle endpoints returned errors. '
                          f'Last: HTTP {last_status}: {last_body}'),
                'hint':  'Verify the node supports /transactor/settle/sync on TequilAPI 4050.',
            }), 502

        return jsonify({'success': False, 'error': 'Could not reach any node for settlement'}), 503

    except Exception as e:
        logger.error(f"Settle error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============ NODE CONFIG ROUTES ============

# TOML config file path (same on all standard installs)
NODE_CONFIG_TOML = Path('/etc/mysterium-node/config-mainnet.toml')

# The one payment key the toolkit sets. v1.4.44.
#
# Checked against the node source (mysteriumnetwork/node, tag 1.39.7). The node
# settles a zero-stake channel in hermes_promise_settler.go needsSettling():
# above payments.unsettled.max-amount it always settles, whatever the fee; from
# payments.zero-stake-unsettled-amount upwards it settles once the blockchain
# fee is below payments.settle.max-fee-percentage of the amount. The defaults
# (5 / 20 / 0.05) come from Mysterium's commits e6a33f8e (2021) and 3ea092af
# "smart settle" (2022).
#
# Only the threshold is offered. Mysterium pointed operators at this flag when
# asked for a configurable payout (node issue #4583); for the other two there
# is no source for any value but the default. The upper bound is derived, not
# chosen: at or above max-amount's default of 20 the threshold is never the
# deciding value, because the node already settles unconditionally there.
#
# payments.provider.invoice-frequency is gone. It is a duration; the node reads
# it with cast.ToDuration, which appends "ns" to a bare number, so the "60" and
# "300" this panel wrote since v1.0.0 became 60 and 300 nanoseconds. See
# _node_config_inspect() for the cleanup.
NODE_CONFIG_KEYS = {
    'payments.zero-stake-unsettled-amount': {
        'toml_section': 'payments', 'toml_key': 'zero-stake-unsettled-amount',
        'unit': 'MYST', 'type': 'float', 'node_default': '5.0',
        'min_exclusive': 0.0, 'max_exclusive': 20.0,
        'label': 'Auto-Settle Threshold',
        'description': ('Unsettled MYST at which the node settles automatically, once the '
                        'blockchain fee is below 5% of the amount. Node default: 5. '
                        'Supported: above 0 and below 20. From 20 MYST the node always '
                        'settles regardless of fee, so a threshold of 20 or more has no effect. '
                        'Hermes takes a fixed 20% at settlement: 12.5 arrives as about 10 MYST.'),
    },
}

# One preset: the node's own default.
NODE_CONFIG_PRESETS = {
    'defaults': {
        'label': 'Standard · Node default',
        'values': {
            'payments.zero-stake-unsettled-amount': '5.0',
        }
    },
}

# Payment keys held at the node default for every operator. v1.4.45.
#
# v1.4.44 only reported a different value, on the grounds that it might be the
# operator's own choice. Three nodes then turned out to hold max-amount
# 15.0 that nobody had chosen, and the decision became: these stay at the node
# default, everywhere. A value that differs is removed through the node's own
# removal path, so the node falls back to its default at its next start. A value
# equal to the default is left alone — there is nothing to correct.
NODE_CONFIG_ENFORCED = {
    'payments.unsettled.max-amount': {
        'label': 'Max Unsettled', 'node_default': 20.0, 'unit': 'MYST',
        'reason': ('above this amount the node always settles, whatever the fee. Mysterium '
                   'advises settling as often as possible, and Hermes can refuse new payments '
                   'when the unsettled balance runs high'),
    },
    'payments.settle.max-fee-percentage': {
        'label': 'Max Settle Fee', 'node_default': 0.05, 'unit': 'ratio',
        'reason': ('the largest share of the unsettled amount the node accepts as blockchain '
                   'fee when settling below Max Unsettled'),
    },
}

# Written by the toolkit itself and removed from the node config automatically.
NODE_CONFIG_INVOICE_KEY = 'payments.provider.invoice-frequency'
NODE_CONFIG_INVOICE_DEFAULT_SECS = 5.0   # config/flags_payments.go:174
# Keys no node version has; the CLI presets wrote them until v1.4.34. The node
# keeps unknown keys and writes them back on every save, so they read like
# settings in effect. Removing them changes nothing the node does.
NODE_CONFIG_OBSOLETE = (
    'payments.unsettled-max-amount',
    'payments.settle.min-amount',
    'payments.min_promise_amount',
    'pingpong.balance-check-interval',
    'pingpong.promise-wait-timeout',
    'port-mapping.enable-upnp',
)


def _parse_toml_simple(toml_path):
    """Minimal TOML parser — reads flat keys and one-level sections.
    Returns dict of section.key -> value strings.
    Uses tomllib (3.11+) or falls back to manual parsing."""
    result = {}
    try:
        if hasattr(__import__('builtins'), '__loader__'):
            pass
        import sys
        if sys.version_info >= (3, 11):
            import tomllib
            with open(toml_path, 'rb') as f:
                data = tomllib.load(f)
        else:
            try:
                import tomli as tomllib
                with open(toml_path, 'rb') as f:
                    data = tomllib.load(f)
            except ImportError:
                data = None

        if data is not None:
            def flatten(d, prefix=''):
                for k, v in d.items():
                    full = f'{prefix}.{k}' if prefix else k
                    if isinstance(v, dict):
                        flatten(v, full)
                    else:
                        result[full] = str(v)
            flatten(data)
            return result
    except Exception:
        pass

    # Manual line-by-line fallback (handles the known TOML structure)
    try:
        section = ''
        with open(toml_path, 'r') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if line.startswith('['):
                    section = line.strip('[]').strip()
                    continue
                if '=' in line:
                    k, _, v = line.partition('=')
                    k = k.strip()
                    v = v.strip().strip('"')
                    full_key = f'{section}.{k}' if section else k
                    result[full_key] = v
    except Exception as e:
        logger.warning(f"TOML parse fallback failed: {e}")

    return result


def _seconds_to_duration(seconds):
    """Convert integer seconds to Go duration string (e.g. 300 -> '5m', 600 -> '10m')."""
    try:
        s = int(seconds)
        if s % 60 == 0:
            return f'{s // 60}m'
        return f'{s}s'
    except Exception:
        return str(seconds)


def _node_config_write(key, value):
    """Write one payment key to the node's user config. Returns (success, method, error).

    v1.4.63: through TequilAPI POST /config/user on NODE_API_URL — the node the
    panel reads from — and verified by reading the config back. It ran
    `myst config set`, first with `sudo -n` (which no sudoers entry allows) and
    then without: the CLI posts to the same route, but always on the default
    address 127.0.0.1:4050, whatever node the toolkit is configured for, and a
    200 was taken as proof. The value is sent as a string, as the CLI did."""
    try:
        resp = requests.post(f'{NODE_API_URL}/config/user',
                             headers={**MetricsCollector.get_tequilapi_headers(),
                                      'Content-Type': 'application/json'},
                             json={'data': {key: str(value)}}, timeout=10)
    except Exception as e:
        return False, None, f'node API not reachable ({type(e).__name__})'
    if resp.status_code != 200:
        return False, None, f'node API answered HTTP {resp.status_code}: {resp.text[:120]}'
    after = _node_config_inspect(NODE_API_URL)
    if not after['ok']:
        return False, None, f'written, but the result could not be verified: {after["error"]}'
    got = after['values'].get(key.lower())
    try:
        same = got is not None and float(got) == float(value)
    except (TypeError, ValueError):
        same = got is not None and str(got) == str(value)
    if not same:
        return False, None, f'the node reports {key} = {got!r} after writing {value!r}'
    with _node_config_lock:
        after['checked_at'] = datetime.now(timezone.utc).isoformat()
        _node_config_state[NODE_API_URL] = after
    return True, 'tequilapi', None


# ── Node config hygiene — v1.4.44 ─────────────────────────────────────────────
#
# Reads and cleans the node's own user config through TequilAPI, never through
# the TOML file: the node holds its config in memory and rewrites the file on
# every save, so a hand edit while it runs is overwritten, and a null value is
# the node's own way to drop a key (RemoveUser in tequilapi/endpoints/config.go).
# One pass per configured node API, so a host running several nodes cleans each.
#
# What is removed automatically: a bare-number invoice-frequency (written by
# this toolkit, read by the node as nanoseconds) and the six obsolete keys
# (written by this toolkit, read by nothing). What is only reported: any other
# deviation from the node default, because that may be the operator's choice.
# The node is never restarted from here. A removal takes effect at the next
# node start, whenever the operator chooses; until then it is shown as pending.

NODE_CONFIG_CHANGES_FILE = Path('config/node_config_changes.json')
_node_config_state = {}          # node url -> result of the last inspection
_node_config_lock = Lock()
NODE_CONFIG_RECHECK_SECS = 3600
NODE_CONFIG_OBSOLETE_SHOWN_SECS = 86400

# ── Settlement visibility (v1.4.52) ───────────────────────────────────────────
# The node settles per Hermes channel, and a settlement the transactor refuses
# never reaches the node's settlement history. On 29 Sept 2026 the transactor's
# fee quote froze and every settlement was refused for a day, while the card
# showed one total above the threshold and nothing else. What can be seen: the
# per-channel balances, how long a channel has been at or above the threshold,
# and whether the transactor's quote has expired.
SETTLE_DUE_WARN_SECS = 3600
FEE_QUOTE_CHECK_SECS = 600
FEE_QUOTE_STALE_WARN_SECS = 1800
_settle_due_since = {}           # (node url, hermes id) -> epoch the channel first reached the threshold
_fee_quote_state = {}            # node url -> last fee quote check
_settle_state_lock = Lock()


def _tokens_ether(t):
    """MYST from a TequilAPI Tokens value ({'wei', 'ether'}) or a bare wei amount."""
    try:
        if isinstance(t, dict):
            if t.get('ether') not in (None, ''):
                return float(t['ether'])
            if t.get('wei') not in (None, ''):
                return int(str(t['wei'])) / 1e18
            return None
        if isinstance(t, (int, str)) and str(t).strip().lstrip('-').isdigit():
            return int(str(t)) / 1e18
    except (TypeError, ValueError):
        pass
    return None


def _parse_go_time(s):
    """RFC 3339 time from Go (up to nine fractional digits, 'Z') -> aware datetime, or None."""
    if not isinstance(s, str):
        return None
    m = re.match(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$', s.strip())
    if not m:
        return None
    frac = (m.group(2) or '')[:6].ljust(6, '0')
    tz = '+00:00' if m.group(3) == 'Z' else m.group(3)
    try:
        return datetime.fromisoformat(f'{m.group(1)}.{frac}{tz}')
    except ValueError:
        return None


def _settle_channels(node_url, data, threshold, now):
    """Per-Hermes channels from an /identities/{id} reply, at most eight.

    due_since is when the channel was first seen at or above the auto-settle
    threshold; it is cleared as soon as the channel drops below it (settled)."""
    per = data.get('earnings_per_hermes') if isinstance(data, dict) else None
    out = []
    if not isinstance(per, dict):
        return out
    for hermes, e in list(per.items())[:8]:
        e = e if isinstance(e, dict) else {}
        unsettled = _tokens_ether(e.get('earnings'))
        lifetime = _tokens_ether(e.get('earnings_total'))
        key = (node_url, str(hermes).lower())
        with _settle_state_lock:
            if threshold is not None and unsettled is not None and unsettled >= threshold:
                since = _settle_due_since.setdefault(key, now)
            else:
                _settle_due_since.pop(key, None)
                since = None
        out.append({'hermes_id': hermes,
                    'unsettled': round(unsettled or 0.0, 4),
                    'lifetime': round(lifetime or 0.0, 4),
                    'threshold': threshold,
                    'due_since': since,
                    'due_secs': round(now - since) if since is not None else None})
    return out


def _settle_threshold(node_url):
    """The node's auto-settle threshold: the operator's value from the last Node
    Config check, else the node default. None until that check has succeeded —
    right after a restart the default would be shown in place of the operator's
    own value (5 instead of 12.5) and channels flagged as due that are not."""
    key = 'payments.zero-stake-unsettled-amount'
    insp = _node_config_state.get(node_url) or {}
    if not insp.get('ok'):
        return None
    v = (insp.get('values') or {}).get(key)
    if v is None:
        v = (NODE_CONFIG_KEYS.get(key) or {}).get('node_default')
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _refresh_fee_quote(node_url, headers):
    entry = {'checked': time.time(), 'expired_secs': None, 'valid_until': None, 'error': None}
    try:
        r = requests.get(f'{node_url}/v2/transactor/fees', headers=headers, timeout=15)
        if r.status_code != 200:
            entry['error'] = f'node answered HTTP {r.status_code}'
        else:
            d = r.json()
            valid = _parse_go_time((d.get('current') or {}).get('valid_until'))
            server = _parse_go_time(d.get('server_time'))
            if valid and server:
                entry['valid_until'] = valid.isoformat()
                entry['expired_secs'] = max(0, round((server - valid).total_seconds()))
            else:
                entry['error'] = 'reply had no valid_until/server_time'
    except Exception as e:
        entry['error'] = f'{type(e).__name__}'
    if entry['error']:
        logger.warning(f'Transactor fee quote check via {node_url} failed: {entry["error"]}')
    with _settle_state_lock:
        _fee_quote_state[node_url] = entry


def _maybe_refresh_fee_quote(node_url, headers):
    """Start a fee quote check in the background when the last one is older than
    FEE_QUOTE_CHECK_SECS; return the last result. Never blocks the poll."""
    with _settle_state_lock:
        last = _fee_quote_state.get(node_url)
        due = last is None or time.time() - last.get('checked', 0) >= FEE_QUOTE_CHECK_SECS
        if due:
            # mark as checked now so a slow node does not start a thread per poll
            _fee_quote_state[node_url] = {**(last or {}), 'checked': time.time()}
    if due:
        Thread(target=_refresh_fee_quote, args=(node_url, dict(headers or {})), daemon=True).start()
    return dict(last) if last else None


def _flatten_user_config(data, prefix=''):
    """Nested /config/user payload -> {'dotted.key': value}. Keys lowercased, as the node does."""
    out = {}
    if isinstance(data, dict):
        for k, v in data.items():
            full = f'{prefix}.{k}' if prefix else str(k)
            if isinstance(v, dict):
                out.update(_flatten_user_config(v, full))
            else:
                out[full.lower()] = v
    return out


def _is_bare_number(value):
    """True for a duration value the node would read as nanoseconds: a number
    without a unit, whether TOML stored it as an integer or as a string."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    import re as _re
    return isinstance(value, str) and bool(_re.fullmatch(r'\s*-?\d+(\.\d+)?\s*', value))


def _node_config_inspect(node_url):
    """Read one node's user config. Read-only.

    Returns {'ok', 'error', 'invoice_bare', 'obsolete', 'enforced', 'advisories', 'values'}.
    'enforced' maps a NODE_CONFIG_ENFORCED key to its value when that differs
    from the node default. 'values' holds the flattened user config so callers
    need not fetch it again."""
    result = {'ok': False, 'error': '', 'invoice_bare': None, 'obsolete': {},
              'enforced': {}, 'advisories': [], 'values': {}}
    try:
        resp = requests.get(f'{node_url}/config/user',
                            headers=MetricsCollector.get_tequilapi_headers(), timeout=5)
    except Exception as e:
        result['error'] = f'node API not reachable ({type(e).__name__})'
        return result
    if resp.status_code != 200:
        result['error'] = f'node API answered HTTP {resp.status_code}'
        return result
    try:
        values = _flatten_user_config((resp.json() or {}).get('data') or {})
    except Exception as e:
        result['error'] = f'unreadable answer from node API ({type(e).__name__})'
        return result

    result['ok'] = True
    result['values'] = values

    inv = values.get(NODE_CONFIG_INVOICE_KEY)
    if inv is not None:
        if _is_bare_number(inv):
            result['invoice_bare'] = inv
        else:
            try:
                secs = _parse_go_duration(str(inv))
            except ValueError:
                secs = None
            if secs != NODE_CONFIG_INVOICE_DEFAULT_SECS:
                result['advisories'].append({
                    'key': NODE_CONFIG_INVOICE_KEY, 'label': 'Invoice Frequency',
                    'value': str(inv), 'restorable': True,
                    'advice': ('Supported: not set. The node starts at 5 seconds and raises the '
                               'interval itself during a session, up to 5 minutes.'),
                })

    for key in NODE_CONFIG_OBSOLETE:
        if key in values:
            result['obsolete'][key] = values[key]

    for key, meta in NODE_CONFIG_ENFORCED.items():
        if key not in values:
            continue
        try:
            differs = float(values[key]) != meta['node_default']
        except (TypeError, ValueError):
            differs = True
        if differs:
            result['enforced'][key] = values[key]

    thr_key = 'payments.zero-stake-unsettled-amount'
    if thr_key in values:
        meta = NODE_CONFIG_KEYS[thr_key]
        try:
            thr = float(values[thr_key])
            outside = not (meta['min_exclusive'] < thr < meta['max_exclusive'])
        except (TypeError, ValueError):
            outside = True
        if outside:
            result['advisories'].append({
                'key': thr_key, 'label': meta['label'], 'value': str(values[thr_key]),
                'restorable': False,
                'advice': ('Supported: above 0 and below 20 MYST. From 20 MYST the node always '
                           'settles regardless of fee, so a higher threshold has no effect. '
                           'Set a value in the Node Config panel.'),
            })
    return result


def _node_config_load_changes():
    try:
        if NODE_CONFIG_CHANGES_FILE.exists():
            data = json.loads(NODE_CONFIG_CHANGES_FILE.read_text())
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.warning(f'Node config: could not read {NODE_CONFIG_CHANGES_FILE}: {e}')
    return {}


def _node_config_save_changes(changes):
    """Returns True on success. A failure is logged: without this file a pending
    restart is forgotten when the backend restarts before the node does."""
    try:
        NODE_CONFIG_CHANGES_FILE.parent.mkdir(parents=True, exist_ok=True)
        NODE_CONFIG_CHANGES_FILE.write_text(json.dumps(changes, indent=2))
        return True
    except Exception as e:
        logger.warning(f'Node config: could not write {NODE_CONFIG_CHANGES_FILE}: {e} — '
                       f'a pending node restart will not be remembered across a toolkit restart')
        return False


def _node_config_remove(node_url, keys):
    """Remove keys from one node's user config via TequilAPI. Returns (ok, error)."""
    try:
        resp = requests.post(f'{node_url}/config/user',
                             headers={**MetricsCollector.get_tequilapi_headers(),
                                      'Content-Type': 'application/json'},
                             json={'data': {k: None for k in keys}}, timeout=10)
    except Exception as e:
        return False, f'node API not reachable ({type(e).__name__})'
    if resp.status_code != 200:
        return False, f'node API answered HTTP {resp.status_code}: {resp.text[:120]}'
    return True, ''


def _node_start_utc(node_url):
    """Start time of the node behind node_url, from /healthcheck uptime. None if unknown."""
    try:
        resp = requests.get(f'{node_url}/healthcheck', timeout=3)
        if resp.status_code == 200:
            up = _parse_go_duration((resp.json() or {}).get('uptime'))
            return datetime.now(timezone.utc) - timedelta(seconds=up)
    except Exception:
        pass
    return None


def _node_config_run(cleanup=True):
    """Inspect every configured node; with cleanup, remove what the toolkit wrote wrongly.

    Every removal is verified by reading the config back — a 200 from the node
    is not taken as proof — and recorded in NODE_CONFIG_CHANGES_FILE."""
    with _node_config_lock:
        changes = _node_config_load_changes()
        changed = False
        for url in NODE_API_URLS:
            insp = _node_config_inspect(url)
            if cleanup and insp['ok']:
                to_remove = dict(insp['obsolete'])
                to_remove.update(insp['enforced'])
                if insp['invoice_bare'] is not None:
                    to_remove[NODE_CONFIG_INVOICE_KEY] = insp['invoice_bare']
                if to_remove:
                    ok, err = _node_config_remove(url, list(to_remove))
                    after = _node_config_inspect(url)
                    still = [k for k in to_remove if after['ok'] and k in after['values']]
                    if not ok or not after['ok'] or still:
                        reason = err or after['error'] or f'still present after removal: {", ".join(still)}'
                        logger.warning(f'Node config ({url}): could not remove '
                                       f'{", ".join(to_remove)} — {reason}')
                        insp['error'] = f'cleanup failed: {reason}'
                    else:
                        now = datetime.now(timezone.utc).isoformat()
                        for k, v in to_remove.items():
                            takes_effect = k not in NODE_CONFIG_OBSOLETE
                            changes.setdefault(url, []).append({
                                'key': k, 'value': str(v), 'removed_at': now,
                                'restart_needed': takes_effect,
                            })
                            if k == NODE_CONFIG_INVOICE_KEY:
                                why = ' (read by the node as nanoseconds)'
                            elif k in NODE_CONFIG_ENFORCED:
                                why = f' (node default {NODE_CONFIG_ENFORCED[k]["node_default"]:g} applies)'
                            else:
                                why = ' (a key the node never reads)'
                            logger.warning(f'Node config ({url}): removed {k} = {v}{why}'
                                           + (' — takes effect at the next node start'
                                              if takes_effect else ''))
                        changed = True
                        insp = after
            insp['checked_at'] = datetime.now(timezone.utc).isoformat()
            _node_config_state[url] = insp
        if changed:
            _node_config_save_changes(changes)


def _node_config_hygiene_loop():
    """First pass shortly after start, retried each minute until every node
    answered, then hourly — so a key set again by hand is cleaned again."""
    time.sleep(20)
    while True:
        try:
            _node_config_run(cleanup=True)
        except Exception as e:
            logger.warning(f'Node config check failed: {e}')
        try:
            _refresh_node_config_health()
        except Exception as e:
            logger.warning(f'Node config health refresh failed: {e}')
        all_ok = bool(_node_config_state) and all(v.get('ok') for v in _node_config_state.values())
        time.sleep(NODE_CONFIG_RECHECK_SECS if all_ok else 60)


def _node_config_health():
    """System Health entry for the node config. Report-only: it changes nothing on
    the node; it only forgets records of removals that have taken effect."""
    with _node_config_lock:
        return _node_config_health_locked()


def _node_config_health_locked():
    sub = {'name': 'NodeConfig', 'title': 'Node Payment Config', 'status': 'ok',
           'checks': [], 'recommendations': [], 'fixable': False,
           # v1.4.45: shown instead of the generic report-only line, which speaks of
           # a command to run — there is none here.
           'report_note': ('Reports only — the toolkit keeps the payment defaults itself; '
                           'when to restart the node is your call.'),
           # v1.4.46: the removals still waiting for a node start, as data, so the
           # dashboard can show a banner without parsing check texts. Empty once
           # the node has started after each removal.
           'pending_restart': []}
    multi = len(NODE_API_URLS) > 1
    changes = _node_config_load_changes()
    changes_dirty = False
    now = datetime.now(timezone.utc)
    statuses = []

    if not _node_config_state:
        sub['checks'].append({'name': 'Node config', 'status': 'info',
                              'detail': 'not checked yet — first check runs shortly after start'})
        sub['status'] = 'info'
        return sub

    for url, insp in _node_config_state.items():
        tag = f' ({MetricsCollector._node_label(url)})' if multi else ''
        if not insp.get('ok') or insp.get('error'):
            sub['checks'].append({'name': f'Node config{tag}', 'status': 'warning',
                                  'detail': f'could not be checked: {insp.get("error") or "unknown error"}'})
            statuses.append('warning')

        node_start = None
        kept = []
        for rec in changes.get(url, []):
            try:
                removed_at = datetime.fromisoformat(rec['removed_at'])
            except Exception:
                continue
            if rec.get('restart_needed'):
                if node_start is None:
                    node_start = _node_start_utc(url) or False
                if node_start and node_start > removed_at:
                    changes_dirty = True        # took effect — drop the record
                    continue
                kept.append(rec)
                sub['pending_restart'].append({
                    'key': rec['key'], 'value': rec['value'], 'removed_at': rec['removed_at'],
                    'label': ('Invoice Frequency' if rec['key'] == NODE_CONFIG_INVOICE_KEY
                              else NODE_CONFIG_ENFORCED.get(rec['key'], {}).get('label', rec['key'])),
                    'node_default': ('5s' if rec['key'] == NODE_CONFIG_INVOICE_KEY
                                     else f'{NODE_CONFIG_ENFORCED.get(rec["key"], {}).get("node_default", 0):g}'),
                    'node': MetricsCollector._node_label(url) if multi else '',
                    # The old value is still active and it costs payments: the
                    # banner says the restart is worth doing soon.
                    'costs_payments': rec['key'] == NODE_CONFIG_INVOICE_KEY,
                })
                if rec['key'] == NODE_CONFIG_INVOICE_KEY:
                    # The bad value is still active in the running node and it costs
                    # payments, hence a warning rather than information.
                    sub['checks'].append({
                        'name': f'Invoice frequency{tag}', 'status': 'warning',
                        'detail': (f'removed "{rec["value"]}" (read by the node as {rec["value"]} nanoseconds) — '
                                   f'takes effect at the next node start')})
                    statuses.append('warning')
                else:
                    meta = NODE_CONFIG_ENFORCED.get(rec['key'], {})
                    sub['checks'].append({
                        'name': f'{meta.get("label", rec["key"])}{tag}', 'status': 'info',
                        'detail': (f'was {rec["value"]}, set back to the node default '
                                   f'{meta.get("node_default", 0):g} — {meta.get("reason", "")}. '
                                   f'Takes effect at the next node start')})
                    statuses.append('info')
            else:
                if (now - removed_at).total_seconds() > NODE_CONFIG_OBSOLETE_SHOWN_SECS:
                    changes_dirty = True
                    continue
                kept.append(rec)
                sub['checks'].append({
                    'name': f'Obsolete key{tag}', 'status': 'info',
                    'detail': f'removed {rec["key"]} — the node never read it, no restart needed'})
                statuses.append('info')
        if kept:
            changes[url] = kept
        elif url in changes:
            del changes[url]

        for adv in insp.get('advisories', []):
            sub['checks'].append({'name': f'{adv["label"]}{tag}', 'status': 'info',
                                  'detail': f'set to {adv["value"]}. {adv["advice"]}'})
            statuses.append('info')

    if any(r.get('restart_needed') for recs in changes.values() for r in recs):
        sub['recommendations'].append(
            'Restart the node when it suits you (Restart in Node Status, or your own systemctl stop/start) '
            'for the removal to take effect. The toolkit does not restart the node.')
    if any(insp.get('advisories') for insp in _node_config_state.values()):
        sub['recommendations'].append(
            'Details and a restore button are in Node Config (Node Status → ⚙).')

    if changes_dirty:
        _node_config_save_changes(changes)

    if not sub['checks']:
        sub['checks'].append({'name': 'Node config', 'status': 'ok',
                              'detail': 'only supported values are set'})

    # v1.4.89: the node's log level and the size of the journal. Report only —
    # the toolkit never changes how the node is started.
    try:
        _lv = _node_log_level()
        if _lv:
            level, source = _lv
            jb = _journal_disk_bytes()
            jtxt = ((f' Journal on disk: {jb / 1024**3:.1f} GB.' if jb >= 1024**3
                     else f' Journal on disk: {jb / 1024**2:.0f} MB.') if jb else '')
            if level in ('trace', 'debug'):
                # v1.4.93: the SD-card advice only where there is an SD card.
                try:
                    _on_pi = PI_MODE or 'raspberry' in Path('/proc/device-tree/model').read_text().lower()
                except Exception:
                    _on_pi = PI_MODE
                _sd = (' On an SD card, --log-level=info in DAEMON_OPTS of '
                       '/etc/default/mysterium-node writes far less and keeps every warning '
                       'and error; it takes effect at the next node start.' if _on_pi else '')
                sub['checks'].append({
                    'name': 'Node log level', 'status': 'info',
                    'detail': (f'{level} ({source}).{jtxt} Debug is the most detailed level '
                               f'and fills the journal fastest.{_sd} '
                               f'The toolkit does not change it.')})
                statuses.append('info')
            else:
                sub['checks'].append({'name': 'Node log level', 'status': 'ok',
                                      'detail': f'{level} ({source}).{jtxt}'})
    except Exception as _le:
        logger.debug(f'node log level check failed: {_le}')

    sub['status'] = 'warning' if 'warning' in statuses else 'info' if 'info' in statuses else 'ok'
    return sub


def _node_log_level():
    """(level, where it comes from) of the node on this machine, or None (v1.4.89).

    A --log-level on the node's command line wins over a log-level in its config
    file; without either the node runs at its default, debug
    (config/flags_node.go)."""
    if NO_LOCAL_NODE:
        return None
    # The node's own process: the PID its /healthcheck reports (any binary name),
    # else a process running `… service` from a binary called myst.
    procs = []
    try:
        if _node_start_state.get('pid'):
            procs.append(psutil.Process(int(_node_start_state['pid'])))
    except (psutil.Error, ValueError, TypeError):
        pass
    if not procs:
        procs = [p for p in psutil.process_iter(['name']) if p.info.get('name') == 'myst']
    for proc in procs:
        try:
            cmd = proc.cmdline() or []
            if 'service' not in cmd:
                continue
            for i, a in enumerate(cmd):
                if a.startswith('--log-level='):
                    return a.split('=', 1)[1].lower(), 'node command line'
                if a == '--log-level' and i + 1 < len(cmd):
                    return cmd[i + 1].lower(), 'node command line'
            break
        except (psutil.Error, OSError):
            continue
    for insp in _node_config_state.values():
        v = (insp.get('values') or {}).get('log-level')
        if v:
            return str(v).lower(), 'node config file'
    return 'debug', 'the node default'


def _journal_disk_bytes():
    """Bytes the systemd journal holds on disk, 0 when it cannot be read."""
    total = 0
    for base in ('/var/log/journal', '/run/log/journal'):
        try:
            for root, _dirs, files in os.walk(base):
                for fn in files:
                    try:
                        total += os.stat(os.path.join(root, fn)).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _node_config_entry():
    try:
        return _node_config_health()
    except Exception as e:
        logger.warning(f'Node config health entry failed: {e}')
        return {'name': 'NodeConfig', 'title': 'Node Payment Config', 'status': 'warning',
                'checks': [{'name': 'Node config', 'status': 'warning', 'detail': str(e)[:80]}],
                'recommendations': [], 'fixable': False}


def _apply_node_config_entry(health, entry):
    """Put entry into a health result in place (replacing any entry with the same
    name) and recompute the overall status the same way scan_all() does."""
    subs = [s for s in (health.get('subsystems') or []) if s.get('name') != entry.get('name')]
    subs.append(entry)
    health['subsystems'] = subs
    statuses = [s.get('status') for s in subs]
    health['overall'] = ('critical' if 'critical' in statuses
                         else 'warning' if 'warning' in statuses else 'ok')
    return health


def _toolkit_health():
    """System Health entry for the toolkit itself. v1.4.47. Report-only.

    Frontend build: a dist/ older than VERSION means the last update pulled new
    code and did not finish building it. One operator's Pi served an August
    bundle against a September backend for a month; the only trace was a file
    date nobody looks at. This card is rendered by any bundle, old ones included,
    because System Health lists subsystems generically.

    Data retention: off by default since v1.3.3, deliberately, and invisible —
    a Pi that never opens the Data Manager keeps everything, and one SD card
    had filled before anyone knew. Shown as information with the database size."""
    sub = {'name': 'Toolkit', 'title': 'Toolkit', 'status': 'ok', 'checks': [],
           'recommendations': [], 'fixable': False,
           'report_note': 'Reports only — about the toolkit itself, not the machine.'}
    statuses = []
    try:
        ver = _toolkit_root / 'VERSION'
        idx = _dist_dir / 'index.html'
        if setup_config.get('setup_mode') == 'lightweight':
            pass
        elif not idx.exists():
            sub['checks'].append({'name': 'Frontend build', 'status': 'warning',
                                  'detail': 'no dist/ — the dashboard has no built frontend'})
            sub['recommendations'].append('Run ./update.sh and read its "Rebuilding frontend" output.')
            statuses.append('warning')
        elif (_dist_dir / 'BUILD_VERSION').exists():
            # v1.4.65: the build writes the version it was built from. File dates
            # gave a false "did not finish building" after a plain git pull or
            # branch switch, which rewrites VERSION without changing the code.
            built_for = (_dist_dir / 'BUILD_VERSION').read_text().strip()
            if built_for == APP_VERSION:
                sub['checks'].append({'name': 'Frontend build', 'status': 'ok',
                                      'detail': f'current with v{APP_VERSION}'})
            else:
                sub['checks'].append({'name': 'Frontend build', 'status': 'warning',
                                      'detail': (f'dist/ was built for v{built_for}, the toolkit is '
                                                 f'v{APP_VERSION} — the last update did not finish '
                                                 f'building the dashboard')})
                sub['recommendations'].append('Run ./update.sh and read its "Rebuilding frontend" output; '
                                              'the npm log is in logs/npm_install.log.')
                statuses.append('warning')
        elif ver.exists() and idx.stat().st_mtime < ver.stat().st_mtime - 120:
            # Builds from before v1.4.65 carry no BUILD_VERSION: file dates.
            built = datetime.fromtimestamp(idx.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
            sub['checks'].append({'name': 'Frontend build', 'status': 'warning',
                                  'detail': (f'dist/ built {built}, older than v{APP_VERSION} — the last '
                                             f'update did not finish building the dashboard')})
            sub['recommendations'].append('Run ./update.sh and read its "Rebuilding frontend" output; '
                                          'the npm log is in logs/npm_install.log.')
            statuses.append('warning')
        else:
            sub['checks'].append({'name': 'Frontend build', 'status': 'ok',
                                  'detail': f'current with v{APP_VERSION}'})
    except Exception as e:
        sub['checks'].append({'name': 'Frontend build', 'status': 'warning',
                              'detail': f'could not be checked: {str(e)[:60]}'})
        statuses.append('warning')

    try:
        active = _get_user_retention_config()
        stored, _flag = _get_stored_retention()
        if active:
            days = sorted(set(active.values()))
            if len(active) == len(_DEFAULT_RETENTION) and len(days) == 1:
                detail = f'pruned daily — {days[0]} days for all seven'
            else:
                detail = 'pruned daily — ' + ', '.join(f'{k} {v} d' for k, v in active.items())
                if len(active) < len(_DEFAULT_RETENTION):
                    detail += '; the others are kept in full'
            sub['checks'].append({'name': 'Data retention', 'status': 'ok', 'detail': detail})
        else:
            db_dir = _toolkit_root / 'backend' / 'databases'
            size_mb = sum(f.stat().st_size for f in db_dir.glob('*.db*') if f.is_file()) / 1e6 \
                if db_dir.exists() else 0.0
            if stored:
                detail = (f'off — values saved by an earlier version are not applied; all history '
                          f'is kept ({size_mb:.0f} MB so far). Apply them or set retention in the '
                          f'Data Manager.')
            else:
                detail = (f'off — all history is kept ({size_mb:.0f} MB so far). Set it in the Data '
                          f'Manager if storage is limited — for a node without its own dashboard, '
                          f'from its view on the fleet master.')
            sub['checks'].append({'name': 'Data retention', 'status': 'info', 'detail': detail})
            statuses.append('info')
    except Exception as e:
        logger.warning(f'Retention check failed: {e}')
        sub['checks'].append({'name': 'Data retention', 'status': 'info',
                              'detail': f'could not be checked: {str(e)[:80]}'})

    # v1.4.53: TLS as it actually runs, the certificate's fingerprint (compare it
    # with what a fleet master shows before pinning), and whether the certificate
    # lists every address this machine has — a master reaching it on a missing
    # one (typically the Tailscale 100.x address) cannot pin it.
    if HTTPS_ENABLED:
        try:
            # Only when _serve() decided on plain HTTP — every such path sets a
            # reason. The collectors start before _serve(), so the first scan
            # after a restart sees neither flag and must not warn (found live on
            # the VPS, 3 Oct 2026: a false "serves plain HTTP: unknown reason").
            if not _TLS_STATE.get('active') and _TLS_STATE.get('reason'):
                sub['checks'].append({'name': 'HTTPS', 'status': 'warning',
                                      'detail': 'enabled in setup.json, but this toolkit serves plain HTTP: '
                                                + _TLS_STATE['reason']})
                statuses.append('warning')
            info = _cert_info(Path(TLS_CERT).read_text()) if Path(TLS_CERT).exists() else None
            if info:
                # myst<N> are the node's own WireGuard tunnels (10.182.0.0/16 by
                # default, created per session) — nobody reaches the toolkit there.
                own = sorted({a.address for name, addrs in psutil.net_if_addrs().items()
                              if not name.startswith('myst') for a in addrs
                              if a.family == socket.AF_INET and not a.address.startswith('127.')})
                missing = [a for a in own if not _cert_covers(info['sans'], a)]
                sub['checks'].append({'name': 'TLS certificate', 'status': 'ok',
                                      'detail': f"SHA-256 {info['fingerprint']}"})
                if missing:
                    sub['checks'].append({
                        'name': 'Certificate addresses', 'status': 'info',
                        'detail': (f"not valid for {', '.join(missing)} — a fleet master using one of "
                                   f"these cannot pin it. Regenerate: start.sh → Security → TLS")})
                    statuses.append('info')
        except Exception as e:
            logger.warning(f'TLS check failed: {e}')
            sub['checks'].append({'name': 'TLS certificate', 'status': 'info',
                                  'detail': f'could not be checked: {str(e)[:80]}'})

    sub['status'] = 'warning' if 'warning' in statuses else 'info' if 'info' in statuses else 'ok'
    return sub


def _with_node_config_health(health):
    """Append the NodeConfig and Toolkit entries to a system_health.scan_all() result."""
    try:
        _apply_node_config_entry(health, _toolkit_health())
    except Exception as e:
        logger.warning(f'Toolkit health entry failed: {e}')
    return _apply_node_config_entry(health, _node_config_entry())


def _refresh_node_config_health():
    """Update the NodeConfig entry in the health already on screen. v1.4.45.

    The full health scan runs on the slow tier, every ten minutes, and the first
    one at startup comes before the first config check — so the card read "not
    checked yet" for up to ten minutes after every toolkit start. The entry is
    cheap to rebuild, so it is refreshed after each check instead of waiting."""
    entry = _node_config_entry()
    with metrics_lock:
        targets = {}
        for h in (MetricsCollector._health_cache, _tier_slow_cache.get('systemHealth'),
                  metrics_cache.get('systemHealth')):
            if isinstance(h, dict) and 'subsystems' in h:
                targets[id(h)] = h
        for h in targets.values():
            _apply_node_config_entry(h, entry)


@app.route('/node/config/current', methods=['GET'])
@require_auth
def get_node_config():
    """Read the current payment config value, plus the key metadata, the presets
    and any advisories about other payment keys.

    v1.4.47: the value comes from the node itself (TequilAPI /config/user) and
    only falls back to the TOML file when the node does not answer. The TOML
    path is written by the node with mode 0700, so the toolkit user often cannot
    read it — the parser then returned nothing, and the panel showed the node
    default (5.0) on a node set to 12.5, with nothing to say it was guessing.
    Where neither source answers, 'current_error' says so."""
    try:
        insp = _node_config_inspect(NODE_API_URL)
        toml_data = {}
        source = 'node'
        if not insp['ok']:
            source = 'toml'
            toml_data = _parse_toml_simple(NODE_CONFIG_TOML) if NODE_CONFIG_TOML.exists() else {}

        current = {}
        for key, meta in NODE_CONFIG_KEYS.items():
            if insp['ok']:
                raw = insp['values'].get(key)
            else:
                toml_lookup = f"{meta['toml_section']}.{meta['toml_key']}"
                raw = toml_data.get(toml_lookup) or toml_data.get(meta['toml_key'])

            if raw is not None:
                current[key] = str(raw)
            else:
                current[key] = meta['node_default']
                current[f'{key}.__source'] = 'default'

        current_error = ''
        if not insp['ok'] and not toml_data:
            current_error = (f'node API: {insp["error"]}; config file '
                             + ('not readable' if NODE_CONFIG_TOML.exists() else 'not found')
                             + ' — values shown are the node defaults, not what the node holds')
            logger.warning(f'Node config: {current_error}')

        # Ship the key metadata with the values. Every client kept its own copy
        # of this list, and the CLI's predates v1.3.3: it still asked for
        # payments.unsettled-max-amount, payments.settle.min-amount,
        # payments.min_promise_amount and two pingpong keys, none of which this
        # endpoint has known since. Five of its seven fields therefore showed an
        # em dash forever, and the one key added since was missing entirely.
        # One list, served from here, cannot drift from the code that reads it.
        keys_meta = {
            key: {
                'label':        meta.get('label', key),
                'unit':         meta.get('unit', ''),
                'type':         meta.get('type', 'str'),
                'description':  meta.get('description', ''),
                'node_default': meta.get('node_default', ''),
                'min_exclusive': meta.get('min_exclusive'),
                'max_exclusive': meta.get('max_exclusive'),
            }
            for key, meta in NODE_CONFIG_KEYS.items()
        }
        return jsonify({
            'success': True,
            'current': current,
            'keys': keys_meta,
            'presets': NODE_CONFIG_PRESETS,
            'advisories': insp['advisories'],
            'advisories_error': insp['error'],
            'current_source': source,
            'current_error': current_error,
            'toml_exists': NODE_CONFIG_TOML.exists(),
            'toml_path': str(NODE_CONFIG_TOML),
        }), 200

    except Exception as e:
        logger.error(f"Node config read error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/node/config/set', methods=['POST'])
@require_auth
def set_node_config():
    """Set one payment config key via myst config set.
    Generic dual_key support kept for future keys that need a companion write
    (no current key uses it — the phantom balance-check pair was removed in v1.3.3).
    Body: {key, value}"""
    try:
        data = request.get_json() or {}
        key = data.get('key', '').strip()
        value = str(data.get('value', '')).strip()

        if not key or not value:
            return jsonify({'success': False, 'error': 'key and value are required'}), 400

        if key not in NODE_CONFIG_KEYS:
            return jsonify({'success': False,
                            'error': f'Unknown key: {key}. Allowed: {list(NODE_CONFIG_KEYS.keys())}'}), 400

        meta = NODE_CONFIG_KEYS[key]

        # Validate type loosely — reject obviously bad input
        try:
            if meta['type'] == 'float':
                num = float(value)
            else:
                num = None
        except ValueError:
            return jsonify({'success': False,
                            'error': f'Invalid value "{value}" for {key} (expected {meta["type"]})'}), 400

        # v1.4.44: the supported range, derived from how the node uses the value.
        lo, hi = meta.get('min_exclusive'), meta.get('max_exclusive')
        if num is not None and (num != num or (lo is not None and num <= lo)
                                or (hi is not None and num >= hi)):
            return jsonify({'success': False,
                            'error': f'Supported for {meta["label"]}: above {lo:g} and below {hi:g} {meta["unit"]}',
                            }), 400

        results = []

        # Primary write
        ok, method, err = _node_config_write(key, value)
        results.append({'key': key, 'value': value, 'success': ok, 'error': err})

        # Generic companion write (no current key defines dual_key)
        if ok and meta.get('dual_key'):
            dual_key = meta['dual_key']
            dual_value = _seconds_to_duration(value)
            ok2, _, err2 = _node_config_write(dual_key, dual_value)
            results.append({'key': dual_key, 'value': dual_value, 'success': ok2, 'error': err2})

        overall_success = all(r['success'] for r in results)
        try:
            _refresh_node_config_health()
        except Exception as e:
            logger.warning(f'Node config health refresh failed: {e}')
        if not overall_success:
            logger.warning(f'Node config: set {key} failed — {results}')

        return jsonify({
            'success': overall_success,
            'method': method,
            'results': results,
            'restart_required': True,
            'hint': '' if overall_success else
                    'The node API did not accept or confirm the value. Check that the '
                    'node is running and that the toolkit reaches it (Node API in Health).'
        }), 200 if overall_success else 500

    except Exception as e:
        logger.error(f"Node config set error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/node/config/reset', methods=['POST'])
@require_auth
def reset_node_config():
    """Reset one or all payment config keys to node defaults.
    Body: {key} for single, or {key: 'all'} for every key in NODE_CONFIG_KEYS."""
    try:
        data = request.get_json() or {}
        key = data.get('key', '').strip()

        keys_to_reset = list(NODE_CONFIG_KEYS.keys()) if key == 'all' else [key]

        if key != 'all' and key not in NODE_CONFIG_KEYS:
            return jsonify({'success': False, 'error': f'Unknown key: {key}'}), 400

        results = []
        for k in keys_to_reset:
            meta = NODE_CONFIG_KEYS[k]
            default_val = meta['node_default']
            ok, method, err = _node_config_write(k, default_val)
            results.append({'key': k, 'value': default_val, 'success': ok, 'error': err})

            # Generic companion write (no current key defines dual_key)
            if ok and meta.get('dual_key'):
                dual_val = _seconds_to_duration(default_val)
                ok2, _, err2 = _node_config_write(meta['dual_key'], dual_val)
                results.append({'key': meta['dual_key'], 'value': dual_val, 'success': ok2, 'error': err2})

        overall = all(r['success'] for r in results)
        try:
            _refresh_node_config_health()
        except Exception as e:
            logger.warning(f'Node config health refresh failed: {e}')
        if not overall:
            logger.warning(f'Node config: reset {key} failed — {results}')
        return jsonify({
            'success': overall,
            'results': results,
            'restart_required': True,
        }), 200 if overall else 500

    except Exception as e:
        logger.error(f"Node config reset error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/node/config/restore-default', methods=['POST'])
@require_auth
def restore_node_config_default():
    """Remove one payment key from the node's user config so the node falls back
    to its own default. v1.4.44. Only for keys the toolkit reports on but does
    not set (NODE_CONFIG_ENFORCED, invoice-frequency). Body: {key}.

    Goes through TequilAPI with a null value, the node's own removal path, and
    reads the config back before reporting success. Does not restart the node."""
    try:
        data = request.get_json() or {}
        key = str(data.get('key', '')).strip().lower()
        allowed = set(NODE_CONFIG_ENFORCED) | {NODE_CONFIG_INVOICE_KEY}
        if key not in allowed:
            return jsonify({'success': False,
                            'error': f'Unknown key: {key}. Allowed: {sorted(allowed)}'}), 400

        ok, err = _node_config_remove(NODE_API_URL, [key])
        after = _node_config_inspect(NODE_API_URL)
        if ok and after['ok'] and key in after['values']:
            ok, err = False, 'the node still reports the key after removal'
        elif ok and not after['ok']:
            ok, err = False, f'removal sent, but the result could not be verified: {after["error"]}'
        with _node_config_lock:
            after['checked_at'] = datetime.now(timezone.utc).isoformat()
            _node_config_state[NODE_API_URL] = after
        try:
            _refresh_node_config_health()
        except Exception as e:
            logger.warning(f'Node config health refresh failed: {e}')
        if not ok:
            logger.warning(f'Node config: restore default for {key} failed — {err}')
            return jsonify({'success': False, 'error': err}), 500
        logger.info(f'Node config: {key} removed, node default applies from the next node start')
        return jsonify({'success': True, 'key': key, 'restart_required': True,
                        'advisories': after['advisories']}), 200
    except Exception as e:
        logger.error(f"Node config restore-default error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============ ERROR HANDLERS ============

@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Endpoint not found'}), 404


@app.errorhandler(500)
def server_error(error):
    logger.error(f"Server error: {error}")
    return jsonify({'error': 'Internal server error'}), 500


# ============ STARTUP ============

@app.route('/peer/data', methods=['GET'])
@require_auth_peer
def peer_data():
    """Rich data endpoint for peer-to-peer fleet mode.
    Called by a remote toolkit to get full local data including:
    - Earnings history (daily/weekly/monthly from snapshots)
    - Uptime stats (30d local tracking)
    - Session archive stats (from sessions_history.db)
    - Node quality (Discovery API)
    - Live metrics snapshot

    ?light=1 (v1.3.8): skip the heavy, slow-changing fields (earnings_history — every
    snapshot ever, unbounded; traffic_history — 30 daily rows; db_stats; logs) and
    return only the live/summary fields. Added because the fleet background collector
    used to fetch the FULL response (worst case: hundreds of KB, growing unbounded as
    earnings_snapshots accumulates) every ~3 seconds per configured node — a measured,
    significant, ever-growing bandwidth cost for fleet installations. The collector now
    uses ?light=1 for its frequent poll and fetches the full (default, unparemeterized)
    response only once a day, caching the heavy fields in between. Default behaviour
    (no ?light) is UNCHANGED — existing one-off callers (node test/setup) keep working
    exactly as before.

    ?light=1&summary=1 (v1.4.67): the light answer without the three session lists
    (sessions.items, active_items, observed_active) — about 90% of the light answer,
    used only by the node page. A fleet master asks for this for every node nobody
    is viewing; the counts, earnings and status that the fleet overview and its
    totals read are all still here. A separate parameter on purpose: a peer older
    than v1.4.67 ignores 'summary' and answers the plain light poll, as before —
    a new value for 'light' would read as false there and return the full payload.
    """
    try:
        with metrics_lock:
            cache = copy.deepcopy(metrics_cache)

        light = request.args.get('light', '').lower() in ('1', 'true', 'yes')
        summary = light and request.args.get('summary', '').lower() in ('1', 'true', 'yes')

        if light:
            earnings_history, uptime_stats, db_stats, traffic_history, logs = {}, {}, {}, {}, []
        else:
            # Earnings history snapshots — read from SQLite (earnings_snapshots table)
            # Previously read from stale earnings_history.json (last updated Mar 25).
            # EarningsDB has 600+ live snapshots; JSON was never updated after migration.
            # Send full earnings history — no days_back limit for fleet peers
            # The fleet master shows this node's complete history as-is
            earnings_history = EarningsDB.get_all_for_chart(days_back=None)

            # Uptime stats
            uptime_stats = MetricsCollector.compute_uptime_stats()

            # Session archive stats
            db_stats = SessionDB.get_stats()

            # v1.3.9: send the FULL traffic history, not just 30 days. TrafficDB stores
            # every day permanently (upsert_day, no retention limit — see class docstring:
            # "complete from the day vnstat was first installed"); days_back=30 was an
            # arbitrary query limit here, not a storage limit, so there was no actual risk
            # of losing data — but it did mean the fleet view could never show more than
            # 30 days even though the source has kept everything. Matches earnings_history
            # (days_back=None) below: request everything the source already has.
            traffic_history = {}
            try:
                rows = TrafficDB.get_range(days_back=None)
                traffic_history['daily'] = rows
                totals = TrafficDB.get_totals()
                traffic_history['totals'] = totals
            except Exception:
                pass

            logs = MetricsCollector._get_logs_cached()

        # Send live bandwidth from metrics cache — same shape as /metrics bandwidth
        # This is what the frontend maps to 'bandwidth' in the fleet node view
        bandwidth = cache.get('bandwidth', {})

        # Send pre-computed analytics from sessions cache
        # Analytics is computed locally by get_sessions() which reads this node's own DB
        # Fleet master uses this directly — no re-computation, no cross-node mixing
        sessions_cache = cache.get('sessions', {})
        analytics = {
            'service_breakdown': sessions_cache.get('service_breakdown', []),
            'country_breakdown': sessions_cache.get('country_breakdown', []),
            'lifetime_totals':   sessions_cache.get('lifetime_totals', {}),
            'monitoring_sessions': sessions_cache.get('monitoring_sessions', 0),
        }
        sessions_out = cache.get('sessions', {})
        if summary and isinstance(sessions_out, dict):
            sessions_out = {k: v for k, v in sessions_out.items()
                            if k not in SESSION_LISTS_NOT_IN_SUMMARY}

        return jsonify({
            'peer_mode':        True,
            'light':            light,
            # v1.4.67: True only when the session lists were left out on request.
            # The master reads it to know whether this answer can feed a node page.
            'summary':          summary,
            'version':          cache.get('nodeStatus', {}).get('version', 'unknown'),
            # The toolkit's own version, distinct from 'version' above, which is
            # the Mysterium node's. Without it a master could only compare its
            # own release against the branch, so the moment the master updated —
            # and it always updates first, being the machine you are looking at —
            # every update button vanished while the other nodes were still
            # behind. One field on a call that already happens.
            'toolkit_version':  APP_VERSION,
            # v1.4.58: this install's own, branch-aware update status, for the fleet card.
            'toolkit_update':   _toolkit_update_status(block=False),
            'node_status':      cache.get('nodeStatus', {}),
            'earnings':         cache.get('earnings', {}),
            'sessions':         sessions_out,
            'services':         cache.get('services', {}),
            'resources':        cache.get('resources', {}),
            'performance':      cache.get('performance', {}),
            'node_quality':     cache.get('nodeQuality', {}),
            'live_connections': cache.get('live_connections', {}),
            'firewall':         cache.get('firewall', {}),
            'systemHealth':     cache.get('systemHealth', {}),
            'clients':          cache.get('clients', {}),
            'uptime_stats':     uptime_stats,
            'db_stats':         db_stats,
            'earnings_history': earnings_history,
            'bandwidth':        bandwidth,
            'traffic_history':  traffic_history,
            'analytics':        analytics,
            'logs':             logs,
            'myst_price':       _myst_price_cache.copy(),
            'timestamp':        datetime.now().isoformat(),
        }), 200
    except Exception as e:
        logger.error(f'peer/data error: {e}')
        return jsonify({'error': str(e)}), 500






# ============ DATA MANAGEMENT ROUTES ============

@app.route('/data/integrity-log', methods=['GET'])
@require_auth
def get_integrity_log():
    """Read-only view of the daily integrity log (v1.3.10) — append-only, one line per
    calendar day: session count, unique consumers, safe token sum, corrupt-row count.
    Exists so the operator can independently verify counts never decrease, without
    needing SSH+Python each time. Nothing here is ever modified or deleted by the toolkit.
    """
    try:
        if not _INTEGRITY_LOG_PATH.exists():
            return jsonify({'entries': [], 'note': 'No entries yet — first one is written within a day of this version running.'}), 200
        lines = _INTEGRITY_LOG_PATH.read_text().strip().splitlines()
        entries = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except Exception:
                continue
        return jsonify({'entries': entries, 'count': len(entries)}), 200
    except Exception as e:
        return jsonify({'entries': [], 'error': str(e)}), 200


@app.route('/data/stats', methods=['GET'])
@require_auth
def get_data_stats():
    """Get consolidated statistics from all databases."""
    try:
        if DataManager is None:
            return jsonify({'error': 'DataManager not available'}), 500
        node_id = request.args.get('node_id')
        stats = DataManager.get_all_stats(node_id=node_id)
        return jsonify(stats), 200
    except Exception as e:
        logger.error(f'Data stats error: {e}')
        return jsonify({'error': str(e)}), 500


# ── Toolkit settings endpoints ─────────────────────────────────────────────

@app.route('/settings', methods=['GET'])
@require_auth
def get_toolkit_settings():
    """Return toolkit-level settings including Pi mode status and hardware detection."""
    global PI_MODE
    # Detect Pi hardware independently so frontend knows even before pi_mode is set
    is_pi = False
    try:
        model = Path('/proc/device-tree/model').read_text()
        if 'Raspberry' in model or 'raspberry' in model:
            is_pi = True
    except Exception:
        pass
    if not is_pi:
        try:
            cpuinfo = Path('/proc/cpuinfo').read_text()
            if 'Raspberry Pi' in cpuinfo or 'BCM2' in cpuinfo:
                is_pi = True
        except Exception:
            pass
    return jsonify({
        'pi_mode': PI_MODE,
        'is_pi': is_pi,
        'log_level': logging.getLevelName(logging.getLogger().level),
        'fail2ban_managed': FAIL2BAN_MANAGED,
    }), 200


@app.route('/settings/pi-mode', methods=['POST'])
@require_auth
def set_pi_mode():
    """Enable or disable Pi mode — reduces log writes for SD card systems.

    Body: {"enabled": true} or {"enabled": false}

    When enabled:
    - Root logger level → WARNING (eliminates ~90% of log writes)
    - Setting persisted to config/setup.json

    Takes effect immediately — no restart required.
    """
    global PI_MODE
    try:
        body = request.get_json(silent=True) or {}
        enabled = bool(body.get('enabled', False))

        # Persist first: a setting that is applied but not saved silently reverts
        # at the next restart.
        try:
            _update_setup_json(lambda d: d.__setitem__('pi_mode', enabled))
        except SetupConfigUnreadable as e:
            logger.error(f'settings/pi-mode not saved: {e}')
            return jsonify({'success': False, 'error': str(e)}), 500

        # Apply immediately to running logger
        new_level = logging.WARNING if enabled else logging.INFO
        logging.getLogger().setLevel(new_level)
        PI_MODE = enabled
        level_name = logging.getLevelName(new_level)
        logger.warning(f"Pi mode {'enabled' if enabled else 'disabled'} — log level set to {level_name}")
        return jsonify({
            'success': True,
            'pi_mode': enabled,
            'log_level': level_name,
        }), 200
    except Exception as e:
        logger.error(f'settings/pi-mode error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/settings/fail2ban-managed', methods=['POST'])
@require_auth
def set_fail2ban_managed():
    """Enable or disable toolkit management of fail2ban jail.local.

    Body: {"enabled": true} or {"enabled": false}

    When disabled:
    - Toolkit never writes to jail.local — read-only mode
    - Existing jails are still displayed in the dashboard
    - Useful when another tool (ServerGuardian etc.) manages fail2ban

    Takes effect immediately — no restart required.
    """
    global FAIL2BAN_MANAGED
    try:
        body = request.get_json(silent=True) or {}
        enabled = bool(body.get('enabled', True))

        # Persist first, then apply — see set_pi_mode.
        try:
            _update_setup_json(lambda d: d.__setitem__('fail2ban_managed', enabled))
        except SetupConfigUnreadable as e:
            logger.error(f'settings/fail2ban-managed not saved: {e}')
            return jsonify({'success': False, 'error': str(e)}), 500
        FAIL2BAN_MANAGED = enabled

        logger.info(f"fail2ban_managed set to {enabled}")
        return jsonify({
            'success': True,
            'fail2ban_managed': enabled,
        }), 200
    except Exception as e:
        logger.error(f'settings/fail2ban-managed error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/data/retention', methods=['GET'])
@require_auth
def get_data_retention():
    """Return current data retention configuration (days per type).

    `retention` is what the editor shows; `active` is what the daily prune will
    actually do. Those were the same field for a long time, and they are not the
    same thing: the display falls back to defaults whenever nothing is
    configured, while the prune requires data_retention_enabled and deletes
    nothing without it. The card therefore announced "Pruned daily" over a set of
    numbers that no prune would ever read — alarming on a machine keeping
    everything, and indistinguishable from a machine that really was deleting.
    """
    try:
        return jsonify(_retention_payload()), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/data/retention', methods=['POST'])
@require_auth
def save_data_retention():
    """Save data retention settings to config/setup.json.
    Accepts a JSON body with any subset of retention keys (days as integers).
    Only valid keys and positive integers are accepted.
    Changes take effect immediately — no restart required.
    """
    try:
        body = request.get_json(silent=True) or {}
        apply_stored = body.get('apply_stored') is True
        new_values = body.get('retention', {})
        if not isinstance(new_values, dict):
            return jsonify({'error': 'retention must be a JSON object'}), 400

        # Validate: only known keys, only positive integers
        accepted = {}
        rejected = {}
        for k, v in new_values.items():
            if k not in _DEFAULT_RETENTION:
                rejected[k] = f'unknown key'
            elif not isinstance(v, int) or isinstance(v, bool) or v <= 0:
                rejected[k] = f'must be a positive integer (got {v!r})'
            else:
                accepted[k] = v

        if not accepted and not apply_stored:
            return jsonify({'error': 'No valid retention values provided', 'rejected': rejected}), 400

        outcome = {}

        def _merge_retention(current):
            enabled_before = bool(current.get('data_retention_enabled'))
            raw = current.get('data_retention')
            stored = {k: v for k, v in raw.items()
                      if k in _DEFAULT_RETENTION and isinstance(v, int) and not isinstance(v, bool) and v > 0} \
                if isinstance(raw, dict) else {}
            if apply_stored:
                # "Apply these saved values": the operator activates the block
                # saved by an earlier version, as it stands, plus any change.
                if not stored and not accepted:
                    raise ValueError('there are no saved retention values to apply')
                new_block = {**stored, **accepted}
            elif enabled_before:
                # Pruning is on: merge, so windows saved earlier are kept.
                new_block = {**stored, **accepted}
            else:
                # First save on this install, or over a block saved before v1.3.3
                # that was never applied. Only what was sent becomes active;
                # merging switched the whole old block on with it.
                new_block = dict(accepted)
                outcome['dropped'] = {k: v for k, v in stored.items() if k not in accepted}
            current['data_retention'] = new_block
            # Explicit opt-in: saving retention via the Data Manager is the ONLY action
            # that enables the daily auto-prune (see _get_user_retention_config).
            current['data_retention_enabled'] = True
            outcome['saved'] = new_block
        try:
            _update_setup_json(_merge_retention)
        except SetupConfigUnreadable as e:
            logger.error(f'data/retention not saved: {e}')
            return jsonify({'success': False, 'error': str(e)}), 500
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400

        logger.info(f"data/retention updated: {outcome.get('saved')}"
                    + (f" — values saved by an earlier version, never applied, dropped: {outcome['dropped']}"
                       if outcome.get('dropped') else ''))
        # Saving is what sets data_retention_enabled, so this reply is the moment
        # the answer changes from "nothing is pruned" to "these windows apply";
        # it carries the same fields as GET so the card never shows two states.
        return jsonify({
            'success':  True,
            'saved':    accepted,
            'rejected': rejected,
            'dropped':  outcome.get('dropped', {}),
            **_retention_payload(),
        }), 200
    except Exception as e:
        logger.error(f'data/retention POST error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/data/delete', methods=['POST'])
@require_auth
def delete_data():
    """Unified data deletion across all databases.
    
    Deletes from DB and immediately syncs in-memory caches to match.
    No locks needed — memory is filtered to match DB after delete.
    Each node only deletes its own data (filtered by node_id/provider_id).
    """
    try:
        if DataManager is None:
            return jsonify({'success': False, 'error': 'DataManager not available'}), 500
        body = request.get_json() or {}
        data_type   = body.get('type', 'all')
        keep_days   = body.get('keep_days')
        before_date = body.get('before_date')
        # Use node_id from body, fall back to live _local_node_id set by slow-tier collector.
        # Never pass 'local' or a beneficiary address — DataManager validates with startswith('0x').
        node_id = body.get('node_id') or (_local_node_id if _local_node_id else None)

        # Perform the actual deletion in all relevant DBs
        result = DataManager.delete_range(data_type=data_type, node_id=node_id,
                                          keep_days=keep_days, before_date=before_date)

        # Compute cutoff datetime for in-memory filtering
        cutoff_dt = None
        if keep_days is not None:
            cutoff_dt = datetime.now(timezone.utc) - timedelta(days=keep_days)

        # Sync earnings in-memory snapshots to match DB
        if data_type in ('earnings', 'all'):
            try:
                if cutoff_dt is not None:
                    # Filter: keep only snapshots newer than cutoff
                    cutoff_iso = cutoff_dt.isoformat()
                    EarningsDeltaTracker._snapshots = [
                        s for s in EarningsDeltaTracker._snapshots
                        if s.get('time', '') >= cutoff_iso
                    ]
                else:
                    # Delete everything — clear all snapshots
                    EarningsDeltaTracker._snapshots = []
                # Force immediate reload from DB so chart reflects delete instantly
                # without waiting for the next 60s collector cycle
                EarningsDeltaTracker._loaded = False
                EarningsDeltaTracker._load(force=True)
                logger.info(f"EarningsDeltaTracker: reloaded from DB after delete (keep_days={keep_days}, snapshots={len(EarningsDeltaTracker._snapshots)})")
            except Exception as _ee:
                logger.warning(f"EarningsDeltaTracker sync after delete failed: {_ee}")

        # Invalidate sessions cache — will recompute from live node data on next request
        if data_type in ('sessions', 'all'):
            try:
                with metrics_lock:
                    metrics_cache.pop('sessions', None)
                    metrics_cache.pop('analytics', None)
            except Exception:
                pass

            # G1: a FULL session reset ("start from zero") must also wipe the permanent
            # rollup, otherwise lifetime totals would linger after the user cleared
            # everything. A dated/partial delete (keep_days/before_date set) is treated
            # like a prune and leaves the rollup intact.
            if keep_days is None and not before_date:
                try:
                    RollupDB.clear()
                except Exception as _rc_e:
                    logger.warning(f"RollupDB clear on reset failed: {_rc_e}")

            # Mirror the DB delete into SessionStore._sessions (in-memory TequilAPI cache).
            # Without this, analytics still shows deleted sessions because it merges
            # live TequilAPI sessions (SessionStore._sessions) with DB rows.
            # Deleted DB rows are gone, but SessionStore._sessions is untouched → stale data.
            try:
                if keep_days is not None:
                    # Keep sessions started within the last keep_days days
                    cutoff_iso = cutoff_dt.isoformat() if cutoff_dt else None
                    if cutoff_iso:
                        def _session_started(s):
                            return s.get('created_at', s.get('started_at', '')) or ''
                        with SessionStore._lock:
                            SessionStore._sessions = {
                                sid: s for sid, s in SessionStore._sessions.items()
                                if _session_started(s) >= cutoff_iso
                            }
                        logger.info(f"SessionStore: filtered in-memory sessions to keep_days={keep_days} "
                                    f"(cutoff={cutoff_iso[:10]}, remaining={len(SessionStore._sessions)})")
                elif before_date is not None:
                    # Keep sessions started on or after before_date
                    with SessionStore._lock:
                        SessionStore._sessions = {
                            sid: s for sid, s in SessionStore._sessions.items()
                            if (s.get('created_at', s.get('started_at', '')) or '') >= before_date
                        }
                    logger.info(f"SessionStore: filtered in-memory sessions before_date={before_date} "
                                f"(remaining={len(SessionStore._sessions)})")
                else:
                    # Delete everything — wipe in-memory session store entirely
                    with SessionStore._lock:
                        SessionStore._sessions.clear()
                    logger.info("SessionStore: cleared all in-memory sessions after delete-all")
            except Exception as _se:
                logger.warning(f"SessionStore in-memory sync after delete failed: {_se}")

        # Invalidate slow/medium tier caches for all affected types
        try:
            for _k in list(_tier_slow_cache.keys()):
                if data_type == 'all' or _k in (data_type, 'sessions', 'earnings'):
                    _tier_slow_cache.pop(_k, None)
            # Reset both tier timestamps — forces full rebuild on next poll
            global _tier_medium_last, _tier_slow_last
            _tier_medium_last = 0
            _tier_slow_last   = 0
        except Exception:
            pass

        return jsonify(result), 200
    except Exception as e:
        logger.error(f'Data delete error: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/data/quality/history', methods=['GET'])
@require_auth
def get_quality_history():
    """Get node quality history for charting."""
    try:
        if QualityDB is None:
            return jsonify({'history': [], 'error': 'QualityDB not available'}), 200
        days    = request.args.get('days', 30, type=int)
        node_id = request.args.get('node_id')
        history = QualityDB.get_history(days_back=days, node_id=node_id)
        return jsonify({'history': history, 'days': days}), 200
    except Exception as e:
        logger.error(f'Quality history error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/data/system/history', methods=['GET'])
@require_auth
def get_system_history():
    """Get system metrics history for charting."""
    try:
        if SystemMetricsDB is None:
            return jsonify({'history': [], 'error': 'SystemMetricsDB not available'}), 200
        days    = request.args.get('days', 7, type=int)
        node_id = request.args.get('node_id')
        history = SystemMetricsDB.get_history(days_back=days, node_id=node_id)
        return jsonify({'history': history, 'days': days}), 200
    except Exception as e:
        logger.error(f'System history error: {e}')
        return jsonify({'error': str(e)}), 500


# What _serve actually did about TLS, for the Toolkit card (v1.4.53). HTTPS_ENABLED
# is what setup.json asks for; this is what is running.
_TLS_STATE = {'active': False, 'reason': ''}


def _serve(wsgi_app, port):
    """Serve the dashboard (v1.4.0).

    Flask's built-in app.run() is a development server: it sends
    'Connection: close' on every response, so each request pays for a fresh TCP
    connection — and, once TLS is enabled, a fresh handshake as well. Measured at
    roughly 360 ms to open the dashboard over HTTPS versus 35 ms with keep-alive.

    Cheroot is a small production WSGI server (single process, thread pool, TLS
    built in) that keeps connections alive. Debug mode still uses Flask's server
    because the interactive reloader depends on it.
    """
    if DEBUG:
        logger.warning("DEBUG is enabled — using the Flask development server. "
                       "Never leave this on for a node that is reachable from the internet.")
        _TLS_STATE['reason'] = 'DEBUG mode runs the Flask development server, which serves plain HTTP'
        wsgi_app.run(host='0.0.0.0', port=port, debug=True)
        return

    try:
        from cheroot.wsgi import Server as _WSGIServer
    except ImportError:
        logger.warning("cheroot is not installed — falling back to the Flask development "
                       "server. Run: pip install -r requirements.txt")
        _TLS_STATE['reason'] = 'cheroot is not installed, so the Flask development server runs, without TLS'
        wsgi_app.run(host='0.0.0.0', port=port, debug=False)
        return

    server = _WSGIServer(('0.0.0.0', port), wsgi_app,
                         numthreads=CHEROOT_THREADS,
                         request_queue_size=CHEROOT_QUEUE,
                         server_name='mysterium-toolkit')

    if HTTPS_ENABLED:
        cert_path, key_path = Path(TLS_CERT), Path(TLS_KEY)
        if not cert_path.exists() or not key_path.exists():
            logger.error(
                f"https_enabled is true but the certificate is missing "
                f"({TLS_CERT} / {TLS_KEY}). Starting over plain HTTP instead. "
                f"Re-run setup.sh to generate a certificate."
            )
            _TLS_STATE['reason'] = f'the certificate is missing ({TLS_CERT} / {TLS_KEY})'
        else:
            from cheroot.ssl.builtin import BuiltinSSLAdapter
            server.ssl_adapter = BuiltinSSLAdapter(str(cert_path), str(key_path))
            logger.info(f"TLS enabled — serving HTTPS using {TLS_CERT}")
            _TLS_STATE['active'] = True

    try:
        server.safe_start()
    except KeyboardInterrupt:
        server.stop()


if __name__ == '__main__':
    # Handle SIGTERM cleanly (exit code 0) so systemd Restart=on-failure does not trigger.
    # Without this, Flask exits with code 1 on SIGTERM → Restart=on-failure restarts during update.
    import signal as _signal
    def _handle_sigterm(sig, frame):
        logger.info('Received SIGTERM — shutting down cleanly')
        raise SystemExit(0)
    _signal.signal(_signal.SIGTERM, _handle_sigterm)

    # One-off: drop retention defaults the operator never chose (see the function).
    _migrate_unowned_retention()

    # Write PID file so start.sh menu can detect running backend
    # regardless of whether it was started manually or via systemd
    try:
        _pid_file = Path('logs/.backend.pid')
        _pid_file.parent.mkdir(parents=True, exist_ok=True)
        _pid_file.write_text(str(os.getpid()))
    except Exception as _pid_e:
        # Anything reading this file to find the running backend gets a stale pid
        # or none at all, and silently failing to write it is how that becomes a
        # puzzle later instead of a line in the log now.
        logger.warning(f'Could not write logs/.backend.pid: {_pid_e}')

    # Ensure logs/ directory exists
    try:
        Path('logs').mkdir(exist_ok=True)
    except Exception:
        pass

    # Remove stale /tmp update log if root-owned (left by older toolkit versions)
    for _stale_log in ['/tmp/mysterium-toolkit-update.log', '/tmp/myst-toolkit-update.log']:
        try:
            _sp = Path(_stale_log)
            if _sp.exists() and os.access(_stale_log, os.W_OK):
                _sp.unlink()
                logger.info(f"Removed stale root-owned log: {_stale_log}")
        except Exception:
            pass

    start_collector()
    _start_live_session_listeners()   # v1.4.55: active sessions from the node's own memory

    # v1.4.44: check the node's payment config and remove what the toolkit
    # itself wrote wrongly (see _node_config_run). Never restarts the node.
    if not NO_LOCAL_NODE:   # v1.4.89: it checks this machine's own node
        Thread(target=_node_config_hygiene_loop, daemon=True, name='node-config-hygiene').start()

    # ── SPA catch-all: serve index.html for all non-API routes ──────────────
    # This makes React Router work correctly in production.
    # Only active when dist/ is built — in dev mode Vite handles routing.
    # Backend-only install (lightweight) — no frontend, do not serve HTML
    _setup_mode = setup_config.get('setup_mode', 'full')
    if _setup_mode == 'lightweight':
        @app.route('/', defaults={'path': ''})
        @app.route('/<path:path>')
        def serve_spa(path):
            """Lightweight mode — backend only, no frontend."""
            # Only serve API responses, not HTML
            if path and not path.startswith('api'):
                return jsonify({
                    'mode': 'lightweight',
                    'message': 'This is a backend-only install. No dashboard UI here. Data is served via /peer/data to a fleet master.',
                    'peer_data': '/peer/data',
                    'health': '/health',
                }), 200
            return jsonify({'status': 'ok'}), 200
    elif _has_dist:
        @app.route('/', defaults={'path': ''})
        @app.route('/<path:path>')
        def serve_spa(path):
            """Serve React SPA — catch all non-API routes.
            Flask already prioritises specific routes (like /health, /metrics) over
            this catch-all, so we only reach here for unknown paths → serve index.html.
            """
            # Serve static file from dist/ if it exists (JS, CSS, images)
            if path:
                target = _dist_dir / path
                if target.exists() and target.is_file():
                    return app.send_static_file(path)
            # Everything else → React app (no-cache so version updates are immediate)
            from flask import make_response
            resp = make_response(app.send_static_file('index.html'))
            resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            resp.headers['Pragma'] = 'no-cache'
            resp.headers['Expires'] = '0'
            return resp

    auth_mode = 'API Key' if API_KEY else ('Basic Auth' if USERNAME else 'None (local only)')
    if (API_KEY or USERNAME) and str(setup_config.get('toolkit_mode', 'local')).lower() == 'local':
        auth_mode += ' — not required on your LAN (toolkit_mode: local)'
    mode_str  = 'PRODUCTION (dist/)' if _has_dist else 'DEV (use npm start for frontend)'

    print(f"""
    ╔════════════════════════════════════════════════════════════╗
    ║   Mysterium Node Toolkit v{APP_VERSION} — Backend                  ║
    ╚════════════════════════════════════════════════════════════╝

    ✓ Mode:     {mode_str}
    ✓ Port:     {PORT}
    ✓ Node API: {NODE_API_URL}
    ✓ Auth:     {auth_mode}
    {'✓ Frontend: ' + ('https' if HTTPS_ENABLED else 'http') + '://0.0.0.0:' + str(PORT) + '/' if _has_dist else '⚠ Frontend: start Vite with ./start.sh'}
    """)

    _serve(app, PORT)

