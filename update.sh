#!/bin/bash
# Mysterium Node Toolkit — Update Script
# Pulls latest code, rebuilds frontend, restarts backend.
# Run from the toolkit directory: ./update.sh  (no sudo needed)
# On root installs (VPS) run as root: ./update.sh
# The script handles privileged commands internally via $SUDO.

set -e

TOOLKIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$TOOLKIT_DIR"

# v1.4.64: a manual run as the operator re-runs itself through sudo when sudoers
# allows this script without a password — setup and every update write that
# line. The root steps below (systemd unit, timer, helper, sudoers, restart) then
# run as root, exactly as under the auto-update timer, while git, pip and npm
# still run as the operator (_as_user). They used to rely on broad sudoers grants
# (tee, systemctl, chmod), which are gone; without this every manual update would
# ask for the password. Where sudo would ask anyway, the script carries on as
# before and asks when it gets there.
if [ "$(id -u)" -ne 0 ] && sudo -n -l "$TOOLKIT_DIR/update.sh" >/dev/null 2>&1; then
    exec sudo -n "$TOOLKIT_DIR/update.sh" "$@"
fi

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
DIM='\033[2m'
NC='\033[0m'
BOLD='\033[1m'

echo
echo -e "${BOLD}╔════════════════════════════════════════════╗${NC}"
echo -e "${BOLD}║   Mysterium Toolkit — Update               ║${NC}"
echo -e "${BOLD}╚════════════════════════════════════════════╝${NC}"
echo

# ── Determine sudo usage ──────────────────────────────────────────────────
# Run without outer sudo — script handles privileges internally via $SUDO.
# On root installs (VPS) SUDO is empty. On non-root installs SUDO=sudo.
[ "$(id -u)" -eq 0 ] && SUDO="" || SUDO="sudo"
_REAL_USER="${SUDO_USER:-${USER:-$(id -un)}}"
_REAL_HOME=$(getent passwd "$_REAL_USER" | cut -d: -f6 2>/dev/null || echo "$HOME")

# v1.4.48: run repository work as the operator, not as root.
# The auto-update timer runs as the operator but its wrapper starts this script
# with `sudo -n update.sh`, so every unattended update ran git pull, pip and the
# npm build as root: .git/ORIG_HEAD, the pulled files, venv/ and dist/ came out
# root-owned, and the next manual run had to repair them ("ownership corrected"
# on every update). Root is still needed here for systemd, sudoers and the
# restart — not for touching the repository. _as_user runs a command as the
# operator when this script is root on their behalf, and unchanged otherwise
# (root installs such as a VPS, and manual runs as the operator).
_as_user() {
    if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        if command -v runuser >/dev/null 2>&1; then
            runuser -u "$SUDO_USER" -- env HOME="$_REAL_HOME" "$@"
        else
            sudo -H -u "$SUDO_USER" "$@"
        fi
    else
        "$@"
    fi
}

# ── Must run from a git repo ──────────────────────────────────────────────
if [ ! -d ".git" ]; then
    echo -e "${RED}✗ Not a git repository.${NC}"
    echo -e "  This script is for git-based installs only."
    echo -e "  Run: git clone https://github.com/IanJohnsons/mysterium-toolkit"
    exit 1
fi

# ── One update at a time (v1.4.70) ────────────────────────────────────────
# The hourly auto-update and a manual run (or the dashboard's Update button)
# could run at once: on 12 October 2026 the timer fired at 15:00 while an
# update was started by hand, and the manual run lost its build files half-way
# through npm (the other run removes them when it finishes). A second run now
# stops before touching anything. The lock is taken here, after the sudo
# re-run at the top (sudo closes open files); a re-run of this script after it
# updated itself keeps the lock it already holds (_MT_UPDATE_LOCKED). The file
# is opened read-only, so a root-owned lock file still works for the operator.
if [ -z "${_MT_UPDATE_LOCKED:-}" ]; then
    _LOCK_FILE="$TOOLKIT_DIR/logs/update.lock"
    [ -d "$TOOLKIT_DIR/logs" ] || _as_user mkdir -p "$TOOLKIT_DIR/logs" 2>/dev/null || true
    [ -e "$_LOCK_FILE" ] || : > "$_LOCK_FILE" 2>/dev/null || true
    if ! command -v flock >/dev/null 2>&1; then
        echo -e "  ${YELLOW}⚠ flock not found — running without the one-update-at-a-time lock${NC}"
    elif ! { exec 9<"$_LOCK_FILE"; } 2>/dev/null; then
        echo -e "  ${YELLOW}⚠ cannot open $_LOCK_FILE — running without the one-update-at-a-time lock${NC}"
    elif ! flock -n 9; then
        echo -e "${RED}✗ Another update is already running — nothing was done${NC}"
        echo -e "  ${DIM}Wait for it to finish (the hourly auto-update starts on the hour), then check: cat VERSION${NC}"
        exit 1
    else
        export _MT_UPDATE_LOCKED=1
    fi
fi

# ── Backup config before git pull ────────────────────────────────────────────
_CONFIG_BACKUP=""
if [ -f "config/setup.json" ]; then
    _CONFIG_BACKUP=$(cat config/setup.json)
    echo -e "  ${DIM}Config backed up in memory before pull${NC}"
fi
_NODES_BACKUP=""
if [ -f "config/nodes.json" ]; then
    _NODES_BACKUP=$(cat config/nodes.json)
    echo -e "  ${DIM}Fleet nodes.json backed up in memory before pull${NC}"
fi

# ── Fix .git ownership if any part is foreign-owned ───────────────────────
# v1.4.5: this used to test only .git/objects. On the Pi it was .git/logs that
# root owned while objects was fine, so the check passed and the pull then died
# on "unable to append to .git/logs/refs/remotes/origin/dev". Test the whole
# tree instead — one find, first hit is enough.
if [ -d ".git" ] && [ -n "$_REAL_USER" ]; then
    # U1 (v1.4.87): every find below ends in "|| true". Under set -e a find
    # that exits non-zero — a start path that does not exist, as node_modules
    # after a build — ended update.sh on the spot, silently, before the
    # helper, sudoers, the timer and the restart.
    _GIT_FOREIGN=$(find .git ! -user "$_REAL_USER" -print -quit 2>/dev/null) || true
    if [ -n "$_GIT_FOREIGN" ]; then
        echo -e "  ${YELLOW}⚠ .git contains files not owned by $_REAL_USER — fixing ownership...${NC}"
        echo -e "  ${DIM}    first offender: $_GIT_FOREIGN${NC}"
        $SUDO chown -R "$_REAL_USER:" ".git" 2>/dev/null || true
        if [ -n "$(find .git ! -user "$_REAL_USER" -print -quit 2>/dev/null)" ]; then
            echo -e "  ${RED}✗ could not restore .git ownership — run:${NC}"
            echo -e "  ${DIM}    sudo chown -R $_REAL_USER: $(pwd)${NC}"
        else
            echo -e "  ${GREEN}✓ .git ownership restored to $_REAL_USER${NC}"
        fi
    fi
