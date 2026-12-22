#!/bin/bash
# Intentionally NO set -e — each step handles its own errors

TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ── TLS certificate generation (v1.4.4) ──────────────────────────────────────
# Extracted into a function so start.sh can invoke it through --tls-only.
# Enabling TLS used to be possible during setup only, which left an existing
# install with no way to turn it on short of editing setup.json by hand.
_tls_default() {
    # v1.4.58: the suggested answer for "Enable TLS?", and why. Sets _TLS_DEF (Y/N),
    # _TLS_WHY and _TLS_ON (1 when HTTPS is already on). Asking [y/N] everywhere
    # left a VPS with a public address and no Tailscale serving its dashboard and
    # API key in clear text unless the operator knew to answer yes.
    _TLS_DEF=N
    _TLS_ON=0
    if python3 -c 'import json,sys; sys.exit(0 if json.load(open("config/setup.json")).get("https_enabled") else 1)' 2>/dev/null; then
        _TLS_DEF=Y
        _TLS_ON=1
        _TLS_WHY="HTTPS is already on — yes keeps it and checks the certificate, no leaves it as it is"
        return 0
    fi
    if command -v tailscale &>/dev/null && [ -n "$(tailscale ip -4 2>/dev/null | head -1)" ]; then
        _TLS_WHY="Tailscale is active — traffic over Tailscale is already encrypted"
        return 0
    fi
    local _pub=""
    if command -v ip &>/dev/null; then
        # Not public: RFC1918, loopback, link-local, CGNAT 100.64.0.0/10, and the
        # node's own WireGuard tunnels (myst*).
        _pub=$(ip -4 -o addr show 2>/dev/null \
            | awk '$2 !~ /^(lo|myst)/ {split($4, a, "/"); print a[1]}' \
            | grep -vE '^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.)' \
            | head -1)
    fi
    if [ -n "$_pub" ]; then
        _TLS_DEF=Y
        _TLS_WHY="this machine has a public address ($_pub) and no Tailscale — without TLS the dashboard and its API key travel unencrypted over the internet"
    else
        _TLS_WHY="only LAN addresses — the dashboard is reached on the local network"
    fi
}

_setup_tls() {

    _TLS_DIR="$TOOLKIT_DIR/config/tls"
    _TLS_CERT="$_TLS_DIR/cert.pem"
    _TLS_KEY="$_TLS_DIR/key.pem"
    mkdir -p "$_TLS_DIR"

    # Every IPv4 address this machine is reached on: all of `hostname -I` (LAN,
    # Tailscale, other interfaces), the Tailscale address explicitly, and the
    # public IP. Until v1.4.53 only the first LAN address went in, so a fleet
    # master reaching the node over Tailscale (100.x) could not pin it: the
    # address was not in the certificate. A certificate still only matches what
    # is listed, so a bare IP stops matching when the provider changes it.
    # myst<N> are the node's own WireGuard tunnels (10.182.0.0/16 by default,
    # created per session): not addresses anyone reaches the toolkit on.
    if command -v ip &>/dev/null; then
        _ADDRS=$(ip -4 -o addr show 2>/dev/null | awk '$2 !~ /^myst/ {split($4, a, "/"); print a[1]}')
    else
        _ADDRS=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v '^10\.182\.')
    fi
    if command -v tailscale &>/dev/null; then
        _ADDRS="$_ADDRS
$(tailscale ip -4 2>/dev/null)"
    fi
    # The public address for the certificate. v1.4.89: said, because it is a
    # request to an outside service (api.ipify.org) that returns this address.
    echo -e "  ${DIM}Asking api.ipify.org for this machine's public address (for the certificate)…${NC}"
    _PUB_IP=$(curl -sf --max-time 5 https://api.ipify.org 2>/dev/null || echo "")
    _ADDRS=$(printf '%s\n%s\n' "$_ADDRS" "$_PUB_IP" | grep -E '^[0-9]+(\.[0-9]+){3}$' | grep -v '^127\.' | sort -u)

    if [ -f "$_TLS_CERT" ] && [ -f "$_TLS_KEY" ]; then
        _missing=""
        if command -v openssl &>/dev/null; then
            _have=$(openssl x509 -in "$_TLS_CERT" -noout -ext subjectAltName 2>/dev/null)
            for _a in $_ADDRS; do
                echo "$_have" | grep -qE "IP Address:${_a//./\\.}(,|$)" || _missing="$_missing $_a"
            done
        fi
        if [ -n "$_missing" ]; then
            echo -e "  ${YELLOW}⚠ Existing certificate — these addresses are missing from the certificate:${_missing}${NC}"
            echo -e "  ${DIM}  A fleet master that reaches this node on one of them cannot pin it.${NC}"
            echo -e "  ${DIM}  A new certificate has a new fingerprint: a master that pinned the old one${NC}"
            echo -e "  ${DIM}  must fetch it again (fleet → edit this node → Fetch certificate).${NC}"
            printf "  Generate a new certificate that includes them? [y/N]: "
            read -r _tls_regen </dev/tty
            if [[ "$_tls_regen" =~ ^[Yy]$ ]]; then
                rm -f "$_TLS_CERT" "$_TLS_KEY"
            fi
        fi
        if [ -f "$_TLS_CERT" ]; then
            echo -e "  ${CYAN}Existing certificate found — keeping it${NC}"
            echo -e "  ${DIM}  Delete $_TLS_CERT to generate a new one${NC}"
        fi
    fi
    if [ ! -f "$_TLS_CERT" ] || [ ! -f "$_TLS_KEY" ]; then
        _SAN="IP:127.0.0.1,DNS:localhost"
        for _a in $_ADDRS; do _SAN="$_SAN,IP:$_a"; done

        echo
        echo -e "  ${DIM}If this machine has a hostname that always points to it (a DNS${NC}"
        echo -e "  ${DIM}record or a dynamic DNS name), enter it. A certificate issued for${NC}"
        echo -e "  ${DIM}a name keeps working when your provider changes your IP address;${NC}"
        echo -e "  ${DIM}one issued for an address does not. Leave empty to skip.${NC}"
        printf "  Hostname (optional): "
        read -r _tls_host </dev/tty
        [ -n "$_tls_host" ] && _SAN="$_SAN,DNS:$_tls_host"

        echo -e "  Generating certificate for: ${CYAN}$_SAN${NC}"

        # v1.4.89: the key is created readable for its owner only. It used to get
        # the default permissions until the chmod 600 below.
        local _tls_umask
        _tls_umask=$(umask)
        umask 077
        if command -v openssl &>/dev/null; then
            openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
                -keyout "$_TLS_KEY" -out "$_TLS_CERT" \
                -subj "/CN=mysterium-toolkit" \
                -addext "subjectAltName=$_SAN" \
                -addext "basicConstraints=critical,CA:FALSE" \
                -addext "keyUsage=critical,digitalSignature,keyEncipherment" \
                -addext "extendedKeyUsage=serverAuth" >/dev/null 2>&1 \
                && echo -e "  ${GREEN}✓ Certificate generated with openssl${NC}" \
                || echo -e "  ${RED}✗ openssl failed${NC}"
        else
            # Minimal images (some Alpine and LXC templates) ship without the
            # openssl CLI. Python can do the same job when cryptography is present.
            echo -e "  ${DIM}  openssl not found — using Python instead${NC}"
            "$TOOLKIT_DIR/venv/bin/python3" - "$_TLS_CERT" "$_TLS_KEY" "$_SAN" << 'TLS_PY_EOF'
import sys, datetime, ipaddress
try:
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    sys.stderr.write("cryptography is not installed\n")
    sys.exit(1)

cert_path, key_path, san_str = sys.argv[1], sys.argv[2], sys.argv[3]
alt = []
for item in san_str.split(','):
    item = item.strip()
    if item.startswith('IP:'):
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(item[3:])))
        except ValueError:
            pass
    elif item.startswith('DNS:'):
        alt.append(x509.DNSName(item[4:]))

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mysterium-toolkit")])
now = datetime.datetime.now(datetime.timezone.utc)
cert = (x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256()))

with open(key_path, 'wb') as f:
    f.write(key.private_bytes(serialization.Encoding.PEM,
                              serialization.PrivateFormat.TraditionalOpenSSL,
                              serialization.NoEncryption()))
with open(cert_path, 'wb') as f:
    f.write(cert.public_bytes(serialization.Encoding.PEM))
TLS_PY_EOF
            if [ -f "$_TLS_CERT" ]; then
                echo -e "  ${GREEN}✓ Certificate generated with Python${NC}"
            else
                echo -e "  ${RED}✗ Could not generate a certificate.${NC}"
                echo -e "  ${DIM}  Install openssl, or: venv/bin/python -m pip install cryptography${NC}"
            fi
        fi
        umask "$_tls_umask"
    fi

    if [ -f "$_TLS_CERT" ] && [ -f "$_TLS_KEY" ]; then
        chmod 600 "$_TLS_KEY"
        chmod 644 "$_TLS_CERT"
        [ -n "$_REAL_USER" ] && chown -R "$_REAL_USER:" "$_TLS_DIR" 2>/dev/null || true

        # Fall back to the system interpreter: --tls-only can run before the venv
        # exists. Writing the config is what actually enables TLS, so its failure
        # must not be reported as success — the certificate alone does nothing.
        _PY="$TOOLKIT_DIR/venv/bin/python3"
        [ -x "$_PY" ] || _PY="$(command -v python3)"
        "$_PY" - << 'TLS_CFG_EOF'
import json, pathlib
p = pathlib.Path('config/setup.json')
d = json.loads(p.read_text()) if p.exists() else {}
d['https_enabled'] = True
d['tls_cert'] = 'config/tls/cert.pem'
d['tls_key'] = 'config/tls/key.pem'
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(d, indent=2))
print("  setup.json updated: https_enabled = true")
TLS_CFG_EOF

        _TLS_ON=$("$_PY" -c "
import json, pathlib
try:
    print(json.loads(pathlib.Path('config/setup.json').read_text()).get('https_enabled'))
except Exception:
    print('False')
" 2>/dev/null)
        if [ "$_TLS_ON" != "True" ]; then
            echo -e "  ${RED}✗ Certificate created, but config/setup.json could not be updated${NC}"
            echo -e "  ${DIM}    TLS is NOT active. Add this to config/setup.json by hand:${NC}"
            echo -e "  ${DIM}      \"https_enabled\": true,${NC}"
            echo -e "  ${DIM}      \"tls_cert\": \"config/tls/cert.pem\",${NC}"
            echo -e "  ${DIM}      \"tls_key\": \"config/tls/key.pem\"${NC}"
            return 1
        fi

        echo -e "  ${GREEN}✓ TLS enabled${NC}"
        echo -e "  ${DIM}  Dashboard: https://localhost:${DASHBOARD_PORT:-5000}${NC}"
        echo -e "  ${DIM}  Your browser will warn about the certificate once — that is${NC}"
        echo -e "  ${DIM}  expected for a self-signed certificate; accept it permanently.${NC}"
        echo -e "  ${YELLOW}  The toolkit uses the new certificate after it restarts${NC}"
        echo -e "  ${DIM}    sudo systemctl stop mysterium-toolkit && sudo systemctl start mysterium-toolkit${NC}"
        echo -e "  ${DIM}  Fleet master: to pin this node, open Fleet → edit this node → Fetch certificate${NC}"
        echo -e "  ${DIM}    after the restart, compare the fingerprint, and save with \"Pin\" ticked.${NC}"

        # v1.4.6: turning TLS on changes what port 5000 serves, but nothing revisits
        # nodes.json. A fleet master's own entry is usually http://localhost:5000, and
        # from this moment it is talking plain HTTP to a port that only speaks TLS —
        # every card for that node answers 502 with nothing explaining why. The backend
        # corrects self-referencing entries at startup; say so here, and point out any
        # other entry that will need attention.
        if [ -f config/nodes.json ]; then
            _HTTP_SELF=$(grep -oE '"toolkit_url"[[:space:]]*:[[:space:]]*"http://[^"]*"' config/nodes.json \
                         | grep -cE 'localhost|127\.0\.0\.1' || true)
            _HTTP_ANY=$(grep -cE '"toolkit_url"[[:space:]]*:[[:space:]]*"http://' config/nodes.json || true)
            if [ "${_HTTP_SELF:-0}" -gt 0 ]; then
                echo -e "  ${YELLOW}⚠ nodes.json has ${_HTTP_SELF} entry/entries pointing at this host over http://${NC}"
                echo -e "  ${DIM}    The backend switches those to https:// on start, but update the${NC}"
                echo -e "  ${DIM}    file to make it permanent.${NC}"
            fi
            if [ "${_HTTP_ANY:-0}" -gt "${_HTTP_SELF:-0}" ]; then
                echo -e "  ${DIM}  Other nodes still listed as http:// keep working — only enable${NC}"
                echo -e "  ${DIM}  TLS on them first, then change their toolkit_url.${NC}"
            fi
        fi
    fi
}

cd "$TOOLKIT_DIR"