fi

# ── Git safe.directory ────────────────────────────────────────────────────
# Git refuses to touch a repository owned by another user ("dubious ownership")
# even for read-only commands. Ownership is corrected above where possible; if
# git still objects, register the exception instead of leaving the operator to
# decode the message.
if ! git rev-parse --git-dir >/dev/null 2>&1; then
    if git rev-parse --git-dir 2>&1 | grep -q "dubious ownership"; then
        echo -e "  ${YELLOW}⚠ git reports dubious ownership — registering safe.directory${NC}"
        _as_user git config --global --add safe.directory "$(pwd)" 2>/dev/null || true
    fi
fi

# ── Pull latest code ──────────────────────────────────────────────────────
echo -e "  Pulling latest code..."
_SELF_BEFORE=$(md5sum "$0" 2>/dev/null | cut -d' ' -f1)
# v1.4.48: git pull now runs as the operator. Files earlier root runs left in the
# working tree would make it fail with permission denied, so when this script is
# root on the operator's behalf, hand anything foreign back to them first.
# venv/ and node_modules/ are handled further down, before pip and npm.
if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    _pre_bad=$(find "$TOOLKIT_DIR" \( -path "$TOOLKIT_DIR/venv" -o -path "$TOOLKIT_DIR/node_modules" \) -prune \
                    -o ! -user "$SUDO_USER" -print -quit 2>/dev/null) || true
    if [ -n "$_pre_bad" ]; then
        if find "$TOOLKIT_DIR" \( -path "$TOOLKIT_DIR/venv" -o -path "$TOOLKIT_DIR/node_modules" \) -prune \
                -o ! -user "$SUDO_USER" -exec chown "$SUDO_USER:" {} + 2>/dev/null; then
            echo -e "  ${GREEN}✓ working tree ownership handed back to $SUDO_USER before pulling${NC}"
        else
            echo -e "  ${YELLOW}⚠ could not hand the working tree back to $SUDO_USER — the pull may fail${NC}"
        fi
    fi
fi
# ── Branch chosen on the dashboard (v1.4.68) ──────────────────────────────
# The dashboard only records the choice (setup.json "update_branch"); the switch
# happens here, as the operator, and is then installed like any update. Exactly
# "main" or "dev" is accepted — this script runs as root and the file is written
# by the toolkit user. A branch behind the running version is not switched to:
# older code over a database a newer version migrated is a downgrade nobody
# checks. A fetch or version problem leaves the install on its own branch and the
# update continues there; a checkout that fails half-way stops the update.
_WANT_BRANCH=""
if [ -f "config/setup.json" ]; then
    _WANT_BRANCH=$(python3 -c 'import json,sys
try:
    b = json.load(open(sys.argv[1])).get("update_branch", "")
except Exception:
    b = ""
print(b if b in ("main", "dev") else "")' "config/setup.json" 2>/dev/null) || _WANT_BRANCH=""
fi
_CUR_BRANCH=$(_as_user git rev-parse --abbrev-ref HEAD 2>/dev/null) || _CUR_BRANCH=""
if [ -n "$_WANT_BRANCH" ] && [ "$_WANT_BRANCH" != "$_CUR_BRANCH" ]; then
    echo -e "  Switching from ${_CUR_BRANCH:-?} to $_WANT_BRANCH (chosen on the dashboard)..."
    _HERE_VER=$(tr -d '[:space:]' < VERSION 2>/dev/null) || _HERE_VER=""
    _TARGET_VER=""
    if _as_user git fetch origin "+refs/heads/$_WANT_BRANCH:refs/remotes/origin/$_WANT_BRANCH" 2>&1; then
        _TARGET_VER=$(_as_user git show "origin/$_WANT_BRANCH:VERSION" 2>/dev/null | tr -d '[:space:]') || _TARGET_VER=""
    fi
    if [ -z "$_TARGET_VER" ]; then
        echo -e "  ${YELLOW}⚠ not switched: could not fetch $_WANT_BRANCH from GitHub — staying on $_CUR_BRANCH${NC}"
    elif [ -n "$_HERE_VER" ] && [ "$_HERE_VER" != "$_TARGET_VER" ] && \
         [ "$(printf '%s\n%s\n' "$_HERE_VER" "$_TARGET_VER" | sort -V | head -1)" = "$_TARGET_VER" ]; then
        echo -e "  ${YELLOW}⚠ not switched: $_WANT_BRANCH is at v$_TARGET_VER, this install runs v$_HERE_VER${NC}"
        echo -e "  ${DIM}    The switch happens by itself once $_WANT_BRANCH reaches v$_HERE_VER.${NC}"
    elif [ -n "$(_as_user git status --porcelain --untracked-files=no 2>/dev/null)" ]; then
        echo -e "  ${YELLOW}⚠ not switched: local changes to tracked files would be overwritten${NC}"
        echo -e "  ${DIM}    Inspect them first, they may be yours: git status --short${NC}"
    else
        # Under set -e an && list whose last command fails ends the script, so
        # every step is tested inside an if and the outcome checked below.
        # The upstream is written with git config rather than --track: in a clone
        # made with --single-branch the fetch refspec does not cover the other
        # branch, and --track then refuses ("starting point is not a branch").
        _SW_OK=0
        if _as_user git show-ref --verify --quiet "refs/heads/$_WANT_BRANCH"; then
            if _as_user git checkout "$_WANT_BRANCH" 2>&1 \
               && _as_user git merge --ff-only "origin/$_WANT_BRANCH" 2>&1; then
                _SW_OK=1
            fi
        elif _as_user git checkout -b "$_WANT_BRANCH" "origin/$_WANT_BRANCH" 2>&1; then
            _SW_OK=1
        fi
        if [ $_SW_OK -eq 1 ]; then
            if ! { _as_user git config "branch.$_WANT_BRANCH.remote" origin \
                   && _as_user git config "branch.$_WANT_BRANCH.merge" "refs/heads/$_WANT_BRANCH"; }; then
                _SW_OK=0
            fi
        fi
        if [ $_SW_OK -eq 1 ] && [ "$(_as_user git rev-parse --abbrev-ref HEAD 2>/dev/null || true)" = "$_WANT_BRANCH" ]; then
            echo -e "  ${GREEN}✓ Now on $_WANT_BRANCH (v$_TARGET_VER)${NC}"
        else
            echo -e "${RED}✗ switching to $_WANT_BRANCH failed — see the git output above${NC}"
            if [ -n "$_CUR_BRANCH" ] && [ "$_CUR_BRANCH" != "HEAD" ]; then
                if _as_user git checkout "$_CUR_BRANCH" >/dev/null 2>&1; then
                    echo -e "  ${DIM}    back on $_CUR_BRANCH; nothing was installed${NC}"
                else
                    echo -e "  ${RED}    could not return to $_CUR_BRANCH — check: git status${NC}"
                fi
            fi
            exit 1
        fi
    fi
fi
# v1.4.69: the exit code is caught inside the assignment. Under set -e a bare
# `_PULL_OUT=$(git pull)` that fails ends the script on that line, so none of the
# explanations below ever ran and git's own message was never printed — the
# operator saw "Pulling latest code..." and then nothing.
_PULL_RC=0
_PULL_OUT=$(_as_user git pull 2>&1) || _PULL_RC=$?
echo "$_PULL_OUT"
if [ $_PULL_RC -ne 0 ]; then
    # v1.4.5: this said "check your network or repo access" for every failure,
    # including two that had nothing to do with either — a root-owned .git and
    # git's dubious-ownership guard. Read the actual message and say what it is.
    if echo "$_PULL_OUT" | grep -qi "permission denied"; then
        echo -e "${RED}✗ git pull failed — permission denied inside .git${NC}"
        echo -e "  ${DIM}A sudo operation left files owned by another user. Fix with:${NC}"
        echo -e "  ${DIM}    sudo chown -R $_REAL_USER: $(pwd)${NC}"
    elif echo "$_PULL_OUT" | grep -qi "dubious ownership"; then
        echo -e "${RED}✗ git pull failed — git refuses this repository's ownership${NC}"
        echo -e "  ${DIM}    sudo chown -R $_REAL_USER: $(pwd)${NC}"
        echo -e "  ${DIM}    or: git config --global --add safe.directory $(pwd)${NC}"
    elif echo "$_PULL_OUT" | grep -qiE "local changes|would be overwritten|conflict"; then
        echo -e "${RED}✗ git pull failed — local changes block the update${NC}"
        echo -e "  ${DIM}Inspect them first, they may be yours:${NC}"
        echo -e "  ${DIM}    git status --short${NC}"
    elif echo "$_PULL_OUT" | grep -qiE "could not resolve host|network is unreachable|timed out|connection refused"; then
        echo -e "${RED}✗ git pull failed — cannot reach GitHub${NC}"
        echo -e "  ${DIM}    git remote -v${NC}"
    elif echo "$_PULL_OUT" | grep -qiE "divergent branches|reconcile|refusing to merge unrelated|not possible to fast-forward"; then
        # v1.4.69: the history on GitHub was rewritten (it was, once, in October
        # 2026), so this copy and GitHub no longer share their latest commits.
        _B=$(_as_user git rev-parse --abbrev-ref HEAD 2>/dev/null) || _B="main"
        echo -e "${RED}✗ git pull failed — this copy and GitHub have different histories${NC}"
        echo -e "  ${DIM}Nothing was changed and the toolkit keeps running. If you made no changes${NC}"
        echo -e "  ${DIM}or commits of your own in this copy, bring it in line with GitHub once:${NC}"
        echo -e "  ${DIM}    git fetch origin && git diff --quiet && git diff --cached --quiet && git reset --hard origin/$_B && ./update.sh${NC}"
        echo -e "  ${DIM}The checks before the reset stop it when there are local changes.${NC}"
    else
        echo -e "${RED}✗ git pull failed — see the git output above.${NC}"
    fi
    exit 1
fi
echo -e "  ${GREEN}✓ Code updated${NC}"
# Re-exec with new update.sh if the script itself changed
_SELF_AFTER=$(md5sum "$0" 2>/dev/null | cut -d' ' -f1)
if [ "$_SELF_BEFORE" != "$_SELF_AFTER" ]; then
    echo -e "  ${YELLOW}update.sh changed — restarting with new version...${NC}"
    exec "$0" "$@"
fi
echo

# ── Restore config if git pull removed it ────────────────────────────────
if [ -n "$_CONFIG_BACKUP" ] && [ ! -f "config/setup.json" ]; then
    mkdir -p config
    echo "$_CONFIG_BACKUP" > config/setup.json
    echo -e "  ${GREEN}✓ config/setup.json restored after pull${NC}"
fi
if [ -n "$_NODES_BACKUP" ] && [ ! -f "config/nodes.json" ]; then
    mkdir -p config
    echo "$_NODES_BACKUP" > config/nodes.json
    echo -e "  ${GREEN}✓ config/nodes.json restored after pull${NC}"
fi

# ── Fleet state (v1.4.59) ─────────────────────────────────────────────────
# A fleet master that lost nodes.json (reinstall, fresh clone) came back as a
# single node and nothing said so. The backend keeps a safety copy outside the
# install directory; report on both. Never restored from here: this script
# also runs unattended from the timer, and a fleet removed on purpose must not
# come back by itself. Silent on installs that never had a fleet.
_FLEET_COPY="${_REAL_HOME:-$HOME}/.config/mysterium-toolkit/nodes.json"
_fleet_count() {
    python3 -c 'import json,sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print(-1); sys.exit(0)
n = d if isinstance(d, list) else d.get("nodes", [])
print(sum(1 for x in n if isinstance(x, str) or (isinstance(x, dict) and (x.get("toolkit_url") or x.get("url")))))' "$1" 2>/dev/null || echo -1
}
if [ -f "config/nodes.json" ]; then
    _FLEET_N=$(_fleet_count "config/nodes.json")
    if [ "$_FLEET_N" = "-1" ]; then
        echo -e "  ${YELLOW}⚠ config/nodes.json is not valid JSON — the fleet will not load${NC}"
    elif [ "$_FLEET_N" -gt 0 ] 2>/dev/null; then
        echo -e "  ${GREEN}✓ Fleet: $_FLEET_N node(s) in config/nodes.json${NC}"
    fi
elif [ -f "$_FLEET_COPY" ]; then
    _FLEET_COPY_N=$(_fleet_count "$_FLEET_COPY")
    if [ "$_FLEET_COPY_N" -gt 0 ] 2>/dev/null; then
        echo -e "  ${YELLOW}⚠ Fleet configuration missing: no config/nodes.json, but a saved copy with $_FLEET_COPY_N node(s) exists${NC}"
        echo -e "  ${DIM}    This dashboard will start as a single node. To get the fleet back:${NC}"
        echo -e "  ${DIM}    open the dashboard and press \"Restore fleet\", or run:${NC}"
        echo -e "  ${DIM}    cp $_FLEET_COPY $TOOLKIT_DIR/config/nodes.json${NC}"
        echo -e "  ${DIM}    (Restore fleet also puts back the certificates pinned for https:// nodes)${NC}"
    fi
fi

# ── Migrate databases from config/ to backend/databases/ (v1.2.28+) ─────────
# Copies if src exists and has data, and dst is missing or smaller than src
_DB_MIGRATED=0
for _dbname in earnings_history.db sessions_history.db traffic_history.db quality_history.db system_metrics.db service_events.db; do
    _src="$TOOLKIT_DIR/config/$_dbname"
    _dst="$TOOLKIT_DIR/backend/databases/$_dbname"
    if [ -f "$_src" ]; then
        _src_size=$(stat -c%s "$_src" 2>/dev/null || echo 0)
        _dst_size=$(stat -c%s "$_dst" 2>/dev/null || echo 0)
        if [ "$_src_size" -gt 8192 ] && [ "$_src_size" -gt "$_dst_size" ]; then
            mkdir -p "$TOOLKIT_DIR/backend/databases"
            cp "$_src" "$_dst"
            echo -e "  ${GREEN}✓ Migrated $_dbname → backend/databases/ ($_src_size bytes)${NC}"
            _DB_MIGRATED=$((_DB_MIGRATED + 1))
        fi
    fi
done
[ "$_DB_MIGRATED" -gt 0 ] && echo -e "  ${GREEN}✓ Database migration complete ($_DB_MIGRATED files)${NC}"

# ── Fix ownership — git pull and sudo migrations can leave files root-owned ──
# v1.4.2: this used to cover config/ only. The databases moved to
# backend/databases/ in v1.2.28, and on at least one install a sudo migration
# left them owned by root while the service ran as a normal user. SQLite could
# not write, the database modules swallowed the error, and three databases
# recorded nothing for six weeks without a single visible warning.
_REAL_USER="${SUDO_USER:-${USER:-$(id -un)}}"
if [ "$_REAL_USER" != "root" ]; then
    # dist/ is included since v1.4.4: a sudo build or a root-run update leaves the
    # built frontend owned by root, and the next build then fails with EACCES while
    # update.sh still reports success. The stale bundle keeps being served, so new
    # UI features silently never appear.
    # v1.4.47: every tracked directory, not only the three above.
    # v1.4.48: plus venv/ and node_modules/. pip and npm now run as the operator
    # (see _as_user), so what earlier root runs left behind there has to be
    # theirs first, or the first run after this change fails with EACCES. The
    # cause of the root-owned files — the auto-update wrapper running this
    # script as root — is fixed at the source by _as_user.
    for _d in "$TOOLKIT_DIR/config" "$TOOLKIT_DIR/backend" "$TOOLKIT_DIR/dist" \
              "$TOOLKIT_DIR/bin" "$TOOLKIT_DIR/scripts" "$TOOLKIT_DIR/frontend" \
              "$TOOLKIT_DIR/cli" "$TOOLKIT_DIR/docs" "$TOOLKIT_DIR/.build" \
              "$TOOLKIT_DIR/venv" "$TOOLKIT_DIR/node_modules"; do
        if [ -d "$_d" ]; then
            # Looking only for root-owned files missed the case that actually
            # happened: a dist/ owned by neither root nor the service user, where
            # the check stayed quiet and the Vite build then failed on EACCES
            # while update.sh reported a successful run. Anything not owned by the
            # user the service runs as is a problem, whoever owns it.
            #
            # find exits non-zero when it cannot resolve the user name, and an
            # unresolvable name also makes it print nothing — which would read as
            # "all good" and reintroduce the silence this check exists to break.
            _find_rc=0
            _bad=$(find "$_d" ! -user "$_REAL_USER" -print -quit 2>/dev/null) || _find_rc=$?
            if [ "$_find_rc" -ne 0 ]; then
                echo -e "  ${YELLOW}⚠ could not check ownership of $(basename "$_d")/ — is '$_REAL_USER' a valid user?${NC}"
                _bad=""
            fi
            if [ -n "$_bad" ]; then
                # The success line used to print unconditionally after a chown that
                # swallowed its own errors, so a failed repair announced itself as a
                # completed one — and the build then failed further down for a reason
                # the operator had just been told was fixed.
                if $SUDO chown -R "$_REAL_USER:" "$_d" 2>/dev/null; then
                    echo -e "  ${GREEN}✓ $(basename "$_d")/ ownership corrected → $_REAL_USER${NC}"
                else
                    echo -e "  ${YELLOW}⚠ $(basename "$_d")/ has root-owned files and could not be corrected${NC}"
                    echo -e "  ${DIM}    sudo chown -R $_REAL_USER: $_d${NC}"
                fi
            fi
        fi
    done

    # Files directly in the repository root (VERSION, README.md, update.sh, ...).
    # Not recursive: the directories are handled above, and venv/ must not be walked.
    _root_bad=$(find "$TOOLKIT_DIR" -maxdepth 1 -type f ! -user "$_REAL_USER" 2>/dev/null) || true
    if [ -n "$_root_bad" ]; then
        _n_bad=$(printf '%s\n' "$_root_bad" | wc -l)
        _root_fix_ok=1
        while IFS= read -r _f; do
            [ -n "$_f" ] && { $SUDO chown "$_REAL_USER:" "$_f" 2>/dev/null || _root_fix_ok=0; }
        done <<< "$_root_bad"
        if [ "$_root_fix_ok" -eq 1 ]; then
            echo -e "  ${GREEN}✓ $_n_bad file(s) in the toolkit root had another owner — corrected → $_REAL_USER${NC}"
        else
            echo -e "  ${YELLOW}⚠ $_n_bad file(s) in the toolkit root have another owner and could not be corrected${NC}"
            echo -e "  ${DIM}    sudo chown $_REAL_USER: $TOOLKIT_DIR/*${NC}"
        fi
    fi

    # Verify the databases are writable now — a database the service cannot write
    # to is a silent failure, so surface it here where the operator will see it.
    _DBDIR="$TOOLKIT_DIR/backend/databases"
    if [ -d "$_DBDIR" ]; then
        _unwritable=""
        for _db in "$_DBDIR"/*.db; do
            [ -e "$_db" ] || continue
            # As the operator. `$SUDO -u` became `-u …` when this script runs as
            # root (SUDO is empty then): "command not found", so every database
            # was reported not writable on every unattended update.
            _as_user test -w "$_db" 2>/dev/null || _unwritable="$_unwritable $(basename "$_db")"
        done
        if [ -n "$_unwritable" ]; then
            echo -e "  ${RED}✗ Not writable by $_REAL_USER:$_unwritable${NC}"
            echo -e "  ${DIM}    These databases will silently record nothing.${NC}"
            echo -e "  ${DIM}    Fix with: sudo chown -R $_REAL_USER: $_DBDIR${NC}"
        fi
    fi
fi

# ── Retention defaults are deliberately NOT written here ─────────────────────
# This block used to add a data_retention dict to setup.json when one was
# missing. scripts/setup_wizard.py stopped doing exactly that in v1.3.3, for a
# reason: pre-writing defaults makes every install look user-configured, and the
# Data Manager then shows retention windows the operator never chose. One Pi
# carried 30/90/365/730 purely because this ran on its first update.
#
# Data is kept forever until the operator saves retention in the Data Manager,
# which is also what sets data_retention_enabled. Leave it to them.


# ── New version ───────────────────────────────────────────────────────────
NEW_VERSION=$(cat VERSION 2>/dev/null || echo "unknown")
# v1.4.47: this is what was pulled, not yet what is installed — the build and
# restart still follow, and "Update complete" at the end is the one that counts.
echo -e "  Pulled: ${BOLD}v${NEW_VERSION}${NC} — installing"
echo

# ── Check first-time setup has been done ─────────────────────────────────
if [ ! -f "config/setup.json" ]; then
    echo -e "${RED}✗ config/setup.json not found.${NC}"
    echo -e "  Run ${BOLD}sudo ./setup.sh${NC} first before using update.sh."
    exit 1
fi

# ── Update Python packages ────────────────────────────────────────────────
# v1.4.39: pip runs as "venv/bin/python -m pip", never as venv/bin/pip. The pip
# script carries the absolute path of the directory the venv was created in in
# its shebang; after the install directory was moved or renamed it failed with
# exit 127, its output in /dev/null, and set -e ended the whole update right
# there — no frontend build, no service update, no restart, no error message.
# The auto-update timer would have failed that way every hour. The python
# binary holds no path and keeps working wherever the directory goes.
_PIP_FAILED=0
_VENV_PY="$TOOLKIT_DIR/venv/bin/python"
if [ -x "$_VENV_PY" ]; then
    echo -e "  Updating Python packages..."
    mkdir -p logs
    _PIP_LOG="logs/pip_install.log"
    # A pip self-upgrade needs the network and is optional; its failure alone
    # is not a failed update. The requirements install is what matters.
    _as_user "$_VENV_PY" -m pip install --upgrade pip > "$_PIP_LOG" 2>&1 || true
    # v1.4.92: the requirements need Python 3.10+. An older venv keeps the
    # packages it has, and the backend keeps running on them.
    if ! "$_VENV_PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        _PIP_FAILED=1
        rm -f "$_PIP_LOG"
        echo -e "  ${YELLOW}⚠ Python $("$_VENV_PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null) — the packages need 3.10 or newer, so they were NOT updated${NC}"
        echo -e "  ${DIM}    The backend keeps the packages it already had. Install Python 3.10+, then run setup again.${NC}"
    elif _as_user "$_VENV_PY" -m pip install -r requirements.txt >> "$_PIP_LOG" 2>&1; then
        rm -f "$_PIP_LOG"
        echo -e "  ${GREEN}✓ Python packages updated${NC}"
    else
        _PIP_FAILED=1
        echo -e "  ${YELLOW}⚠ Python packages NOT updated — the backend keeps the packages it already had${NC}"
        _PIP_PAT="error|denied|No space|bad interpreter|not found"
        if grep -qiE "$_PIP_PAT" "$_PIP_LOG"; then
            grep -iE "$_PIP_PAT" "$_PIP_LOG" | tail -6
        else
            tail -6 "$_PIP_LOG"
        fi
        echo -e "  ${DIM}    Full log: $TOOLKIT_DIR/$_PIP_LOG${NC}"
    fi
else
    echo -e "  ${YELLOW}⚠ venv not found — run sudo ./setup.sh first${NC}"
    exit 1
fi

# ── Detect setup mode (skip frontend for Type 3) ─────────────────────────
SETUP_MODE=""
if [ -f "config/setup.json" ]; then
    SETUP_MODE=$(python3 -c "
import json, sys
try:
    d = json.load(open('config/setup.json'))
    print(d.get('setup_mode', ''))
except:
    print('')
" 2>/dev/null)
fi

# ── fail2ban filter migration (v1.4.4) ───────────────────────────────────────
# The old filter matched a web-server access log line. Since the dashboard moved
# from werkzeug to cheroot there is no access log, so the jail loaded, reported
# zero bans and detected nothing at all — worse than having no jail, because it
# looked like protection. Replace it with one that matches the line the
# application writes itself.
_F2B_FILTER="/etc/fail2ban/filter.d/mysterium-dashboard.conf"
if [ -f "$_F2B_FILTER" ] && grep -q '401' "$_F2B_FILTER" 2>/dev/null; then
    echo -e "  Updating fail2ban filter (the old one could not match anything)..."
    $SUDO tee "$_F2B_FILTER" > /dev/null << 'F2B_MIG_EOF'
[Definition]
failregex = ^.*Auth failed from <HOST>\s.*$
ignoreregex =
F2B_MIG_EOF
    if $SUDO systemctl reload fail2ban 2>/dev/null || $SUDO systemctl restart fail2ban 2>/dev/null; then
        sleep 2
        if $SUDO fail2ban-client status 2>/dev/null | grep -q "mysterium-dashboard"; then
            echo -e "  ${GREEN}✓ fail2ban filter updated — jail active${NC}"
        else
            echo -e "  ${YELLOW}⚠ Filter updated but the jail is not loaded${NC}"
            echo -e "  ${DIM}    Check: sudo journalctl -u fail2ban -n 20${NC}"
        fi
    else
        echo -e "  ${YELLOW}⚠ Filter updated but fail2ban could not be reloaded${NC}"
    fi
fi

# ── Rebuild frontend ──────────────────────────────────────────────────────
# R8 (v1.4.87): setup.json stores the mode by name ("lightweight"); comparing
# with "3" never matched, so a backend-only install rebuilt the frontend anyway.
if [ "$SETUP_MODE" = "3" ] || [ "$SETUP_MODE" = "lightweight" ]; then
    echo -e "  ${DIM}No web dashboard on this install (no usable Node.js) — skipping the frontend build${NC}"
elif command -v npm &>/dev/null && [ -d ".build" ]; then
    echo -e "  Rebuilding frontend..."
    cp .build/package.json .build/package-lock.json .build/vite.config.js .build/postcss.config.js .build/tailwind.config.js .build/index.html . 2>/dev/null || true
    rm -rf dist_new/ 2>/dev/null || true   # leftover from versions before v1.4.49
    # Disable set -e for npm — warnings produce non-zero exit but build can still succeed
    set +e
    # npm install output used to go to /dev/null. On one install the esbuild binary
    # crashed with SIGSEGV during install, so vite was never unpacked and the build
    # then failed with "Cannot find module .../vite.js". The six lines printed below
    # described that missing module — the actual cause was in the discarded output.
    mkdir -p logs
    # v1.4.87: a ~/.npm left root-owned by an earlier setup run as root made
    # every npm install here fail with EACCES. Hand it back first.
    if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ] \
       && [ -d "$_REAL_HOME/.npm" ] && [ -n "$(find "$_REAL_HOME/.npm" ! -user "$SUDO_USER" -print -quit 2>/dev/null || true)" ]; then
        chown -R "$SUDO_USER:" "$_REAL_HOME/.npm" 2>/dev/null \
            && echo -e "  ${DIM}  ~/.npm handed back to $SUDO_USER (an earlier run as root owned it)${NC}"
    fi
    _NPM_LOG="logs/npm_install.log"
    # v1.4.92: npm ci installs exactly the versions in package-lock.json. The
    # build tool needs Node.js 20.19+ or 22.12+; an older one keeps the last build.
    _NODE_V=$(node --version 2>/dev/null | sed -n 's/^v\([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1 \2/p')
    read -r _NMAJ _NMIN <<< "$_NODE_V"
    if [ -n "$_NMAJ" ] && { [ "$_NMAJ" -ge 23 ] || { [ "$_NMAJ" -eq 22 ] && [ "$_NMIN" -ge 12 ]; } \
         || { [ "$_NMAJ" -eq 20 ] && [ "$_NMIN" -ge 19 ]; }; }; then
        _as_user npm ci --no-audit --no-fund > "$_NPM_LOG" 2>&1
        _NPM_RC=$?
        BUILD_OUT=$(_as_user npm run build 2>&1)
    else
        _NPM_RC=0
        BUILD_OUT="Node.js $(node --version 2>/dev/null) is too old for the dashboard build — it needs 20.19+ or 22.12+. Run setup again, or install Node.js 22 or newer."
    fi
    set -e
    if [ "$_NPM_RC" -ne 0 ] && ! echo "$BUILD_OUT" | grep -q "built in"; then
        echo -e "  ${YELLOW}⚠ npm install failed (exit $_NPM_RC) — the build below could not use fresh packages${NC}"
        # v1.4.47: a pipeline's status is tail's, so "grep | tail || tail" never
        # fell back and showed nothing when grep matched nothing.
        if grep -qiE "error|SIGSEGV|EACCES|ENOSPC" "$_NPM_LOG"; then
            grep -iE "error|SIGSEGV|EACCES|ENOSPC" "$_NPM_LOG" | tail -8
        else
            tail -8 "$_NPM_LOG"
        fi
        echo -e "  ${DIM}    Full log: $TOOLKIT_DIR/$_NPM_LOG${NC}"
    fi
    if [ -f "dist/index.html" ] && echo "$BUILD_OUT" | grep -q "built in"; then
        # Vite builds straight into dist/. The rename-and-swap that stood here
        # did nothing useful, and a failed second mv would have left no dist/ at
        # all under a "Frontend rebuilt" line. Removed in v1.4.49.
        rm -f "$_NPM_LOG"
        echo -e "  ${GREEN}✓ Frontend rebuilt${NC}"
    else
        # v1.4.4: this used to report success whenever dist/index.html existed,
        # even when the build had failed — so a stale bundle kept being served and
        # new UI features appeared to be missing with no error anywhere. The most
        # common cause is dist/ being owned by root while the build runs as the
        # service user, which fails with EACCES.
        echo -e "  ${YELLOW}⚠ Frontend build FAILED — the dashboard still serves the previous build${NC}"
        echo "$BUILD_OUT" | tail -6
        if echo "$BUILD_OUT" | grep -q "EACCES"; then
            echo -e "  ${YELLOW}    Permission problem on dist/. Fix with:${NC}"
            echo -e "  ${DIM}    sudo chown -R \$USER: $TOOLKIT_DIR/dist${NC}"
        fi
        [ -s "$_NPM_LOG" ] && echo -e "  ${DIM}    npm install log: $TOOLKIT_DIR/$_NPM_LOG${NC}"
    fi
    rm -f vite.config.js postcss.config.js tailwind.config.js package.json package-lock.json index.html
else
    echo -e "  ${YELLOW}⚠ npm not found — frontend not rebuilt${NC}"
fi

# ── Ownership after this run (v1.4.48) ────────────────────────────────────
# Safety net for _as_user. If this run, as root on the operator's behalf, still
# left something in the repository owned by root, correct it and say so plainly:
# it means a step here writes as root that should not, and that is a bug to report.
if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    _late=$(find "$TOOLKIT_DIR/.git" "$TOOLKIT_DIR/dist" "$TOOLKIT_DIR/venv" "$TOOLKIT_DIR/node_modules" \
                 -maxdepth 2 ! -user "$SUDO_USER" -print -quit 2>/dev/null) || true
    if [ -n "$_late" ]; then
        for _d in .git dist venv node_modules; do
            [ -e "$TOOLKIT_DIR/$_d" ] && chown -R "$SUDO_USER:" "$TOOLKIT_DIR/$_d" 2>/dev/null
        done
        echo -e "  ${YELLOW}⚠ This run left files owned by root (first: ${_late#$TOOLKIT_DIR/}) — corrected.${NC}"
        echo -e "  ${DIM}    Please report this: a step in update.sh still writes as root.${NC}"
    fi
fi

# ── Executable bits ───────────────────────────────────────────────────────
# A file copied by hand out of a browser download loses its executable bit, and
# git does not restore it on a file that is already tracked. bin/node_update.sh
# is invoked through sudo, so a missing bit shows up as a permission error with
# no obvious cause.
chmod +x "$TOOLKIT_DIR"/bin/*.sh 2>/dev/null || true
chmod +x "$TOOLKIT_DIR"/*.sh 2>/dev/null || true

# ── v1.4.93: remove the host tuning the toolkit no longer has ──────────────
# The CPU governor, CPU load balancing (RPS, irqbalance), the auto-RPS watcher and
# BBR left the toolkit. What older versions wrote for them is removed here: their
# own scripts and units, and the lines and files they persisted. Nothing is
# changed live — no sysctl, no governor, no node restart. Active values stay
# until the machine restarts; then the system's defaults apply. A file without
# the toolkit's header, or one that was changed by hand, stays where it is.
# irqbalance and cpupower stay installed: they are ordinary packages.
_tk_retired_tuning() {
    command -v systemctl >/dev/null 2>&1 || return 0
    { [ "$(id -u)" -eq 0 ] || $SUDO -n true 2>/dev/null; } || return 0
    local done_list="" kept_list="" u f changed=0

    for u in mysterium-rps-watcher.timer mysterium-rps-watcher.service mysterium-cpu-governor.service; do
        if [ -f "/etc/systemd/system/$u" ]; then
            $SUDO systemctl disable --now "$u" >/dev/null 2>&1 || true
            $SUDO rm -f "/etc/systemd/system/$u" && done_list="$done_list $u" && changed=1
        fi
    done
    for f in /usr/local/bin/mysterium-rps-watcher.sh /usr/local/bin/mysterium-cpu-governor.sh; do
        [ -f "$f" ] && $SUDO rm -f "$f" && done_list="$done_list $f"
    done

    # Governor files from before v1.4.40 had no header: only the exact content.
    _tk_rm_exact() {
        [ -f "$1" ] || return 0
        if [ "$(cat "$1" 2>/dev/null)" = "$2" ]; then
            $SUDO rm -f "$1" && done_list="$done_list $1"
        else
            kept_list="$kept_list $1"
        fi
    }
    _tk_rm_exact /etc/default/cpupower 'GOVERNOR=performance'
    _tk_rm_exact /etc/default/cpufrequtils 'GOVERNOR="performance"'
    _tk_rm_exact /etc/local.d/myst-governor.start '#!/bin/sh
for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo performance > "$g" 2>/dev/null; done'

    # BBR: the two lines in the toolkit's own sysctl file, and tcp_bbr at boot.
    local sc=/etc/sysctl.d/99-mysterium-node.conf
    if [ -f "$sc" ] && head -3 "$sc" | grep -q 'Mysterium Node Toolkit' \
       && grep -qE '^[[:space:]]*net\.(ipv4\.tcp_congestion_control|core\.default_qdisc)[[:space:]]*=' "$sc"; then
        $SUDO sed -i -E '/^[[:space:]]*net\.(ipv4\.tcp_congestion_control|core\.default_qdisc)[[:space:]]*=/d' "$sc" \
            && done_list="$done_list BBR-lines-in-$sc"
        if [ "$(cat /etc/modules-load.d/tcp_bbr.conf 2>/dev/null)" = "tcp_bbr" ]; then
            $SUDO rm -f /etc/modules-load.d/tcp_bbr.conf && done_list="$done_list /etc/modules-load.d/tcp_bbr.conf"
        fi
        if [ -f /etc/modules ] && grep -qx 'tcp_bbr' /etc/modules; then
            $SUDO sed -i '/^tcp_bbr$/d' /etc/modules && done_list="$done_list tcp_bbr-in-/etc/modules"
        fi
    fi

    # The NIC boot script keeps its ethtool lines; the RPS part goes.
    local bs=/usr/local/bin/mysterium-rps-setup.sh
    if [ -f "$bs" ] && head -3 "$bs" | grep -q 'Mysterium Node Toolkit' && grep -q 'rps_cpus' "$bs"; then
        local iface eth
        iface=$(sed -n 's/^IFACE="\([A-Za-z0-9_.:-]*\)".*/\1/p' "$bs" | head -1)
        eth=$(grep -E '^[[:space:]]*ethtool -[CK] ' "$bs" | sed -e 's/^[[:space:]]*//' -e "s/\\\$IFACE/$iface/g")
        if [ -n "$eth" ]; then
            printf '%s\n' '#!/bin/bash' '# Mysterium Node Toolkit — NIC tuning (runs at boot)' "$eth" \
                | $SUDO tee "$bs.new" >/dev/null && $SUDO chmod 755 "$bs.new" && $SUDO mv -f "$bs.new" "$bs" \
                && done_list="$done_list RPS-lines-in-$bs"
        else
            $SUDO systemctl disable mysterium-rps-tuning.service >/dev/null 2>&1 || true
            $SUDO rm -f "$bs" /etc/systemd/system/mysterium-rps-tuning.service \
                && done_list="$done_list $bs mysterium-rps-tuning.service" && changed=1
        fi
    fi

    [ "$changed" = 1 ] && $SUDO systemctl daemon-reload >/dev/null 2>&1
    # Silent when there was nothing to remove: this runs on every update.
    if [ -n "$done_list" ]; then
        echo -e "  Removed toolkit tuning no longer used (active values stay until the next reboot):"
        echo -e "  ${DIM}  ${done_list# }${NC}"
        [ -n "$kept_list" ] && echo -e "  ${DIM}  Left in place, changed since the toolkit wrote it:${kept_list}${NC}"
    fi
    return 0
}
_tk_retired_tuning