# Read version
VERSION=$(cat VERSION 2>/dev/null || echo "unknown")
DASHBOARD_PORT=$(python3 -c "
import json, pathlib, os
cfg = pathlib.Path('config/setup.json')
if cfg.exists():
    d = json.loads(cfg.read_text())
    print(d.get('dashboard_port', 5000))
else:
    print(os.environ.get('DASHBOARD_PORT', 5000))
" 2>/dev/null || echo "5000")

# Box drawing helper
_box_line() {
    local text="$1" color="${2:-}"
    local box_inner=68
    local padded
    padded=$(printf "%-${box_inner}s" "   $text")
    if [ -n "$color" ]; then
        echo -e "${color}║${padded}║\033[0m"
    else
        echo "║${padded}║"
    fi
}
_box_top() { local b=""; for((i=0;i<68;i++)); do b+="═"; done; echo "╔${b}╗"; }
_box_bot() { local b=""; for((i=0;i<68;i++)); do b+="═"; done; echo "╚${b}╝"; }

_box_top
_box_line "Mysterium Node Monitoring Dashboard v${VERSION}"
_box_line "Setup"
_box_bot
echo

# Disclaimer is shown by start.sh (full version with I AGREE prompt).
# setup.sh does not duplicate it — .agreed is written by start.sh on first run.

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[96m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

# --tls-only: run just the TLS step (used by start.sh → Security & Upgrades)
if [ "${1:-}" = "--tls-only" ]; then
    cd "$TOOLKIT_DIR" || exit 1
    _REAL_USER="${SUDO_USER:-${USER:-$(id -un)}}"
    DASHBOARD_PORT=$(grep -oP '(?<=DASHBOARD_PORT=)\d+' "$TOOLKIT_DIR/.env" 2>/dev/null || echo "5000")
    _setup_tls
    _tls_rc=$?
    # v1.4.58: pass the result on — this always exited 0, so start.sh could not
    # tell a failed TLS step from a successful one.
    exit $_tls_rc
fi


# ── Who this install belongs to (S2, v1.4.87) ──────────────────────────────
# Decided once, here. Every file setup writes is handed to this user at the end,
# and the service runs as this user. Run with sudo, files used to stay owned by
# root and the service — running as the user — could not open its own database
# or TLS key and restarted in a loop.
_REAL_USER="${SUDO_USER:-$(id -un)}"
[ -z "$_REAL_USER" ] && _REAL_USER="$(id -un)"
_REAL_HOME=$(getent passwd "$_REAL_USER" 2>/dev/null | cut -d: -f6)
[ -z "$_REAL_HOME" ] && _REAL_HOME="$HOME"

# Run a command as root (S1, v1.4.87). The old helper called itself and ended
# in a segfault for every non-root run; a root run without sudo installed (a
# minimal container) could not use plain `sudo` at all.
_sudo() {
    if [ "$(id -u)" = "0" ]; then
        "$@"
    else
        sudo "$@"
    fi
}

# Run a command as the install's owner (v1.4.87). Setup is usually started with
# sudo; pip, npm and the build then ran as root and left root-owned caches in
# the owner's home (~/.npm), which broke every later update with EACCES.
_as_user() {
    if [ "$(id -u)" = "0" ] && [ "$_REAL_USER" != "root" ]; then
        runuser -u "$_REAL_USER" -- env HOME="$_REAL_HOME" "$@"
    else
        "$@"
    fi
}

# Hand back what an earlier run as root left in the owner's home.
_fix_user_caches() {
    [ "$(id -u)" = "0" ] && [ "$_REAL_USER" != "root" ] || return 0
    local _d
    for _d in "$_REAL_HOME/.npm" "$_REAL_HOME/.cache" "$_REAL_HOME/.config/mysterium-toolkit"; do
        [ -e "$_d" ] && [ -n "$(find "$_d" ! -user "$_REAL_USER" -print -quit 2>/dev/null)" ] \
            && chown -R "$_REAL_USER:" "$_d" 2>/dev/null
    done
    return 0
}

# SETUP_MODE: 1 = node on this machine, 2 = no node here (watches other nodes),
# 3 = node on this machine without the web dashboard (no usable Node.js). It is
# settled by the node check in step 0 and the Node.js check in step 4 — never
# asked as a question (R1, R6, v1.4.87).
SETUP_MODE=1

# ── Detect package manager once ──────────────────────────────
PKG_MGR=""
command -v apt-get >/dev/null 2>&1 && PKG_MGR="apt"
command -v dnf     >/dev/null 2>&1 && [ -z "$PKG_MGR" ] && PKG_MGR="dnf"
command -v yum     >/dev/null 2>&1 && [ -z "$PKG_MGR" ] && PKG_MGR="yum"
command -v pacman  >/dev/null 2>&1 && [ -z "$PKG_MGR" ] && PKG_MGR="pacman"
command -v apk     >/dev/null 2>&1 && [ -z "$PKG_MGR" ] && PKG_MGR="apk"

# ── Portable process kill — pgrep -af is GNU only ────────────
_pkill_toolkit() {
    # S14 (v1.4.87): only processes of THIS install (their command line or working
    # directory is in $TOOLKIT_DIR), and SIGTERM first. It used to SIGKILL every
    # vite and every backend/app.py on the machine — another install's too.
    local pattern="$1" pid cmd cwd pids=""
    for pid in $(pgrep -f "$pattern" 2>/dev/null); do
        [ "$pid" = "$$" ] && continue
        cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
        cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null)
        case "$cmd $cwd" in
            *"$TOOLKIT_DIR"*) pids="$pids $pid" ;;
        esac
    done
    [ -z "$pids" ] && return 0
    kill $pids 2>/dev/null || true
    sleep 2
    for pid in $pids; do
        kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null
    done
    return 0
}

# S10 (v1.4.87): a fresh machine's package lists are often empty or old; every
# install then failed with "no installation candidate".
_APT_UPDATED=false
_apt_update_once() {
    [ "$PKG_MGR" = "apt" ] && [ "$_APT_UPDATED" = false ] || return 0
    _APT_UPDATED=true
    echo -e "  ${DIM}Refreshing package lists (apt-get update)...${NC}"
    _sudo apt-get update -qq >/dev/null 2>&1 \
        || echo -e "  ${YELLOW}⚠ apt-get update failed — installs may use old package lists${NC}"
}

# ── Install helper — all major distros + Alpine ──────────────
pkg_install() {
    local tool="$1" apt_p="$2" dnf_p="$3" pac_p="${4:-$3}" apk_p="${5:-$2}"
    if command -v "$tool" >/dev/null 2>&1; then
        echo -e "  ${GREEN}✓ ${tool}${NC}"; return 0
    fi
    echo -e "  ${YELLOW}⚠ ${tool} not found — installing...${NC}"
    # The || true per line is correct: the command -v check below is what decides
    # whether this worked. What was missing is why it did not. "Could not install
    # X — some features may be limited" sends nobody anywhere; a held package, a
    # missing suite for this distribution and a full disk all looked identical.
    local _pkg_log
    _pkg_log=$(mktemp 2>/dev/null || echo /dev/null)
    _apt_update_once
    case "$PKG_MGR" in
        apt)    _sudo apt-get install -y -qq "$apt_p" >"$_pkg_log" 2>&1 || true ;;
        dnf)    _sudo dnf install -y -q   "$dnf_p"  >"$_pkg_log" 2>&1 || true ;;
        yum)    _sudo yum install -y -q   "$dnf_p"  >"$_pkg_log" 2>&1 || true ;;
        pacman) _sudo pacman -S --noconfirm "$pac_p" >"$_pkg_log" 2>&1 || true ;;
        apk)    apk add "$apk_p"                   >"$_pkg_log" 2>&1 || true ;;
        *)      echo -e "  ${YELLOW}⚠ No supported package manager — install ${tool} manually${NC}"; return 0 ;;
    esac
    if command -v "$tool" >/dev/null 2>&1; then
        echo -e "  ${GREEN}✓ ${tool} installed${NC}"
    else
        echo -e "  ${YELLOW}⚠ Could not install ${tool} — some features may be limited${NC}"
        if [ -s "$_pkg_log" ]; then
            echo -e "  ${DIM}    $(grep -iE '^E:|error|not found|unable|no candidate' "$_pkg_log" | tail -1 | cut -c1-100)${NC}"
        fi
    fi
    [ "$_pkg_log" != "/dev/null" ] && rm -f "$_pkg_log"
    return 0
}
# ============ PRE-FLIGHT: PYTHON VERSION CHECK ============
echo "Pre-flight checks..."
PYTHON_CMD=""

# 1. Check pyenv shims first — works even under sudo if SUDO_USER has pyenv installed.
#    This is needed on systems like Raspberry Pi Buster where system python3 is 3.7
#    but the user installed 3.9+ via pyenv.
_SUDO_HOME=""
if [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != "root" ]; then
    _SUDO_HOME=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)
fi
for _pyenv_candidate in \
    "${_SUDO_HOME}/.pyenv/shims/python3" \
    "${HOME}/.pyenv/shims/python3" \
    "/root/.pyenv/shims/python3"; do
    if [ -x "$_pyenv_candidate" ]; then
        PYTHON_CMD="$_pyenv_candidate"
        break
    fi
done

# 2. Fall back to system python3/python if no pyenv found
if [ -z "$PYTHON_CMD" ]; then
    if command -v python3 &> /dev/null; then
        PYTHON_CMD="python3"
    elif command -v python &> /dev/null; then
        PYTHON_CMD="python"
    fi
fi

if [ -z "$PYTHON_CMD" ]; then
    echo -e "${RED}✗ Python 3 not found. Install python3 (3.10+) first.${NC}"
    echo "  Debian/Ubuntu: sudo apt install python3 python3-pip python3-venv"
    echo "  Fedora/RHEL:   sudo dnf install python3 python3-pip"
    echo "  Arch:          sudo pacman -S python python-pip"
    echo "  Alpine:        apk add python3 py3-pip"
    echo "  pyenv:         curl https://pyenv.run | bash  (then: pyenv install 3.12)"
    exit 1
fi

PY_VER=$($PYTHON_CMD -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null)
PY_MAJOR=$($PYTHON_CMD -c 'import sys; print(sys.version_info.major)' 2>/dev/null || echo 0)
PY_MINOR=$($PYTHON_CMD -c 'import sys; print(sys.version_info.minor)' 2>/dev/null || echo 0)

if [ "$PY_MAJOR" -lt 3 ] || ([ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 10 ]); then
    echo -e "${RED}✗ Python $PY_VER found but 3.10+ required.${NC}"
    echo "  Upgrade: sudo apt install python3"
    echo "  Or use pyenv: curl https://pyenv.run | bash  (then: pyenv install 3.12 && pyenv global 3.12)"
    echo "  Then re-run: sudo env PATH="\$PATH" bash bin/setup.sh"
    exit 1
fi
echo -e "${GREEN}✓ Python $PY_VER${NC}"

# Check pip
if ! $PYTHON_CMD -m pip --version &> /dev/null; then
    echo -e "${YELLOW}⚠ pip not found. Installing...${NC}"
    if command -v apt &> /dev/null; then
        _sudo apt install -y python3-pip python3-venv 2>/dev/null || true
    elif command -v dnf &> /dev/null; then
        _sudo dnf install -y python3-pip 2>/dev/null || true
    elif command -v pacman &> /dev/null; then
        _sudo pacman -S --noconfirm python-pip 2>/dev/null || true
    elif command -v apk &> /dev/null; then
        apk add py3-pip 2>/dev/null || true
    fi
fi

# Check optional tools
echo -n "  Optional tools: "
OPTIONALS=""
command -v vnstat &> /dev/null && OPTIONALS+="vnstat " || true
command -v ethtool &> /dev/null && OPTIONALS+="ethtool " || true
command -v ufw &> /dev/null && OPTIONALS+="ufw " || true
command -v docker &> /dev/null && OPTIONALS+="docker " || true
command -v node &> /dev/null && OPTIONALS+="node " || true
command -v npm &> /dev/null && OPTIONALS+="npm " || true
echo -e "${CYAN}${OPTIONALS:-none}${NC}"

# Check node/npm for webdash
if ! command -v node &> /dev/null || ! command -v npm &> /dev/null; then
    echo -e "${YELLOW}⚠ Node.js/npm not found — web dashboard won't work (CLI still works).${NC}"
    echo "  Install: https://nodejs.org/ or: sudo apt install nodejs npm"
fi
echo

# ============ STEP 0: THE NODE ON THIS MACHINE ============
# v1.4.87: one check, before anything is installed (R1, N2, N17, N18, N20).
# Running node → carry on. Installed but stopped → say so, offer to start it.
# No node → install one, or set this toolkit up to watch other nodes only.
echo "Step 0: Mysterium node on this machine..."
_node_state() {
    "$PYTHON_CMD" "$TOOLKIT_DIR/scripts/node_installer.py" --detect 2>/dev/null | head -1
}
_show_nodeui_address() {
    local _ip
    _ip=$(ip -4 -o route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
    echo -e "  ${CYAN}NodeUI:${NC} http://${_ip:-<this machine>}:4449"
    echo -e "  ${DIM}  On a VPS, use an SSH tunnel from your own computer instead:${NC}"
    echo -e "  ${DIM}    ssh -L 4449:127.0.0.1:4449 ${_REAL_USER}@<server address>${NC}"
    echo -e "  ${DIM}  then open http://localhost:4449 there.${NC}"
}

_PREV_LOCAL_NODE=$("$PYTHON_CMD" -c 'import json,sys
try:
    d = json.load(open("config/setup.json"))
except Exception:
    sys.exit(0)
print("no" if d.get("local_node") is False else "yes")' 2>/dev/null)

if [ "$_PREV_LOCAL_NODE" = "no" ]; then
    SETUP_MODE=2
    echo -e "  ${CYAN}This toolkit has no node of its own — it watches other nodes (kept from the previous setup).${NC}"
else
    _NS=$(_node_state)
    case "${_NS%%	*}" in
        running)
            echo -e "  ${GREEN}✓ Node is running${NC} ${DIM}(${_NS#*	})${NC}"
            ;;
        stopped)
            echo -e "  ${YELLOW}⚠ A node is installed here but not running: ${_NS#*	}${NC}"
            "$PYTHON_CMD" "$TOOLKIT_DIR/scripts/node_installer.py" --install
            if [ "$(_node_state | cut -f1)" != "running" ]; then
                echo -e "  ${RED}✗ The node is still not running. Fix that first, then run setup again.${NC}"
                exit 1
            fi
            ;;
        *)
            echo
            echo -e "  ${YELLOW}No Mysterium node found on this machine.${NC}"
            echo
            echo -e "  ${CYAN}1)${NC} Install a node here now ${DIM}(recommended)${NC}"
            echo -e "  ${CYAN}2)${NC} No node here — use this toolkit only to watch other nodes (fleet)"
            echo -e "  ${CYAN}3)${NC} Stop"
            echo
            read -r -p "  Select (1-3): " _node_choice </dev/tty || _node_choice=3
            case "$_node_choice" in
                1)
                    if ! "$PYTHON_CMD" "$TOOLKIT_DIR/scripts/node_installer.py" --install; then
                        echo -e "  ${RED}✗ The node installation did not finish — nothing else was changed.${NC}"
                        echo -e "  ${DIM}  Run setup again when you are ready.${NC}"
                        exit 1
                    fi
                    if [ "$(_node_state | cut -f1)" != "running" ]; then
                        echo -e "  ${RED}✗ The installer finished, but no node is running.${NC}"
                        echo -e "  ${DIM}  Check: sudo journalctl -u mysterium-node -n 30 --no-pager${NC}"
                        exit 1
                    fi
                    echo
                    echo -e "  ${BOLD}Finish the node's onboarding now, in NodeUI:${NC}"
                    _show_nodeui_address
                    echo -e "  ${DIM}  Accept the terms, choose your node password, claim the node on${NC}"
                    echo -e "  ${DIM}  mystnodes.com with your MMN API key and set your payout wallet.${NC}"
                    echo -e "  ${DIM}  Setup asks for that node password later and checks the registration.${NC}"
                    echo
                    read -r -p "  Press Enter when the onboarding is done... " _onb </dev/tty || true
                    ;;
                2)
                    SETUP_MODE=2
                    echo -e "  ${CYAN}No node here — the dashboard will open in the fleet view, where you add your nodes.${NC}"
                    ;;
                *)
                    echo -e "  ${DIM}Stopped. Nothing was changed.${NC}"
                    exit 0
                    ;;
            esac
            ;;
    esac