# ── System pieces: unit, helper, sudoers, auto-update timer (v1.4.87) ──────
# One definition for setup.sh, update.sh and start.sh, in bin/system_units.sh.
# Sourced here, after the pull, so this run uses the version it just fetched.
# shellcheck source=bin/system_units.sh
. "$TOOLKIT_DIR/bin/system_units.sh"

# The unit is rewritten only when the install has one: autostart stays the
# operator's choice (setup.sh turns it on for a new install).
if [ -f "$TK_SERVICE_FILE" ]; then
    echo -e "  Updating systemd service..."
    tk_write_unit
    echo -e "  ${GREEN}✓ Systemd service updated${NC}"
fi

# ── Migrate: move toolkit jail from jail.local block → standalone jail.d file ──
# Older versions wrote a managed block into jail.local. We now use an isolated
# jail.d file that cannot conflict with a user's jail.local. Strip the old block;
# the jail.d file itself is (re)written by the backend/setup when fail2ban is used.
_F2B_LOCAL="/etc/fail2ban/jail.local"
_BLOCK_START="# --- Mysterium Toolkit managed jails ---"
_BLOCK_END="# --- End Mysterium Toolkit ---"
# v1.4.49: read without sudo. jail.local is world-readable, and grep is not in
# the NOPASSWD list, so `sudo grep` asked for the password on every update of a
# machine that has a jail.local — to find a block that was removed long ago.
# sudo is used only when the file cannot be read, and then non-interactively.
# The removal itself still needs root and happens at most once.
_F2B_HAS_BLOCK=0
if [ -f "$_F2B_LOCAL" ]; then
    if [ -r "$_F2B_LOCAL" ]; then
        grep -qF "$_BLOCK_START" "$_F2B_LOCAL" 2>/dev/null && _F2B_HAS_BLOCK=1
    else
        ${SUDO:+$SUDO -n} grep -qF "$_BLOCK_START" "$_F2B_LOCAL" 2>/dev/null && _F2B_HAS_BLOCK=1
    fi
fi
if [ "$_F2B_HAS_BLOCK" -eq 1 ]; then
    # The success line used to print even when sed failed (|| true).
    if $SUDO sed -i "/$_BLOCK_START/,/$_BLOCK_END/d" "$_F2B_LOCAL" 2>/dev/null; then
        $SUDO fail2ban-client reload >/dev/null 2>&1 || true
        echo -e "  ${GREEN}✓ Migrated: moved toolkit jail out of jail.local (now in jail.d)${NC}"
    else
        echo -e "  ${YELLOW}⚠ The old toolkit block in $_F2B_LOCAL could not be removed${NC}"
        echo -e "  ${DIM}    sudo sed -i '/$_BLOCK_START/,/$_BLOCK_END/d' $_F2B_LOCAL${NC}"
    fi
fi

# ── Helper, sudoers and the auto-update timer — always, regardless of autostart ──
tk_install_helper || true
tk_write_sudoers || true
tk_write_update_timer || true

# ── Restart backend ───────────────────────────────────────────────────────
echo
echo -e "  Restarting backend..."
# U2 (v1.4.87): the port this install really serves on, not always 5000, and
# only this install's own backend is stopped — never "whatever listens there".
_DASH_PORT=$(python3 -c 'import json,sys
try:
    print(int(json.load(open(sys.argv[1])).get("dashboard_port", 5000)))
except Exception:
    print(5000)' "$TOOLKIT_DIR/config/setup.json" 2>/dev/null) || _DASH_PORT=5000
case "$_DASH_PORT" in ''|*[!0-9]*) _DASH_PORT=5000 ;; esac
_port_busy() { ss -tln 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${_DASH_PORT}\$"; }
_own_backend_pids() {
    local _p _c _w
    for _p in $(pgrep -f 'backend/app.py' 2>/dev/null); do
        _c=$(tr '\0' ' ' < "/proc/$_p/cmdline" 2>/dev/null)
        _w=$(readlink "/proc/$_p/cwd" 2>/dev/null)
        case "$_c $_w" in *"$TOOLKIT_DIR"*) echo "$_p" ;; esac
    done
}
$SUDO systemctl stop mysterium-toolkit 2>/dev/null || true
# Wait and handle auto-restart: backend exits with code 1 on SIGTERM which triggers
# Restart=on-failure after RestartSec (10s). Detect and stop any auto-restart.
_wait=0
while [ $_wait -lt 20 ]; do
    sleep 1
    _wait=$((_wait + 1))
    if systemctl is-active --quiet mysterium-toolkit 2>/dev/null; then
        $SUDO systemctl stop mysterium-toolkit 2>/dev/null || true
    fi
    if ! _port_busy; then
        break
    fi