fi
echo

# ============ STEP 0.5: STOP RUNNING SERVICE IF ACTIVE ============
# Stopped for the install, started again in step 13. v1.4.87: no longer
# disabled — step 12 enables the service on every install, so there is no
# "switch autostart back on" to forget (it was forgotten before v1.4.59).
_TOOLKIT_SVC="mysterium-toolkit"
# "activating" counts too: a unit stuck in a restart loop is not "active", and
# was left looping underneath the install.
_TOOLKIT_SVC_STATE=$(systemctl is-active "$_TOOLKIT_SVC" 2>/dev/null)
if [ "$_TOOLKIT_SVC_STATE" = "active" ] || [ "$_TOOLKIT_SVC_STATE" = "activating" ]; then
    echo -e "${YELLOW}⚠ Toolkit service is running — stopping it for the install (started again at the end)...${NC}"
    _sudo systemctl stop "$_TOOLKIT_SVC" 2>/dev/null || true
    echo
fi

# ============ STEP 1: KILL OLD PROCESSES ============
echo "Step 1: Checking for old processes..."
_pkill_toolkit "python.*backend/app.py"
_pkill_toolkit "vite"
_pkill_toolkit "npm.*start"
sleep 1
echo -e "${GREEN}✓ Old processes cleaned${NC}"
echo

# ============ STEP 2: SCAN FOR PREVIOUS INSTALLATIONS ============
echo "Step 2: Scanning for previous toolkit installations..."
echo
if [ -f "$TOOLKIT_DIR/scripts/env_scanner.py" ]; then
    # Use system python (not venv) since venv may not exist yet
    SCAN_PYTHON=""
    if command -v python3 &> /dev/null; then
        SCAN_PYTHON="python3"
    elif command -v python &> /dev/null; then
        SCAN_PYTHON="python"
    fi

    if [ -n "$SCAN_PYTHON" ]; then
        $SCAN_PYTHON "$TOOLKIT_DIR/scripts/env_scanner.py" --auto || true
        echo
    else
        echo -e "${YELLOW}⚠ Python not available yet — skipping environment scan${NC}"
        echo
    fi
else
    echo -e "${YELLOW}⚠ Scanner script not found — skipping${NC}"
    echo
fi

# ============ STEP 2.5: DATA MIGRATION ============
# Auto-detect previous install and offer to copy tracked data.
echo "Step 2.5: Checking for tracked data from previous installs..."

# Safety: remove any empty DB placeholder that may have shipped in the release zip.
# An empty earnings_history.db blocks migration because migrate_data.py sees the file
# exists and skips the copy — even though it contains no data.
_MIGRATE_PYTHON=""
if command -v python3 &> /dev/null; then _MIGRATE_PYTHON="python3"
elif command -v python &> /dev/null; then _MIGRATE_PYTHON="python"; fi
if [ -n "$_MIGRATE_PYTHON" ]; then
    for _db_file in "backend/databases/earnings_history.db" "backend/databases/sessions_history.db" "backend/databases/traffic_history.db"; do
        _db_path="$TOOLKIT_DIR/$_db_file"
        if [ -f "$_db_path" ]; then
            _row_count=$($_MIGRATE_PYTHON -c "import sqlite3,sys
try:
    c=sqlite3.connect('$_db_path',timeout=5)
    t=[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    print(sum(c.execute(f'SELECT COUNT(*) FROM {x}').fetchone()[0] for x in t) if t else 0)
    c.close()
except Exception:
    print(-1)" 2>/dev/null || echo "-1")
            if [ "$_row_count" = "0" ]; then
                rm -f "$_db_path"
                echo -e "  ${DIM}Removed empty DB placeholder: $_db_file${NC}"
            fi
        fi
    done
fi

MIGRATE_SCRIPT="$TOOLKIT_DIR/scripts/migrate_data.py"
MIGRATE_PYTHON=""
if command -v python3 &> /dev/null; then MIGRATE_PYTHON="python3"
elif command -v python &> /dev/null; then MIGRATE_PYTHON="python"; fi

if [ -f "$MIGRATE_SCRIPT" ] && [ -n "$MIGRATE_PYTHON" ]; then
    # Run auto-scan and capture whether a previous install was found
    PREV_INSTALL=$($MIGRATE_PYTHON "$MIGRATE_SCRIPT" --scan-only --dest "$TOOLKIT_DIR" 2>/dev/null)

    if [ -n "$PREV_INSTALL" ]; then
        echo
        echo -e "  ${CYAN}Previous install found: ${PREV_INSTALL}${NC}"
        echo -e "  ${DIM}(earnings history, uptime log, node config)${NC}"
        echo
        read -p "  Copy tracked data from previous install? [Y/n]: " migrate_choice
        case "$migrate_choice" in
            [nN]|[nN][oO])
                echo -e "  ${DIM}Skipped.${NC}"
                ;;
            *)
                # v1.4.49: the success line used to print whatever the script returned.
                if $MIGRATE_PYTHON "$MIGRATE_SCRIPT" --auto --dest "$TOOLKIT_DIR"; then
                    echo -e "  ${GREEN}✓ Data copied.${NC}"
                else
                    echo -e "  ${YELLOW}⚠ Copying data from the old installation failed — see the output above.${NC}"
                    echo -e "  ${YELLOW}  Do not remove the old installation until this is resolved.${NC}"
                    _MIGRATE_FAILED=1
                fi
                ;;
        esac
    else
        # No previous install found — but check if data already exists in this install
        DB_FILE="$TOOLKIT_DIR/backend/databases/earnings_history.db"
        JSON_FILE="$TOOLKIT_DIR/config/earnings_history.json"
        if [ -f "$DB_FILE" ] || [ -f "$JSON_FILE" ]; then
            SNAP_COUNT=$($MIGRATE_PYTHON "$MIGRATE_SCRIPT" --count-snapshots --dest "$TOOLKIT_DIR" 2>/dev/null || echo "0")
            echo -e "  ${GREEN}✓ Data already present in this install ($SNAP_COUNT snapshots — earnings history intact)${NC}"
        else
            echo -e "${DIM}  No previous install found — starting fresh.${NC}"
        fi
    fi

    # Offer to remove old toolkit installations to reclaim disk space
    OLD_INSTALLS=$($MIGRATE_PYTHON "$MIGRATE_SCRIPT" --list-old --dest "$TOOLKIT_DIR" 2>/dev/null)
    # v1.4.49: never offer to delete the old installation after its data failed to copy.
    if [ -n "$OLD_INSTALLS" ] && [ "${_MIGRATE_FAILED:-0}" -eq 1 ]; then
        echo -e "  ${YELLOW}Old toolkit installations kept — the data copy above did not complete.${NC}"
    elif [ -n "$OLD_INSTALLS" ]; then
        echo
        echo -e "  ${YELLOW}Old toolkit installations found:${NC}"
        echo "$OLD_INSTALLS" | while IFS= read -r line; do
            echo -e "    ${DIM}$line${NC}"
        done
        echo
        read -p "  Remove old installations to reclaim disk space? [y/N]: " cleanup_choice
        case "$cleanup_choice" in
            [yY]|[yY][eE][sS])
                if $MIGRATE_PYTHON "$MIGRATE_SCRIPT" --remove-old --dest "$TOOLKIT_DIR"; then
                    echo -e "  ${GREEN}✓ Old installations removed.${NC}"
                else
                    echo -e "  ${YELLOW}⚠ Removing the old installations did not complete — see the output above.${NC}"
                fi
                ;;
            *)
                echo -e "  ${DIM}Skipped — old installs kept.${NC}"
                ;;
        esac
    fi
else
    echo -e "${YELLOW}⚠ Migration script not found — skipping${NC}"
fi
echo

# ============ STEP 3: CHECK EXISTING SETUP ============
# v1.4.87 (S5, S16): "Update" now runs every step below with the configuration
# kept. It used to rebuild only Python and the frontend, skip the unit, the
# helper and sudoers, call a firewall function that was not defined yet, and
# leave the service stopped. "Fresh install (delete everything)" deleted the
# configuration only — the label now says so.
_KEEP_CONFIG=false
if [ -d "venv" ] && [ -f ".env" ]; then
    echo "Step 3: Existing setup detected in this directory."
    echo "  1. Update this install — keep the configuration (recommended)"
    echo "  2. Start over — delete the configuration (config/setup.json, .env),"
    echo "     the virtual environment and the frontend build. Tracked data"
    echo "     (backend/databases) and the fleet list are kept."
    echo "  3. Exit"
    echo
    read -r -p "Select (1-3) [1]: " choice </dev/tty || choice=3
    case "${choice:-1}" in
        1)
            _KEEP_CONFIG=true
            echo -e "  ${GREEN}✓ Configuration kept — running every step with it${NC}"
            ;;
        2)
            read -r -p "  Delete the configuration and start over? [y/N]: " _sure </dev/tty || _sure=n
            if [[ "$_sure" =~ ^[Yy]$ ]]; then
                rm -rf venv node_modules dist/ .env config/setup.json 2>/dev/null || true
                echo -e "  ${GREEN}✓ Removed — continuing with a fresh setup${NC}"
            else
                echo -e "  ${DIM}Nothing deleted. Exiting.${NC}"
                exit 0
            fi
            ;;
        *)
            exit 0
            ;;
    esac
fi

echo

# ============ STEP 4: CHECK REQUIREMENTS ============
echo "Step 4: Checking requirements..."

# System dependencies needed by health tools and monitoring
echo "  Checking system tools..."

# pkg_install is defined above (supports apt/dnf/yum/pacman/apk)
pkg_install "vnstat" "vnstat" "vnstat" "vnstat" "vnstat"

# Install udev rule so myst* tunnel interfaces are automatically registered
# with vnstat the moment Mysterium creates them — even before the toolkit runs.
UDEV_RULE='/etc/udev/rules.d/99-myst-vnstat.rules'
UDEV_CONTENT='ACTION=="add", SUBSYSTEM=="net", KERNEL=="myst*", RUN+="/usr/bin/vnstat --add -i %k"'
if [ -f "$UDEV_RULE" ] && grep -qF "$UDEV_CONTENT" "$UDEV_RULE" 2>/dev/null; then
    echo -e "  ${GREEN}✓ udev rule for myst* vnstat tracking (already installed)${NC}"
else
    if echo "$UDEV_CONTENT" | _sudo tee "$UDEV_RULE" > /dev/null 2>&1; then
        _sudo udevadm control --reload-rules 2>/dev/null || true
        echo -e "  ${GREEN}✓ udev rule installed: myst* interfaces auto-registered with vnstat${NC}"
    else
        echo -e "  ${YELLOW}⚠ Could not install udev rule — myst* vnstat tracking via toolkit fallback only${NC}"
    fi
fi

pkg_install "ethtool" "ethtool" "ethtool" "ethtool" "ethtool"
pkg_install "curl" "curl" "curl" "curl" "curl"
pkg_install "ping" "iputils-ping" "iputils" "iputils" "iputils"
# lm-sensors: skip on ARM — sysfs thermal fallback handles temperature there
_ARCH=$(uname -m)
case "$_ARCH" in
    arm*|aarch64)
        echo -e "  ${DIM}Skipping lm-sensors on ARM (sysfs thermal used instead)${NC}" ;;
    *)
        pkg_install "sensors" "lm-sensors" "lm_sensors" "lm_sensors" "lm_sensors" ;;
esac
pkg_install "sqlite3" "sqlite3" "sqlite" "sqlite" "sqlite"
# cpupower: the diagnostics tell an operator to run `cpupower frequency-set -g
# performance` when the CPU is scaling below its maximum, and on a Pi that is a
# real finding — one was throttled to 40% of its clock. Without the package the
# advice fails at the first command, which teaches people to ignore the whole
# report. Binary is `cpupower`; Debian ships it in linux-cpupower, and on a Pi
# that pulls in kernel headers, so it is installed here rather than left to the
# moment someone is already troubleshooting.
# Skipped in a container: the governor belongs to the host. Detected inline
# because IS_CONTAINER is not set until the kernel-tuning step further down, and
# reading it here would test an empty variable that always passes.
if ! systemd-detect-virt --container --quiet 2>/dev/null \
   && ! grep -qE "docker|lxc|kubepods|containerd" /proc/1/cgroup 2>/dev/null; then
    pkg_install "cpupower" "linux-cpupower" "kernel-tools" "kernel-tools" "cpupower"
else
    echo -e "  ${DIM}Skipping cpupower — CPU governor belongs to the host${NC}"