done
# A backend of this install started without systemd (start.sh, an earlier
# update): SIGTERM, then SIGKILL only if it is still there.
_OWN=$(_own_backend_pids || true)
if [ -n "$_OWN" ]; then
    kill $_OWN 2>/dev/null || true
    sleep 3
    for _p in $_OWN; do kill -0 "$_p" 2>/dev/null && kill -9 "$_p" 2>/dev/null; done
fi
_port_wait=0
while _port_busy && [ $_port_wait -lt 15 ]; do
    sleep 1
    _port_wait=$((_port_wait + 1))
done
if _port_busy; then
    echo -e "  ${YELLOW}⚠ Port ${_DASH_PORT} is still in use by another program — the backend may not start${NC}"
    echo -e "  ${DIM}    sudo ss -tlnp | grep ':${_DASH_PORT} '${NC}"
fi
# An install without autostart has no unit. The stop above still killed the
# backend that start.sh had launched, so starting only through systemd left the
# dashboard down after every update, with nothing but "Unit not found" to show
# for it — and after an unattended run of the auto-update timer, not even that.
_HAS_UNIT=false
if [ -f "/etc/systemd/system/mysterium-toolkit.service" ] \
   || systemctl list-unit-files 2>/dev/null | grep -q '^mysterium-toolkit\.service'; then
    _HAS_UNIT=true