fi
# v1.4.5: the node maps ports over UPnP by default (nat-port-mapping is on, traversal
# is manual,upnp,holepunching). Without miniupnpc the toolkit could not see the router's
# mapping table at all, so a failed mapping showed up only as quality 0.00 with no
# stated cause. Since v1.4.6 the Router Port Mapping health check reads it through
# `upnpc`. Binary is `upnpc`; on Debian/Ubuntu it ships in miniupnpc.
pkg_install "upnpc" "miniupnpc" "miniupnpc" "miniupnpc" "miniupnpc"
# Buster/EOL fallback: if sqlite3 still not installed, download from snapshot.debian.org
if ! command -v sqlite3 &> /dev/null; then
    echo -e "  ${YELLOW}Trying snapshot.debian.org fallback for sqlite3...${NC}"
    _SQLITE_URL=""
    case "$_ARCH" in
        armv7l|armhf) _SQLITE_URL="https://snapshot.debian.org/file/bb2d0925c417a377769dee3aca8f6987ce6a1045/sqlite3_3.27.2-3%2Bdeb10u2_armhf.deb" ;;
        aarch64|arm64) _SQLITE_URL="https://snapshot.debian.org/file/bb2d0925c417a377769dee3aca8f6987ce6a1045/sqlite3_3.27.2-3%2Bdeb10u2_arm64.deb" ;;
        x86_64|amd64)  _SQLITE_URL="https://snapshot.debian.org/file/bb2d0925c417a377769dee3aca8f6987ce6a1045/sqlite3_3.27.2-3%2Bdeb10u2_amd64.deb" ;;
    esac
    if [ -n "$_SQLITE_URL" ]; then
        _SQLITE_DEB="$TOOLKIT_DIR/logs/sqlite3.deb"
        mkdir -p "$TOOLKIT_DIR/logs"
        curl -fsSL "$_SQLITE_URL" -o "$_SQLITE_DEB" 2>/dev/null &&             _sudo dpkg -i --force-depends "$_SQLITE_DEB" >/dev/null 2>&1 &&             rm -f "$_SQLITE_DEB" &&             echo -e "  ${GREEN}✓ sqlite3 installed from snapshot${NC}" ||             echo -e "  ${YELLOW}⚠ Could not install sqlite3 — some features may be limited${NC}"
    fi
fi

# irqbalance is a service, check differently
if command -v irqbalance &> /dev/null || systemctl is-active irqbalance &> /dev/null 2>&1; then
    echo -e "  ${GREEN}✓ irqbalance${NC}"
else
    echo -e "  ${YELLOW}⚠ irqbalance not found — installing...${NC}"
    case "$PKG_MGR" in
        apt)    _sudo apt-get install -y -qq irqbalance >/dev/null 2>&1 || true ;;
        dnf|yum) _sudo dnf install -y irqbalance >/dev/null 2>&1 || true ;;
        pacman) _sudo pacman -S --noconfirm irqbalance >/dev/null 2>&1 || true ;;
        apk)    apk add irqbalance >/dev/null 2>&1 || true ;;
    esac
    command -v irqbalance >/dev/null 2>&1 && echo -e "  ${GREEN}✓ irqbalance installed${NC}" || echo -e "  ${YELLOW}⚠ irqbalance install failed (non-fatal)${NC}"
fi

# conntrack
if command -v conntrack &> /dev/null; then
    echo -e "  ${GREEN}✓ conntrack${NC}"
else
    echo -e "  ${YELLOW}⚠ conntrack not found — installing...${NC}"
    case "$PKG_MGR" in
        apt)    _sudo apt-get install -y -qq conntrack >/dev/null 2>&1 || true ;;
        dnf|yum) _sudo dnf install -y conntrack-tools >/dev/null 2>&1 || true ;;
        pacman) _sudo pacman -S --noconfirm conntrack-tools >/dev/null 2>&1 || true ;;
        apk)    apk add conntrack-tools >/dev/null 2>&1 || true ;;
    esac
    command -v conntrack >/dev/null 2>&1 && echo -e "  ${GREEN}✓ conntrack installed${NC}" || echo -e "  ${YELLOW}⚠ conntrack install failed (non-fatal)${NC}"
fi

echo ""

# Python
if ! command -v python3 &> /dev/null; then
    echo -e "${RED}✗ Python 3 required${NC}"
    exit 1
fi
PYTHON_VERSION=$(python3 --version 2>&1 | awk '{print $2}')
echo -e "${GREEN}✓ Python: $PYTHON_VERSION${NC}"

# ── Node.js install / upgrade ─────────────────────────────────────────────
_install_nodejs_binary() {
    # Downloads a Node.js LTS binary from nodejs.org when the distribution has no
    # usable one (v1.4.92: Node.js 24, or 22 on 32-bit ARM, which has no 24 build).
    # The archive is checked against the SHA256 published by nodejs.org first.
    local _arch_node="" _ver="24.24.0"
    case "$_ARCH" in
        x86_64|amd64)  _arch_node="x64" ;;
        aarch64|arm64) _arch_node="arm64" ;;
        armv7l|armhf)  _arch_node="armv7l"; _ver="22.24.0" ;;
        armv6l)        echo -e "  ${YELLOW}⚠ ARMv6 — no Node.js build for Pi Zero/Pi 1. Skipping.${NC}"; return 1 ;;
        *)             _arch_node="x64" ;;
    esac
    local _file="node-v${_ver}-linux-${_arch_node}.tar.xz"
    local _base="https://nodejs.org/dist/v${_ver}"
    local _node_tar="$TOOLKIT_DIR/logs/$_file"
    echo -e "  ${YELLOW}Downloading Node.js ${_ver} LTS (${_arch_node}) from nodejs.org...${NC}"
    mkdir -p "$TOOLKIT_DIR/logs"
    local _sum
    _sum=$(curl -fsSL "$_base/SHASUMS256.txt" 2>/dev/null | awk -v f="$_file" '$2 == f {print $1}')
    if [ -z "$_sum" ] || ! curl -fsSL "$_base/$_file" -o "$_node_tar"; then
        echo -e "  ${RED}✗ Failed to download Node.js ${_ver}${NC}"
        rm -f "$_node_tar"
        return 1
    fi
    if ! echo "$_sum  $_node_tar" | sha256sum -c --status 2>/dev/null; then
        echo -e "  ${RED}✗ Node.js ${_ver}: checksum does not match nodejs.org — not installed${NC}"
        rm -f "$_node_tar"
        return 1
    fi
    _sudo tar -xJf "$_node_tar" -C /usr/local --strip-components=1 --no-same-owner
    rm -f "$_node_tar"
    # Fix npm symlink if needed
    if ! npm --version >/dev/null 2>&1; then
        _sudo ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm 2>/dev/null || true
    fi
    hash -r 2>/dev/null || true
    echo -e "  ${GREEN}✓ Node.js ${_ver} installed from nodejs.org${NC}"
    return 0
}

_fix_npm_if_broken() {
    # Detect and fix broken npm (TypeError: Class extends value)
    if npm --version 2>&1 | grep -q "TypeError\|Error"; then
        echo -e "  ${YELLOW}npm appears broken — reinstalling...${NC}"
        local _npm_tar="$TOOLKIT_DIR/logs/npm.tgz"
        mkdir -p "$TOOLKIT_DIR/logs"
        if curl -fsSL https://registry.npmjs.org/npm/-/npm-8.19.4.tgz -o "$_npm_tar"; then
            _sudo rm -rf /usr/local/lib/node_modules/npm
            _sudo tar -xzf "$_npm_tar" -C /usr/local/lib/node_modules
            _sudo mv /usr/local/lib/node_modules/package /usr/local/lib/node_modules/npm 2>/dev/null || true
            _sudo ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
            rm -f "$_npm_tar"
            echo -e "  ${GREEN}✓ npm reinstalled${NC}"
        fi
    fi
}

# v1.4.87: Node.js and npm are checked separately (T8) — a machine with Node.js
# but without npm stopped at the frontend build, after everything else had been
# installed. A machine where no usable Node.js can be had (ARMv6, a Pi Zero)
# continues without the web dashboard instead of failing (S7); everything else,
# the firewall and the node checks included, still runs (S8).
_node_major() { node --version 2>/dev/null | sed -n 's/^v\([0-9][0-9]*\).*/\1/p'; }
# v1.4.92: what the dashboard's build tool (Vite) needs: 20.19+ or 22.12+.
_node_ok() {
    local v maj min
    v=$(node --version 2>/dev/null | sed -n 's/^v\([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1 \2/p')
    read -r maj min <<< "$v"
    [ -n "$maj" ] || return 1
    [ "$maj" -ge 23 ] || { [ "$maj" -eq 22 ] && [ "$min" -ge 12 ]; } || { [ "$maj" -eq 20 ] && [ "$min" -ge 19 ]; }
}

if ! command -v node &> /dev/null; then
    echo -e "${YELLOW}Installing Node.js...${NC}"
    _apt_update_once
    case "$PKG_MGR" in
        apt)     _sudo apt-get install -y -qq nodejs npm >/dev/null 2>&1 || true ;;
        dnf|yum) _sudo dnf install -y nodejs npm >/dev/null 2>&1 || true ;;
        pacman)  _sudo pacman -S --noconfirm nodejs npm >/dev/null 2>&1 || true ;;
        apk)     _sudo apk add nodejs npm >/dev/null 2>&1 || true ;;
    esac
fi
if command -v node &> /dev/null && ! _node_ok && [ "$_ARCH" != "armv6l" ]; then
    echo -e "${YELLOW}⚠ Node.js $(node --version 2>/dev/null) is too old — the dashboard build needs 20.19+ or 22.12+.${NC}"
    _install_nodejs_binary || true
elif ! command -v node &> /dev/null && [ "$_ARCH" != "armv6l" ]; then
    _install_nodejs_binary || true
fi
if _node_ok && ! command -v npm &> /dev/null; then
    echo -e "${YELLOW}Node.js is here but npm is not — installing npm...${NC}"
    _apt_update_once
    case "$PKG_MGR" in
        apt)     _sudo apt-get install -y -qq npm >/dev/null 2>&1 || true ;;
        dnf|yum) _sudo dnf install -y npm >/dev/null 2>&1 || true ;;
        pacman)  _sudo pacman -S --noconfirm npm >/dev/null 2>&1 || true ;;
        apk)     _sudo apk add npm >/dev/null 2>&1 || true ;;
    esac
fi
_fix_npm_if_broken

if _node_ok && command -v npm &> /dev/null; then
    NODE_VERSION=$(node --version 2>&1)
    echo -e "${GREEN}✓ Node.js: $NODE_VERSION, npm $(npm --version 2>/dev/null)${NC}"
elif [ "$SETUP_MODE" = "2" ]; then
    echo -e "${RED}✗ No usable Node.js (20.19+ or 22.12+) with npm on this machine.${NC}"
    echo -e "  ${DIM}A toolkit that only watches other nodes needs the web dashboard,${NC}"
    echo -e "  ${DIM}which is built with Node.js. Install Node.js 22 or newer and npm, then run setup again.${NC}"
    exit 1
else
    SETUP_MODE=3
    echo -e "${YELLOW}⚠ No usable Node.js (20.19+ or 22.12+) with npm here — continuing without the web dashboard.${NC}"
    echo -e "  ${DIM}The toolkit still collects everything, serves the terminal dashboard (./start.sh)${NC}"
    echo -e "  ${DIM}and can be added to a fleet master, which shows it in its own web dashboard.${NC}"
fi
echo

# ============ STEP 5: CREATE VENV ============
# From here on the install is built as its owner (S2, v1.4.87).
if [ "$(id -u)" = "0" ] && [ "$_REAL_USER" != "root" ]; then
    chown -R "$_REAL_USER:" "$TOOLKIT_DIR" 2>/dev/null || true
    _fix_user_caches
fi
echo "Step 5: Creating virtual environment..."
# S11 (v1.4.87): the Python found in the pre-flight check (it can be a pyenv
# one), not whatever python3 is first on PATH — and checked, not assumed.
if [ -x "$TOOLKIT_DIR/venv/bin/python" ] && "$TOOLKIT_DIR/venv/bin/python" -c 'import sys' 2>/dev/null; then
    echo -e "${GREEN}✓ Venv present${NC}"
elif _as_user "$PYTHON_CMD" -m venv "$TOOLKIT_DIR/venv" && [ -x "$TOOLKIT_DIR/venv/bin/python" ]; then
    echo -e "${GREEN}✓ Venv created ($("$TOOLKIT_DIR/venv/bin/python" --version 2>&1))${NC}"
else
    echo -e "${RED}✗ Could not create the virtual environment${NC}"
    echo -e "  ${DIM}Debian/Ubuntu: sudo apt install python3-venv — then run setup again${NC}"
    exit 1
fi
echo

# ============ STEP 6: INSTALL PYTHON PACKAGES ============
echo "Step 6: Installing Python packages..."
# v1.4.39: pip runs as "venv/bin/python -m pip". venv/bin/pip carries the
# absolute path of the directory the venv was created in, so after the install
# was moved it existed, passed a -f test, and failed on every call — reported
# below as a network problem.
VENV_PYTHON="$TOOLKIT_DIR/venv/bin/python"
if ! "$VENV_PYTHON" -m pip --version > /dev/null 2>&1; then
    echo -e "  ${YELLOW}⚠ venv has no usable pip — recreating venv${NC}"
    rm -rf "$TOOLKIT_DIR/venv"
    _as_user "$PYTHON_CMD" -m venv "$TOOLKIT_DIR/venv"
fi
_as_user "$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel > /dev/null 2>&1 || true
if _as_user "$VENV_PYTHON" -m pip install -r requirements.txt; then
    echo -e "${GREEN}✓ Python packages installed${NC}"
else
    echo -e "${RED}✗ pip install failed — the reason is in the output above${NC}"
    exit 1
fi
echo

# ============ STEP 7: INSTALL FRONTEND ============
echo "Step 7: Building frontend for production..."
mkdir -p logs config
# Fix ownership so the real user (not root) can write to logs/
# This prevents the systemd autostart service from failing with Permission denied
_SETUP_REAL_USER="${SUDO_USER:-${USER:-$(id -un)}}"
if [ "$_SETUP_REAL_USER" != "root" ]; then
    chown -R "$_SETUP_REAL_USER:" logs/ 2>/dev/null || true
fi

# No usable Node.js (step 4): no web dashboard to build.
if [ "$SETUP_MODE" = "3" ]; then
    echo -e "  ${DIM}Skipped — no usable Node.js on this machine (see step 4).${NC}"
    echo -e "  ${DIM}A fleet master can still read this toolkit and show it in its dashboard.${NC}"
    echo
else

# Copy build config files from .build/ to root (needed by npm/vite)
if [ -d ".build" ]; then
    cp .build/package.json .build/package-lock.json .build/vite.config.js .build/postcss.config.js .build/tailwind.config.js . 2>/dev/null || true
    # Use the correct index.html that points to frontend/main.jsx
    cat > index.html << 'HTMLEOF'