fi

if [ "$_HAS_UNIT" = true ]; then
    $SUDO systemctl reset-failed mysterium-toolkit 2>/dev/null || true
    $SUDO systemctl start mysterium-toolkit
    sleep 3
    if systemctl is-active --quiet mysterium-toolkit 2>/dev/null; then
        echo -e "  ${GREEN}✓ Backend restarted via systemd${NC}"
    else
        echo -e "  ${RED}✗ Backend failed to restart — check: journalctl -u mysterium-toolkit -n 20${NC}"
    fi
else
    # Same launch start.sh uses, including its PID file, so the menu keeps
    # recognising the process it did not start itself.
    echo -e "  ${DIM}No systemd service on this install — starting the backend directly${NC}"
    mkdir -p "$TOOLKIT_DIR/logs"
    _PY_BIN="$TOOLKIT_DIR/venv/bin/python"
    [ -x "$_PY_BIN" ] || _PY_BIN=$(command -v python3 || command -v python)
    # U3 (v1.4.87): as the operator, never as root. update.sh re-runs itself as
    # root, and the backend it started here ran as root — writing root-owned
    # databases the service (as the operator) then could not open.
    touch "$TOOLKIT_DIR/logs/backend.log" "$TOOLKIT_DIR/logs/backend.console.log"
    _RUN_AS=()
    if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        chown "$SUDO_USER:" "$TOOLKIT_DIR/logs" "$TOOLKIT_DIR/logs/backend.log" "$TOOLKIT_DIR/logs/backend.console.log" 2>/dev/null || true
        if command -v setpriv >/dev/null 2>&1; then
            # setpriv execs: $! is the backend itself, which start.sh relies on.
            _RUN_AS=(setpriv --reuid="$SUDO_USER" --regid="$(id -g "$SUDO_USER")" --init-groups env HOME="$_REAL_HOME")
        else
            _RUN_AS=(sudo -u "$SUDO_USER" env HOME="$_REAL_HOME")
        fi
    fi
    # No subshell around this: $! inside one reports the subshell's own child,
    # not the backend, and start.sh then reads a PID file pointing at a process
    # that is not the dashboard. update.sh already runs from TOOLKIT_DIR.
    # 9<&-: the backend must not inherit the update lock (v1.4.70), or it would
    # hold it for as long as it runs and refuse every later update.
    # Console output to its own file: the backend writes backend.log itself.
    nohup "${_RUN_AS[@]}" "$_PY_BIN" backend/app.py > "$TOOLKIT_DIR/logs/backend.console.log" 2>&1 9<&- &
    _NEW_PID=$!
    echo "$_NEW_PID" > "$TOOLKIT_DIR/logs/.backend.pid"
    sleep 5
    if [ -n "$_NEW_PID" ] && kill -0 "$_NEW_PID" 2>/dev/null; then
        echo -e "  ${GREEN}✓ Backend restarted (PID $_NEW_PID)${NC}"
        echo -e "  ${DIM}    Enable autostart from ./start.sh so it also survives a reboot${NC}"
    else
        rm -f "$TOOLKIT_DIR/logs/.backend.pid"
        echo -e "  ${RED}✗ Backend failed to start — check: tail -20 $TOOLKIT_DIR/logs/backend.console.log${NC}"
    fi
fi

echo
echo -e "${GREEN}✓ Update complete — v${NEW_VERSION}${NC}"
if [ "${_PIP_FAILED:-0}" = "1" ]; then
    echo -e "  ${YELLOW}⚠ except the Python packages — see $TOOLKIT_DIR/logs/pip_install.log${NC}"
fi
echo