<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/>
<title>Mysterium Dashboard</title></head>
<body><div id="root"></div><script type="module" src="/frontend/main.jsx"></script></body>
</html>
HTMLEOF
fi

# Install packages needed for the build
echo -e "  Installing npm packages..."
_NPM_LOG="$TOOLKIT_DIR/logs/npm_install.log"
mkdir -p "$TOOLKIT_DIR/logs"
[ "$(id -u)" = "0" ] && [ "$_REAL_USER" != "root" ] \
    && chown "$_REAL_USER:" package.json package-lock.json vite.config.js postcss.config.js tailwind.config.js index.html "$TOOLKIT_DIR/logs" 2>/dev/null
# v1.4.92: npm ci installs exactly the versions in package-lock.json.
if ! _as_user npm ci --no-audit --no-fund > "$_NPM_LOG" 2>&1; then
    echo -e "  ${RED}✗ npm install failed. Build log:${NC}"
    tail -20 "$_NPM_LOG"
    exit 1
fi
rm -f "$_NPM_LOG"
echo -e "  ${GREEN}✓ npm packages installed${NC}"

# Remove any stale dist/ only — node_modules must stay for the build
rm -rf dist/ 2>/dev/null || true

echo -e "  Building React app..."
BUILD_LOG=$(_as_user npm run build 2>&1)
BUILD_EXIT=$?

# Primary check: did vite produce dist/index.html?
# vite can exit non-zero on warnings but still produce a valid build.
# We treat a present dist/index.html as success regardless of exit code,
# but show warnings if exit code was non-zero.
if [ -f "dist/index.html" ]; then
    if [ $BUILD_EXIT -ne 0 ]; then
        echo -e "  ${YELLOW}⚠ Build completed with warnings (exit $BUILD_EXIT) — dist/ looks valid, continuing.${NC}"
        echo "$BUILD_LOG" | grep -iE "error|warn" | head -10 || true
    else
        echo -e "  ${GREEN}✓ Frontend built → dist/${NC}"
    fi
else
    echo -e "  ${RED}✗ Frontend build failed — dist/index.html not produced. Full build log:${NC}"
    echo "$BUILD_LOG"
    echo
    echo -e "  ${RED}Setup cannot continue without a working frontend build.${NC}"
    echo -e "  ${YELLOW}Common causes:${NC}"
    echo -e "  ${DIM}  • Node.js version too old (need 20.19+ or 22.12+): node --version${NC}"
    echo -e "  ${DIM}  • Missing system dependency: check errors above${NC}"
    echo -e "  ${DIM}  • Syntax error in Dashboard.jsx: check the build output${NC}"
    echo
    rm -rf node_modules
    rm -f vite.config.js postcss.config.js tailwind.config.js
    rm -f package.json package-lock.json index.html
    exit 1
fi

# Clean up build tools (node_modules etc. not needed at runtime)
echo -e "  Cleaning up build tools (node_modules, vite config)..."
rm -rf node_modules
rm -f vite.config.js postcss.config.js tailwind.config.js
rm -f package.json package-lock.json package-lock.json.bak
rm -f index.html
echo -e "  ${GREEN}✓ Build tools removed — dist/ is all Flask needs${NC}"
echo -e "  ${DIM}  Freed: ~88MB node_modules${NC}"
echo -e "  ${GREEN}✓ Frontend ready${NC}"
echo
fi  # end modus 1/2 frontend build block

# ============ STEP 7.5: DETECT EXISTING CONFIGURATION ============
_SKIP_WIZARD=false
if [ -f "$TOOLKIT_DIR/config/setup.json" ]; then
    _CFG_VALID=$("$TOOLKIT_DIR/venv/bin/python" - << 'PYEOF'
import json, pathlib, sys
cfg = pathlib.Path('config/setup.json')
try:
    d = json.loads(cfg.read_text())
    ok = bool(d.get('node_host') and (d.get('dashboard_api_key') or d.get('dashboard_username') or d.get('dashboard_password')))
    print('yes' if ok else 'no')
except Exception:
    print('no')
PYEOF
    )
    if [ "$_CFG_VALID" = "yes" ]; then
        echo
        echo -e "  ${CYAN}Existing configuration found in config/setup.json${NC}"
        if [ "$_KEEP_CONFIG" = true ]; then
            _keep_cfg=Y
        else
            read -r -p "  Keep existing configuration and skip setup wizard? [Y/n]: " _keep_cfg </dev/tty || _keep_cfg=Y
        fi
        case "${_keep_cfg:-Y}" in
            [nN]|[nN][oO])
                echo -e "  ${DIM}Running fresh setup wizard...${NC}"
                ;;
            *)
                echo -e "  Reconstructing .env from existing configuration..."
                "$TOOLKIT_DIR/venv/bin/python" - << 'PYEOF'
import json, pathlib
cfg = pathlib.Path('config/setup.json')
d = json.loads(cfg.read_text())
auth = d.get('dashboard_auth_method', '')
env = (
    "# Mysterium Node API Configuration\n"
    f"MYSTERIUM_NODE_API=http://{d.get('node_host','localhost')}:{d.get('node_port',4050)}\n"
    f"MYSTERIUM_NODE_USERNAME={d.get('node_username','')}\n"
    f"MYSTERIUM_NODE_PASSWORD={d.get('node_password','')}\n\n"
    f"# Dashboard API Server\n"
    f"DASHBOARD_PORT={d.get('dashboard_port',5000)}\n\n"
    f"# Dashboard Authentication\n"
)
if auth == 'apikey':
    env += f"DASHBOARD_API_KEY={d.get('dashboard_api_key','')}\n"
elif auth == 'userpass':
    env += f"DASHBOARD_USERNAME={d.get('dashboard_username','admin')}\nDASHBOARD_PASSWORD={d.get('dashboard_password','')}\n"
else:
    env += "ALLOW_NO_AUTH=true\n"
env += f"\n# Monitoring Configuration\nDEBUG={'true' if d.get('debug') else 'false'}\nLOG_LEVEL={d.get('log_level','INFO')}\n"
pathlib.Path('.env').write_text(env)
print('  .env reconstructed')
PYEOF
                echo -e "  ${GREEN}✓ Configuration kept — setup wizard skipped${NC}"
                echo
                _SKIP_WIZARD=true
                ;;
        esac
        echo
    fi
fi

# ============ STEP 8: RUN SETUP WIZARD ============
if [ "$_SKIP_WIZARD" = "false" ]; then
echo "Step 8: Running setup wizard..."
echo
TOOLKIT_SETUP_MODE=$SETUP_MODE "$TOOLKIT_DIR/venv/bin/python" scripts/setup_wizard.py
if [ $? -ne 0 ]; then
    echo -e "${RED}✗ Setup wizard failed${NC}"
    exit 1
fi
echo
echo -e "${GREEN}✓ Setup complete!${NC}"
echo
echo -e "${DIM}Tip: the CLI dashboard adapts to your terminal width.${NC}"
echo -e "${DIM}     At 120+ columns it shows full consumer IDs — resize your${NC}"
echo -e "${DIM}     terminal window before launching for the best experience.${NC}"
echo
fi  # end _SKIP_WIZARD

# ============ STEP 8.4: PREVIOUS FLEET (v1.4.59) ============
# The backend keeps a copy of nodes.json outside the install directory. A fresh
# clone, "Fresh install" or a deleted install directory took the fleet with it,
# and the master then started as a single node without a word. Offer the copy
# back — in every setup mode, since a full install can be a fleet master too.
_FLEET_OWNER="${SUDO_USER:-${USER:-$(id -un)}}"
_FLEET_OWNER_HOME=$(getent passwd "$_FLEET_OWNER" | cut -d: -f6)
_FLEET_COPY="${_FLEET_OWNER_HOME:-$HOME}/.config/mysterium-toolkit/nodes.json"
if [ ! -f "$TOOLKIT_DIR/config/nodes.json" ] && [ -f "$_FLEET_COPY" ]; then
    _FLEET_COPY_N=$(python3 -c 'import json,sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print(0); sys.exit(0)
n = d if isinstance(d, list) else d.get("nodes", [])
print(sum(1 for x in n if isinstance(x, str) or (isinstance(x, dict) and (x.get("toolkit_url") or x.get("url")))))' "$_FLEET_COPY" 2>/dev/null || echo 0)
    if [ "$_FLEET_COPY_N" -gt 0 ] 2>/dev/null; then
        _FLEET_COPY_DATE=$(date -r "$_FLEET_COPY" '+%Y-%m-%d %H:%M' 2>/dev/null)
        echo "Step 8.4: Previous fleet configuration..."
        echo
        echo -e "  ${YELLOW}A fleet of $_FLEET_COPY_N node(s) from a previous install was found${NC} ${DIM}(saved $_FLEET_COPY_DATE)${NC}"
        echo -e "  ${DIM}  Restoring it brings the fleet view back with the same nodes and keys.${NC}"
        read -r -p "  Restore it? [Y/n]: " _fleet_restore_ans </dev/tty || _fleet_restore_ans=""
        case "${_fleet_restore_ans:-Y}" in
            [nN]|[nN][oO])
                echo -e "  ${DIM}  Not restored — the copy stays at $_FLEET_COPY${NC}"
                ;;
            *)
                mkdir -p "$TOOLKIT_DIR/config"
                if cp "$_FLEET_COPY" "$TOOLKIT_DIR/config/nodes.json"; then
                    chmod 600 "$TOOLKIT_DIR/config/nodes.json" 2>/dev/null || true
                    chown "$_FLEET_OWNER:" "$TOOLKIT_DIR/config/nodes.json" 2>/dev/null || true
                    echo -e "  ${GREEN}✓ Fleet restored → config/nodes.json ($_FLEET_COPY_N node(s))${NC}"
                    # v1.4.66: the certificates pinned for https:// nodes are kept
                    # next to the copy; put back any that are missing.
                    _FLEET_PEERS="$(dirname "$_FLEET_COPY")/peers"
                    if [ -d "$_FLEET_PEERS" ]; then
                        _peer_n=0
                        mkdir -p "$TOOLKIT_DIR/config/tls/peers"
                        for _pem in "$_FLEET_PEERS"/*.pem; do
                            [ -f "$_pem" ] || continue
                            _dst="$TOOLKIT_DIR/config/tls/peers/$(basename "$_pem")"
                            [ -e "$_dst" ] && continue
                            cp "$_pem" "$_dst" && chmod 600 "$_dst" && _peer_n=$((_peer_n + 1))
                        done
                        chown -R "$_FLEET_OWNER:" "$TOOLKIT_DIR/config/tls" 2>/dev/null || true
                        if [ "$_peer_n" -gt 0 ]; then echo -e "  ${GREEN}✓ $_peer_n pinned certificate(s) restored → config/tls/peers/${NC}"; fi
                    fi
                else
                    echo -e "  ${RED}✗ Could not copy the fleet back — run: cp $_FLEET_COPY $TOOLKIT_DIR/config/nodes.json${NC}"
                fi
                ;;
        esac
        echo
    fi
fi

# v1.4.87: no nodes.json template here (step 8.5 is gone). A fleet is built in
# the dashboard with ⊕ Add Node; a toolkit with no node of its own (step 0,
# choice 2) opens in the fleet view for exactly that.

# ── vnstat: extend day retention to 3 years (1095 days) ──────────────
if command -v vnstat &>/dev/null; then
    VNSTAT_CONF="/etc/vnstat.conf"
    if [ -f "$VNSTAT_CONF" ]; then
        # v1.4.89: vnstat 2.x keeps days under DailyDays (default 62, commented
        # out in the shipped file); DayEntries and MonthEntries are vnstat 1.x.
        # The old step looked for "DayEntries", matched ";TopDayEntries" on
        # vnstat 2, changed nothing and still reported success. Each key is set
        # whether its line is commented out or not, and appended when missing.
        _vn_set() {   # KEY VALUE — only ever raises a retention, never lowers one
            local _cur
            _cur=$(grep -E "^$1[[:space:]]" "$VNSTAT_CONF" | tail -1 | awk '{print $2}')
            if [ "$_cur" = "-1" ] || { [ -n "$_cur" ] && [ "$_cur" -ge "$2" ] 2>/dev/null; }; then
                return 0
            fi
            if grep -qE "^[;#[:space:]]*$1[[:space:]]" "$VNSTAT_CONF"; then
                _sudo sed -i -E "s/^[;#[:space:]]*$1[[:space:]].*/$1 $2/" "$VNSTAT_CONF" 2>/dev/null
            else
                echo "$1 $2" | _sudo tee -a "$VNSTAT_CONF" >/dev/null 2>&1
            fi
        }
        if grep -qE "^[;#[:space:]]*DayEntries[[:space:]]" "$VNSTAT_CONF"; then
            _vn_set DayEntries 1095 && _vn_set MonthEntries 36 \
                && echo -e "  ${GREEN}✓ vnstat keeps at least 3 years of days (DayEntries)${NC}"
        else
            _vn_set DailyDays 1095 && _vn_set MonthlyMonths 36 \
                && echo -e "  ${GREEN}✓ vnstat keeps at least 3 years of days (DailyDays)${NC}"
        fi
        _sudo systemctl restart vnstat 2>/dev/null || _sudo service vnstat restart 2>/dev/null || true
    else
        echo -e "  ${DIM}vnstat.conf not found — skipping day retention config${NC}"
    fi
fi


_detect_ssh_ports() {
    # Echo space-separated SSH port(s) from sshd_config (+ sshd_config.d). Default 22.
    # Not everyone runs SSH on 22 — we must never lock the real SSH port(s).
    local ports=""
    if [ -r /etc/ssh/sshd_config ]; then
        ports=$(grep -iE '^[[:space:]]*Port[[:space:]]+[0-9]+' /etc/ssh/sshd_config 2>/dev/null | awk '{print $2}')
    fi
    if [ -d /etc/ssh/sshd_config.d ]; then
        local extra
        extra=$(grep -hiE '^[[:space:]]*Port[[:space:]]+[0-9]+' /etc/ssh/sshd_config.d/*.conf 2>/dev/null | awk '{print $2}')
        ports=$(printf '%s\n%s\n' "$ports" "$extra")
    fi
    ports=$(printf '%s\n' "$ports" | grep -E '^[0-9]+$' | sort -un | tr '\n' ' ')
    [ -z "${ports// /}" ] && ports="22"
    echo "$ports"
}

_whitelist_ssh() {
    # Always allow the detected SSH port(s) BEFORE any other firewall change,
    # so the toolkit can never lock the user out of their own machine.
    local p
    for p in $(_detect_ssh_ports); do
        _open_port "$p" tcp "SSH (keep access)"
    done
}

_apply_firewall_rules() {
# ── Apply rules ────────────────────────────────────────────────────────────
_FW_TYPE=$(_detect_firewall)
echo -e "  ${DIM}Firewall: ${_FW_TYPE}${NC}"

# SAFETY: never auto-enable a default-deny firewall — that can lock out SSH.
# Only add allow-rules to a firewall that is ALREADY active. When none is active,
# the required ports are already reachable and we leave it that way.
case "$_FW_TYPE" in
    none|"")
        echo -e "  ${YELLOW}No active firewall detected — required ports are already open.${NC}"
        echo -e "  ${DIM}  Not enabling one automatically (avoids locking out SSH).${NC}"
        echo
        echo -e "  ${YELLOW}Read this before you enable a firewall later:${NC}"
        echo -e "  ${DIM}  Nothing re-runs this step on its own. Turn on ufw or firewalld${NC}"
        echo -e "  ${DIM}  after today and the dashboard port and the whole Mysterium UDP${NC}"
        echo -e "  ${DIM}  range go dark, with no warning anywhere — the node stays online${NC}"
        echo -e "  ${DIM}  and in discovery while carrying nothing.${NC}"
        echo
        echo -e "  ${DIM}  When you do, run either of these to put the rules back:${NC}"
        echo -e "  ${CYAN}    ./start.sh${NC}${DIM}  →  Security & Upgrades${NC}"
        echo -e "  ${CYAN}    ./setup.sh${NC}${DIM}  →  re-runs this step${NC}"
        ;;
    *)
        # A firewall is active. Whitelist the real SSH port(s) FIRST — never lock out.
        _whitelist_ssh

        # Toolkit dashboard port
        _open_port "${DASHBOARD_PORT:-5000}" tcp "Toolkit dashboard"
        # v1.4.75: the rule above admits any address. Fine on a LAN or behind
        # Tailscale; on a public address it puts the control panel on the internet.
        echo -e "  ${YELLOW}⚠ Port ${DASHBOARD_PORT:-5000} is now open to any address.${NC}"
        echo -e "  ${DIM}  On a machine with a public IP (a VPS) or a router that forwards ${DASHBOARD_PORT:-5000},${NC}"
        echo -e "  ${DIM}  that is the internet. Limit it to your own networks — and keep your fleet${NC}"
        echo -e "  ${DIM}  master allowed if this node is in a fleet. System Health → Dashboard Exposure${NC}"
        echo -e "  ${DIM}  checks this and gives the commands.${NC}"

        # The node's UDP range, when the node runs on this machine. v1.4.87: from
        # step 0, not toolkit_mode — that setting is about who may skip the login.
        if [ "$SETUP_MODE" != "2" ]; then
            # v1.4.2: read the range the node actually listens on instead of
            # assuming its default. An operator who sets udp.ports to 10000:65000
            # previously ended up with 5000 ports open on the node but blocked by
            # ufw — inbound connections failed and p2p latency went through the
            # roof, with nothing anywhere reporting it.
            _UDP_FROM=10000
            _UDP_TO=60000
            _NODE_CFG=""
            # config-mainnet.toml is the name the node actually writes: resolveLocation()
            # in config/urfavecli/clicontext/user.go joins the config dir with that name.
            # Only config.toml was checked here, so this never found anything and silently
            # fell back to the default range — the exact assumption v1.4.2 set out to fix.
            for _c in /etc/mysterium-node/config-mainnet.toml /var/lib/mysterium-node/config-mainnet.toml \
                      /etc/mysterium-node/config.toml /var/lib/mysterium-node/config.toml; do
                [ -r "$_c" ] && _NODE_CFG="$_c" && break
            done
            # The config dir is commonly root-owned (0700), so a non-root setup run cannot
            # read it. Say so instead of reporting the default range as if it were read.
            if [ -z "$_NODE_CFG" ] && [ -d /etc/mysterium-node ] && [ ! -r /etc/mysterium-node ]; then
                echo -e "  ${DIM}  Node config directory not readable as $(whoami) — using the node default range${NC}"
            fi
            if [ -n "$_NODE_CFG" ]; then
                _RANGE=$(grep -A5 '^\[udp\]' "$_NODE_CFG" 2>/dev/null \
                         | grep -m1 '^[[:space:]]*ports' \
                         | sed 's/.*=//' | tr -d ' "'"'")
                if echo "$_RANGE" | grep -qE '^[0-9]+:[0-9]+$'; then
                    _UDP_FROM=${_RANGE%%:*}
                    _UDP_TO=${_RANGE##*:}
                    echo -e "  ${DIM}  Read udp.ports from $_NODE_CFG: ${_UDP_FROM}-${_UDP_TO}${NC}"
                fi
            else
                echo -e "  ${DIM}  Node config not found — using the node default range${NC}"
            fi

            _open_range "$_UDP_FROM" "$_UDP_TO" udp  # P2P / NAT hole punching
            echo -e "  ${GREEN}✓ Mysterium P2P ports configured (${_UDP_FROM}-${_UDP_TO}/udp)${NC}"
            echo -e "  ${DIM}  Note: the Node UI (4449/tcp) is intentionally NOT opened to the internet —${NC}"
            echo -e "  ${DIM}  it stays reachable on localhost/LAN. OpenVPN (1194) and WireGuard (51820)${NC}"
            echo -e "  ${DIM}  are NOT needed — Mysterium uses WireGuard over the UDP range via NAT hole punching.${NC}"
        fi

        # Persist rules for the active backend
        case "$_FW_TYPE" in
            iptables*) _ipt_persist ;;
            firewalld) _firewalld_reload ;;
        esac
        ;;
esac

if [ "$SETUP_MODE" != "2" ]; then
    echo -e "  ${DIM}NodeUI: http://$(python3 -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('8.8.8.8',80)); print(s.getsockname()[0]); s.close()" 2>/dev/null || echo "YOUR_IP"):4449  (keep 4449 closed to the internet)${NC}"
fi
echo
    echo -e "  ${DIM}─────────────────────────────────────────────${NC}"
    echo -e "  ${GREEN}Firewall configuration done. Press Enter to continue...${NC}"
    read -r _fw_confirm
}

# ============ STEP 11.5: OPEN REQUIRED FIREWALL PORTS ============
# S8 (v1.4.87): also without the web dashboard — the node's UDP range still has
# to be open there, and the dashboard port serves the fleet master.
echo "Step 11.5: Configuring firewall..."

# ── Firewall detection ─────────────────────────────────────────────────────
# Ensure sbin directories are in PATH (sudo bash may strip them)
export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"
# Priority: firewalld → ufw → nftables → iptables → iptables-legacy → warn
_detect_firewall() {
    # Ensure sbin in PATH — sudo bash may strip it
    export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"

    # Detection based on ACTIVE rules, not binary presence.
    # A binary being installed does not mean it is the active firewall.

    # 1. firewalld: only if the service is actually running
    if command -v firewall-cmd &>/dev/null; then
        if systemctl is-active --quiet firewalld 2>/dev/null; then
            echo "firewalld"; return
        fi
    fi

    # 2. iptables with actual rules — check first before nftables
    #    On Parrot/Debian: nft binary exists but iptables may be the active manager
    #    Key signal: iptables -L INPUT has more than the default 2 lines (policy + header)
    if command -v iptables &>/dev/null; then
        local ipt_rules_count
        ipt_rules_count=$(iptables -L INPUT -n 2>/dev/null | grep -c "^ACCEPT\|^DROP\|^REJECT" || echo "0")
        if [ "$ipt_rules_count" -gt 0 ] 2>/dev/null; then
            local ipt_ver
            ipt_ver=$(iptables --version 2>/dev/null || echo "")
            if echo "$ipt_ver" | grep -q "nf_tables"; then
                echo "iptables-nft"; return
            fi
            echo "iptables"; return
        fi
    fi

    # 3. ufw: only if explicitly active
    if command -v ufw &>/dev/null; then
        local ufw_out
        ufw_out=$(ufw status 2>/dev/null || sudo -n ufw status 2>/dev/null || echo "")
        if echo "$ufw_out" | grep -qi "^Status: active"; then
            echo "ufw"; return
        fi
    fi

    # 4. nftables: only if it has actual tables/rules configured
    if command -v nft &>/dev/null; then
        local nft_out
        nft_out=$(nft list ruleset 2>/dev/null || sudo -n nft list ruleset 2>/dev/null || echo "")
        if echo "$nft_out" | grep -q "table"; then
            echo "nftables"; return
        fi
    fi

    # 5. Fallback: iptables exists but has no rules yet — still use it
    if command -v iptables-legacy &>/dev/null; then
        echo "iptables-legacy"; return
    fi
    if command -v iptables &>/dev/null; then
        local ipt_ver
        ipt_ver=$(iptables --version 2>/dev/null || echo "")
        if echo "$ipt_ver" | grep -q "nf_tables"; then
            echo "iptables-nft"; return
        fi
        echo "iptables"; return
    fi

    # 6. ufw inactive fallback — enable it
    if command -v ufw &>/dev/null; then
        echo "ufw"; return
    fi

    echo "none"
}

# ── UFW helpers ────────────────────────────────────────────────────────────
# Cache ufw status to avoid multiple calls
_UFW_STATUS_CACHE=""
_ufw_status() {
    if [ -z "$_UFW_STATUS_CACHE" ]; then
        _UFW_STATUS_CACHE=$(_sudo ufw status verbose 2>/dev/null || _sudo ufw status 2>/dev/null || echo "")
    fi
    echo "$_UFW_STATUS_CACHE"
}

_ufw_rule_exists() {
    local port=$1 proto=$2
    # Check multiple formats: port/proto, port (any), port/proto ALLOW
    _ufw_status | grep -qiE "^${port}/${proto}|^${port} |ALLOW.*${port}/${proto}|ALLOW.*${port} " 2>/dev/null
}

_ufw_open() {
    local port=$1 proto=${2:-tcp} label=${3:-}
    if _ufw_rule_exists "$port" "$proto"; then
        echo -e "  ${DIM}· ufw: ${port}/${proto} already allowed${NC}"
        return 0
    fi
    if _sudo ufw allow "${port}/${proto}" &>/dev/null 2>&1; then
        _UFW_STATUS_CACHE=""  # Invalidate cache after change
        echo -e "  ${GREEN}✓ ufw: ${port}/${proto} opened${label:+ ($label)}${NC}"
    else
        echo -e "  ${YELLOW}⚠ ufw: ${port}/${proto} failed — run manually: sudo ufw allow ${port}/${proto}${NC}"
    fi
}

_ufw_open_range() {
    local start=$1 end=$2 proto=${3:-udp}
    if _ufw_status | grep -qE "${start}:${end}/${proto}|${start}-${end}/${proto}" 2>/dev/null; then
        echo -e "  ${DIM}· ufw: ${start}:${end}/${proto} already allowed${NC}"
        return 0
    fi
    if _sudo ufw allow "${start}:${end}/${proto}" &>/dev/null 2>&1; then
        _UFW_STATUS_CACHE=""
        echo -e "  ${GREEN}✓ ufw: ${start}:${end}/${proto} opened${NC}"
    else
        echo -e "  ${YELLOW}⚠ ufw: range ${start}:${end}/${proto} failed${NC}"
    fi
}

# ── firewalld helpers ──────────────────────────────────────────────────────
_firewalld_open() {
    local port=$1 proto=${2:-tcp} label=${3:-}
    local zone
    zone=$(_sudo firewall-cmd --get-default-zone 2>/dev/null || echo "public")
    # Check if already open (permanent) in active zone
    if _sudo firewall-cmd --permanent --zone="$zone" --query-port="${port}/${proto}" &>/dev/null 2>&1; then
        echo -e "  ${DIM}· firewalld: ${port}/${proto} already open in zone ${zone}${NC}"
        return 0
    fi
    # Add permanently and to runtime
    if _sudo firewall-cmd --permanent --zone="$zone" --add-port="${port}/${proto}" &>/dev/null 2>&1 && \
       _sudo firewall-cmd --zone="$zone" --add-port="${port}/${proto}" &>/dev/null 2>&1; then
        echo -e "  ${GREEN}✓ firewalld (${zone}): ${port}/${proto} opened${label:+ ($label)}${NC}"
    else
        echo -e "  ${YELLOW}⚠ firewalld: ${port}/${proto} failed — run: sudo firewall-cmd --permanent --zone=${zone} --add-port=${port}/${proto}${NC}"
    fi
}

_firewalld_open_range() {
    local start=$1 end=$2 proto=${3:-udp}
    if _sudo firewall-cmd --permanent --query-port="${start}-${end}/${proto}" &>/dev/null 2>&1; then
        echo -e "  ${DIM}· firewalld: ${start}-${end}/${proto} already open${NC}"
        return 0
    fi
    if _sudo firewall-cmd --permanent --add-port="${start}-${end}/${proto}" &>/dev/null 2>&1 && \
       _sudo firewall-cmd --add-port="${start}-${end}/${proto}" &>/dev/null 2>&1; then
        echo -e "  ${GREEN}✓ firewalld: ${start}-${end}/${proto} opened${NC}"
    else
        echo -e "  ${YELLOW}⚠ firewalld: range failed — run: sudo firewall-cmd --permanent --add-port=${start}-${end}/${proto}${NC}"
    fi
}

_firewalld_reload() {
    _sudo firewall-cmd --reload &>/dev/null 2>&1 || true
}

# ── iptables helpers (works for iptables, iptables-nft, iptables-legacy) ──
_ipt_bin=""
_ipt_detect_bin() {
    if [ -n "$_ipt_bin" ]; then return; fi
    # Ensure sbin is in PATH — sudo bash may not inherit full PATH
    export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"
    # Prefer iptables-legacy if explicitly available, otherwise use iptables
    for _candidate in iptables-legacy /usr/sbin/iptables-legacy /sbin/iptables-legacy; do
        if command -v "$_candidate" &>/dev/null 2>&1; then
            _ipt_bin="$_candidate"; return
        fi
    done
    for _candidate in iptables /usr/sbin/iptables /sbin/iptables; do
        if command -v "$_candidate" &>/dev/null 2>&1; then
            _ipt_bin="$_candidate"; return
        fi
    done
    _ipt_bin=""
}

# Cache iptables ruleset to avoid repeated calls
_IPT_RULES_CACHE=""
_ipt_rules() {
    if [ -z "$_IPT_RULES_CACHE" ]; then
        _IPT_RULES_CACHE=$(_sudo "$_ipt_bin" -L INPUT -n 2>/dev/null || echo "")
    fi
    echo "$_IPT_RULES_CACHE"
}

_ipt_open() {
    local port=$1 proto=${2:-tcp} label=${3:-}
    _ipt_detect_bin
    [ -z "$_ipt_bin" ] && return 1
    # First check cached ruleset, then use -C for exact match
    if _ipt_rules | grep -qE "ACCEPT.*${proto}.*dpt:${port}([^0-9]|$)" 2>/dev/null; then
        echo -e "  ${DIM}· iptables: ${port}/${proto} already open${NC}"
        return 0
    fi
    if _sudo "$_ipt_bin" -C INPUT -p "$proto" --dport "$port" -j ACCEPT &>/dev/null 2>&1; then
        echo -e "  ${DIM}· iptables: ${port}/${proto} already open${NC}"
        return 0
    fi
    if _sudo "$_ipt_bin" -A INPUT -p "$proto" --dport "$port" -j ACCEPT &>/dev/null 2>&1; then
        _IPT_RULES_CACHE=""  # Invalidate cache
        echo -e "  ${GREEN}✓ iptables: ${port}/${proto} opened${label:+ ($label)}${NC}"
    else
        echo -e "  ${YELLOW}⚠ iptables: ${port}/${proto} failed — run: sudo iptables -A INPUT -p ${proto} --dport ${port} -j ACCEPT${NC}"
    fi
}

_ipt_open_range() {
    local start=$1 end=$2 proto=${3:-udp}
    _ipt_detect_bin
    [ -z "$_ipt_bin" ] && return 1
    if _ipt_rules | grep -qE "ACCEPT.*${proto}.*dpts:${start}:" 2>/dev/null; then
        echo -e "  ${DIM}· iptables: ${start}:${end}/${proto} already open${NC}"
        return 0
    fi
    if _sudo "$_ipt_bin" -C INPUT -p "$proto" --dport "${start}:${end}" -j ACCEPT &>/dev/null 2>&1; then
        echo -e "  ${DIM}· iptables: ${start}:${end}/${proto} already open${NC}"
        return 0
    fi
    if _sudo "$_ipt_bin" -A INPUT -p "$proto" --dport "${start}:${end}" -j ACCEPT &>/dev/null 2>&1; then
        _IPT_RULES_CACHE=""
        echo -e "  ${GREEN}✓ iptables: ${start}:${end}/${proto} opened${NC}"
    else
        echo -e "  ${YELLOW}⚠ iptables: range ${start}:${end}/${proto} failed${NC}"
    fi
}

_ipt_persist() {
    # Save iptables rules so they survive reboot
    # Try in order: iptables-save → netfilter-persistent → iptables-persistent
    if command -v iptables-save &>/dev/null; then
        local rules_file="/etc/iptables/rules.v4"
        local rules_dir; rules_dir=$(dirname "$rules_file")
        if _sudo mkdir -p "$rules_dir" &>/dev/null 2>&1 && \
           _sudo bash -c "iptables-save > ${rules_file}" &>/dev/null 2>&1; then
            echo -e "  ${GREEN}✓ iptables rules saved to ${rules_file}${NC}"
            # Enable netfilter-persistent if available
            if command -v netfilter-persistent &>/dev/null; then
                _sudo systemctl enable netfilter-persistent &>/dev/null 2>&1 || true
            fi
            return 0
        fi
    fi
    echo -e "  ${DIM}· iptables-save not available — rules may reset on reboot${NC}"
    echo -e "  ${DIM}  Install: sudo apt install iptables-persistent  (Debian/Ubuntu)${NC}"
    echo -e "  ${DIM}           sudo dnf install iptables-services    (RHEL/Fedora)${NC}"
}

# ── nftables helpers ───────────────────────────────────────────────────────
_nft_table="inet"
_nft_chain="input"
_nft_file="/etc/nftables.conf"

_NFT_RULESET_CACHE=""
_nft_ruleset() {
    if [ -z "$_NFT_RULESET_CACHE" ]; then
        _NFT_RULESET_CACHE=$(_sudo nft list ruleset 2>/dev/null || echo "")
    fi
    echo "$_NFT_RULESET_CACHE"
}

_nft_rule_exists() {
    local port=$1 proto=$2
    _nft_ruleset | grep -qE "${proto}.*dport.*${port}.*accept|dport.*${port}.*${proto}.*accept" 2>/dev/null
}

_nft_ensure_chain() {
    # Create inet filter table + input chain if not present (needed on fresh Debian VPS)
    if ! _sudo nft list table inet filter &>/dev/null 2>&1; then
        _sudo nft add table inet filter &>/dev/null 2>&1 || true
    fi
    if ! _sudo nft list chain inet filter input &>/dev/null 2>&1; then
        _sudo nft add chain inet filter input '{ type filter hook input priority 0; policy accept; }' &>/dev/null 2>&1 || true
        _NFT_RULESET_CACHE=""
    fi
}

_nft_open() {
    local port=$1 proto=${2:-tcp} label=${3:-}
    if _nft_rule_exists "$port" "$proto"; then
        echo -e "  ${DIM}· nftables: ${port}/${proto} already open${NC}"
        return 0
    fi
    _nft_ensure_chain
    if _sudo nft add rule inet filter input "$proto" dport "$port" accept &>/dev/null 2>&1; then
        _NFT_RULESET_CACHE=""
        echo -e "  ${GREEN}✓ nftables: ${port}/${proto} opened${label:+ ($label)}${NC}"
        _nft_persist
    else
        echo -e "  ${YELLOW}⚠ nftables: ${port}/${proto} failed — add manually:${NC}"
        echo -e "  ${DIM}  sudo nft add rule inet filter input ${proto} dport ${port} accept${NC}"
    fi
}

_nft_open_range() {
    local start=$1 end=$2 proto=${3:-udp}
    if _nft_ruleset | grep -qE "${proto}.*dport.*${start}-${end}.*accept" 2>/dev/null; then
        echo -e "  ${DIM}· nftables: ${start}-${end}/${proto} already open${NC}"
        return 0
    fi
    _nft_ensure_chain
    if _sudo nft add rule inet filter input "$proto" dport "{ ${start}-${end} }" accept &>/dev/null 2>&1; then
        _NFT_RULESET_CACHE=""
        echo -e "  ${GREEN}✓ nftables: ${start}-${end}/${proto} opened${NC}"
        _nft_persist
    else
        echo -e "  ${YELLOW}⚠ nftables: range failed — add manually:${NC}"
        echo -e "  ${DIM}  sudo nft add rule inet filter input ${proto} dport { ${start}-${end} } accept${NC}"
    fi
}

_nft_persist() {
    # Save nftables ruleset to conf file for persistence
    if [ -f "$_nft_file" ] && _sudo bash -c "nft list ruleset > ${_nft_file}" &>/dev/null 2>&1; then
        return 0
    fi
    # Try alternate paths
    for conf in /etc/nftables.conf /etc/nftables/main.conf; do
        if [ -f "$conf" ] && _sudo bash -c "nft list ruleset > ${conf}" &>/dev/null 2>&1; then
            return 0
        fi
    done
}

# _sudo is defined at the top of this script (S1, v1.4.87).

# ── Main port opener (auto-detects firewall) ───────────────────────────────
_FW_TYPE=""
_open_port() {
    local port=$1 proto=${2:-tcp} label=${3:-}
    # _FW_TYPE is set before apply rules section; detect here as fallback
    if [ -z "$_FW_TYPE" ]; then
        _FW_TYPE=$(_detect_firewall)
    fi
    case "$_FW_TYPE" in
        firewalld)     _firewalld_open "$port" "$proto" "$label" ;;
        ufw)           _ufw_open       "$port" "$proto" "$label" ;;
        nftables)      _nft_open       "$port" "$proto" "$label" ;;
        iptables*)     _ipt_open       "$port" "$proto" "$label" ;;
        none)
            echo -e "  ${YELLOW}⚠ No firewall detected — port ${port}/${proto} not configured${NC}"
            echo -e "  ${DIM}  Install ufw: sudo apt install ufw && sudo ufw allow ${port}/${proto}${NC}"
            ;;
    esac
}

_open_range() {
    local start=$1 end=$2 proto=${3:-udp}
    case "$_FW_TYPE" in
        firewalld) _firewalld_open_range "$start" "$end" "$proto" ;;
        ufw)       _ufw_open_range       "$start" "$end" "$proto" ;;
        nftables)  _nft_open_range       "$start" "$end" "$proto" ;;
        iptables*) _ipt_open_range       "$start" "$end" "$proto" ;;
    esac
}

_apply_firewall_rules

# ============ STEP 12: SERVICE, HELPER, SUDOERS, AUTO-UPDATE ============
# S4 (v1.4.87): always. These were written only when a unit already existed, so
# a fresh install had no autostart, no sudoers (±20 failed sudo calls at every
# start of the backend) and no auto-update timer. One definition for setup.sh,
# update.sh and start.sh: bin/system_units.sh.
. "$TOOLKIT_DIR/bin/system_units.sh"
echo "Step 12: Service, privileged helper, sudoers and auto-update..."
mkdir -p "$TOOLKIT_DIR/logs"
if tk_has_systemd; then
    tk_write_unit
    if _sudo systemctl enable "$TK_SERVICE_NAME" >/dev/null 2>&1; then
        echo -e "  ${GREEN}✓ Toolkit service installed — starts at every boot${NC}"
    else
        echo -e "  ${YELLOW}⚠ Toolkit service written but could not be enabled${NC}"
    fi
    tk_install_helper || true
    tk_write_sudoers || true
    tk_write_update_timer || true
else
    echo -e "  ${YELLOW}⚠ No systemd on this machine — no service, sudoers or auto-update timer.${NC}"
    echo -e "  ${DIM}  Start the toolkit with ./start.sh and update it with ./update.sh.${NC}"
fi
echo

# ============ STEP 12.2: SYSTEM SETTINGS FOR THE NODE ============
# S3 (v1.4.87): setup called `system_health.py --health-fix --health-persist`,
# which has no command line: it did nothing and setup printed "applied". This
# runs what the dashboard's System Health → Fix All runs, through the helper
# just installed: only subsystems that report a problem, nothing on a healthy
# machine, never inside a container (the kernel is the host's).
if [ "$SETUP_MODE" != "2" ] && tk_has_systemd; then
    _IN_CONTAINER=false
    if systemd-detect-virt --container --quiet 2>/dev/null \
       || grep -qE "docker|lxc|kubepods|containerd" /proc/1/cgroup 2>/dev/null; then
        _IN_CONTAINER=true
    fi
    echo "Step 12.2: System settings for the node..."
    if [ "$_IN_CONTAINER" = true ]; then
        echo -e "  ${DIM}Container: kernel settings belong to the host — skipped.${NC}"
    else
        echo -e "  ${DIM}The same as System Health → Fix All in the dashboard: only what reports${NC}"
        echo -e "  ${DIM}a problem is changed, and each change is kept across reboots.${NC}"
        read -r -p "  Apply the recommended settings now? [Y/n]: " _opt </dev/tty || _opt=n
        if [[ ! "$_opt" =~ ^[Nn] ]]; then
            "$TOOLKIT_DIR/venv/bin/python" - << 'HEALTH_EOF'
import sys
sys.path.insert(0, 'scripts')
import system_health as h
fixed = h.fix_all()
for sub in (fixed.get('subsystems') if isinstance(fixed, dict) else fixed) or []:
    for a in (sub.get('actions') or []):
        if a.get('skipped'):
            continue
        mark = '✓' if a.get('success', True) else '✗'
        print(f"  {mark} {sub.get('name', '?')}: {a.get('action', '')}"
              + (f" — {a['error']}" if a.get('error') else ''))
h.persist_all()
print("  Done. System Health in the dashboard shows the result.")
HEALTH_EOF
        else
            echo -e "  ${DIM}Skipped — System Health in the dashboard shows what it would change.${NC}"
        fi
    fi
    echo
fi

# ============ STEP 12.5: OPTIONAL FAIL2BAN ============
echo
echo "Step 12.5: fail2ban (optional brute force protection)..."
# v1.4.89: also when fail2ban is already installed — it used to skip the jail
# then, so the dashboard had no protection unless fail2ban came from this step.
# Installs and writes through sudo (it used an undefined $SUDO and a bare
# apt-get, which failed for a setup started without sudo), and writes the jail
# file the dashboard manages (jail.d/zz-mysterium-toolkit.conf).
_F2B_DO=0
if command -v fail2ban-client &>/dev/null; then
    if [ -f /etc/fail2ban/jail.d/zz-mysterium-toolkit.conf ] || [ -f /etc/fail2ban/jail.d/mysterium-toolkit.conf ]; then
        echo -e "  ${GREEN}✓ fail2ban installed, mysterium-dashboard jail present${NC}"
    else
        echo -e "  fail2ban is installed. It can block addresses that keep guessing the dashboard login."
        echo -e "  ${DIM}  Only the mysterium-dashboard jail is created — existing jails are never touched.${NC}"
        printf "  Add the mysterium-dashboard jail? [y/N]: "
        read -r _f2b_answer </dev/tty
        [[ "$_f2b_answer" =~ ^[Yy]$ ]] && _F2B_DO=1 || echo -e "  ${DIM}  Skipped${NC}"
    fi
else
    echo -e "  fail2ban provides brute force protection for your toolkit dashboard (port ${DASHBOARD_PORT:-5000})."
    echo -e "  ${DIM}  Only the mysterium-dashboard jail is created — existing jails are never touched.${NC}"
    echo
    printf "  Install fail2ban? [y/N]: "
    read -r _f2b_answer </dev/tty
    if [[ "$_f2b_answer" =~ ^[Yy]$ ]]; then
        _sudo apt-get install -y -qq fail2ban >/dev/null 2>&1 || true
        if command -v fail2ban-client &>/dev/null; then
            _F2B_DO=1
        else
            echo -e "  ${RED}✗ fail2ban installation failed${NC}"
        fi
    else
        echo -e "  ${DIM}  Skipped${NC}"
    fi
fi
if [ "$_F2B_DO" = "1" ]; then
    _F2B_JAILD="/etc/fail2ban/jail.d/zz-mysterium-toolkit.conf"
    _F2B_LOCAL="/etc/fail2ban/jail.local"
    _F2B_FILTER="/etc/fail2ban/filter.d/mysterium-dashboard.conf"
    # v1.4.2: this used to run without sudo. When setup ran as a normal
    # user the write to /etc/fail2ban/filter.d/ failed with permission
    # denied, the error went to stderr, and setup still reported success.
    # fail2ban then skipped the jail entirely ("Unable to read the filter")
    # and the dashboard showed no protection and no warning.
    _sudo tee "$_F2B_FILTER" > /dev/null << 'F2B_FILTER_EOF'
[Definition]
# Matches the line the application writes itself, not a web-server access log.
# The previous pattern (^<HOST> -.*".*" 401) relied on werkzeug's access log;
# since v1.4.4 the dashboard is served by cheroot, which writes none — the jail
# loaded, reported zero bans and detected nothing.
failregex = ^.*Auth failed from <HOST>\s.*$
ignoreregex =
F2B_FILTER_EOF
    # Migration: remove the old toolkit block from jail.local (older versions
    # wrote there). We now use an isolated jail.d file that cannot conflict
    # with a user's existing jail.local.
    _BLOCK_START="# --- Mysterium Toolkit managed jails ---"
    _BLOCK_END="# --- End Mysterium Toolkit ---"
    if [ -f "$_F2B_LOCAL" ] && _sudo grep -q "$_BLOCK_START" "$_F2B_LOCAL" 2>/dev/null; then
        _sudo sed -i "/$_BLOCK_START/,/$_BLOCK_END/d" "$_F2B_LOCAL" 2>/dev/null || true
        echo -e "  ${DIM}  Migrated: removed old toolkit block from jail.local${NC}"
    fi
    # Write the standalone toolkit jail file (dashboard port only — never sshd).
    {
        echo "# Mysterium Toolkit — managed jail file."
        echo "# This entire file is owned by the toolkit; edit jails via the dashboard."
        echo "# The toolkit never touches sshd, recidive or any system jail."
        echo ""
        echo "[mysterium-dashboard]"
        echo "enabled  = true"
        echo "port     = ${DASHBOARD_PORT:-5000}"
        echo "filter   = mysterium-dashboard"
        echo "logpath  = $TOOLKIT_DIR/logs/backend.log"
        echo "maxretry = 5"
        echo "bantime  = 86400"
        echo "findtime = 600"
    } | _sudo tee "$_F2B_JAILD" > /dev/null
    echo -e "  ${DIM}  Created mysterium-dashboard jail in jail.d (protects dashboard on port ${DASHBOARD_PORT:-5000})${NC}"

    _sudo systemctl enable fail2ban >/dev/null 2>&1 || true
    _sudo systemctl restart fail2ban >/dev/null 2>&1 || true

    # v1.4.2: verify instead of assuming. Both files must exist and the
    # jail must actually be loaded — fail2ban skips a jail whose filter is
    # missing and reports that only in its own log, which nobody reads.
    sleep 2
    _F2B_OK=1
    if [ ! -f "$_F2B_FILTER" ]; then
        echo -e "  ${RED}✗ filter file was not created: $_F2B_FILTER${NC}"
        _F2B_OK=0
    fi
    if [ ! -f "$_F2B_JAILD" ]; then
        echo -e "  ${RED}✗ jail file was not created: $_F2B_JAILD${NC}"
        _F2B_OK=0
    fi
    if [ "$_F2B_OK" = "1" ]; then
        if _sudo fail2ban-client status 2>/dev/null | grep -q "mysterium-dashboard"; then
            echo -e "  ${GREEN}✓ fail2ban configured — mysterium-dashboard jail active${NC}"
        else
            echo -e "  ${RED}✗ jail files written but fail2ban did not load the jail${NC}"
            echo -e "  ${DIM}    Check: sudo journalctl -u fail2ban -n 20${NC}"
            _F2B_OK=0
        fi
    fi
    if [ "$_F2B_OK" = "0" ]; then
        echo -e "  ${DIM}    The dashboard is running WITHOUT fail2ban protection.${NC}"
        echo -e "  ${DIM}    Re-run setup with sudo, or configure it later via ./start.sh${NC}"
    fi
fi

# ============ STEP 12.55: OPTIONAL TLS ============
echo
echo "Step 12.55: TLS / HTTPS (optional)..."
echo -e "  By default the dashboard is served over plain HTTP. On a LAN that is fine."
echo -e "  If you reach the dashboard over the internet, or run a fleet where the"
echo -e "  master polls nodes across the internet, that traffic — including your"
echo -e "  API key — travels in clear text."
echo -e "  ${DIM}  A self-signed certificate is generated locally. No domain name,${NC}"
echo -e "  ${DIM}  no Let's Encrypt, no certbot and no port 80 are required.${NC}"
echo
_tls_default
if [ "$_TLS_DEF" = "Y" ]; then
    echo -e "  ${CYAN}Suggested: yes${NC} ${DIM}— $_TLS_WHY${NC}"
    printf "  Enable TLS (HTTPS) for the dashboard? [Y/n]: "
else
    echo -e "  ${DIM}Suggested: no — $_TLS_WHY${NC}"
    printf "  Enable TLS (HTTPS) for the dashboard? [y/N]: "
fi
read -r _tls_answer </dev/tty
[ -z "$_tls_answer" ] && _tls_answer="$_TLS_DEF"
if [[ "$_tls_answer" =~ ^[Yy]$ ]]; then
    _setup_tls
elif [ "$_TLS_ON" = "1" ]; then
    echo -e "  ${DIM}  Left as it is — HTTPS stays on (start.sh → Security → TLS to change)${NC}"
else
    echo -e "  ${DIM}  Skipped — dashboard stays on plain HTTP${NC}"
fi

# ============ STEP 12.6: OPTIONAL TAILSCALE ============
echo
echo "Step 12.6: Tailscale (optional private access)..."
echo -e "  Tailscale lets you reach the dashboard over a private mesh network,"
echo -e "  so you don't have to expose port ${DASHBOARD_PORT:-5000} to the internet at all."
echo -e "  ${DIM}  This is optional — the dashboard works fine without it.${NC}"
echo
printf "  Use Tailscale for private access? [y/N]: "
read -r _ts_answer </dev/tty
if [[ "$_ts_answer" =~ ^[Yy]$ ]]; then
    if command -v tailscale &>/dev/null; then
        _ts_ip=$(tailscale ip -4 2>/dev/null | head -1)
        if [ -n "$_ts_ip" ]; then
            _ts_scheme=http
            grep -q '"https_enabled": *true' "$TOOLKIT_DIR/config/setup.json" 2>/dev/null && _ts_scheme=https
            echo -e "  ${GREEN}✓ Tailscale detected — reach the dashboard at ${_ts_scheme}://${_ts_ip}:${DASHBOARD_PORT:-5000}${NC}"
        else
            echo -e "  ${YELLOW}⚠ Tailscale installed but not connected. Run: sudo tailscale up${NC}"
        fi
    else
        echo -e "  ${DIM}  Tailscale is not installed. Install it from https://tailscale.com/download${NC}"
        echo -e "  ${DIM}  then run: sudo tailscale up${NC}"
    fi
    # Store the preference (no bind change here — that stays a deliberate manual step
    # so the dashboard can never become unreachable from a setup run).
    python3 -c "
import json, pathlib
p = pathlib.Path('config/setup.json')
d = json.loads(p.read_text()) if p.exists() else {}
d['use_tailscale'] = True
p.write_text(json.dumps(d, indent=2))
" 2>/dev/null || true
    echo -e "  ${DIM}  Preference saved. To restrict the dashboard to Tailscale only, bind it to your${NC}"
    echo -e "  ${DIM}  Tailscale IP in config and add a firewall rule — see the docs.${NC}"
else
    echo -e "  ${DIM}  Skipped — dashboard stays reachable as configured.${NC}"
fi

# ============ STEP 12.9: OWNERSHIP ============
# S2 (v1.4.87): the whole install belongs to the user the service runs as.
# Run with sudo, setup left databases, setup.json and the TLS key owned by root,
# and the service could not open them.
if [ "$(id -u)" = "0" ] && [ "$_REAL_USER" != "root" ]; then
    chown -R "$_REAL_USER:" "$TOOLKIT_DIR" 2>/dev/null \
        && echo -e "  ${GREEN}✓ Install owned by $_REAL_USER${NC}" \
        || echo -e "  ${YELLOW}⚠ Could not hand the install to $_REAL_USER — run: sudo chown -R $_REAL_USER: $TOOLKIT_DIR${NC}"
fi
chmod 600 "$TOOLKIT_DIR/config/setup.json" "$TOOLKIT_DIR/.env" 2>/dev/null || true

# ============ STEP 13: START AND SHOW WHERE IT IS ============
# S6, S12, T10 (v1.4.87): setup ends with the toolkit running, checked, and
# the address it really serves on — scheme, port, LAN and Tailscale address.
echo
echo "Step 13: Starting the toolkit..."
_CFG_SCHEME=$("$TOOLKIT_DIR/venv/bin/python" -c 'import json
try:
    d = json.load(open("config/setup.json"))
except Exception:
    d = {}
print("https" if d.get("https_enabled") else "http", int(d.get("dashboard_port", 5000)),
      d.get("dashboard_auth_method", ""))' 2>/dev/null)
read -r _SCHEME _PORT _AUTH <<< "${_CFG_SCHEME:-http 5000 }"
_RUNNING=false
if tk_has_systemd; then
    _pkill_toolkit "backend/app.py"
    _sudo systemctl stop "$TK_SERVICE_NAME" 2>/dev/null || true
    _sudo systemctl reset-failed "$TK_SERVICE_NAME" 2>/dev/null || true
    _sudo systemctl start "$TK_SERVICE_NAME" 2>/dev/null || true
    for _i in $(seq 1 30); do
        sleep 1
        ss -tln 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${_PORT}\$" && break
    done
    sleep 5
    # Asked through _sudo: a non-root systemctl needs D-Bus, which minimal
    # systems and containers may not run.
    if _sudo systemctl is-active --quiet "$TK_SERVICE_NAME" \
       && ss -tln 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${_PORT}\$"; then
        _RUNNING=true
        echo -e "  ${GREEN}✓ Toolkit running (service ${TK_SERVICE_NAME})${NC}"
    else
        echo -e "  ${RED}✗ The toolkit service did not stay up.${NC}"
        echo -e "  ${DIM}    sudo journalctl -u ${TK_SERVICE_NAME} -n 30 --no-pager${NC}"
    fi
else
    echo -e "  ${DIM}No systemd: start the toolkit with ./start.sh${NC}"
fi

_LAN_IP=$(ip -4 -o route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
_TS_IP=$(command -v tailscale >/dev/null 2>&1 && tailscale ip -4 2>/dev/null | head -1)
echo
echo -e "  ${BOLD}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "  ${BOLD}║  Setup complete                                          ║${NC}"
echo -e "  ${BOLD}╚══════════════════════════════════════════════════════════╝${NC}"
echo
if [ "$SETUP_MODE" = "3" ]; then
    echo -e "  ${CYAN}No web dashboard on this machine${NC} (no usable Node.js)."
    echo -e "  ${DIM}  Terminal dashboard: ./start.sh → CLI dashboard${NC}"
    echo -e "  ${DIM}  Add it to a fleet master with this address:${NC}"
fi
echo -e "  ${GREEN}Dashboard:${NC} ${_SCHEME}://localhost:${_PORT}   ${DIM}(on this machine)${NC}"
[ -n "$_LAN_IP" ] && echo -e "  ${GREEN}           ${NC} ${_SCHEME}://${_LAN_IP}:${_PORT}   ${DIM}(local network)${NC}"
[ -n "$_TS_IP" ]  && echo -e "  ${GREEN}           ${NC} ${_SCHEME}://${_TS_IP}:${_PORT}   ${DIM}(Tailscale)${NC}"
case "$_AUTH" in
    apikey)   echo -e "  ${GREEN}Login:${NC}     your toolkit API key — config/setup.json → dashboard_api_key" ;;
    userpass) echo -e "  ${GREEN}Login:${NC}     admin and the password shown during setup" ;;
esac
[ "$_SCHEME" = "https" ] && echo -e "  ${DIM}  Self-signed certificate: the browser warns once — accept it.${NC}"
if [ "$SETUP_MODE" = "2" ]; then
    echo -e "  ${CYAN}Next:${NC} open the dashboard and add your nodes with ⊕ Add Node."
    echo -e "  ${DIM}  On each node machine: install the toolkit there, then use its address${NC}"
    echo -e "  ${DIM}  and its toolkit API key here.${NC}"
fi
echo -e "  ${DIM}  Reach it from outside your network through Tailscale or a VPN —${NC}"
echo -e "  ${DIM}  do not forward port ${_PORT} on your router.${NC}"
echo -e "  ${DIM}  ./start.sh opens the menu: status, CLI dashboard, security, maintenance.${NC}"
echo
read -r -p "  Press Enter to open the menu (Ctrl-C to leave)... " _setup_done </dev/tty || exit 0
echo
# The menu runs as the install's owner: anything it starts or writes must not
# be owned by root (S2).
if [ "$(id -u)" = "0" ] && [ "$_REAL_USER" != "root" ] && command -v runuser >/dev/null 2>&1; then
    exec runuser -u "$_REAL_USER" -- env HOME="$_REAL_HOME" "$TOOLKIT_DIR/bin/start.sh"
fi
exec "$TOOLKIT_DIR/bin/start.sh"
