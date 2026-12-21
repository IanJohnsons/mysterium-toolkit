import React, { useState, useEffect, useCallback, useRef } from 'react';
import { AlertCircle, CheckCircle2, Zap, Activity, Shield, Terminal, Wifi, Database, RefreshCw, Eye, Heart } from 'lucide-react';
import DataManager from './components/DataManager';

// ============ ERROR BOUNDARY ============
// Catches any render crash in child components and shows a recoverable error screen
// instead of a blank white page. Critical for production server deployments.
class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, info: null };
  }
  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }
  componentDidCatch(error, info) {
    this.setState({ info });
    console.error('[Mysterium Dashboard] Render error:', error, info);
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white flex items-center justify-center p-6">
          <div className="max-w-lg text-center">
            <div className="inline-block p-4 rounded-lg bg-red-500/10 border border-red-500/30 mb-6">
              <AlertCircle className="w-8 h-8 text-red-400" />
            </div>
            <h1 className="text-2xl font-bold mb-3">Dashboard Error</h1>
            <p className="text-slate-400 mb-4 text-sm">
              A component failed to render. This is usually caused by unexpected data
              from the backend or a connection issue.
            </p>
            {this.state.error && (
              <div className="bg-slate-900/60 border border-slate-700 rounded p-3 mb-6 text-left">
                <p className="text-xs font-mono text-red-300 break-all">{String(this.state.error)}</p>
              </div>
            )}
            <div className="flex gap-3 justify-center">
              <button
                onClick={() => { this.setState({ hasError: false, error: null, info: null }); }}
                className="px-5 py-2 bg-emerald-500 hover:bg-emerald-600 text-white rounded font-semibold transition text-sm"
              >
                Try Again
              </button>
              <button
                onClick={() => window.location.reload()}
                className="px-5 py-2 bg-slate-700 hover:bg-slate-600 text-white rounded font-semibold transition text-sm"
              >
                Reload Page
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}


// Semantic colors are NEVER overridden by any theme:
//   green / red / yellow / amber  →  ok / error / warning / caution (health, temps, scores)
//   rose                          →  System Health section identity (heart icon)
//
// Themed color families (3 distinct roles per theme):
//   accent    → primary identity    (replaces emerald) — main metrics, primary buttons, badges
//   secondary → supporting data     (replaces blue)    — month panels, session counts, persist
//   highlight → live / active       (replaces cyan)    — tunnels, consumer IDs, live counters
//   fleet     → fleet section       (replaces violet + purple)
//
// Each slot uses a DIFFERENT color family so the dashboard has visual depth, not a flat palette.

const THEMES = {
  // ── Default ─ emerald green ──────────────────────────────────────────────
  emerald: {
    name: 'Emerald',
    dot:  '#34d399',
    accent:    null,
    secondary: { c200:'226 232 240', c300:'203 213 225', c400:'148 163 184', c500:'100 116 139', c600:' 71  85 105' },
    highlight: null,
    fleet:     null,
    bg: null,
  },

  // ── Cyber ─ deep-space synthwave ─ cyan / sky / blue / indigo ───────────
  cyber: {
    name: 'Cyber',
    dot:  '#22d3ee',
    accent:    { c200:'165 243 252', c300:'103 232 249', c400:' 34 211 238', c500:'  6 182 212', c600:'  8 145 178' }, // cyan
    secondary: { c200:'186 230 253', c300:'125 211 252', c400:' 56 189 248', c500:' 14 165 233', c600:'  2 132 199' }, // sky
    highlight: { c200:'191 219 254', c300:'147 197 253', c400:' 96 165 250', c500:' 59 130 246', c600:' 37  99 235' }, // blue
    fleet:     { c200:'199 210 254', c300:'165 180 252', c400:'129 140 248', c500:' 99 102 241', c600:' 79  70 229' }, // indigo
    bg: ['#050e18','#0a1628','#06101e'],
  },

  // ── Sunset ─ desert dusk ─ orange / amber / yellow / red-orange ─────────
  sunset: {
    name: 'Sunset',
    dot:  '#fb923c',
    accent:    { c200:'254 215 170', c300:'253 186 116', c400:'251 146  60', c500:'249 115  22', c600:'234  88  12' }, // orange
    secondary: { c200:'254 240 138', c300:'253 224  71', c400:'250 204  21', c500:'234 179   8', c600:'202 138   4' }, // yellow
    highlight: { c200:'254 226 226', c300:'252 165 165', c400:'248 113 113', c500:'239  68  68', c600:'220  38  38' }, // red
    fleet:     { c200:'217 249 157', c300:'190 242 100', c400:'163 230  53', c500:'132 204  22', c600:'101 163  13' }, // lime
    bg: ['#170c05','#1c1008','#120a04'],
  },

  // ── Violet ─ deep purple ─ violet / purple / indigo / blue ──────────────
  violet: {
    name: 'Violet',
    dot:  '#a78bfa',
    accent:    { c200:'221 214 254', c300:'196 181 253', c400:'167 139 250', c500:'139  92 246', c600:'124  58 237' }, // violet
    secondary: { c200:'233 213 255', c300:'216 180 254', c400:'192 132 252', c500:'168  85 247', c600:'147  51 234' }, // purple
    highlight: { c200:'199 210 254', c300:'165 180 252', c400:'129 140 248', c500:' 99 102 241', c600:' 79  70 229' }, // indigo
    fleet:     { c200:'191 219 254', c300:'147 197 253', c400:' 96 165 250', c500:' 59 130 246', c600:' 37  99 235' }, // blue
    bg: ['#0f0a1a','#110c1f','#0d0917'],
  },

  // ── Crimson ─ deep red ─ red / rose-dark / orange-red / amber ───────────
  crimson: {
    name: 'Crimson',
    dot:  '#ef4444',
    accent:    { c200:'254 202 202', c300:'252 165 165', c400:'248 113 113', c500:'239  68  68', c600:'220  38  38' }, // red
    secondary: { c200:'254 215 170', c300:'253 186 116', c400:'251 146  60', c500:'249 115  22', c600:'234  88  12' }, // orange
    highlight: { c200:'254 240 138', c300:'253 224  71', c400:'250 204  21', c500:'234 179   8', c600:'202 138   4' }, // amber
    fleet:     { c200:'254 226 226', c300:'252 165 165', c400:'248 113 113', c500:'239  68  68', c600:'220  38  38' }, // red
    bg: ['#1a0505','#1c0606','#180404'],
  },

  // ── Matrix ─ terminal hacker ─ bright-green / teal / green / cyan ───────
  matrix: {
    name: 'Matrix',
    dot:  '#00ff41',
    accent:    { c200:'180 255 190', c300:' 80 255 110', c400:'  0 255  65', c500:'  0 210  55', c600:'  0 170  45' }, // matrix green
    secondary: { c200:'153 246 228', c300:' 94 234 212', c400:' 45 212 191', c500:' 20 184 166', c600:' 13 148 136' }, // teal
    highlight: { c200:'187 247 208', c300:'134 239 172', c400:' 74 222 128', c500:' 34 197  94', c600:' 22 163  74' }, // green
    fleet:     { c200:'165 243 252', c300:'103 232 249', c400:' 34 211 238', c500:'  6 182 212', c600:'  8 145 178' }, // cyan
    bg: ['#000a00','#001200','#000800'],
  },

  // ── Phosphor ─ retro CRT amber/gold ─ gold / orange / amber / lime ──────
  phosphor: {
    name: 'Phosphor',
    dot:  '#ffb000',
    accent:    { c200:'255 236 100', c300:'255 214   0', c400:'255 191   0', c500:'220 160   0', c600:'180 120   0' }, // gold
    secondary: { c200:'254 215 170', c300:'253 186 116', c400:'251 146  60', c500:'249 115  22', c600:'234  88  12' }, // orange
    highlight: { c200:'254 240 138', c300:'253 224  71', c400:'250 204  21', c500:'234 179   8', c600:'202 138   4' }, // yellow
    fleet:     { c200:'217 249 157', c300:'190 242 100', c400:'163 230  53', c500:'132 204  22', c600:'101 163  13' }, // lime
    bg: ['#0a0800','#0d0a00','#080600'],
  },

  // ── Ghost ─ monochrome ─ slate / zinc ────────────────────────────────────
  ghost: {
    name: 'Ghost',
    dot:  '#94a3b8',
    accent:    { c200:'226 232 240', c300:'203 213 225', c400:'148 163 184', c500:'100 116 139', c600:' 71  85 105' }, // slate
    secondary: { c200:'212 212 216', c300:'161 161 170', c400:'113 113 122', c500:' 82  82  91', c600:' 63  63  70' }, // zinc
    highlight: { c200:'241 245 249', c300:'226 232 240', c400:'203 213 225', c500:'148 163 184', c600:'100 116 139' }, // slate bright
    fleet:     { c200:'228 228 231', c300:'212 212 216', c400:'161 161 170', c500:'113 113 122', c600:' 82  82  91' }, // zinc
    bg: ['#080808','#0a0a0a','#060606'],
  },

  // ── Midnight ─ steel blue dark ─ steel / slate-blue / cobalt / navy ──────
  midnight: {
    name: 'Midnight',
    dot:  '#60a5fa',
    accent:    { c200:'191 219 254', c300:'147 197 253', c400:' 96 165 250', c500:' 59 130 246', c600:' 37  99 235' }, // blue-400
    secondary: { c200:'199 210 254', c300:'165 180 252', c400:'129 140 248', c500:' 99 102 241', c600:' 79  70 229' }, // indigo
    highlight: { c200:'186 230 253', c300:'125 211 252', c400:' 56 189 248', c500:' 14 165 233', c600:'  2 132 199' }, // sky
    fleet:     { c200:'165 243 252', c300:'103 232 249', c400:' 34 211 238', c500:'  6 182 212', c600:'  8 145 178' }, // cyan
    bg: ['#020818','#030c20','#010612'],
  },

  // ── Steel ─ industrial metal ─ zinc / slate / stone / neutral ────────────
  steel: {
    name: 'Steel',
    dot:  '#a1a1aa',
    accent:    { c200:'212 212 216', c300:'161 161 170', c400:'113 113 122', c500:' 82  82  91', c600:' 63  63  70' }, // zinc
    secondary: { c200:'214 211 209', c300:'168 162 158', c400:'120 113 108', c500:' 87  83  78', c600:' 68  64  60' }, // stone
    highlight: { c200:'226 232 240', c300:'203 213 225', c400:'148 163 184', c500:'100 116 139', c600:' 71  85 105' }, // slate
    fleet:     { c200:'191 219 254', c300:'147 197 253', c400:' 96 165 250', c500:' 59 130 246', c600:' 37  99 235' }, // blue accent
    bg: ['#080808','#0c0c0e','#060608'],
  },

  // ── Military ─ olive / army green ─ olive / stone / amber / lime ─────────
  military: {
    name: 'Military',
    dot:  '#84cc16',
    accent:    { c200:'217 249 157', c300:'190 242 100', c400:'163 230  53', c500:'132 204  22', c600:'101 163  13' }, // lime
    secondary: { c200:'254 240 138', c300:'253 224  71', c400:'250 204  21', c500:'234 179   8', c600:'202 138   4' }, // yellow-amber
    highlight: { c200:'214 211 209', c300:'168 162 158', c400:'120 113 108', c500:' 87  83  78', c600:' 68  64  60' }, // stone
    fleet:     { c200:'187 247 208', c300:'134 239 172', c400:' 74 222 128', c500:' 34 197  94', c600:' 22 163  74' }, // green
    bg: ['#060800','#080a00','#050700'],
  },
};

const THEME_KEYS = Object.keys(THEMES);

// ─── Service type labels ────────────────────────────────────────────────────
// Global so any component can use fmtType() without scope issues.
const SERVICE_LABELS = {
  wireguard:     'Public',          // NodeUI: Public service type = wireguard
  dvpn:          'VPN',
  public:        'Public',          // fallback if node ever uses this label
  data_transfer: 'B2B VPN and data transfer',
  scraping:      'B2B Data Scraping',
  quic_scraping: 'B2B Data Scraping',
  noop:          'Noop',
  monitoring:    'Monitoring',
};
const fmtType = (t) => SERVICE_LABELS[t] || t;

// v1.4.7: the node's own updater has four outcomes, not two. Top level on purpose —
// the version block renders in both the fleet branch and the node dashboard, and a
// const declared inside one of those is invisible to the other.
// A fleet master can be proxying a node still on v1.4.6, which sends only the
// boolean, so fall back to it rather than showing nothing.
const selfUpdaterState = (info) => {
  if (info?.self_updater?.state) return info.self_updater.state;
  if (info?.self_updating === true) return 'on';
  if (info?.self_updating === false) return 'off';
  return null;
};

// v1.4.8: one line about the node's own updater, weighted by whether anything is
// actually at stake. Amber only when the node is missing a release it cannot reach
// on its own; otherwise the same fact, stated once, in grey.
//
// v1.4.72: every line checked against the node source (updater/deb/updater.go,
// parse.go, myst-updater.timer). What the updater really does:
//   - it installs APT's candidate, and only when that candidate comes from the
//     Mysterium PPA and is higher than the installed version;
//   - a package not from the PPA (a .deb installed by hand, a custom build) stays
//     the candidate only while its version is higher than the PPA's. Each run
//     then exits with "candidate X is not supplied by the Mysterium node PPA" —
//     but as soon as the PPA has a higher version, the next run installs it.
//     So that case is waiting, not broken, and the line says so. Before this it
//     read "inactive" with a tooltip saying it would never install anything;
//   - without a PPA source in APT every run fails, until the source is added;
//   - the timer fires every 6 to 12 hours (OnUnitActiveSec=6h plus
//     RandomizedDelaySec=6h), not every six.
// Versions are shown with their build suffix: "PPA has 1.39.7, you run 1.39.7"
// hid that one was 1.39.7+build…+<suite> and the other e.g. 1.39.7+custom. A fleet
// master proxying an older node gets no *_full fields and falls back to the short.
//
// Returns null when there is nothing to say, or when a fleet master is proxying a
// node on v1.4.6 that sends no updater state at all.
// tone: 'ok' | 'warn' | 'muted'
const aptFull = (apt, key) => apt?.[key + '_full'] || apt?.[key] || '';

const updaterLine = (info) => {
  const state = selfUpdaterState(info);
  if (!state) return null;

  const apt = info?.apt || {};
  const behind = Boolean(info?.update_available);

  if (state === 'on') {
    if (apt.reason === 'ppa_update_pending') {
      return { tone: 'ok', text: 'node self-updater: on — ' + (apt.candidate || 'a newer version') +
                                 ' is in the PPA, installs on its next run' };
    }
    return { tone: 'ok', text: 'node self-updater: on' };
  }
  if (state === 'failing') {
    if (apt.reason === 'local_package_outranks_ppa') {
      const above = aptFull(apt, 'candidate') || aptFull(apt, 'installed');
      return { tone: 'muted', text: 'node self-updater: on — waiting for a PPA release above ' +
                                    (above || 'the installed package') };
    }
    if (apt.reason === 'no_ppa_source') {
      return { tone: behind ? 'warn' : 'muted',
               text: 'node self-updater: failing every run — no Mysterium PPA in APT' };
    }
    return { tone: behind ? 'warn' : 'muted', text: 'node self-updater: last run failed' };
  }
  if (state === 'absent') {
    return { tone: 'muted', text: 'node self-updater: timer not active' };
  }
  return { tone: 'muted', text: 'node self-updater: off' };
};

const updaterTitle = (info) => {
  const state = selfUpdaterState(info);
  const apt = info?.apt || {};
  const check = ' Check with: journalctl -u myst-updater.service -n 20';
  if (state === 'on') {
    return 'myst-updater.timer runs every 6 to 12 hours. When the Mysterium PPA has a higher myst version than the one installed, it installs it and restarts the node, so the version can change without anyone touching the dashboard.' +
           (apt.reason === 'ppa_update_pending'
             ? ' The PPA has ' + aptFull(apt, 'candidate') + ' now; the next run installs it.'
             : '') +
           ' Disable with MYST_UPDATER_ENABLED=false in /etc/default/myst-updater.';
  }
  if (state === 'failing') {
    if (apt.reason === 'local_package_outranks_ppa') {
      const installed = aptFull(apt, 'installed');
      const candidate = aptFull(apt, 'candidate');
      const ppa = aptFull(apt, 'ppa_version');
      const what = (candidate && candidate !== installed)
        ? 'APT prefers ' + candidate + ', which'
        : 'the installed package' + (installed ? ' (' + installed + ')' : '');
      return 'Waiting, not broken: ' + what + ' does not come from the Mysterium PPA and is newer than the PPA\'s version' +
             (ppa ? ' (' + ppa + ')' : '') +
             ', so each run stops without installing anything. As soon as the PPA has a higher version, the next run installs it and restarts the node.' + check;
    }
    if (apt.reason === 'no_ppa_source') {
      return 'myst-updater.timer runs, but APT on this system has no Mysterium PPA source, so every run stops before it looks at a version. Nothing is installed until the PPA is added.' + check;
    }
    const code = info?.self_updater?.exit_code;
    return 'The last run of myst-updater.service ended with an error' +
           (code !== null && code !== undefined ? ' (exit ' + code + ')' : '') + '.' + check;
  }
  if (state === 'absent') {
    return 'myst-updater.timer is not active on this node: the node is older than 1.39.0, the first release that ships one, or the timer was stopped or disabled. You decide when it changes version.';
  }
  return 'MYST_UPDATER_ENABLED=false in /etc/default/myst-updater: the timer still runs, but each run exits without checking. You decide when it changes version.';
};

// v1.4.72: the "↑ X" badge said "self-updating" whenever the updater was on, also
// while the PPA did not have X yet. Only say so when the PPA carries it.
// Compared on the short version: the GitHub tag has no build suffix.
const updaterBadge = (info) => {
  const latest = info?.latest;
  const state = selfUpdaterState(info);
  const apt = info?.apt;
  const inPpa = Boolean(latest && apt?.ppa_version === latest);
  if (state === 'on' && inPpa) {
    return { suffix: ' — self-updating',
             title: 'Node v' + latest + ' is in the Mysterium PPA; myst-updater.timer installs it on its next run (every 6 to 12 hours) and restarts the node.' };
  }
  // Only claim the PPA lacks it when APT shows a PPA version to compare with.
  if ((state === 'on' || state === 'failing') && apt?.ppa_version) {
    return { suffix: ' available',
             title: 'Node v' + latest + ' is released on GitHub but not in the Mysterium PPA yet. myst-updater.timer installs it once the PPA has it.' };
  }
  return { suffix: ' available', title: 'Mysterium node v' + latest + ' available' };
};

// v1.4.72: the GitHub install button's tooltip, checked against the node source.
// Removed three claims that were not true: that install.sh rejects Parrot and Kali
// (every distribution that is not ubuntu gets the Debian path with the focal suite),
// that a restart settles the unsettled balance regardless of the threshold
// (handleNodeStart() force-settles only channels with Hermeses that are no longer
// active), and that myst-updater keeps failing afterwards (it fails only until the
// PPA has a higher version — which the PPA build of the same release is).
const githubInstallTitle = (info) => {
  const latest = info?.latest || 'this release';
  const state = selfUpdaterState(info);
  const ppaPresent = Boolean(info?.apt?.ppa_version);
  return 'Downloads myst_linux_<arch>.deb from the Mysterium GitHub release, checks its SHA256 against the checksum GitHub publishes, installs it with dpkg and restarts the node. No APT repository is involved.' +
         ((state === 'on' || state === 'failing') && ppaPresent
           ? ' The GitHub package is versioned ' + latest + '; the PPA build of the same release carries a build suffix and ranks higher, so myst-updater installs this release again once the PPA has it and restarts the node a second time.'
           : '');
};

// v1.4.74: a branch chosen on a dashboard is offered as an update, also at the same
// version number (v1.4.68, _toolkit_update_fetch). The node page named the branch;
// the fleet view did not, and read "↑ v1.4.73 available" / "Update 1 node to v1.4.73"
// on a node already running v1.4.73. Top level, used only in the fleet branch, and
// pure so tests/test_v1474_fleet_switch_labels.py can run them.
//
// The branch a toolkit update status will switch to, or null for a plain update.
const toolkitSwitchTarget = (u) => {
  return (u && u.switch_pending && !u.switch_blocked && u.target_branch) ? u.target_branch : null;
};

// The fleet header badge for the master's own install.
const fleetUpdateBadge = (u) => {
  const target = toolkitSwitchTarget(u);
  if (target) {
    return { text: '↑ switch to ' + target + ' · v' + u.latest,
             title: 'Chosen on this dashboard: this install moves to the ' + target + ' branch at the next update. Same version number, different code.' };
  }
  return { text: '↑ v' + u.latest + ' available', title: 'v' + u.latest + ' available' };
};

// The fleet header button. switchTargets: one entry per node the button acts on —
// the branch it switches to, or null for a plain update. ownTarget: the master's
// own switch, used when no node is listed as behind.
const fleetUpdateLabel = (switchTargets, latest, ownTarget) => {
  const n = switchTargets.length;
  if (!n) return ownTarget ? '↑ Switch to ' + ownTarget : '↑ Update All to v' + latest;
  const nodes = n + ' node' + (n !== 1 ? 's' : '');
  const branches = [...new Set(switchTargets)];
  if (branches.length === 1 && branches[0]) return '↑ Switch ' + nodes + ' to ' + branches[0];
  if (switchTargets.some(Boolean)) return '↑ Update ' + nodes;   // mixed: no single version to name
  return '↑ Update ' + nodes + ' to v' + latest;
};

// NAT labels lived inside the node dashboard only, so the fleet cards printed the
// raw value from the node — `prcone` instead of `Port Restricted`. Same mistake as
// fmtType once had. Module level so every view reads the same table.
const NAT_LABEL_MAP = {
  none:      'Open / No NAT',
  fullcone:  'Full Cone',
  rcone:     'Restricted Cone',
  prcone:    'Port Restricted',
  symmetric: 'Symmetric',
};
// An empty value is not "unknown": a node on a public IP does no NAT detection and
// reports nothing. Saying so keeps every fleet card on the same set of rows.
// The `reachable` flag matters — an offline node also reports nothing, and calling
// that "No NAT (public)" states a fact about a machine we could not even contact.
const fmtNat = (n, reachable = true) => {
  const k = String(n || '').toLowerCase();
  if (!k) return reachable ? 'No NAT (public)' : '—';
  return NAT_LABEL_MAP[k] || (k === 'unknown' ? 'Detecting…' : n);
};

// ─── CSS generator ─────────────────────────────────────────────────────────
// Maps each Tailwind color class family → the theme slot that replaces it.
// amber / red / green / yellow / rose are NEVER in this map — they are semantic.
function generateThemeCSS(key) {
  if (key === 'emerald') return ''; // emerald IS the base — no overrides
  const t = THEMES[key];
  if (!t.accent) return '';        // safety guard

  const s = `[data-theme="${key}"]`;

  // Each entry: [tailwindFamily, themeSlot]
  const map = [
    ['emerald', t.accent],
    ['sky',     t.secondary],
    ['cyan',    t.highlight],
    ['violet',  t.fleet],
    ['purple',  t.fleet],
  ];

  // Helper: emit all variants for one color family
  const emit = (fam, slot) => {
    const {c200,c300,c400,c500,c600} = slot;
    return `
  ${s} .text-${fam}-100{color:rgb(${c200})!important}
  ${s} .text-${fam}-200{color:rgb(${c200})!important}
  ${s} .text-${fam}-300{color:rgb(${c300})!important}
  ${s} .text-${fam}-400{color:rgb(${c400})!important}
  ${s} .text-${fam}-400\\/60{color:rgb(${c400}/0.6)!important}
  ${s} .text-${fam}-400\\/80{color:rgb(${c400}/0.8)!important}
  ${s} .hover\\:text-${fam}-100:hover{color:rgb(${c200})!important}
  ${s} .hover\\:text-${fam}-400:hover{color:rgb(${c400})!important}
  ${s} .bg-${fam}-400{background-color:rgb(${c400})!important}
  ${s} .bg-${fam}-500{background-color:rgb(${c500})!important}
  ${s} .bg-${fam}-600{background-color:rgb(${c600})!important}
  ${s} .bg-${fam}-500\\/5{background-color:rgb(${c500}/0.05)!important}
  ${s} .bg-${fam}-500\\/10{background-color:rgb(${c500}/0.1)!important}
  ${s} .bg-${fam}-500\\/20{background-color:rgb(${c500}/0.2)!important}
  ${s} .bg-${fam}-500\\/30{background-color:rgb(${c500}/0.3)!important}
  ${s} .bg-${fam}-500\\/15{background-color:rgb(${c500}/0.15)!important}
  ${s} .bg-${fam}-500\\/25{background-color:rgb(${c500}/0.25)!important}
  ${s} .bg-${fam}-500\\/35{background-color:rgb(${c500}/0.35)!important}
  ${s} .bg-${fam}-500\\/70{background-color:rgb(${c500}/0.7)!important}
  ${s} .group:hover .group-hover\\:bg-${fam}-400{background-color:rgb(${c400})!important}
  ${s} .hover\\:bg-${fam}-500\\/5:hover{background-color:rgb(${c500}/0.05)!important}
  ${s} .hover\\:bg-${fam}-500\\/10:hover{background-color:rgb(${c500}/0.1)!important}
  ${s} .hover\\:bg-${fam}-500\\/20:hover{background-color:rgb(${c500}/0.2)!important}
  ${s} .hover\\:bg-${fam}-500\\/30:hover{background-color:rgb(${c500}/0.3)!important}
  ${s} .hover\\:bg-${fam}-600:hover{background-color:rgb(${c600})!important}
  ${s} .border-${fam}-400{border-color:rgb(${c400})!important}
  ${s} .border-${fam}-500\\/15{border-color:rgb(${c500}/0.15)!important}
  ${s} .border-${fam}-500\\/20{border-color:rgb(${c500}/0.2)!important}
  ${s} .border-${fam}-500\\/30{border-color:rgb(${c500}/0.3)!important}
  ${s} .border-${fam}-500\\/40{border-color:rgb(${c500}/0.4)!important}
  ${s} .border-${fam}-500\\/50{border-color:rgb(${c500}/0.5)!important}
  ${s} .hover\\:border-${fam}-400:hover{border-color:rgb(${c400})!important}
  ${s} .hover\\:border-${fam}-500\\/30:hover{border-color:rgb(${c500}/0.3)!important}
  ${s} .hover\\:border-${fam}-500\\/40:hover{border-color:rgb(${c500}/0.4)!important}
  ${s} .hover\\:border-${fam}-500\\/50:hover{border-color:rgb(${c500}/0.5)!important}
  ${s} .focus\\:border-${fam}-400:focus{border-color:rgb(${c400})!important}
  ${s} .focus\\:border-${fam}-500\\/60:focus{border-color:rgb(${c500}/0.6)!important}
  ${s} .ring-${fam}-500\\/20{--tw-ring-color:rgb(${c500}/0.2)!important}
  ${s} .ring-${fam}-500\\/30{--tw-ring-color:rgb(${c500}/0.3)!important}
  ${s} .from-${fam}-500\\/10{--tw-gradient-from:rgb(${c500}/0.1)!important}
  ${s} .accent-${fam}-500{accent-color:rgb(${c500})!important}`;
  };

  let css = '';
  for (const [fam, slot] of map) {
    css += emit(fam, slot);
  }

  // Background gradient
  const [from, via, to] = t.bg;
  css += `
  ${s}.min-h-screen{background:linear-gradient(to bottom right,${from},${via},${to})!important}
  ${s}{--panel-bg:${t.bg[0]}}`;

  return css;
}

// ─── MobileSortBar ────────────────────────────────────────────────────────────
// ─── CopyableId ────────────────────────────────────────────────────────────
// Displays a full Ethereum address with copy-to-clipboard.
// Click the abbreviated form on ANY device → overlay with full address + copy button.
// Unified behaviour — no hidden hover-only icons.
const CopyableId = ({ id, className = '', label = 'Consumer ID' }) => {
  const [copied, setCopied] = useState(false);
  const [open, setOpen] = useState(false);
  if (!id) return <span className={`text-slate-500 font-mono text-xs ${className}`}>—</span>;
  const short = id.length > 16 ? id.slice(0, 10) + '…' + id.slice(-4) : id;
  const doCopy = (e) => {
    e && e.stopPropagation();
    const ta = document.createElement('textarea');
    ta.value = id;
    ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;pointer-events:none';
    document.body.appendChild(ta);
    ta.focus({ preventScroll: true }); ta.select();
    try { document.execCommand('copy'); } catch (_) {}
    document.body.removeChild(ta);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <>
      <button
        className={`font-mono text-xs text-cyan-300 text-left hover:text-cyan-200 transition-colors ${className}`}
        onClick={(e) => { e.stopPropagation(); setOpen(true); }}
        title="Click to view & copy full ID"
      >{short}</button>
      {open && (
        <div className="fixed inset-0 z-[300] flex items-center justify-center p-5 bg-black/70 backdrop-blur-sm" onClick={() => setOpen(false)}>
          <div className="bg-slate-900 border border-slate-700 rounded-xl p-4 w-full max-w-sm shadow-2xl" onClick={e => e.stopPropagation()}>
            <div className="text-[10px] text-slate-500 uppercase tracking-wider mb-1.5">{label}</div>
            <div className="font-mono text-xs text-cyan-300 break-all leading-relaxed mb-3 select-all">{id}</div>
            <div className="flex gap-2">
              <button onClick={doCopy} className="flex-1 py-2 text-xs bg-slate-800 border border-slate-600/40 rounded-lg hover:bg-slate-700 transition font-semibold text-slate-200">
                {copied ? '✓ Copied!' : '⎘ Copy'}
              </button>
              <button onClick={() => setOpen(false)} className="flex-1 py-2 text-xs bg-slate-800 border border-slate-600/40 rounded-lg hover:bg-slate-700 transition text-slate-400">
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
};

// Compact pill-button sort bar for mobile card views.
// keys = [{ key: 'field_name', label: 'Display' }, ...]
const MobileSortBar = ({ state, setState, keys }) => (
  <div className="sm:hidden flex flex-wrap gap-1.5 mb-2.5 pb-2 border-b border-slate-700/40">
    <span className="text-[10px] text-slate-500 self-center mr-0.5 uppercase tracking-wider">Sort</span>
    {keys.map(({ key, label }) => {
      const active = state.key === key;
      return (
        <button
          key={key}
          onClick={() => setState(prev => ({
            key,
            dir: prev.key === key && prev.dir === 'desc' ? 'asc' : 'desc'
          }))}
          className={`px-2 py-0.5 rounded text-[11px] font-semibold border transition-colors flex items-center gap-1 ${
            active
              ? 'bg-slate-600/70 border-slate-500 text-slate-100'
              : 'bg-slate-800/40 border-slate-700/40 text-slate-400 active:bg-slate-700/50'
          }`}
        >
          {label}
          {active && <span className="text-[9px] leading-none">{state.dir === 'desc' ? '▼' : '▲'}</span>}
        </button>
      );
    })}
  </div>
);

// v1.4.89: Mysterium's own quality thresholds (help.mystnodes.com, "Node service
// quality explained"): 1.8 or higher serves all services, 0.5 or higher still
// carries business (B2B) traffic, and a node without enough data is set to 1.5.
const QUALITY_ALL = 1.8;
const QUALITY_B2B = 0.5;
const QUALITY_HELP = 'Mysterium quality score, 0–3. 1.8 or higher: all services. 0.5–1.8: business (B2B) traffic only. Below 0.5: under both thresholds. A new node without enough data is set to 1.5.';
const qualityClass = (score) => score == null ? 'text-slate-500'
  : score >= QUALITY_ALL ? 'text-green-400'
  : score >= QUALITY_B2B ? 'text-amber-400'
  : 'text-red-400';

// Auto-retry component shown when backend is unreachable (e.g. during update)
const formatDataSize = (mb) => {
  const v = (mb == null || isNaN(mb)) ? 0 : Number(mb);
  if (v >= 1024 * 1024) return `${(v / 1024 / 1024).toFixed(2)} TiB`;
  if (v >= 1024)        return `${(v / 1024).toFixed(2)} GiB`;
  if (v >= 1)           return `${v.toFixed(1)} MB`;
  if (v > 0)            return `${(v * 1024).toFixed(0)} KB`;
  return '0 MB';
};

// Strip the fleet-proxy suffix from a node-aware backend URL.
//
// Cards that show node-bound numbers receive getNodeAwareUrl(), which becomes
// `<base>/fleet/node/<id>/proxy` as soon as a fleet node is selected. That is
// correct for anything the node itself owns. It is wrong for the MYST token
// price: that number comes from a public exchange API via the local backend and
// is identical on every machine. Asking a remote node for it routed the request
// through the fleet proxy, whose allow-list does not contain `myst-price`, so
// the proxy answered 403 — swallowed by an empty .catch(). The result was
// "fiat value loading…" forever on every fleet node, with nothing logged.
const localBase = (url) => (url || '').replace(/\/fleet\/node\/[^/]+\/proxy$/, '');

// WireGuard adds a fixed header to every packet: 20 bytes IPv4 + 8 UDP +
// 16 WireGuard + 16 Poly1305 tag. The myst interfaces run at MTU 1420, so the
// real transport overhead is that header over the payload — about 4.2%.
const WG_HEADER_BYTES = 60;
const MYST_MTU = 1420;
// v1.4.71: how often the payment errors card re-reads its counts (the backend
// caches them for the same five minutes).
const PAYMENT_ERRORS_POLL_MS = 5 * 60 * 1000;

const countryFlag = (code) => {
  if (!code || code.length !== 2) return '';
  const offset = 127397;
  return String.fromCodePoint(...[...code.toUpperCase()].map(c => c.charCodeAt(0) + offset));
};

const ConsumerCard = ({ c, onHistory }) => (
  <div className={`p-3 rounded border ${c.active_sessions > 0 ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-slate-900/30 border-slate-700/30'}`}>
    <div className="flex items-center justify-between mb-1">
      {onHistory ? (
        <button onClick={() => onHistory(c.consumer_id)}
                title="Click for this wallet's full session history"
                className="font-mono text-xs text-sky-400 hover:text-sky-300 hover:underline truncate text-left min-w-0">
          {c.consumer_id ? `${c.consumer_id.slice(0, 10)}…${c.consumer_id.slice(-4)}` : '—'}
        </button>
      ) : <CopyableId id={c.consumer_id} />}
      <div className="flex items-center gap-2">
        {onHistory && (
          <button onClick={() => onHistory(c.consumer_id)}
                  title="View this wallet's full session history"
                  className="text-[11px] text-sky-400 hover:text-sky-300">history ↗</button>
        )}
        <span className={`text-xs font-semibold ${c.total_earnings > 0 ? 'text-emerald-400' : 'text-slate-500'}`}>
          {c.total_earnings > 0 ? `${(c.total_earnings || 0).toFixed(4)} MYST` : '—'}
        </span>
      </div>
    </div>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-400">
      <span>{countryFlag(c.consumer_country) || '—'}</span>
      {(c.service_types || []).map(st => <span key={st} className="text-slate-300">{fmtType(st)}</span>)}
      <span>{c.sessions}{c.active_sessions > 0 ? ` (${c.active_sessions} live)` : ''}</span>
      <span>{formatDataSize(c.total_data_mb)}</span>
      {c.active_sessions > 0 ? <span className="text-emerald-400">● connected</span> : <span className="text-slate-500">○ offline</span>}
    </div>
  </div>
);

const ConsumerRow = ({ c, onHistory }) => (
  <div className={`grid grid-cols-12 gap-2 text-xs px-3 py-2 rounded border transition ${c.active_sessions > 0 ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-slate-900/30 border-slate-700/30'}`}>
    <div className="col-span-3 min-w-0 flex items-center gap-2">
      {onHistory ? (
        <button onClick={() => onHistory(c.consumer_id)}
                title="Click for this wallet's full session history"
                className="font-mono text-xs text-sky-400 hover:text-sky-300 hover:underline truncate text-left min-w-0">
          {c.consumer_id ? `${c.consumer_id.slice(0, 10)}…${c.consumer_id.slice(-4)}` : '—'}
        </button>
      ) : <CopyableId id={c.consumer_id} />}
      {onHistory && (
        <button onClick={() => onHistory(c.consumer_id)}
                title="View this wallet's full session history"
                className="text-[11px] text-sky-400 hover:text-sky-300 shrink-0">↗</button>
      )}
    </div>
    <div className="col-span-1 text-sm">{countryFlag(c.consumer_country) || '—'}</div>
    <div className="col-span-2 text-slate-300 text-xs truncate">{(c.service_types || []).map(t => fmtType(t)).join(', ') || '—'}</div>
    <div className="col-span-1 text-slate-300">{c.sessions}{c.active_sessions > 0 ? ` (${c.active_sessions} live)` : ''}</div>
    <div className="col-span-2 text-slate-300">{formatDataSize(c.total_data_mb)}</div>
    <div className={`col-span-2 font-semibold ${c.total_earnings > 0 ? 'text-emerald-400' : 'text-slate-500'}`}>
      {c.total_earnings > 0 ? `${(c.total_earnings || 0).toFixed(4)} MYST` : '—'}
    </div>
    <div className="col-span-1">
      {c.active_sessions > 0 ? <span className="text-emerald-400 text-xs">● live</span> : <span className="text-slate-500 text-xs">○</span>}
    </div>
  </div>
);

const SecurityPage = ({ backendUrl, localUrl, authHeaders, firewallData }) => {
  const [f2bJails, setF2bJails] = useState(null);
  // What the jail list deliberately leaves out, so an empty list can explain
  // itself instead of claiming nothing is configured.
  const [f2bInfo, setF2bInfo] = useState({});
  const [f2bRepairing, setF2bRepairing] = useState(false);
  const [f2bRepairMsg, setF2bRepairMsg] = useState('');
  const [f2bLoading, setF2bLoading] = useState(false);
  const [f2bSaving, setF2bSaving] = useState(false);
  const [f2bMsg, setF2bMsg] = useState(null);
  const [f2bInstalled, setF2bInstalled] = useState(null);
  const [f2bRunning, setF2bRunning] = useState(false);
  const [f2bStarting, setF2bStarting] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [editJail, setEditJail] = useState(null);
  const [ufwMsg, setUfwMsg] = useState(null);
  const [ufwRules, setUfwRules] = useState(null);
  const [newRule, setNewRule] = useState({ action:'allow', port:'', proto:'tcp', from:'' });
  const [ufwSaving, setUfwSaving] = useState(false);
  const [editUfwRule, setEditUfwRule] = useState(null); // {index, original, action, port, proto}
  const [f2bManaged, setF2bManaged] = useState(true);
  const [f2bManagedLoading, setF2bManagedLoading] = useState(false);
  const [tailscale, setTailscale] = useState(null);

  const fmtTime = s => { s=parseInt(s); if(s<0) return 'perm'; if(s>=86400) return `${Math.round(s/86400)}d`; if(s>=3600) return `${Math.round(s/3600)}h`; if(s>=60) return `${Math.round(s/60)}m`; return `${s}s`; };

  const loadJails = () => {
    setF2bLoading(true);
    fetch(`${backendUrl}/firewall/fail2ban/jails`, { headers: authHeaders||{} })
      .then(r=>r.json()).then(d=>{
        if (!d.ok && d.error === 'fail2ban not installed') { setF2bInstalled(false); setF2bLoading(false); return; }
        setF2bInstalled(true);
        setF2bRunning(d.running !== false);
        setF2bJails(d.ok ? d.jails : []);
        if (d.ok) setF2bInfo({ external: d.external_jails || [], jailFile: d.jail_file,
                               status: d.status, repairable: d.repairable });
        setF2bLoading(false);
      }).catch(e=>{
        setF2bJails([]); setF2bLoading(false);
        console.warn('fail2ban/jails load failed:', e?.message || e);
      });
  };

  const loadUfw = () => {
    fetch(`${backendUrl}/firewall`, { headers: authHeaders||{} })
      .then(r=>r.json()).then(d=>setUfwRules(d.ufw_rules||[]))
      .catch(()=>setUfwRules([]));
  };
  useEffect(()=>{ loadJails(); loadUfw(); }, [backendUrl]);
  useEffect(()=>{ if(firewallData?.ufw_rules) setUfwRules(firewallData.ufw_rules); }, [firewallData]);
  // Load fail2ban_managed setting once on mount — NOT on firewallData change
  // firewallData refreshes every 5s and would reset the toggle state
  useEffect(()=>{
    fetch(`${localUrl}/settings`, { headers: authHeaders||{} })
      .then(r=>r.json()).then(d=>{ if(typeof d.fail2ban_managed === 'boolean') setF2bManaged(d.fail2ban_managed); }).catch(e => console.warn('/settings failed:', e?.message || e));
  }, [backendUrl]);
  // Tailscale status — update from firewallData when available
  useEffect(()=>{
    if(firewallData?.tailscale) setTailscale(firewallData.tailscale);
  }, [firewallData]);

  const installF2b = () => {
    setInstalling(true);
    fetch(`${localUrl}/system/fail2ban/install`, { method:'POST', headers: authHeaders||{} })
      .then(r=>r.json()).then(d=>{ setInstalling(false); if(d.ok){ loadJails(); } else setF2bMsg({ok:false,text:d.error}); })
      .catch(()=>{ setInstalling(false); setF2bMsg({ok:false,text:'Install failed'}); });
  };

  const repairF2b = () => {
    // The route existed since v1.4.18 with nothing to trigger it: the health
    // check reported repairable and the screen offered no way to act on it.
    setF2bRepairing(true);
    setF2bRepairMsg('');
    fetch(`${backendUrl}/firewall/fail2ban/repair`, { method:'POST', headers: authHeaders||{} })
      .then(r=>r.json()).then(d=>{
        setF2bRepairing(false);
        setF2bRepairMsg(d.ok ? (d.note || 'Jail written and fail2ban reloaded.')
                             : (d.error || 'Repair failed'));
        if (d.ok) setTimeout(loadJails, 1500);
      })
      .catch(e => { setF2bRepairing(false); setF2bRepairMsg(e?.message || 'Repair failed'); });
  };

  const toggleF2b = () => {
    setF2bStarting(true);
    const ep = f2bRunning ? 'stop' : 'start';
    fetch(`${backendUrl}/firewall/fail2ban/${ep}`, { method:'POST', headers: authHeaders||{} })
      .then(r=>r.json()).then(d=>{ setF2bStarting(false); if(d.ok){ setTimeout(loadJails, 1500); } else setF2bMsg({ok:false,text:d.error}); })
      .catch(e=>{
        setF2bStarting(false);
        setF2bMsg({ok:false, text:`Could not reach fail2ban: ${e?.message || e}`});
      });
  };

  const saveJails = (jails) => {
    setF2bSaving(true);
    fetch(`${backendUrl}/firewall/fail2ban/jails`, {
      method:'POST', headers:{...(authHeaders||{}),'Content-Type':'application/json'},
      body: JSON.stringify({ jails })
    }).then(r=>r.json()).then(d=>{
      setF2bSaving(false);
      setF2bMsg(d.ok?{ok:true,text:d.message}:{ok:false,text:d.error});
      if(d.ok){ setEditJail(null); setShowAddJail(false); loadJails(); }
    }).catch(e=>{
      setF2bSaving(false);
      // "Request failed" said nothing about which failure it was. A save that
      // reached the backend and was written can still land here — a broken
      // connection, or a reply that was not JSON — and then the screen reports a
      // failure over a change that succeeded. That happened on a VPS: the jail
      // file held the new values while the card showed an error.
      setF2bMsg({ok:false, text:`Save request failed: ${e?.message || e}. `
                               + `The change may still have been written — reload to check.`});
      console.warn('fail2ban/jails save failed:', e);
    });
  };

  const unban = (jail, ip) => {
    fetch(`${backendUrl}/firewall/fail2ban/unban`, {
      method:'POST', headers:{...(authHeaders||{}),'Content-Type':'application/json'},
      body: JSON.stringify({jail, ip})
    }).then(()=>loadJails()).catch(e => console.warn('/firewall/fail2ban/unban failed:', e?.message || e));
  };

  const ufwAdd = () => {
    if(!newRule.port && !newRule.from) return;
    setUfwSaving(true);
    fetch(`${backendUrl}/firewall/ufw/add`, {
      method:'POST', headers:{...(authHeaders||{}),'Content-Type':'application/json'},
      body: JSON.stringify(newRule)
    }).then(r=>r.json()).then(d=>{
      setUfwSaving(false);
      setUfwMsg(d.ok?{ok:true,text:d.message}:{ok:false,text:d.error});
      if(d.ok){ setNewRule({action:'allow',port:'',proto:'tcp',from:''}); loadUfw(); }
    }).catch(()=>{ setUfwSaving(false); setUfwMsg({ok:false,text:'Failed'}); });
  };

  const ufwDelete = (rule, fromAction, fromIp) => {
    setUfwSaving(true);
    const body = fromIp ? { action: fromAction||'deny', from: fromIp } : { rule };
    fetch(`${backendUrl}/firewall/ufw/delete`, {
      method:'POST', headers:{...(authHeaders||{}),'Content-Type':'application/json'},
      body: JSON.stringify(body)
    }).then(r=>r.json()).then(d=>{
      setUfwSaving(false);
      setUfwMsg(d.ok?{ok:true,text:'Rule deleted'}:{ok:false,text:d.error});
      if(d.ok) loadUfw();
    }).catch(()=>{ setUfwSaving(false); setUfwMsg({ok:false,text:'Failed'}); });
  };

  const inp = 'w-full bg-slate-900 border border-slate-600 rounded px-3 py-2 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50';

  return (
    <div id="security-section" className="border border-violet-500/30 rounded-lg bg-slate-800/20 backdrop-blur mb-6 overflow-hidden">
      <div className="px-5 py-3 border-b border-slate-700/50 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-violet-400">🛡</span>
          <h3 className="text-sm font-semibold tracking-wide text-slate-200">Security Settings</h3>
        </div>
      </div>

      <div className="p-4 space-y-8">

        {/* ── fail2ban ── */}
        <div>
          <div className="flex items-center justify-between mb-4">
            <h4 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">fail2ban</h4>
            {f2bInstalled && (
              <div className="flex items-center gap-2">
                <span className={`text-[10px] px-2 py-0.5 rounded font-medium ${f2bRunning ? 'bg-emerald-500/20 text-emerald-400' : 'bg-red-500/20 text-red-400'}`}>
                  {f2bRunning ? 'running' : 'stopped'}
                </span>
                <button onClick={toggleF2b} disabled={f2bStarting}
                  className={`text-[10px] px-3 py-1 rounded border transition disabled:opacity-50 ${f2bRunning ? 'border-red-500/30 text-red-400 hover:bg-red-500/10' : 'border-emerald-500/30 text-emerald-400 hover:bg-emerald-500/10'}`}>
                  {f2bStarting ? '…' : f2bRunning ? 'Stop' : 'Start'}
                </button>
              </div>
            )}
          </div>

          {f2bMsg && <div className={`mb-3 p-2 rounded text-xs ${f2bMsg.ok?'bg-emerald-500/10 text-emerald-400':'bg-red-500/10 text-red-400'}`}>{f2bMsg.ok?'✓':'✗'} {f2bMsg.text}</div>}

          {f2bInstalled === false ? (
            <div className="p-4 border border-slate-700/40 rounded text-center">
              <p className="text-xs text-slate-400 mb-2">fail2ban is not installed.</p>
              <p className="text-[10px] text-slate-500 mb-4">Protects toolkit dashboard (port 5000) against brute force login attempts.</p>
              <button onClick={installF2b} disabled={installing}
                className="px-5 py-2 text-xs bg-violet-600 hover:bg-violet-700 text-white rounded font-semibold transition disabled:opacity-50">
                {installing ? 'Installing…' : '⬇ Install fail2ban'}
              </button>
            </div>
          ) : f2bLoading ? (
            <p className="text-xs text-slate-500">Loading jails…</p>
          ) : (
            <div className="space-y-2">
              {(f2bJails||[]).length === 0 && (
                <div className="p-3 border border-dashed border-slate-700 rounded text-[10px] text-slate-500 space-y-2">
                  {/* "No jails configured" was true of the toolkit's own file and
                      false of the machine: one VPS ran eleven jails, one of them
                      named mysterium-dashboard, while this box claimed none
                      existed. The list still shows only what the toolkit owns —
                      offering to edit another product's config would be worse —
                      but it now says what it is leaving out. */}
                  <div className="text-center">
                    The toolkit has no jail of its own on this machine.
                  </div>
                  {(f2bInfo.external || []).length > 0 && (
                    <div className="text-center text-slate-600">
                      fail2ban is running {f2bInfo.external.length} jail
                      {f2bInfo.external.length === 1 ? '' : 's'} managed elsewhere
                      ({f2bInfo.external.slice(0, 6).join(', ')}
                      {f2bInfo.external.length > 6 ? '…' : ''}) — those are not shown
                      here and are never modified.
                    </div>
                  )}
                  {f2bInfo.repairable && (
                    <div className="text-center pt-1">
                      <button
                        onClick={repairF2b}
                        disabled={f2bRepairing}
                        className={`px-3 py-1 rounded text-[10px] font-semibold border ${
                          f2bRepairing
                            ? 'border-slate-700 text-slate-600'
                            : 'border-emerald-600/50 text-emerald-300 hover:bg-emerald-600/10'
                        }`}>
                        {f2bRepairing ? 'Writing…' : 'Create the toolkit jail'}
                      </button>
                      <div className="text-slate-600 mt-1">
                        Writes {f2bInfo.jailFile || 'the toolkit jail file'} and reloads fail2ban.
                        Only the toolkit's own file is touched.
                      </div>
                    </div>
                  )}
                  {f2bRepairMsg && (
                    <div className="text-center text-slate-400">{f2bRepairMsg}</div>
                  )}
                </div>
              )}
              {(f2bJails||[]).map(jail => (
                <div key={jail.name} className={`rounded border p-3 ${jail.is_toolkit ? 'border-slate-600 bg-slate-800/30' : 'border-slate-700/30 bg-slate-800/10'}`}>
                  {editJail?.name === jail.name ? (
                    <div>
                      <div className="flex items-center justify-between mb-3">
                        <span className="text-xs font-mono font-semibold text-slate-200">[{jail.name}]</span>
                        <button onClick={()=>setEditJail(null)} className="text-[10px] text-slate-500 hover:text-slate-300">cancel</button>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-3">
                        {[['Max retries','attempts before ban','maxretry',1],['Ban time','seconds (−1 = permanent)','bantime',-1],['Find time','window (s)','findtime',1]].map(([label,hint,key,min])=>(
                          <div key={key}>
                            <label className="block text-[10px] text-slate-400 mb-1">{label} <span className="text-slate-600">— {hint}</span></label>
                            <input type="number" min={min} value={editJail[key]}
                              onChange={e=>{const v=parseInt(e.target.value);setEditJail({...editJail,[key]:isNaN(v)?min:v});}}
                              className={inp} />
                            {key!=='maxretry' && <p className="text-[9px] text-slate-600 mt-0.5">{fmtTime(editJail[key])}</p>}
                          </div>
                        ))}
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-3 mt-1">
                        {/* Port field */}
                        <div>
                          <label className="block text-[10px] text-slate-400 mb-1">Port <span className="text-slate-600">— e.g. 22,80</span></label>
                          <input type="text" value={editJail.port||''} onChange={e=>setEditJail({...editJail,port:e.target.value})} className={inp} />
                        </div>
                        {/* Logpath field — systemd backend: locked; file backend: show detected path */}
                        <div>
                          <label className="block text-[10px] text-slate-400 mb-1">Log path
                            {editJail.backend_type==='systemd' && <span className="text-emerald-600 ml-1">— systemd journal</span>}
                            {editJail.backend_type==='file' && <span className="text-slate-600 ml-1">— detected</span>}
                            {!editJail.backend_type && <span className="text-slate-600 ml-1">— full path to log</span>}
                          </label>
                          {editJail.backend_type==='systemd'
                            ? <input type="text" value="systemd journal (no file needed)" disabled className={inp+' opacity-40 cursor-not-allowed'} />
                            : <input type="text" value={editJail.logpath||''} onChange={e=>setEditJail({...editJail,logpath:e.target.value})}
                                placeholder={{sshd:'/var/log/auth.log','nginx-http-auth':'/var/log/nginx/error.log','nginx-botsearch':'/var/log/nginx/error.log',recidive:'/var/log/fail2ban.log','apache-auth':'/var/log/apache2/error.log'}[editJail.name]||'full path to log'}
                                className={inp} />}
                        </div>
                        {/* Filter field */}
                        <div>
                          <label className="block text-[10px] text-slate-400 mb-1">Filter <span className="text-slate-600">— leeg = jail naam</span></label>
                          <input type="text" value={editJail.filter||''} onChange={e=>setEditJail({...editJail,filter:e.target.value})} className={inp} />
                        </div>
                      </div>
                      <label className="flex items-center gap-2 text-xs text-slate-400 cursor-pointer mb-3">
                        <input type="checkbox" checked={editJail.enabled} onChange={e=>setEditJail({...editJail,enabled:e.target.checked})} className="accent-violet-500" /> Enabled
                      </label>
                      <div className="flex gap-2">
                        <button onClick={()=>{
                          const tkJails = (f2bJails||[]).filter(j=>j.is_toolkit);
                          const exists = tkJails.find(j=>j.name===editJail.name);
                          const updated = exists ? tkJails.map(j=>j.name===editJail.name?{...editJail,is_toolkit:true}:j) : [...tkJails,{...editJail,is_toolkit:true}];
                          saveJails(updated);
                        }} disabled={f2bSaving}
                          className="flex-1 py-2 text-xs bg-violet-600 hover:bg-violet-700 text-white rounded font-semibold transition disabled:opacity-50">
                          {f2bSaving?'Saving…':'✓ Save & reload'}
                        </button>
                        {jail.is_toolkit && <button onClick={()=>{ if(confirm(`Remove [${jail.name}]?`)) saveJails((f2bJails||[]).filter(j=>j.is_toolkit&&j.name!==jail.name)); }}
                          className="px-3 py-2 text-xs bg-red-500/10 border border-red-500/30 hover:bg-red-500/20 text-red-400 rounded transition">Remove</button>}
                      </div>
                    </div>
                  ) : (
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="text-xs font-mono font-semibold text-slate-200">[{jail.name}]</span>
                            <span className={`text-[9px] px-1.5 py-0.5 rounded ${jail.is_toolkit?'bg-violet-500/20 text-violet-400':'bg-slate-600/40 text-slate-400'}`}>{jail.is_toolkit?'toolkit':'external'}</span>
                            <span className={`text-[9px] px-1.5 py-0.5 rounded ${jail.enabled?'bg-emerald-500/10 text-emerald-500':'bg-slate-700 text-slate-500'}`}>{jail.enabled?'enabled':'disabled'}</span>
                          </div>
                          <div className="flex gap-3 mt-1 text-[10px] text-slate-500 flex-wrap">
                            <span>retry: <span className="text-slate-400">{jail.maxretry}×</span></span>
                            <span>ban: <span className="text-slate-400">{fmtTime(jail.bantime)}</span></span>
                            <span>window: <span className="text-slate-400">{fmtTime(jail.findtime)}</span></span>
                            {!jail.is_toolkit && <span className="text-slate-600 text-[9px]">{jail.source_file?.split('/').pop()}</span>}
                          </div>
                          {jail.active_bans > 0 && (
                            <div className="mt-2 space-y-1">
                              <span className="text-[10px] text-amber-400 font-semibold">{jail.active_bans} active ban{jail.active_bans!==1?'s':''}{jail.active_bans>(jail.banned_ips||[]).length?<span className="text-slate-500 font-normal"> — showing {(jail.banned_ips||[]).length}</span>:''}</span>{(jail.total_failed>0||jail.currently_failed>0)&&(<span className="text-[10px] text-slate-500 ml-2">{jail.currently_failed} failing now · {jail.total_failed} total</span>)}
                              {(jail.banned_ips||[]).map(ip => (
                                <div key={ip} className="flex items-center justify-between pl-2">
                                  <span className="text-[10px] font-mono text-red-400/80">{ip}</span>
                                  <button onClick={()=>unban(jail.name,ip)}
                                    className="text-[10px] px-2 py-0.5 border border-slate-700 rounded hover:border-emerald-500/40 hover:text-emerald-400 text-slate-500 transition">unban</button>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                        <div className="flex gap-1 flex-shrink-0">
                          <button onClick={()=>setEditJail({...jail})} className="text-[10px] px-2 py-1.5 border border-slate-600 rounded hover:border-violet-500/40 hover:text-violet-400 text-slate-400 transition">✎</button>
                          {jail.is_toolkit && <button onClick={()=>{ if(confirm(`Remove [${jail.name}]?`)) saveJails((f2bJails||[]).filter(j=>j.is_toolkit&&j.name!==jail.name)); }} className="text-[10px] px-2 py-1.5 border border-slate-700 rounded hover:border-red-500/40 hover:text-red-400 text-slate-600 transition" title="Remove toolkit-managed jail">✕</button>}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              ))}

              <div className="mt-2 p-3 border border-dashed border-slate-700/50 rounded text-[10px] text-slate-600">
                💡 The toolkit only manages the <code className="text-slate-500">mysterium-dashboard</code> jail, in its own file <code className="text-slate-500">/etc/fail2ban/jail.d/zz-mysterium-toolkit.conf</code>. Add other jails wherever you like — <code className="text-slate-500">jail.local</code> or another file in <code className="text-slate-500">jail.d/</code> — the toolkit never reads or writes them.
              </div>
            </div>
          )}
        </div>

        {/* ── fail2ban managed toggle ── */}
        {f2bInstalled !== false && (
          <div className="p-3 bg-slate-800/30 border border-slate-700/40 rounded-lg flex items-center justify-between gap-3">
            <div>
              <div className="text-xs font-semibold text-slate-300 mb-0.5">Toolkit manages fail2ban</div>
              <p className="text-[10px] text-slate-500">
                {f2bManaged
                  ? 'Toolkit writes its own file in jail.d/ — disable if you want it read-only.'
                  : 'Read-only mode — toolkit displays jails but writes nothing.'}
              </p>
            </div>
            <button
              disabled={f2bManagedLoading}
              onClick={async () => {
                setF2bManagedLoading(true);
                try {
                  const r = await fetch(`${localUrl}/settings/fail2ban-managed`, {
                    method: 'POST',
                    headers: { ...(authHeaders||{}), 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled: !f2bManaged }),
                  });
                  const d = await r.json();
                  if (d.success) setF2bManaged(d.fail2ban_managed);
                } catch(e) { console.error('fail2ban-managed toggle failed:', e); }
                finally { setF2bManagedLoading(false); }
              }}
              className={`shrink-0 px-4 py-2 text-xs font-semibold rounded border transition disabled:opacity-40 ${
                f2bManaged
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30 hover:bg-emerald-500/30'
                  : 'bg-slate-600/30 text-slate-400 border-slate-600/40 hover:bg-slate-600/50'
              }`}
            >
              {f2bManagedLoading ? '…' : f2bManaged ? 'Managed: ON' : 'Managed: OFF'}
            </button>
          </div>
        )}

        {/* ── Tailscale ── */}
        <div>
          <div className="flex items-center justify-between mb-3">
            <h4 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">Tailscale</h4>
            {tailscale?.installed && (
              <span className={`text-[10px] px-2 py-0.5 rounded font-medium ${tailscale.running ? 'bg-emerald-500/20 text-emerald-400' : 'bg-yellow-500/20 text-yellow-400'}`}>
                {tailscale.running ? 'connected' : 'not connected'}
              </span>
            )}
          </div>
          {tailscale?.installed ? (
            tailscale.running ? (
              <div className="p-3 bg-slate-800/30 border border-slate-700/40 rounded-lg space-y-2">
                {tailscale.ip && (
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-slate-500">IP</span>
                    <code className="text-emerald-400 font-mono">{tailscale.ip}</code>
                    <span className="text-[10px] text-slate-600">— use this to access dashboard from other devices</span>
                  </div>
                )}
                {tailscale.peers > 0 && (
                  <div className="text-[10px] text-slate-500">{tailscale.peers} peer{tailscale.peers !== 1 ? 's' : ''} in your Tailscale network</div>
                )}
                <div className="text-[10px] text-slate-600">
                  Dashboard via Tailscale: <code className="text-slate-400">http://{tailscale.ip || '100.x.x.x'}:5000</code>
                </div>
                <div className="pt-1 border-t border-slate-700/40">
                  <div className="text-[10px] text-slate-500 mb-1">Optional: hide dashboard from internet (run in terminal)</div>
                  <code className="block text-[10px] text-slate-400 bg-slate-900/50 rounded px-2 py-1 font-mono">sudo ufw deny 5000</code>
                  <code className="block text-[10px] text-slate-400 bg-slate-900/50 rounded px-2 py-1 font-mono mt-1">sudo ufw allow in on tailscale0</code>
                  <div className="text-[9px] text-slate-600 mt-1">⚠ Only do this after confirming Tailscale works — dashboard will only be reachable via Tailscale IP afterwards.</div>
                </div>
              </div>
            ) : (
              <div className="p-3 bg-slate-800/30 border border-yellow-500/20 rounded-lg space-y-2">
                <p className="text-xs text-yellow-400">Tailscale is installed but not connected.</p>
                <p className="text-[10px] text-slate-500">Run the following command to connect:</p>
                <code className="block text-[10px] text-slate-300 bg-slate-900/50 rounded px-2 py-1 font-mono">sudo tailscale up</code>
                <p className="text-[10px] text-slate-600">Open the URL shown and authenticate with your Tailscale account.</p>
              </div>
            )
          ) : (
            <div className="p-4 border border-slate-700/40 rounded text-center">
              <p className="text-xs text-slate-400 mb-1">Tailscale is not installed.</p>
              <p className="text-[10px] text-slate-500 mb-4">Tailscale hides your dashboard from the internet — only reachable via your private Tailscale network.</p>
              <a
                href="https://tailscale.com/download"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-block px-5 py-2 text-xs bg-violet-600 hover:bg-violet-700 text-white rounded font-semibold transition"
              >
                ↗ Install Tailscale
              </a>
              <p className="text-[10px] text-slate-600 mt-3">Or install via CLI menu → Security &amp; Upgrades → Tailscale</p>
            </div>
          )}
        </div>

        {/* ── UFW ── */}
        <div>
          <h4 className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-4">UFW Rules</h4>
          {ufwMsg && <div className={`mb-2 p-2 rounded text-xs ${ufwMsg.ok?'bg-emerald-500/10 text-emerald-400':'bg-red-500/10 text-red-400'}`}>{ufwMsg.ok?'✓':'✗'} {ufwMsg.text}</div>}
          <div className="flex flex-wrap gap-2 mb-4 items-end">
            <div>
              <label className="block text-[10px] text-slate-400 mb-1">Action</label>
              <select value={newRule.action} onChange={e=>setNewRule({...newRule,action:e.target.value})}
                className="bg-slate-900 border border-slate-600 rounded px-2 py-2 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50">
                <option value="allow">allow</option>
                <option value="deny">deny</option>
                <option value="reject">reject</option>
                <option value="limit">limit</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-slate-400 mb-1">Port</label>
              <input type="text" placeholder="e.g. 8080" value={newRule.port} onChange={e=>setNewRule({...newRule,port:e.target.value})}
                className="w-28 bg-slate-900 border border-slate-600 rounded px-3 py-2 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50" />
            </div>
            <div>
              <label className="block text-[10px] text-slate-400 mb-1">Protocol</label>
              <select value={newRule.proto} onChange={e=>setNewRule({...newRule,proto:e.target.value})}
                className="bg-slate-900 border border-slate-600 rounded px-2 py-2 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50">
                <option value="tcp">tcp</option>
                <option value="udp">udp</option>
                <option value="">any</option>
              </select>
            </div>
            <div>
              <label className="block text-[10px] text-slate-400 mb-1">From IP/CIDR <span className="text-slate-600">— optional block</span></label>
              <input type="text" placeholder="e.g. 2.57.122.0/24" value={newRule.from||''} onChange={e=>setNewRule({...newRule,from:e.target.value})}
                className="w-36 bg-slate-900 border border-slate-600 rounded px-3 py-2 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50" />
            </div>
            <button onClick={ufwAdd} disabled={ufwSaving||(!newRule.port&&!newRule.from)}
              className="px-4 py-2 text-xs bg-violet-600 hover:bg-violet-700 text-white rounded font-semibold transition disabled:opacity-50">
              {ufwSaving?'…':'+ Add rule'}
            </button>
          </div>
          <div className="space-y-1 max-h-80 overflow-y-auto">
            {ufwRules === null && <p className="text-xs text-slate-500">Loading…</p>}
            {(ufwRules||[]).length === 0 && ufwRules !== null && <p className="text-[10px] text-slate-600">No UFW rules configured.</p>}
            {(ufwRules||[]).map((rule,i)=>(
              <div key={i} className="bg-slate-900/30 border border-slate-700/30 rounded">
                {editUfwRule?.index === i ? (
                  <div className="p-2">
                    <div className="flex flex-wrap gap-2 items-end mb-2">
                      <div>
                        <label className="block text-[10px] text-slate-400 mb-1">Action</label>
                        <select value={editUfwRule.action} onChange={e=>setEditUfwRule({...editUfwRule,action:e.target.value})}
                          className="bg-slate-900 border border-slate-600 rounded px-2 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50">
                          <option value="allow">allow</option>
                          <option value="deny">deny</option>
                          <option value="reject">reject</option>
                          <option value="limit">limit</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-400 mb-1">Port</label>
                        <input type="text" value={editUfwRule.port} onChange={e=>setEditUfwRule({...editUfwRule,port:e.target.value})}
                          className="w-28 bg-slate-900 border border-slate-600 rounded px-2 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50" />
                      </div>
                      <div>
                        <label className="block text-[10px] text-slate-400 mb-1">Protocol</label>
                        <select value={editUfwRule.proto} onChange={e=>setEditUfwRule({...editUfwRule,proto:e.target.value})}
                          className="bg-slate-900 border border-slate-600 rounded px-2 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-violet-500/50">
                          <option value="tcp">tcp</option>
                          <option value="udp">udp</option>
                          <option value="">any</option>
                        </select>
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button onClick={()=>{
                        setUfwSaving(true);
                        const pp=editUfwRule.proto?`${editUfwRule.port}/${editUfwRule.proto}`:editUfwRule.port;
                        const delBody=editUfwRule.isFromRule?{action:editUfwRule.action,from:editUfwRule.port}:{rule:`${editUfwRule.action} ${pp}`};
                        const addBody=editUfwRule.isFromRule?{action:editUfwRule.action,from:editUfwRule.port}:{action:editUfwRule.action,port:editUfwRule.port,proto:editUfwRule.proto};
                        fetch(`${backendUrl}/firewall/ufw/delete`,{method:'POST',headers:{...(authHeaders||{}),'Content-Type':'application/json'},body:JSON.stringify(delBody)})
                          .then(()=>fetch(`${backendUrl}/firewall/ufw/add`,{method:'POST',headers:{...(authHeaders||{}),'Content-Type':'application/json'},body:JSON.stringify(addBody)}))
                          .then(r=>r.json()).then(d=>{ setUfwSaving(false); setEditUfwRule(null); if(d.ok) loadUfw(); else setUfwMsg({ok:false,text:d.error}); })
                          .catch(()=>{ setUfwSaving(false); });
                      }} disabled={ufwSaving||!editUfwRule.port}
                        className="flex-1 py-1.5 text-xs bg-violet-600 hover:bg-violet-700 text-white rounded font-semibold transition disabled:opacity-50">
                        {ufwSaving?'…':'✓ Save'}
                      </button>
                      <button onClick={()=>setEditUfwRule(null)} className="px-3 py-1.5 text-xs text-slate-500 hover:text-slate-300 border border-slate-700 rounded">cancel</button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center justify-between px-2 py-1.5">
                    <span className="text-xs font-mono text-slate-400 flex-1 mr-2">{rule}</span>
                    <div className="flex gap-1">
                      <button onClick={()=>{
                        // Parse UFW rule: handle standard port/proto AND 'Anywhere DENY IN x.x.x.x/24' blocks
                        const pts=rule.replace(/\(v6\)/gi,'').trim().split(/\s+/);
                        const act=pts.find(p=>['ALLOW','DENY','REJECT','LIMIT'].includes(p.toUpperCase()))?.toLowerCase()||'allow';
                        const first=pts[0]||'';
                        const isFrom=first.toLowerCase()==='anywhere';
                        let port,proto;
                        if(isFrom){
                          // 'Anywhere DENY IN 2.57.122.0/24' — IP is last token, no proto field
                          port=pts[pts.length-1]||''; proto='';
                        } else {
                          const pp=first.split('/');
                          port=pp[0]||''; proto=pp[1]||'tcp';
                        }
                        setEditUfwRule({index:i,original:rule,action:act,port,proto,isFromRule:isFrom});
                      }} className="text-[10px] text-slate-600 hover:text-violet-400 transition px-2 py-0.5 border border-slate-700 rounded hover:border-violet-500/40">✎</button>
                      <button onClick={()=>{
                        // Build correct delete string: 'allow 22/tcp' or 'deny from 2.57.122.0/24'
                        const dpts=rule.replace(/\(v6\)/gi,'').trim().split(/\s+/);
                        const dact=dpts.find(p=>['ALLOW','DENY','REJECT','LIMIT'].includes(p.toUpperCase()))?.toLowerCase()||'deny';
                        const dfirst=dpts[0]||'';
                        if(dfirst.toLowerCase()==='anywhere'){
                          ufwDelete(null,dact,dpts[dpts.length-1]);
                        } else {
                          ufwDelete(`${dact} ${dfirst}`);
                        }
                      }}
                        className="text-[10px] text-slate-600 hover:text-red-400 transition px-2 py-0.5 border border-slate-700 rounded hover:border-red-500/40">✕</button>
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>

      </div>
    </div>
  );
};
const FirewallSection = ({ title, count, badge, badgeColor = 'slate', children }) => {
  const [open, setOpen] = useState(false);
  const badgeCls = badge
    ? badgeColor === 'emerald' ? 'bg-emerald-500/20 text-emerald-400'
    : badgeColor === 'red' ? 'bg-red-500/20 text-red-400'
    : badgeColor === 'amber' ? 'bg-amber-500/20 text-amber-400'
    : 'bg-slate-500/20 text-slate-400'
    : '';
  return (
    <div className="border border-slate-700/40 rounded overflow-hidden">
      <button onClick={() => setOpen(v => !v)}
        className="w-full flex items-center justify-between px-3 py-2 bg-slate-900/20 hover:bg-slate-800/40 transition">
        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold text-slate-300">{title}</span>
          {badge && <span className={`text-[9px] px-1.5 py-0.5 rounded font-medium ${badgeCls}`}>{badge}</span>}
          <span className="text-[10px] text-slate-500">{count}</span>
        </div>
        <span className="text-[10px] text-slate-500">{open ? '▲' : '▶'}</span>
      </button>
      {open && <div className="px-3 py-3">{children}</div>}
    </div>
  );
};

const UpdateWaiter = ({ onBack }) => {
  const [secs, setSecs] = useState(10);
  useEffect(() => {
    const iv = setInterval(() => {
      setSecs(s => {
        if (s <= 1) {
          fetch('/api/version').then(() => window.location.reload()).catch(e => console.warn('/api/version failed:', e?.message || e));
          return 10;
        }
        return s - 1;
      });
    }, 1000);
    return () => clearInterval(iv);
  }, []);
  return (
    <div className="flex flex-col items-center gap-3">
      <p className="text-xs text-slate-600">Auto-retry in {secs}s…</p>
      <button onClick={onBack} className="text-xs text-slate-500 underline">Try now</button>
    </div>
  );
};

// v1.4.68: which branch this install follows for updates. Only on the machine's
// own dashboard — the node view of a remote fleet node does not render it, and
// /toolkit/branch is not in the fleet proxy allow-list. Choosing a branch only
// records it; the next update (button or hourly auto-update) does the switch.
// Declared at module scope: a component inside the main function's fleet branch
// is invisible to the node view (the toggleAutoUpdate / nodeIsBehind trap).
// v1.4.85: on the fleet page it also takes fleetTargets ([{id, label}]) and offers to
// set the branch of every node at once, through the fleet proxy. Each node's own
// route still checks the choice; the result is shown per node.
const BranchSelector = ({ localUrl, authHeaders, onChanged, fleetTargets }) => {
  const [info, setInfo] = useState(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);   // { ok, text }
  const [fleetResults, setFleetResults] = useState(null);   // [{ label, ok, text }]

  const load = useCallback(() => {
    if (!localUrl) return;
    fetch(`${localUrl}/toolkit/branch`, { headers: authHeaders || {} })
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(d => setInfo(d))
      .catch(e => console.warn('/toolkit/branch failed:', e?.message || e));
  }, [localUrl, authHeaders]);

  useEffect(() => { load(); }, [load]);

  if (!info) return null;
  const pending = info.wanted && info.wanted !== info.current;

  const chooseForFleet = async (branch) => {
    if (busy || !fleetTargets || fleetTargets.length === 0) return;
    if (!confirm('Set the update branch of all ' + fleetTargets.length + ' fleet nodes to ' + branch + '? ' +
      'Each node switches at its next update — the update button, or its hourly auto-update.' +
      (branch === 'dev' ? ' dev is the test branch: fixes land there before a release.' : ''))) return;
    setBusy(true);
    setNote(null);
    setFleetResults(null);
    const results = await Promise.all(fleetTargets.map(async (n) => {
      try {
        const r = await fetch(`${localUrl}/fleet/node/${encodeURIComponent(n.id)}/proxy/toolkit/branch`, {
          method: 'POST',
          headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
          body: JSON.stringify({ branch }),
        });
        const d = await r.json().catch(() => ({}));
        return { label: n.label || n.id, ok: !!d.ok, text: d.ok ? d.message : (d.error || `HTTP ${r.status}`) };
      } catch (e) {
        return { label: n.label || n.id, ok: false, text: 'Request failed: ' + (e?.message || e) };
      }
    }));
    setFleetResults(results);
    setBusy(false);
    load();
    if (onChanged) onChanged();
  };

  const choose = async (branch) => {
    if (busy) return;
    if (branch === 'dev' && info.current !== 'dev' && !confirm(
      'dev is the test branch: fixes land there before a release and have not been through a release round. ' +
      'The next update switches this install to dev and restarts the toolkit. Continue?')) return;
    setBusy(true);
    setNote(null);
    try {
      const r = await fetch(`${localUrl}/toolkit/branch`, {
        method: 'POST',
        headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
        body: JSON.stringify({ branch }),
      });
      const d = await r.json().catch(() => ({}));
      setNote({ ok: !!d.ok, text: d.ok ? d.message : (d.error || `HTTP ${r.status}`) });
      load();
      if (d.ok && onChanged) onChanged();
    } catch (e) {
      setNote({ ok: false, text: 'Request failed: ' + (e?.message || e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className="relative inline-block">
      <button
        onClick={() => setOpen(o => !o)}
        title={pending ? ('Switches to ' + info.wanted + ' at the next update') : 'Branch this install follows for updates'}
        className={`ml-2 text-xs font-normal rounded px-1.5 py-0.5 border transition ${
          pending ? 'text-amber-400 border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20'
                  : 'text-slate-400 border-slate-600 hover:bg-slate-800'
        }`}
      >
        {pending ? ('⎇ ' + info.current + ' → ' + info.wanted) : ('⎇ ' + info.current)}
      </button>
      {open && (
        <div className="absolute right-0 sm:right-auto sm:left-0 top-full mt-1 z-50 w-72 max-w-[calc(100vw-1.5rem)] p-3 rounded-lg border border-slate-700 bg-slate-900 shadow-xl text-left font-normal leading-snug tracking-normal">
          <div className="text-xs font-semibold text-slate-300 mb-1">Update branch</div>
          <div className="text-[11px] text-slate-400 mb-2">
            Runs v{info.running} from {info.current}. The choice takes effect at the next update — the update button, or the hourly auto-update if it is on.
          </div>
          <div className="flex gap-2 mb-2">
            {(info.branches || []).map(b => {
              const active = (info.wanted || info.current) === b;
              const v = info.versions?.[b];
              return (
                <button
                  key={b}
                  disabled={busy || active}
                  onClick={() => choose(b)}
                  className={`flex-1 text-xs rounded px-2 py-1.5 border transition disabled:cursor-default ${
                    active ? 'text-emerald-300 border-emerald-500/40 bg-emerald-500/10'
                           : 'text-slate-300 border-slate-600 hover:bg-slate-800'
                  }`}
                >
                  {b}{v ? (' · v' + v) : ''}
                </button>
              );
            })}
          </div>
          {pending && (
            <div className="text-[11px] text-amber-400 mb-1">
              Switches from {info.current} to {info.wanted} at the next update.
            </div>
          )}
          {info.local_changes && info.local_changes.length > 0 && (
            <div className="text-[11px] text-amber-400 mb-1">
              Local changes to tracked files block a switch: {info.local_changes.slice(0, 3).join(', ')}
            </div>
          )}
          {note && (
            <div className={`text-[11px] ${note.ok ? 'text-emerald-400' : 'text-red-400'}`}>{note.text}</div>
          )}
          {fleetTargets && fleetTargets.length > 0 && (
            <div className="mt-2 pt-2 border-t border-slate-700/60">
              <div className="text-xs font-semibold text-slate-300 mb-1">Every node in the fleet</div>
              <div className="text-[11px] text-slate-400 mb-2">
                Sets the branch on all {fleetTargets.length} nodes. Each switches at its next update.
              </div>
              <div className="flex gap-2 mb-1">
                {(info.branches || []).map(b => (
                  <button
                    key={b}
                    disabled={busy}
                    onClick={() => chooseForFleet(b)}
                    className="flex-1 text-xs rounded px-2 py-1.5 border text-slate-300 border-slate-600 hover:bg-slate-800 transition disabled:opacity-50"
                  >
                    {'all → ' + b}
                  </button>
                ))}
              </div>
              {fleetResults && (
                <div className="space-y-0.5 max-h-40 overflow-y-auto">
                  {fleetResults.map((r, i) => (
                    <div key={i} className={`text-[11px] ${r.ok ? 'text-emerald-400' : 'text-red-400'}`}>
                      {(r.ok ? '✓ ' : '✗ ') + r.label + ': ' + r.text}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </span>
  );
};

const MysteriumDashboard = () => {
  // ============ STATE ============
  const [setupMode, setSetupMode] = useState('loading'); // loading | config | connected | error
  const [config, setConfig] = useState(null);
  const [isConnected, setIsConnected] = useState(false);
  const [connectionError, setConnectionError] = useState(null);

  // Auth state
  const [apiKey, setApiKey] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  // Metrics
  const [metrics, setMetrics] = useState({
    nodeStatus: { status: 'offline', uptime: '0s' },
    earnings: { balance: 0, unsettled: 0, lifetime: 0, daily: 0, weekly: 0, monthly: 0, earnings_source: 'sessions', wallet_address: '', channel_address: '' },
    bandwidth: { in: 0, out: 0, total: 0, paid_in: 0, paid_out: 0, paid_total: 0, vpn_today_in: 0, vpn_today_out: 0, vpn_today_total: 0, vpn_month_in: 0, vpn_month_out: 0, vpn_month_total: 0, vnstat_available: false, vnstat_nic_name: 'NIC', vnstat_today_total: 0, vnstat_month_total: 0, has_vpn_vnstat: false, vpn_interfaces: {}, data_source: 'none' },
    services: { items: [], total: 0, active: 0 },
    sessions: { items: [], total: 0, active: 0 },
    live_connections: { peers: [], active: 0, total: 0, svc_connections: 0 },
    clients: { connected: 0, peak: 0 },
    performance: { latency: 0, packet_loss: 0, speed_in: 0, speed_out: 0, speed_total: 0, sys_speed_in: 0, sys_speed_out: 0, sys_speed_total: 0, sys_nic: 'NIC', idle: false },
    resources: { cpu: 0, ram: 0, disk: 0, cpu_temp: null, cpu_temp_source: '', all_temps: [] },
    firewall: { status: 'unconfigured', rules: 0, blocked: 0, rule_details: [], ufw_rules: [], firewalld_rules: [], fail2ban: { installed: null, running: false, jails: [] } },
    systemHealth: { overall: 'unknown', subsystems: [] },
    nodeQuality: { available: false, quality_score: null, latency_ms: null, bandwidth_mbps: null, uptime_24h_net: null, packet_loss_net: null, uptime_24h_local: null, uptime_30d_local: null, tracking_since: null, tracking_days: 0, monitoring_failed: null, services: [], error: null },
    logs: [],
    nodeConnected: false
  });

  const [updateInterval, setUpdateInterval] = useState(5000);
  const [toolkitVersion, setToolkitVersion] = useState('...');
  const [updateInfo, setUpdateInfo]         = useState(null);
  const [autoUpdate, setAutoUpdate]         = useState(null);
  const [autoUpdateBusy, setAutoUpdateBusy] = useState(false);
  const [autoUpdateError, setAutoUpdateError] = useState('');
  const [nodeUpdateInfo, setNodeUpdateInfo] = useState(null);
  const [nodeUpdateStates, setNodeUpdateStates] = useState({}); // {nodeId: 'idle'|'updating'|'done'|'error'}
  const [nodeUpdateErrors, setNodeUpdateErrors] = useState({}); // v1.4.89: {nodeId: why the update did not start}
  // v1.4.42: what the fleet update button actually did, per node. Declared here
  // rather than inside the fleet branch — a const in that branch is invisible to
  // the node dashboard JSX below it, which is how toggleAutoUpdate broke once.
  const [fleetUpdateNote, setFleetUpdateNote] = useState('');
  // v1.4.42: hermes causes the node did not recognise, and the sessions they cost.
  // Hourly on the backend; fetched once per dashboard load.
  const [paymentErrors, setPaymentErrors] = useState(null);
  const [fleetUpdateResults, setFleetUpdateResults] = useState({}); // {nodeId: 'scheduled'|reason}
  const [fleetMystPrice, setFleetMystPrice] = useState(null); // {usd, eur} for fleet bar
  const [healthToast, setHealthToast] = useState(null);
  // Track which health level the user already dismissed — don't re-show
  // until the level changes (e.g. warning → critical or back to ok).
  const healthToastDismissedRef = useRef(null);  // {msg, level} — degraded-state notification

  // Fleet Node Manager state — must be at top level to survive fetchMetrics re-renders
  const [fleetModalOpen, setFleetModalOpen] = useState(false);
  const [fleetEditNode, setFleetEditNode] = useState(null);
  // Mirrors fleetEditNode for use inside async callbacks, which would otherwise
  // close over the value as it was when the request went out.
  const fleetEditNodeRef = useRef(null);
  useEffect(() => { fleetEditNodeRef.current = fleetEditNode; }, [fleetEditNode]);
  const [fleetForm, setFleetForm] = useState({ label: '', toolkit_url: '', url: '', toolkit_api_key: '', toolkit_username: '', toolkit_password: '', tls_cert: '', tls_verify: true });
  // v1.4.53: certificate fetched from an https:// node, and whether to pin it on save.
  const [fleetCert, setFleetCert] = useState({ loading: false, result: null, pin: false });
  const [fleetProbing, setFleetProbing] = useState(false);
  const [fleetProbeResult, setFleetProbeResult] = useState(null);
  const [fleetSaving, setFleetSaving] = useState(false);
  const [fleetSaveError, setFleetSaveError] = useState('');
  const [fleetConfigNodes, setFleetConfigNodes] = useState([]);
  // v1.4.77: true only after GET /fleet/config returned a real list for the open dialog.
  const [fleetConfigLoaded, setFleetConfigLoaded] = useState(false);
  const [fleetRemoveError, setFleetRemoveError] = useState('');
  // v1.4.85: adding this master's own node to the fleet in one step.
  const [selfAddBusy, setSelfAddBusy] = useState(false);
  const [selfAddNote, setSelfAddNote] = useState('');
  const [healthBusy, setHealthBusy] = useState(false);   // scan in progress
  const [fixResults, setFixResults] = useState({});       // subsystem name → actions[]
  const [fixStamp, setFixStamp] = useState({});           // subsystem name → Date of that fix
  const [lastUpdate, setLastUpdate] = useState(null);
  const [tickCount, setTickCount] = useState(0); // 1s counter for live countdown
  const [activePanel, setActivePanel] = useState(null); // 'services' | 'sessions' | 'firewall' | 'fail2ban' | 'health' | 'data' | 'fleet' | null
  const [sessionTab, setSessionTab] = useState('live'); // 'live' | 'history'
  const [consumerSort, setConsumerSort] = useState({ key: 'total_earnings', dir: 'desc' });
  const [historySort, setHistorySort] = useState({ key: 'started', dir: 'desc' });
  const [showProbes, setShowProbes] = useState(false);
  // Wallet history modal (audit view): shows all archived sessions for one consumer wallet.
  const [walletHistory, setWalletHistory] = useState(null);   // { wallet, items, summary } | null
  // Consumers tab data (v1.3.7): fetched on demand only when the tab is opened, no
  // longer embedded in every 5s /metrics poll (was a real, measured bandwidth cost —
  // the full consumer array, 1000+ entries on an active node, sent on every poll
  // regardless of whether this tab was even open).
  const [consumersData, setConsumersData] = useState(null); // { top_consumers, unique_consumers, ... } | null
  const [consumersLoading, setConsumersLoading] = useState(false);
  const [walletHistoryLoading, setWalletHistoryLoading] = useState(false);
  const [archiveSessions, setArchiveSessions] = useState([]);
  const [archiveTotal, setArchiveTotal] = useState(0);
  const [archiveLoading, setArchiveLoading] = useState(false);
  const [archiveOffset, setArchiveOffset] = useState(0);
  const [archiveSearch, setArchiveSearch] = useState('');  // wallet / session-id search (History tab)
  const [exportFmt, setExportFmt] = useState('csv');       // CSV/TXT export format
  const [exportDays, setExportDays] = useState(30);        // export window (0 = all)
  const [exportBusy, setExportBusy] = useState(false);
  const [exportErr, setExportErr] = useState('');
  const ARCHIVE_PAGE = 100;
  // Pi mode state
  const [piMode, setPiMode] = useState(false);
  const [isPi, setIsPi] = useState(false);
  const [piModeLoading, setPiModeLoading] = useState(false);
  const [activeSort, setActiveSort] = useState({ key: 'earnings_myst', dir: 'desc' });
  const [tunnelSort, setTunnelSort] = useState({ key: 'total_mb', dir: 'desc' });
  const [fleetSort, setFleetSort] = useState({ key: 'unsettled', dir: 'desc' });
  const [selectedNodeId, setSelectedNodeId] = useState(() => {
    // Restore selected node from URL on page load/refresh
    try {
      const params = new URLSearchParams(window.location.search);
      return params.get('node') || null;
    } catch { return null; }
  });
  const selectedNodeRef = useRef(null); // keep ref in sync for fetchMetrics
  // v1.4.68: true while the Clients & Tunnels panel is open. fetchMetrics asks for
  // the session lists only then (?lists=0 otherwise); a ref so that opening the
  // panel does not recreate fetchMetrics and restart the poll interval.
  const sessionListsWantedRef = useRef(false);
  const nodeAwareUrlRef = useRef('');   // keep ref in sync for fetchArchive (avoids stale closure)
  const archiveSearchRef = useRef('');  // search term read inside fetchArchive (stale-closure safe)
  // healthBackendUrl: returns the correct URL base for health fix/scan/persist requests.
  // For fleet nodes: routes via /fleet/node/<id>/proxy/<endpoint> on the central backend.
  // This keeps the remote API key server-side and never exposes it to the browser.
  const healthFixUrl = (endpoint) => {
    if (selectedNodeId) {
      return `${backendUrlRef.current}/fleet/node/${encodeURIComponent(selectedNodeId)}/proxy/${endpoint}`;
    }
    return `${backendUrlRef.current}/${endpoint}`;
  };

  // nodeAwareUrl: when viewing a fleet node, route card API calls via proxy
  // so each card fetches data from the correct remote node, not the central VPS.
  //
  // v1.4.5: this used to key off `metrics._fleet_node && metrics._node_id`, which
  // is set only after the first metrics response arrives. Two ways that went wrong:
  //   1. On page load with ?node=<id>, the header already showed the remote node
  //      while metrics was still empty — so every self-fetching card (traffic,
  //      earnings history, system metrics, analytics, settlements) pulled its first
  //      round from the LOCAL backend and drew fleet-master data under the remote
  //      node's name.
  //   2. Whenever a fleet poll failed, _fleet_node dropped out of metrics and this
  //      silently fell back to the local backend — same wrong data, no error.
  // selectedNodeId is initialised straight from the URL and only changes when the
  // operator picks a node, so it is correct from the very first render. If the id
  // is not in the registry the proxy answers 404, which is visible — far better
  // than quietly serving the wrong machine's numbers.
  const getNodeAwareUrl = () => {
    if (selectedNodeId) {
      return `${backendUrlRef.current}/fleet/node/${encodeURIComponent(selectedNodeId)}/proxy`;
    }
    return backendUrlRef.current;
  };

  // nodeKey: React remount key for every card that fetches node-bound numbers.
  // Cards keep their own state, and their fetch handlers swallow failures
  // (`.catch(() => setLoading(false))`) — so a card that already held data for
  // node A and then failed to load node B kept showing A's numbers under B's
  // name, indefinitely and without a word. Changing the key throws the old
  // component away instead of letting stale data survive a node switch.
  const nodeKey = selectedNodeId || 'local';

  // Sync selectedNodeId to URL so browser back/forward works
  useEffect(() => {
    try {
      if (selectedNodeId) {
        const url = `${window.location.pathname}?node=${encodeURIComponent(selectedNodeId)}`;
        window.history.pushState({ node: selectedNodeId }, '', url);
      } else {
        window.history.pushState({ node: null }, '', window.location.pathname);
      }
    } catch {}
  }, [selectedNodeId]);

  // Handle browser back/forward button
  useEffect(() => {
    const onPop = (e) => {
      const nodeId = e.state?.node || null;
      setSelectedNodeId(nodeId);
      selectedNodeRef.current = nodeId;
      setTimeout(fetchMetrics, 50);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const mkSort = (setState) => (key) => setState(prev => ({
    key, dir: prev.key === key && prev.dir === 'desc' ? 'asc' : 'desc'
  }));
  const sortIcon = (state, key) => state.key === key ? (state.dir === 'desc' ? '▼' : '▲') : '⇅';
  const hdrCls = (state, key) => `cursor-pointer select-none flex items-center gap-1 hover:text-slate-200 transition${state.key === key ? ' text-slate-200' : ''}`;
  // v1.4.57: the sign was inverted, so every list on ▼ showed the smallest first.
  const sortRows = (rows, state) => [...rows].sort((a, b) => {
    const mul = state.dir === 'desc' ? -1 : 1;
    const av = a[state.key] ?? '';
    const bv = b[state.key] ?? '';
    return av > bv ? mul : av < bv ? -mul : 0;
  });
  const [showLogs, setShowLogs] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [showSecurity, setShowSecurity] = useState(false);
  const [showAllBans, setShowAllBans] = useState({});
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem('myst-theme') || 'emerald'; } catch { return 'emerald'; }
  });

  // Darkest background for fullscreen panels and modals — follows theme bg[0], falls back to neutral black
  const panelBg = THEMES[theme]?.bg?.[0] ?? '#0a0a0a';

  // Persist theme
  useEffect(() => {
    try { localStorage.setItem('myst-theme', theme); } catch {}
  }, [theme]);

  // Refs for stable access in callbacks
  const backendUrlRef = useRef('');
  const authHeaderRef = useRef({});

  // ============ HELPERS ============
  const safeNum = (val, fallback = 0) => {
    const n = Number(val);
    return Number.isFinite(n) ? n : fallback;
  };

  // formatDataSize and countryFlag moved to module level

  // Format speed in MB/s with auto-scale + bits
  const formatSpeed = (mbps) => {
    const v = safeNum(mbps);
    if (v <= 0) return '0 B/s';
    const Bps = v * 1024 * 1024;
    if (v >= 1) return `${v.toFixed(2)} MB/s`;
    if (Bps >= 1024) return `${(Bps / 1024).toFixed(1)} KB/s`;
    return `${Bps.toFixed(0)} B/s`;
  };

  // Short speed for subtitles
  const formatSpeedShort = (mbps) => {
    const v = safeNum(mbps);
    if (v <= 0) return '0 B/s';
    const Bps = v * 1024 * 1024;
    if (v >= 1) return `${v.toFixed(2)} MB/s`;
    if (Bps >= 1024) return `${(Bps / 1024).toFixed(1)} KB/s`;
    return `${Bps.toFixed(0)} B/s`;
  };

  const getBackendUrl = useCallback(() => {
    if (backendUrlRef.current) return backendUrlRef.current;
    return toolkitBaseUrl(config?.dashboard_port || 5000);
  }, [config]);

  // ============ INITIALIZATION ============
  useEffect(() => {
    loadConfig();
    // Fetch toolkit version from backend (no auth required)
    fetch('/api/version').then(r => r.ok ? r.json() : null).then(d => {
      if (d?.version) setToolkitVersion(d.version);
    }).catch(e => console.warn('/api/version failed:', e?.message || e));
    // Check for available update (cached 1h on backend)
    fetch('/api/update-check').then(r => r.ok ? r.json() : null).then(d => {
      if (d) setUpdateInfo(d);
    }).catch(e => console.warn('/api/version failed:', e?.message || e));
    // Fetch MYST price for fleet bar fiat display
    fetch('/myst-price').then(r => r.ok ? r.json() : null).then(d => {
      if (d?.usd) setFleetMystPrice(d);
    }).catch(e => console.warn('/api/update-check failed:', e?.message || e));
    // Check for available Mysterium node update — see the node-bound effect below.
  }, []);

  // v1.4.8: the node version block belongs to the node being viewed, so its data
  // has to come from that node.
  //
  // Until now this was a bare `fetch('/api/node-update-check')` on mount with an
  // empty dependency array: always the local backend, never re-fetched. Viewing a
  // remote node from the fleet master therefore showed the MASTER's updater state
  // and APT candidate underneath the remote node's name — the same wrong
  // attribution that cost two days in v1.4.5, and it matters more now that this
  // block carries three separate claims about the machine. Someone running a
  // hundred nodes on a mix of distributions would have been reading one machine's
  // package state for all of them.
  //
  // Cleared first so a failed fetch cannot leave the previous node's answer on
  // screen, which is the same reason nodeKey remounts the cards.
  //
  // Waits for isConnected for the same reason the auto-update fetch does: the
  // proxy route requires auth and authHeaderRef is empty until the first
  // successful /metrics call. Fetching earlier returns 401 and hides the block
  // with no visible error.
  // Pulled out of the effect so the update button can call it too: after a
  // successful install the version block is stale until something re-reads it,
  // and telling the operator to reload the page is not an answer.
  const refreshNodeUpdateInfo = () => {
    if (!isConnected) return;
    fetch(`${getNodeAwareUrl()}/api/node-update-check`, { headers: authHeaderRef.current })
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (d) setNodeUpdateInfo(d); })
      .catch(e => console.warn('/api/node-update-check failed:', e?.message || e));
  };

  useEffect(() => {
    if (!isConnected) return;
    let cancelled = false;
    setNodeUpdateInfo(null);
    fetch(`${getNodeAwareUrl()}/api/node-update-check`, { headers: authHeaderRef.current })
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (d && !cancelled) setNodeUpdateInfo(d); })
      .catch(e => console.warn('/api/node-update-check failed:', e?.message || e));
    return () => { cancelled = true; };
  }, [selectedNodeId, isConnected]);

  // Auto-update timer state. Deliberately not fetched on mount: /api/autoupdate
  // requires auth, and authHeaderRef is still empty until the first successful
  // /metrics call. Fetching too early returns 401, leaves autoUpdate null and
  // hides the toggle without any visible error — which is exactly what happened
  // when the dashboard was opened over Tailscale, whose CGNAT addresses
  // is_local_request() does not treat as local.
  useEffect(() => {
    if (!isConnected) return;
    fetch(`${backendUrlRef.current}/api/autoupdate`, { headers: authHeaderRef.current })
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (d) setAutoUpdate(d); })
      .catch(e => console.warn('/api/autoupdate failed:', e?.message || e));
  }, [isConnected]);

  const loadConfig = async () => {
    // Try restoring previous session first (survives page refresh)
    try {
      const savedAuth = localStorage.getItem('myst-auth');
      const savedUrl = localStorage.getItem('myst-backend-url');
      if (savedAuth && savedUrl) {
        const headers = JSON.parse(savedAuth);
        const resp = await fetch(`${savedUrl}/metrics`, { headers, signal: AbortSignal.timeout(5000) });
        if (resp.ok) {
          backendUrlRef.current = savedUrl;
          authHeaderRef.current = headers;
          setIsConnected(true);
          setSetupMode('connected');
          return;
        }
      }
    } catch {}

    try {
      const response = await fetch('/config/setup.json');
      if (response.ok) {
        const data = await response.json();
        setConfig(data);

        // Determine backend URL — use proxy for remote access (phone/LAN)
        const backendUrl = toolkitBaseUrl(data.dashboard_port || 5000);
        backendUrlRef.current = backendUrl;

        // Show appropriate auth UI based on setup
        if (data.dashboard_auth_method === 'apikey') {
          setSetupMode('apikey_input');
        } else if (data.dashboard_auth_method === 'userpass') {
          setSetupMode('userpass_input');
        } else {
          attemptAutoConnect(backendUrl, {});
        }
      } else {
        // No config file — try auto-connect anyway (proxy or localhost)
        const backendUrl = toolkitBaseUrl(5000);
        backendUrlRef.current = backendUrl;
        attemptAutoConnect(backendUrl, {});
      }
    } catch (e) {
      // Network error — still try auto-connect
      const backendUrl = toolkitBaseUrl(5000);
      backendUrlRef.current = backendUrl;
      attemptAutoConnect(backendUrl, {});
    }
  };

  const attemptAutoConnect = useCallback(async (backendUrl, headers) => {
    try {
      const response = await fetch(`${backendUrl}/metrics`, {
        headers,
        signal: AbortSignal.timeout(5000)
      });

      if (response.ok) {
        backendUrlRef.current = backendUrl;
        authHeaderRef.current = headers;
        setIsConnected(true);
        setSetupMode('connected');
        setConnectionError(null);
        // Persist auth so page refresh doesn't lose session
        try {
          localStorage.setItem('myst-auth', JSON.stringify(headers));
          localStorage.setItem('myst-backend-url', backendUrl);
        } catch {}
        return true;
      } else if (response.status === 401) {
        // 401 → show correct login screen based on configured auth method
        setConnectionError('');
        const cfg = await fetch('/config/setup.json').then(r=>r.ok?r.json():null).catch(()=>null);
        const method = cfg?.dashboard_auth_method || 'apikey';
        setSetupMode(method === 'userpass' ? 'userpass_input' : 'apikey_input');
        return false;
      } else if (response.status === 429) {
        // v1.4.65: too many wrong logins from this address — stay on the login
        // screen and say how long, instead of "is the toolkit running?".
        const d = await response.json().catch(() => ({}));
        setConnectionError(d.error || 'Too many wrong logins from this address — try again later.');
        const cfg = await fetch('/config/setup.json').then(r=>r.ok?r.json():null).catch(()=>null);
        const method = cfg?.dashboard_auth_method || 'apikey';
        setSetupMode(method === 'userpass' ? 'userpass_input' : 'apikey_input');
        return false;
      } else {
        setConnectionError(`Backend returned HTTP ${response.status}. Is the toolkit running?`);
        setSetupMode('no_config');
        return false;
      }
    } catch (err) {
      // Cannot reach backend at all — show actionable error, never stay on loading screen
      const msg = err.name === 'TimeoutError'
        ? 'Connection timed out — backend not reachable. Start the toolkit with ./start.sh'
        : `Cannot connect to backend: ${err.message}. Run ./start.sh to start the toolkit.`;
      setConnectionError(msg);
      setSetupMode('no_config');
      return false;
    }
  }, []);

  const connectWithApiKey = useCallback((key) => {
    const url = getBackendUrl();
    const headers = key ? { 'Authorization': `Bearer ${key}` } : {};
    attemptAutoConnect(url, headers);
  }, [getBackendUrl, attemptAutoConnect]);

  const connectWithCredentials = useCallback((user, pass) => {
    const url = getBackendUrl();
    const headers = (user && pass)
      ? { 'Authorization': `Basic ${btoa(`${user}:${pass}`)}` }
      : {};
    attemptAutoConnect(url, headers);
  }, [getBackendUrl, attemptAutoConnect]);

  // ============ DATA FETCHING ============
  const fetchMetrics = useCallback(async () => {
    if (!isConnected) return;

    try {
      // When a remote node is selected, fetch from fleet endpoint and map to metrics shape
      const nodeId = selectedNodeRef.current;
      // v1.4.68: the session lists are only fetched while the sessions panel is open.
      const listsQuery = sessionListsWantedRef.current ? '' : '?lists=0';
      const metricsUrl = nodeId
        ? `${backendUrlRef.current}/fleet/node/${encodeURIComponent(nodeId)}${listsQuery}`
        : `${backendUrlRef.current}/metrics${listsQuery}`;

      const response = await fetch(metricsUrl, {
        headers: authHeaderRef.current,
        signal: AbortSignal.timeout(10000)
      });
      if (response.ok) {
        const raw = await response.json();

        // Map fleet/node/<id> response to the same metrics shape used by /metrics
        const data = nodeId ? {
          nodeStatus: {
            status:    raw.status || 'unknown',
            version:   raw.version || '',
            uptime:    raw.uptime || '',
            nat_type:  raw.nat || '',
            public_ip: raw.ip || '',
            identity:  raw.identity || raw.wallet || '',
          },
          earnings:        raw.earnings || {},
          sessions:        {
            ...raw.sessions,
            active_items: (raw.sessions?.items || []).filter(s => s.is_active),
            // Use pre-computed analytics from remote node — no re-computation on fleet master
            service_breakdown: raw.analytics?.service_breakdown || raw.sessions?.service_breakdown || [],
            country_breakdown: raw.analytics?.country_breakdown || raw.sessions?.country_breakdown || [],
            lifetime_totals:   raw.analytics?.lifetime_totals   || raw.sessions?.lifetime_totals   || {},
            monitoring_sessions: raw.analytics?.monitoring_sessions ?? raw.sessions?.monitoring_sessions ?? 0,
          },
          services:        raw.services || {},
          resources:       raw.resources || {},
          nodeQuality:     raw.node_quality || {},
          bandwidth:       raw.traffic || {},
          clients:         { connected: raw.clients?.connected ?? raw.sessions?.vpn_tunnel_count ?? raw.live_connections?.active ?? 0, peak: raw.clients?.peak ?? 0 },
          performance:     raw.performance || { speed_total: 0, speed_in: 0, speed_out: 0, idle: true },
          firewall:        raw.firewall || { status: 'unknown', rules: 0, blocked: 0, rule_details: [], ufw_rules: [], firewalld_rules: [], fail2ban: { installed: null, running: false, jails: [] } },
          systemHealth:    raw.systemHealth || { overall: 'ok', subsystems: [] },
          live_connections: raw.live_connections || { active: 0, peers: [], svc_connections: 0 },
          logs:            raw.logs || [],
          nodeConnected:   raw.status === 'online',
          fleet:           null,  // hide fleet bar when viewing a specific node
          _fleet_node:     true,  // marker so UI knows we're in single-node view
          _node_label:     raw.label || nodeId,
          _node_id:        nodeId,
          _node_toolkit_url: raw.toolkit_url || null,  // remote toolkit URL for fix requests
          _shared_ip_with: raw.shared_ip_with || [],
        } : raw;

        setMetrics(prev => {
          // v1.4.68: an answer without lists that arrives after the panel was opened
          // (it was requested just before) keeps the lists already shown instead of
          // blanking them until the next poll.
          let sessions = data.sessions || prev.sessions;
          if (data.sessions?.lists_omitted && sessionListsWantedRef.current && prev.sessions) {
            sessions = {
              ...data.sessions,
              items: prev.sessions.items,
              active_items: prev.sessions.active_items,
              observed_active: prev.sessions.observed_active,
            };
          }
          return {
          nodeStatus: data.nodeStatus || prev.nodeStatus,
          earnings: data.earnings || prev.earnings,
          bandwidth: data.bandwidth || prev.bandwidth,
          services: data.services || prev.services,
          sessions,
          live_connections: data.live_connections || prev.live_connections,
          clients: data.clients || prev.clients,
          performance: data.performance || prev.performance,
          resources: data.resources || prev.resources,
          firewall: data.firewall || prev.firewall,
          systemHealth: data.systemHealth || prev.systemHealth,
          nodeQuality: data.nodeQuality || prev.nodeQuality,
          logs: data.logs || prev.logs,
          traffic_history: data.traffic_history || prev.traffic_history,
          nodeConnected: data.nodeConnected ?? false,
          fleet: data.fleet !== undefined ? data.fleet : prev.fleet,
          _fleet_node: data._fleet_node || false,
          _node_label: data._node_label || '',
          _node_id: data._node_id || '',
          _node_toolkit_url: data._node_toolkit_url || null,
          _shared_ip_with: data._shared_ip_with || [],
          };
        });
        setLastUpdate(new Date());
        // Backend answered: whatever restart was expected is over.
        try { localStorage.removeItem('myst-update-started'); } catch {}
        // Degraded-state toast: show once per level per session.
        // If user dismissed a warning, don't re-show on every refresh.
        // Only show again if the level changes (e.g. ok→warning, warning→critical).
        if (data.systemHealth && data.systemHealth.overall) {
          const level = data.systemHealth.overall;
          if (level !== 'ok') {
            // 'info' is a report-only finding: visible, not a fault. Counting it
            // turned five informational cards into "5 health issues detected".
            const issues = (data.systemHealth.subsystems || []).filter(s => s.status !== 'ok' && s.status !== 'info').length;
            // Only show if this level hasn't been dismissed yet this session
            if (healthToastDismissedRef.current !== level) {
              setHealthToast({ msg: `${issues} health issue${issues !== 1 ? 's' : ''} detected`, level });
              // Auto-dismiss after 45s — gives time to read without being too aggressive
              setTimeout(() => setHealthToast(null), 45000);
            }
          } else {
            // Health is ok — reset dismissed state so future warnings show again
            healthToastDismissedRef.current = null;
            setHealthToast(null);
          }
        }
      } else if (response.status === 401) {
        // Auth failed — clear stale credentials and show fresh login
        try { localStorage.removeItem('myst-auth'); localStorage.removeItem('myst-backend-url'); } catch {}
        setIsConnected(false);
        backendUrlRef.current = '';
        authHeaderRef.current = {};
        setSetupMode('apikey_input');
        setConnectionError('');
      }
    } catch (err) {
      console.error('Fetch error:', err);
    }
  }, [isConnected]);

  // Keep refs in sync with state (refs are readable inside stale callbacks)
  useEffect(() => { selectedNodeRef.current = selectedNodeId; }, [selectedNodeId]);

  // Sync nodeAwareUrlRef whenever fleet node selection changes —
  // fetchArchive uses this ref to avoid the stale-closure bug with useCallback([])
  useEffect(() => { nodeAwareUrlRef.current = getNodeAwareUrl(); });
  useEffect(() => { archiveSearchRef.current = archiveSearch; });

  // Open the wallet-history modal: fetch all archived sessions for one wallet.
  const openWalletHistory = useCallback((wallet) => {
    if (!wallet) return;
    setWalletHistory({ wallet, items: [], summary: {} });
    setWalletHistoryLoading(true);
    const base = nodeAwareUrlRef.current || getNodeAwareUrl();
    fetch(`${base}/sessions/by-wallet?wallet=${encodeURIComponent(wallet)}`, {
      headers: authHeaderRef.current || {},
    })
      .then(r => r.json())
      .then(d => {
        setWalletHistory({ wallet, items: d.items || [], summary: d.summary || {} });
      })
      .catch(() => {
        setWalletHistory({ wallet, items: [], summary: {}, error: true });
      })
      .finally(() => setWalletHistoryLoading(false));
  }, []);

  // Fetch the Consumers tab list on demand — only called when that tab is opened,
  // not on every metrics poll (see consumersData state comment).
  const fetchConsumers = useCallback(() => {
    setConsumersLoading(true);
    const base = nodeAwareUrlRef.current || getNodeAwareUrl();
    fetch(`${base}/consumers/top`, { headers: authHeaderRef.current || {} })
      .then(r => r.json())
      .then(d => setConsumersData(d))
      .catch(() => setConsumersData({ top_consumers: [], unique_consumers: 0, paying_consumers: 0, unpaid_consumers: 0, unpaid_mb: 0, error: true }))
      .finally(() => setConsumersLoading(false));
  }, []);

  // Fetch archive sessions from SessionDB when History tab is opened
  const fetchArchive = useCallback((offset = 0, replace = true) => {
    if (!backendUrlRef.current) return;
    setArchiveLoading(true);
    const hdrs = authHeaderRef.current || {};
    fetch(`${nodeAwareUrlRef.current}/sessions/archive?limit=${ARCHIVE_PAGE}&offset=${offset}&search=${encodeURIComponent(archiveSearchRef.current || '')}`, { headers: hdrs })
      .then(r => r.json())
      .then(data => {
        const items = data.items || [];
        // Get IDs already in live store to avoid duplicates
        setArchiveSessions(prev => replace ? items : [...prev, ...items]);
        setArchiveTotal(data.total || 0);
        setArchiveLoading(false);
      })
      .catch(() => setArchiveLoading(false));
  }, []);

  useEffect(() => {
    if (sessionTab !== 'history') return;
    setArchiveOffset(0);
    const t = setTimeout(() => fetchArchive(0, true), archiveSearch ? 300 : 0);
    return () => clearTimeout(t);
  }, [sessionTab, fetchArchive, selectedNodeId, archiveSearch]);

  // Fetch the Consumers list only when that tab is opened (v1.3.7 bandwidth fix) —
  // re-fetches on node switch too, matching the History-tab pattern above.
  useEffect(() => {
    if (sessionTab !== 'consumers') return;
    fetchConsumers();
  }, [sessionTab, fetchConsumers, selectedNodeId]);

  // Auto-refresh every 5s
  useEffect(() => {
    const onDeleted = (e) => {
      // Force immediate refresh + second pass 3s later so backend slow-cache also clears
      setTimeout(fetchMetrics, 300);
      setTimeout(fetchMetrics, 3500);
    };
    window.addEventListener('myst-data-deleted', onDeleted);
    return () => window.removeEventListener('myst-data-deleted', onDeleted);
  }, []);

  // v1.4.71: payment errors of the node being viewed, re-read every five minutes
  // while the tab is visible. Until now the card was fetched once per page load,
  // and from the dashboard's own backend: a page left open kept its first count,
  // and a fleet node's page showed the master's journal (a laptop viewed through
  // the VPS read "1 session" — the VPS's one — against 22 in the laptop's own).
  useEffect(() => {
    if (!isConnected) return;
    let cancelled = false;
    let timer = null;
    setPaymentErrors(null);
    const load = () => {
      fetch(`${getNodeAwareUrl()}/api/payment-errors`, { headers: authHeaderRef.current })
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (!cancelled) setPaymentErrors(d || null); })
        .catch(e => console.warn('/api/payment-errors failed:', e?.message || e));
    };
    const start = () => {
      if (timer) return;
      load();
      timer = setInterval(load, PAYMENT_ERRORS_POLL_MS);
    };
    const stop = () => {
      if (timer) { clearInterval(timer); timer = null; }
    };
    const onVisibility = () => { if (document.hidden) stop(); else start(); };
    if (!document.hidden) start();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      cancelled = true;
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [isConnected, selectedNodeId]);

  // v1.4.68: no polling while the tab is hidden (a background tab, a phone with the
  // screen off). Chrome only slows a hidden tab to about once a minute after five
  // minutes, so a forgotten laptop tab kept polling every 5 s (~15 MB an hour).
  // When the tab is shown again one poll runs at once, then the interval resumes.
  useEffect(() => {
    if (!isConnected) return;
    let interval = null;
    const start = () => {
      if (interval) return;
      fetchMetrics();
      interval = setInterval(fetchMetrics, updateInterval);
    };
    const stop = () => {
      if (interval) { clearInterval(interval); interval = null; }
    };
    const onVisibility = () => { if (document.hidden) stop(); else start(); };
    if (!document.hidden) start();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [isConnected, fetchMetrics, updateInterval]);

  // v1.4.68: the session lists travel only while the Clients & Tunnels panel is
  // open. Opening it fetches at once, so the lists appear without waiting for the
  // next 5 s poll; closing it makes the next poll ask with ?lists=0.
  useEffect(() => {
    const wanted = activePanel === 'sessions';
    const changed = sessionListsWantedRef.current !== wanted;
    sessionListsWantedRef.current = wanted;
    if (wanted && changed && isConnected && !document.hidden) fetchMetrics();
  }, [activePanel, isConnected, fetchMetrics]);

  // Fetch toolkit settings (pi mode, hardware detection) once on connect
  useEffect(() => {
    if (!isConnected || !backendUrlRef.current) return;
    fetch(`${backendUrlRef.current}/settings`, { headers: authHeaderRef.current || {} })
      .then(r => r.ok ? r.json() : null)
      .then(d => {
        if (d) {
          setPiMode(!!d.pi_mode);
          setIsPi(!!d.is_pi);
        }
      })
      .catch(e => console.warn('request failed:', e?.message || e));
  }, [isConnected]);

  // 1-second ticker for live "Xs ago" countdown
  useEffect(() => {
    if (!isConnected) return;
    const tick = setInterval(() => setTickCount(c => c + 1), 1000);
    return () => clearInterval(tick);
  }, [isConnected]);

  // ============ DISCONNECT ============
  const handleDisconnect = () => {
    backendUrlRef.current = '';
    authHeaderRef.current = {};
    try { localStorage.removeItem('myst-auth'); localStorage.removeItem('myst-backend-url'); } catch {}
    setIsConnected(false);
    setSetupMode('loading');
    loadConfig();
  };

  // An update this browser started, within the window a restart can take.
  // localStorage, so it survives the reload the update itself causes.
  const updateRecentlyStarted = () => {
    try {
      const at = parseInt(localStorage.getItem('myst-update-started') || '0', 10);
      return at > 0 && (Date.now() - at) < 12 * 60 * 1000;
    } catch { return false; }
  };

  // v1.4.85: when this fleet master sees a newer toolkit version, ask every node
  // that does not report it yet to check again now. Each node caches its own check
  // for five minutes, so the "update available" tag used to appear card by card.
  // Once per node and version; the node itself allows one forced check per 30 s.
  // At top level, before the early returns below (React error #310).
  const fleetRecheckedRef = useRef(new Set());
  useEffect(() => {
    const latest = updateInfo?.update_available ? updateInfo.latest : null;
    const nodes = metrics?.fleet?.nodes || [];
    if (!latest || nodes.length === 0 || !backendUrlRef.current) return;
    nodes.forEach(n => {
      const known = n.toolkit_update?.latest;
      const key = n.id + '@' + latest;
      if (!n.id || known === latest || fleetRecheckedRef.current.has(key)) return;
      fleetRecheckedRef.current.add(key);
      fetch(`${backendUrlRef.current}/fleet/node/${encodeURIComponent(n.id)}/proxy/api/update-check?refresh=1`,
            { headers: authHeaderRef.current || {} })
        .catch(e => console.warn('fleet update re-check failed:', n.id, e?.message || e));
    });
  }, [updateInfo, metrics?.fleet?.nodes]);

  // ============ UI: LOADING ============
  if (setupMode === 'loading') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 flex items-center justify-center">
        <div className="text-center">
          <div className="inline-block p-4 rounded-lg bg-emerald-500/10 border border-emerald-500/30 mb-6 animate-pulse">
            <Zap className="w-8 h-8 text-emerald-400" />
          </div>
          <h1 className="text-2xl font-bold text-white mb-2">Mysterium Dashboard</h1>
          <p className="text-slate-400">Initializing...</p>
        </div>
      </div>
    );
  }

  // ============ UI: NO CONFIGURATION ============
  if (setupMode === 'no_config') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white font-['SF_Mono',monospace] flex items-center justify-center p-6">
        <div className="max-w-md text-center">
          {/* v1.4.42: this used to fire on any connection error containing the
              word "connect", so a backend that was merely slow to answer told
              the operator an update was running. One operator spent a day and a
              half on that, re-logging in each time because a restart drops the
              session. The screen now needs an update that this browser actually
              started: updateStartedAt is set when the update button is pressed
              and cleared once the backend answers again. Anything else says
              plainly that the backend is not responding. */}
          {connectionError && connectionError.includes('connect') && updateRecentlyStarted() ? (
            <>
              <div className="inline-block p-4 rounded-lg bg-amber-500/10 border border-amber-500/30 mb-6">
                <svg className="w-8 h-8 text-amber-400 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"/>
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"/>
                </svg>
              </div>
              <h1 className="text-2xl font-bold mb-3 text-amber-300">Update in progress…</h1>
              <p className="text-sm text-slate-400 mb-4">The toolkit is restarting after an update. This takes 1–7 minutes depending on your system. The page will reload automatically when the backend is back.</p>
              <div className="bg-slate-900/60 border border-amber-500/20 rounded p-3 mb-5 text-left text-xs text-slate-500">
                If this message persists more than 10 minutes, run: <code className="text-amber-400">systemctl start mysterium-toolkit</code>
              </div>
              <UpdateWaiter onBack={() => { setSetupMode('loading'); setConnectionError(null); loadConfig(); }} />
            </>
          ) : (
            <>
              <div className="inline-block p-4 rounded-lg bg-red-500/10 border border-red-500/30 mb-6">
                <AlertCircle className="w-8 h-8 text-red-400" />
              </div>
              <h1 className="text-2xl font-bold mb-4">
                {connectionError ? 'Backend not responding' : 'Setup Required'}
              </h1>
          {connectionError ? (
            <>
              <div className="bg-slate-900/60 border border-red-500/20 rounded p-3 mb-5 text-left">
                <p className="text-sm text-red-300">{connectionError}</p>
              </div>
              <p className="text-sm text-slate-400 mb-5">Make sure the toolkit backend is running:</p>
              <code className="block bg-slate-800 p-3 rounded border border-slate-700 text-sm mb-5 text-left">
                ./start.sh
              </code>
              <div className="flex gap-3 justify-center">
                <button
                  onClick={() => { setSetupMode('loading'); setConnectionError(null); loadConfig(); }}
                  className="px-5 py-2 bg-emerald-500 hover:bg-emerald-600 text-white rounded font-semibold transition text-sm"
                >
                  Retry
                </button>
              </div>
            </>
          ) : (
            <>
              <p className="text-slate-400 mb-6">The dashboard hasn't been configured yet.</p>
              <p className="text-sm text-slate-500 mb-4">Run the setup wizard:</p>
              <code className="block bg-slate-800 p-4 rounded border border-slate-700 text-sm mb-4">
                sudo ./setup.sh
              </code>
              <p className="text-xs text-slate-500 mb-5">Setup starts the toolkit when it ends. Then press Retry.</p>
              <button
                onClick={() => { setSetupMode('loading'); loadConfig(); }}
                className="px-5 py-2 bg-emerald-500 hover:bg-emerald-600 text-white rounded font-semibold transition text-sm"
              >
                Retry
              </button>
            </>
          )}
            </>
          )}
        </div>
      </div>
    );

  }

  // ============ UI: API KEY INPUT ============
  if (setupMode === 'apikey_input') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white font-['SF_Mono',monospace] flex items-center justify-center p-6">
        <div className="max-w-md">
          <div className="text-center mb-8">
            <div className="inline-block p-4 rounded-lg bg-emerald-500/10 border border-emerald-500/30 mb-6">
              <Zap className="w-8 h-8 text-emerald-400" />
            </div>
            <h1 className="text-2xl font-bold">Mysterium Dashboard</h1>
            <p className="text-slate-400 text-sm mt-2">Enter your API Key</p>
          </div>

          <div className="bg-slate-800/40 border border-slate-700 rounded-lg p-6 backdrop-blur">
            <label className="block text-xs font-semibold text-slate-300 mb-1 tracking-widest">API KEY</label>
            <p className="text-xs text-amber-400/80 mb-3">⚠ Copy &amp; paste your key — do not type it manually.</p>
            <input
              type="password"
              placeholder="Paste your API key here"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && apiKey && connectWithApiKey(apiKey)}
              className="w-full px-4 py-2 bg-slate-900 border border-slate-600 rounded text-white mb-4 focus:border-emerald-400 focus:outline-none"
            />
            <button
              onClick={() => connectWithApiKey(apiKey)}
              disabled={!apiKey}
              className="w-full px-4 py-2 bg-emerald-500 hover:bg-emerald-600 text-white rounded font-semibold transition disabled:opacity-50 disabled:cursor-not-allowed"
            >
              Login
            </button>
            <p className="text-xs text-slate-500 mt-3 text-center">Key set during setup.sh — find it in <code className="bg-slate-800 px-1 rounded">.env</code> or <code className="bg-slate-800 px-1 rounded">config/setup.json</code></p>
          </div>

          {connectionError && (
            <div className="mt-6 p-4 bg-red-500/10 border border-red-500/30 rounded flex gap-3 items-start">
              <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0 mt-0.5" />
              <div>
                <div className="text-sm text-red-200">{connectionError}</div>
                {connectionError.includes('connect') && (
                  <div className="mt-2 text-xs text-slate-400 space-y-1">
                    <div>Is the toolkit backend running? Start it with <code className="bg-slate-800 px-1 rounded">./start.sh</code></div>
                    <div>Is the Mysterium node running? Check: <code className="bg-slate-800 px-1 rounded">sudo systemctl status mysterium-node</code></div>
                    <div>NodeUI: <a href="http://localhost:4449" target="_blank" rel="noopener noreferrer" className="text-slate-300 underline">http://localhost:4449</a></div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  if (setupMode === 'userpass_input') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white font-['SF_Mono',monospace] flex items-center justify-center p-6">
        <div className="max-w-md">
          <div className="text-center mb-8">
            <div className="inline-block p-4 rounded-lg bg-emerald-500/10 border border-emerald-500/30 mb-6">
              <Zap className="w-8 h-8 text-emerald-400" />
            </div>
            <h1 className="text-2xl font-bold">Mysterium Dashboard</h1>
            <p className="text-slate-400 text-sm mt-2">Enter your credentials</p>
          </div>

          <div className="bg-slate-800/40 border border-slate-700 rounded-lg p-6 backdrop-blur">
            <label className="block text-xs font-semibold text-slate-300 mb-1 tracking-widest">USERNAME</label>
            <p className="text-xs text-slate-500 mb-2">Default username: <span className="text-slate-300 font-mono">admin</span></p>
            <input
              type="text"
              placeholder="admin"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full px-4 py-2 bg-slate-900 border border-slate-600 rounded text-white mb-4 focus:border-emerald-400 focus:outline-none"
            />

            <label className="block text-xs font-semibold text-slate-300 mb-2 tracking-widest">PASSWORD</label>
            <input
              type="password"
              placeholder="Password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && username && password && connectWithCredentials(username, password)}
              className="w-full px-4 py-2 bg-slate-900 border border-slate-600 rounded text-white mb-4 focus:border-emerald-400 focus:outline-none"
            />

            <button
              onClick={() => connectWithCredentials(username, password)}
              disabled={!username || !password}
              className="w-full px-4 py-2 bg-emerald-500 hover:bg-emerald-600 text-white rounded font-semibold transition disabled:opacity-50 disabled:cursor-not-allowed"
            >
              Login
            </button>
            <p className="text-xs text-slate-500 mt-3 text-center">Credentials set during setup.sh — find them in <code className="bg-slate-800 px-1 rounded">.env</code> or <code className="bg-slate-800 px-1 rounded">config/setup.json</code></p>
          </div>

          {connectionError && (
            <div className="mt-6 p-4 bg-red-500/10 border border-red-500/30 rounded flex gap-3 items-start">
              <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0 mt-0.5" />
              <div>
                <div className="text-sm text-red-200">{connectionError}</div>
                {connectionError.includes('connect') && (
                  <div className="mt-2 text-xs text-slate-400 space-y-1">
                    <div>Is the toolkit backend running? Start it with <code className="bg-slate-800 px-1 rounded">./start.sh</code></div>
                    <div>Is the Mysterium node running? Check: <code className="bg-slate-800 px-1 rounded">sudo systemctl status mysterium-node</code></div>
                    <div>NodeUI: <a href="http://localhost:4449" target="_blank" rel="noopener noreferrer" className="text-slate-300 underline">http://localhost:4449</a></div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  if (setupMode === 'connected' && isConnected) {
    // ── FLEET LANDING PAGE ─────────────────────────────────────────────────
    // When fleet mode is active and no node is selected yet, show the fleet
    // overview as a dedicated landing page — not embedded in the dashboard.
    // Defined outside the fleet-view block: the toggle is rendered in the node
    // dashboard further down, which is a different scope. Declaring it inside the
    // fleet branch left it undefined there and the whole dashboard failed to render.
    const toggleAutoUpdate = async () => {
      if (autoUpdateBusy || !autoUpdate?.supported) return;
      setAutoUpdateBusy(true);
      try {
        const r = await fetch(`${backendUrlRef.current}/api/autoupdate`, {
          method: 'POST',
          headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: !autoUpdate.enabled }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
          // Surface the failure. Non-200 responses used to be merged into state as
          // if they had succeeded, so a 403 looked exactly like a button that does
          // nothing — no message, no log line, nothing to go on.
          setAutoUpdateError(d.error || `Request failed (HTTP ${r.status})`);
          setAutoUpdateBusy(false);
          return;
        }
        setAutoUpdateError('');
        setAutoUpdate(prev => ({ ...prev, ...d }));
      } catch (e) {
        setAutoUpdateError(e.message || 'Could not reach the backend');
      }
      setAutoUpdateBusy(false);
    };

    if (metrics.fleet?.fleet_mode && !selectedNodeId) {
      const fleetNodes = metrics.fleet.nodes || [];

      // Which nodes are behind, and is anything behind at all.
      //
      // All three update buttons used to hang on updateInfo.update_available,
      // which compares THIS machine's release against the branch. The master is
      // the machine you are looking at and the one whose timer fires first, so
      // it reaches the new version before the others — and at that moment every
      // update button disappeared, while the rest of the fleet sat one or two
      // releases behind with no way to act on it. Observed with the master on
      // 1.4.28 and the two others on 1.4.26 and 1.4.27.
      //
      // A node whose toolkit_version is empty is running a peer older than
      // v1.4.29 and cannot report it; fall back to the master's own answer for
      // those rather than guessing they are fine.
      const fleetLatest = updateInfo?.latest || '';
      // v1.4.58: each node reports its own update status, for the branch it is on.
      // The master's newest version only stands in for nodes too old to report it,
      // and then only when the node is really older — never a "downgrade update".
      const verTuple = (v) => String(v || '').replace(/^v/, '').split('+')[0].split('-')[0]
        .split('.').map(x => parseInt(x, 10) || 0);
      const verOlder = (a, b) => {
        const x = verTuple(a), y = verTuple(b);
        for (let i = 0; i < Math.max(x.length, y.length); i++) {
          if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0);
        }
        return false;
      };
      const nodeIsBehind = (n) => {
        if (n.toolkit_update) return !!n.toolkit_update.update_available;
        const v = n.toolkit_version || '';
        if (!v) return !!updateInfo?.update_available;   // the master's own card, as before
        return !!(fleetLatest && verOlder(v, fleetLatest));
      };
      const nodeLatest = (n) => (n.toolkit_update && n.toolkit_update.latest) || fleetLatest;
      // Same source as nodeIsBehind: the node's own status, or the master's for its own card.
      const nodeSwitch = (n) => toolkitSwitchTarget(n.toolkit_update || (!n.toolkit_version ? updateInfo : null));
      const behindNodes = fleetNodes.filter(nodeIsBehind);
      const anyBehind = behindNodes.length > 0 || !!updateInfo?.update_available;

      // ── Fleet Node Manager — uses top-level state to survive re-renders ───
      const openFleetAdd = () => {
        setFleetEditNode(null);
        setFleetForm({ label: '', toolkit_url: '', url: '', toolkit_api_key: '', toolkit_username: '', toolkit_password: '', tls_cert: '', tls_verify: true });
        setFleetCert({ loading: false, result: null, pin: false });
        setFleetProbeResult(null);
        setFleetSaveError('');
        setFleetConfigLoaded(false);
        setFleetModalOpen(true);
        fetch(`${backendUrlRef.current}/fleet/config`, { headers: authHeaderRef.current })
          .then(r => r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)))
          .then(d => {
            if (!Array.isArray(d.nodes)) throw new Error('no node list in response');
            setFleetConfigNodes(d.nodes);
            setFleetConfigLoaded(true);
          })
          .catch(e => setFleetSaveError('Could not read the fleet list (' + (e?.message || e) + ') — close and reopen before saving.'));
      };

      // v1.4.5: the form used to be filled from the fleet status payload, which
      // deliberately carries no toolkit_api_key — so the key field came up empty,
      // the Save button stayed disabled on `!fleetForm.toolkit_api_key`, and
      // renaming a node was impossible without pasting the key again. The real
      // config comes from /fleet/config; the key itself now stays on the server
      // and an empty field means "leave it as it is".
      const openFleetEdit = (node) => {
        setFleetEditNode(node);
        setFleetCert({ loading: false, result: null, pin: false });
        setFleetForm({
          label: node.label || '', toolkit_url: node.toolkit_url || '', url: node.url || '',
          toolkit_api_key: '', toolkit_username: '', toolkit_password: '',
          tls_cert: node.tls_cert || '', tls_verify: node.tls_verify !== false,
        });
        setFleetProbeResult(null);
        setFleetSaveError('');
        setFleetConfigLoaded(false);
        setFleetModalOpen(true);
        const _openedFor = node.id || node.toolkit_url;
        fetch(`${backendUrlRef.current}/fleet/config`, { headers: authHeaderRef.current })
          .then(r => r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)))
          .then(d => {
            if (!Array.isArray(d.nodes)) throw new Error('no node list in response');
            const list = d.nodes;
            setFleetConfigNodes(list);
            setFleetConfigLoaded(true);
            const cfg = list.find(n => n.id === node.id) || list.find(n => n.toolkit_url === node.toolkit_url);
            if (!cfg) return;
            // v1.4.5: this arrives a moment after the dialog opens, and it used to
            // overwrite the form wholesale — so anything typed in that window was
            // silently reverted to the stored value. Adding the "s" to https:// and
            // watching it disappear was exactly this. Only fill fields the operator
            // has not touched, and only while the dialog still shows this node.
            setFleetForm(f => {
              if ((fleetEditNodeRef.current?.id || fleetEditNodeRef.current?.toolkit_url) !== _openedFor) return f;
              return {
                ...f,
                label: f.label === (node.label || '') ? (cfg.label || f.label) : f.label,
                toolkit_url: f.toolkit_url === (node.toolkit_url || '') ? (cfg.toolkit_url || f.toolkit_url) : f.toolkit_url,
                url: f.url === (node.url || '') ? (cfg.url || f.url) : f.url,
                toolkit_username: f.toolkit_username || cfg.toolkit_username || '',
                tls_cert: f.tls_cert === (node.tls_cert || '') ? (cfg.tls_cert || '') : f.tls_cert,
                tls_verify: f.tls_verify === (node.tls_verify !== false) ? (cfg.tls_verify !== false) : f.tls_verify,
              };
            });
          })
          .catch(() => setFleetSaveError('Could not read fleet config — do not save until this loads.'));
      };

      // Kept out of the JSX: an expression starting with {/ can be mistaken for the
      // opening of a JSX comment by the bundler.
      const fleetUrlIsHttps = String(fleetForm.toolkit_url || '').toLowerCase().startsWith('https://');
      // What pinning a certificate is worth depends entirely on the address the
      // operator just typed, and the panel used to give everyone the same
      // warning regardless. Someone on localhost was told a man-in-the-middle
      // attack becomes possible; someone on a public IP got no more emphasis
      // than that. The result is a warning nobody reads and a correct setup that
      // looks wrong.
      //
      // Read from the input field, not from any knowledge of the remote machine
      // — the master has none before it connects.
      const fleetHost = (String(fleetForm.toolkit_url || '')
        .replace(/^https?:\/\//i, '').split('/')[0].split(':')[0] || '').toLowerCase();
      const fleetReach =
        (fleetHost === 'localhost' || fleetHost === '127.0.0.1' || fleetHost === '::1')
          ? 'loopback'
        : /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(fleetHost)
          ? 'tailscale'
        : /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(fleetHost)
          ? 'lan'
        : 'public';

      const handleFleetProbe = async () => {
        if (!fleetForm.toolkit_url) return;
        setFleetProbing(true);
        setFleetProbeResult(null);
        try {
          const r = await fetch(`${backendUrlRef.current}/fleet/probe`, {
            method: 'POST',
            headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
            body: JSON.stringify({ toolkit_url: fleetForm.toolkit_url, toolkit_api_key: fleetForm.toolkit_api_key, toolkit_username: fleetForm.toolkit_username, toolkit_password: fleetForm.toolkit_password, node_id: fleetEditNode ? fleetEditNode.id : undefined, tls_cert: fleetForm.tls_cert, tls_verify: fleetForm.tls_verify }),
          });
          const d = await r.json();
          setFleetProbeResult(d);
          if (d.success && !fleetForm.label) {
            setFleetForm(f => ({ ...f, label: d.suggested_label || '' }));
          }
        } catch (e) {
          setFleetProbeResult({ success: false, error: e.message });
        }
        setFleetProbing(false);
      };

      const handleFleetSave = async () => {
        if (!fleetForm.toolkit_url) {
          setFleetSaveError('Toolkit URL is required.');
          return;
        }
        const fleetUsesPassword = !!(fleetForm.toolkit_username && fleetForm.toolkit_password);
        if (!fleetEditNode && !fleetForm.toolkit_api_key && !fleetUsesPassword) {
          setFleetSaveError('Give the node\'s toolkit API key, or the username and password it logs in with.');
          return;
        }
        // v1.4.5: this POST rewrites the whole of nodes.json from fleetConfigNodes.
        // If that fetch had not finished, or failed, the list is empty and the save
        // wiped every configured node. Two entries were lost that way in August.
        // v1.4.77: the check covered Edit only — Add did the same with
        // [...emptyList, newNode]. It now applies to both, and the backend refuses
        // any save that drops a configured node not named in remove_ids.
        if (!fleetConfigLoaded) {
          setFleetSaveError('Fleet list not loaded — not saving, as that could erase configured nodes. Close and reopen.');
          return;
        }
        setFleetSaving(true);
        setFleetSaveError('');
        try {
          let updated;
          // Only write tls_* when the URL is https — leaving them on an http node
          // is confusing and they are ignored anyway.
          const isHttps = String(fleetForm.toolkit_url || '').toLowerCase().startsWith('https://');
          const pinNow = isHttps && fleetCert.pin && fleetCert.result && fleetCert.result.success && fleetCert.result.covers_host;
          const tlsFields = isHttps
            ? (pinNow
                // v1.4.53: the backend writes it to config/tls/peers/<id>.pem and pins it.
                ? { tls_cert_pem: fleetCert.result.pem, tls_verify: true }
                : { tls_cert: fleetForm.tls_cert || '', tls_verify: fleetForm.tls_verify !== false })
            : {};
          if (fleetEditNode) {
            // Match on id, not toolkit_url: the URL is itself editable, so matching
            // on it meant that changing it found nothing and the node silently
            // vanished from the saved file.
            let matched = false;
            updated = fleetConfigNodes.map(n => {
              const isTarget = fleetEditNode.id ? (n.id === fleetEditNode.id)
                                                : (n.toolkit_url === fleetEditNode.toolkit_url);
              if (!isTarget) return n;
              matched = true;
              const merged = { ...n, label: fleetForm.label, toolkit_url: fleetForm.toolkit_url, ...tlsFields };
              if (fleetForm.url) merged.url = fleetForm.url;
              // Empty key field means "unchanged" — the backend keeps the stored one.
              if (fleetForm.toolkit_api_key) merged.toolkit_api_key = fleetForm.toolkit_api_key;
              else delete merged.toolkit_api_key;
              // v1.4.89: username + password instead of a key. An empty password
              // keeps the stored one (the backend matches it by username).
              if (fleetForm.toolkit_username) {
                merged.toolkit_username = fleetForm.toolkit_username;
                if (fleetForm.toolkit_password) merged.toolkit_password = fleetForm.toolkit_password;
                else delete merged.toolkit_password;
              } else { delete merged.toolkit_username; delete merged.toolkit_password; }
              if (!isHttps) { delete merged.tls_cert; delete merged.tls_verify; }
              delete merged.has_api_key; delete merged.api_key_hint; delete merged.has_password;
              return merged;
            });
            if (!matched) {
              setFleetSaving(false);
              setFleetSaveError('Could not find this node in the saved config — not saving. Reopen the fleet manager.');
              return;
            }
          } else {
            const newNode = {
              id: fleetForm.label.toLowerCase().replace(/[^a-z0-9]/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '') || `node${fleetConfigNodes.length}`,
              label: fleetForm.label || fleetForm.toolkit_url,
              toolkit_url: fleetForm.toolkit_url,
              ...(fleetForm.toolkit_api_key ? { toolkit_api_key: fleetForm.toolkit_api_key } : {}),
              ...(fleetUsesPassword ? { toolkit_username: fleetForm.toolkit_username, toolkit_password: fleetForm.toolkit_password } : {}),
              ...(fleetForm.url ? { url: fleetForm.url } : {}),
              ...tlsFields,
            };
            updated = [...fleetConfigNodes.map(n => {
              const c = { ...n }; delete c.has_api_key; delete c.api_key_hint; delete c.has_password; return c;
            }), newNode];
          }
          const r = await fetch(`${backendUrlRef.current}/fleet/config`, {
            method: 'POST',
            headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
            body: JSON.stringify({ nodes: updated }),
          });
          const d = await r.json();
          if (d.success) {
            setFleetModalOpen(false);
            setTimeout(fetchMetrics, 500);
          } else {
            setFleetSaveError(d.error || 'Save failed');
          }
        } catch (e) {
          setFleetSaveError(e.message);
        }
        setFleetSaving(false);
      };

      const handleFleetRemove = async (node) => {
        if (!window.confirm(`Remove "${node.label || node.toolkit_url}" from fleet?`)) return;
        setFleetRemoveError('');
        const _name = node.label || node.id || node.toolkit_url;
        try {
          const cfgR = await fetch(`${backendUrlRef.current}/fleet/config`, { headers: authHeaderRef.current });
          if (!cfgR.ok) throw new Error('could not read the fleet list (HTTP ' + cfgR.status + ')');
          const cfg = await cfgR.json();
          if (!Array.isArray(cfg.nodes)) throw new Error('could not read the fleet list');
          // v1.4.77: match on id first — the URL alone could also hit a second entry
          // with the same address. remove_ids tells the backend this drop is meant.
          const isTarget = n => node.id ? n.id === node.id : n.toolkit_url === node.toolkit_url;
          const target = cfg.nodes.find(isTarget);
          if (!target) throw new Error('node not found in the saved config');
          const updated = cfg.nodes.filter(n => !isTarget(n)).map(n => {
            const c = { ...n }; delete c.has_api_key; delete c.api_key_hint; return c;
          });
          const r = await fetch(`${backendUrlRef.current}/fleet/config`, {
            method: 'POST',
            headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
            body: JSON.stringify({ nodes: updated, remove_ids: [target.id || target.toolkit_url] }),
          });
          const d = await r.json().catch(() => ({}));
          if (!r.ok || !d.success) throw new Error(d.error || ('HTTP ' + r.status));
          // Immediately sync local state so the node disappears without waiting for metrics refresh
          setFleetConfigNodes(updated);
          setTimeout(fetchMetrics, 500);
        } catch (e) {
          setFleetRemoveError('Could not remove ' + _name + ': ' + (e?.message || e));
        }
      };


      return (
        <div data-theme={theme} className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white font-['SF_Mono',monospace]">
          {theme !== 'emerald' && <style>{generateThemeCSS(theme)}</style>}
          <div className="max-w-4xl mx-auto px-4 py-10">
            {/* Header */}
            {/* justify-between without wrapping squeezed the title column to a few
                characters on a phone: "v1.4.34 — select a node to view its dashboard"
                broke across five lines next to the buttons. Wrapping lets the button
                group drop to its own line and gives the text the full width. */}
            <div className="flex flex-wrap items-center justify-between gap-3 mb-8">
              <div className="flex items-center gap-3 min-w-0">
                <div className="p-2 bg-violet-500/10 rounded-lg border border-violet-500/20">
                  <span className="text-violet-400 text-lg">⬡</span>
                </div>
                <div>
                  <h1 className="text-lg font-bold tracking-tight">Mysterium Fleet</h1>
                  {/* The tag used to sit inside the sentence, so it wrapped
                      wherever the line happened to end — leaving "↑" dangling
                      after "dashboard" and "v1.4.32 available" on the next line,
                      underlined as though the whole paragraph were a link.
                      Its own flex row keeps it beside the text and lets it move
                      to the next line whole. */}
                  <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                    <span>v{toolkitVersion} — select a node to view its dashboard</span>
                    {updateInfo?.update_available && (
                      <span className="whitespace-nowrap text-amber-400 border border-amber-500/40 bg-amber-500/10 rounded px-1.5 py-0.5" title={fleetUpdateBadge(updateInfo).title}>
                        {fleetUpdateBadge(updateInfo).text}
                      </span>
                    )}
                    {/* v1.4.68: the fleet master's own install. v1.4.85: its popup can
                        also set the branch of every fleet node. */}
                    <BranchSelector
                      localUrl={backendUrlRef.current}
                      authHeaders={authHeaderRef.current}
                      fleetTargets={fleetNodes.map(n => ({ id: n.id, label: n.label }))}
                      onChanged={() => {
                        fetch('/api/update-check').then(r => r.ok ? r.json() : null)
                          .then(d => { if (d) setUpdateInfo(d); })
                          .catch(e => console.warn('/api/update-check failed:', e?.message || e));
                      }}
                    />
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-3">
                <span className={`text-xs px-2 py-1 rounded-full font-medium ${
                  metrics.fleet.fleet_online === metrics.fleet.fleet_nodes
                    ? 'bg-emerald-500/20 text-emerald-300'
                    : 'bg-amber-500/20 text-amber-300'
                }`}>{metrics.fleet.fleet_online}/{metrics.fleet.fleet_nodes} online</span>
                {anyBehind && (
                  <button
                    onClick={async () => {
                      // Only the nodes that need it. Sending system/update to a
                      // node already on the latest release restarts its backend
                      // for nothing and drops whoever is connected to it.
                      const ids = (behindNodes.length ? behindNodes : fleetNodes).map(n => n.id);
                      // v1.4.42: say what pressing this does. The request only
                      // schedules the update on each node; its own timer applies
                      // it within the hour. Without a word about that the button
                      // looks like it did nothing, and the operator presses it
                      // again — or goes looking for a failure that is not there.
                      setFleetUpdateNote(`Scheduled on ${ids.length} node${ids.length !== 1 ? 's' : ''} — each applies it within the hour`);
                      for (const id of ids) {
                        setNodeUpdateStates(s => ({ ...s, [id]: 'updating' }));
                      }
                      await Promise.all(ids.map(async id => {
                        try {
                          const url = `${backendUrlRef.current}/fleet/node/${encodeURIComponent(id)}/proxy/system/update`;
                          const r = await fetch(url, { method: 'POST', headers: authHeaderRef.current || {} });
                          const d = await r.json();
                          setNodeUpdateStates(s => ({ ...s, [id]: d.success ? 'done' : 'error' }));
                          setFleetUpdateResults(r => ({ ...r, [id]: d.success ? 'scheduled' : (d.error || 'refused') }));
                        } catch (e) {
                          setNodeUpdateStates(s => ({ ...s, [id]: 'error' }));
                          setFleetUpdateResults(r => ({ ...r, [id]: e?.message || 'unreachable' }));
                        }
                      }));
                    }}
                    className="text-xs px-3 py-1.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 transition font-semibold"
                  >
                    {fleetUpdateLabel(behindNodes.map(nodeSwitch), updateInfo?.latest, toolkitSwitchTarget(updateInfo))}
                  </button>
                )}
                {fleetUpdateNote && (
                  <span className="text-[10px] text-slate-400 max-w-xs">
                    {fleetUpdateNote}
                    {Object.keys(fleetUpdateResults).length > 0 && (
                      <span className="block text-slate-500">
                        {Object.entries(fleetUpdateResults)
                          .map(([id, r]) => `${id}: ${r}`)
                          .join(' · ')}
                      </span>
                    )}
                  </span>
                )}
                <>
                  {/* Add Node button */}
                  <button onClick={openFleetAdd}
                    className="px-3 py-1.5 text-xs font-semibold rounded border border-violet-500/40 bg-violet-500/10 text-violet-300 hover:bg-violet-500/20 hover:border-violet-400 transition flex items-center gap-1.5">
                    <span>⊕</span> Add Node
                  </button>

                  {/* Edit buttons on node cards — injected via data attribute */}
                  {fleetNodes.map(n => (
                    <button key={`edit-${n.id}`} data-edit-node={n.id}
                      onClick={() => openFleetEdit(n)}
                      className="hidden" />
                  ))}

                  {/* Modal */}
                  {fleetModalOpen && (
                    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4 py-6 overflow-y-auto">
                      {/* v1.4.6: the dialog had no height limit and no scroll, so on a
                          short viewport — a laptop screen, and every phone — the lower
                          half simply ran off the bottom, taking Save Changes with it.
                          It grew worse in v1.4.5 with the TequilAPI field and the TLS
                          block. Cap it to the viewport and let the body scroll; the
                          header and the buttons stay put so the way out is always
                          visible. */}
                      <div className="w-full max-w-md bg-slate-900 border border-violet-500/20 rounded-xl shadow-2xl flex flex-col max-h-[90vh] my-auto">
                        {/* Modal header */}
                        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800">
                          <div className="flex items-center gap-2">
                            <span className="text-violet-400">⬡</span>
                            <h3 className="text-sm font-semibold text-slate-200">
                              {fleetEditNode ? 'Edit Node' : 'Add Node to Fleet'}
                            </h3>
                          </div>
                          <button onClick={() => setFleetModalOpen(false)} className="text-slate-500 hover:text-white transition">✕</button>
                        </div>

                        {/* Modal body */}
                        <div className="px-5 py-4 space-y-4 overflow-y-auto flex-1 min-h-0">
                          {/* Toolkit URL */}
                          <div>
                            <label className="block text-xs text-slate-400 mb-1">Toolkit URL <span className="text-red-400">*</span></label>
                            <input
                              value={fleetForm.toolkit_url}
                              onChange={e => {
                                let v = e.target.value.trim();
                                setFleetForm(f => ({ ...f, toolkit_url: v })); setFleetCert({ loading: false, result: null, pin: false });
                                setFleetProbeResult(null);
                              }}
                              onBlur={e => {
                                let v = e.target.value.trim();
                                // Auto-fix bare IP or hostname: add http:// and :5000
                                if (v && !v.startsWith('http')) v = 'http://' + v;
                                if (v && /^http:\/\/[\d.a-zA-Z-]+$/.test(v)) v = v + ':5000';
                                setFleetForm(f => ({ ...f, toolkit_url: v })); setFleetCert({ loading: false, result: null, pin: false });
                              }}
                              placeholder="http://NODE_IP:5000"
                              className="w-full bg-slate-800 border border-slate-600 focus:border-violet-400 rounded px-3 py-2 text-xs text-slate-200 outline-none transition font-mono"
                            />
                            <p className="text-xs text-slate-600 mt-1">IP address and port of the remote toolkit backend</p>
                          </div>

                          {/* v1.4.89: no TequilAPI URL field. The master reads every node
                              through its toolkit; the node API listens on 127.0.0.1 only
                              and cannot be reached from another machine. A value the
                              connection test fills in is still kept in nodes.json. */}

                          {/* API Key */}
                          <div>
                            <label className="block text-xs text-slate-400 mb-1">
                              API Key {!fleetEditNode && <span className="text-red-400">*</span>}
                            </label>
                            <input
                              type="password"
                              value={fleetForm.toolkit_api_key}
                              onChange={e => { setFleetForm(f => ({ ...f, toolkit_api_key: e.target.value })); setFleetProbeResult(null); }}
                              placeholder={fleetEditNode
                                ? ((() => {
                                    const cfg = fleetConfigNodes.find(n => n.id === fleetEditNode.id)
                                             || fleetConfigNodes.find(n => n.toolkit_url === fleetEditNode.toolkit_url);
                                    return cfg && cfg.has_api_key
                                      ? 'Unchanged — stored key ending …' + (cfg.api_key_hint || '')
                                      : 'No key stored — paste one';
                                  })())
                                : "Paste API key from remote node's config/setup.json"}
                              className="w-full bg-slate-800 border border-slate-600 focus:border-violet-400 rounded px-3 py-2 text-xs text-slate-200 outline-none transition font-mono"
                            />
                            {fleetEditNode && (
                              <p className="text-xs text-slate-600 mt-1">Leave empty to keep the current key. The key stays on the server and is never sent to this page.</p>
                            )}
                          </div>

                          {/* v1.4.89: a node whose toolkit logs in with a username and password */}
                          <div>
                            <label className="block text-xs text-slate-400 mb-1">Or its login <span className="text-slate-600">(a toolkit set up with username and password)</span></label>
                            <div className="flex gap-2">
                              <input
                                value={fleetForm.toolkit_username}
                                onChange={e => { setFleetForm(f => ({ ...f, toolkit_username: e.target.value.trim() })); setFleetProbeResult(null); }}
                                placeholder="username"
                                autoComplete="off"
                                className="w-1/2 bg-slate-800 border border-slate-600 focus:border-violet-400 rounded px-3 py-2 text-xs text-slate-200 outline-none transition font-mono"
                              />
                              <input
                                type="password"
                                value={fleetForm.toolkit_password}
                                onChange={e => { setFleetForm(f => ({ ...f, toolkit_password: e.target.value })); setFleetProbeResult(null); }}
                                placeholder={fleetEditNode && fleetForm.toolkit_username ? 'Unchanged' : 'password'}
                                autoComplete="new-password"
                                className="w-1/2 bg-slate-800 border border-slate-600 focus:border-violet-400 rounded px-3 py-2 text-xs text-slate-200 outline-none transition font-mono"
                              />
                            </div>
                            <p className="text-xs text-slate-600 mt-1">Used only when no API key is given. The password stays on this server.</p>
                          </div>

                          {/* TLS — only relevant for https:// nodes */}
                          {fleetUrlIsHttps && (
                            <div className="border border-emerald-500/30 bg-emerald-500/5 rounded p-3 space-y-2">
                              <p className="text-xs text-emerald-300 font-semibold">TLS certificate</p>
                              <p className="text-xs text-slate-500">
                                Toolkit certificates are self-signed, so a browser and this master cannot
                                verify them against a public authority. Whether that matters depends on how
                                this node is reached.
                              </p>
                              {fleetReach === 'loopback' && (
                                <p className="text-xs text-slate-400">
                                  <span className="text-emerald-300">This address is on this machine.</span>{' '}
                                  The traffic never leaves it, so there is nothing to intercept. Tick
                                  <em> skip verification</em> below; pinning adds no protection here.
                                </p>
                              )}
                              {fleetReach === 'tailscale' && (
                                <p className="text-xs text-slate-400">
                                  <span className="text-emerald-300">This is a Tailscale address.</span>{' '}
                                  That connection is already encrypted and authenticated on keys, so
                                  <em> skip verification</em> is the normal choice. Pinning as a second layer
                                  works only if the node&apos;s certificate lists this address —
                                  <em> Fetch certificate</em> shows whether it does.
                                </p>
                              )}
                              {fleetReach === 'lan' && (
                                <p className="text-xs text-slate-400">
                                  <span className="text-emerald-300">This is a private network address.</span>{' '}
                                  Anyone able to intercept it is already on your network. Either choice is
                                  reasonable; pinning is stricter.
                                </p>
                              )}
                              {fleetReach === 'public' && (
                                <p className="text-xs text-amber-300">
                                  <span className="font-semibold">This address is reachable from the internet.</span>{' '}
                                  Pin the certificate here. Without it the connection is encrypted but not
                                  authenticated, and anything between this master and the node could
                                  impersonate it — including your API key.
                                  <span className="block text-slate-500 mt-1">
                                    Use Fetch certificate below, check the fingerprint matches the one on
                                    that node's Toolkit card, and save with "Pin" ticked.
                                  </span>
                                </p>
                              )}
                              <div className="space-y-1">
                                <button
                                  type="button"
                                  disabled={fleetCert.loading}
                                  onClick={async () => {
                                    setFleetCert({ loading: true, result: null, pin: false });
                                    try {
                                      const r = await fetch(`${backendUrlRef.current}/fleet/fetch-cert`, {
                                        method: 'POST',
                                        headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                                        body: JSON.stringify({ toolkit_url: fleetForm.toolkit_url }),
                                      });
                                      const d = await r.json();
                                      setFleetCert({ loading: false, result: d, pin: !!(d.success && d.covers_host) });
                                    } catch (e) {
                                      setFleetCert({ loading: false, result: { success: false, error: e.message }, pin: false });
                                    }
                                  }}
                                  className="px-2 py-1 rounded border border-emerald-500/40 text-emerald-300 text-xs hover:bg-emerald-500/10 disabled:opacity-50"
                                >
                                  {fleetCert.loading ? 'Fetching…' : 'Fetch certificate'}
                                </button>
                                {fleetCert.result && !fleetCert.result.success && (
                                  <p className="text-xs text-red-300">{'✗ ' + fleetCert.result.error}</p>
                                )}
                                {fleetCert.result && fleetCert.result.success && (
                                  <div className="text-xs space-y-1 p-2 rounded bg-slate-900/60 border border-slate-700">
                                    <div className="text-slate-400">{'SHA-256 fingerprint'}</div>
                                    <div className="font-mono text-[10px] text-slate-200 break-all">{fleetCert.result.fingerprint}</div>
                                    <div className="text-slate-500">
                                      {'Compare it with the fingerprint on that node\u2019s Toolkit card (System Health \u2192 Toolkit) before pinning.'}
                                    </div>
                                    <div className="text-slate-500">{'Valid for: ' + (fleetCert.result.sans || []).join(', ')}</div>
                                    {fleetCert.result.covers_host ? (
                                      <label className="flex items-center gap-2 cursor-pointer text-emerald-300">
                                        <input
                                          type="checkbox"
                                          checked={fleetCert.pin}
                                          onChange={e => setFleetCert(c => ({ ...c, pin: e.target.checked }))}
                                        />
                                        {'Pin this certificate when saving'}
                                      </label>
                                    ) : (
                                      <p className="text-amber-300">
                                        {'This certificate does not list ' + fleetCert.result.host + ', so pinning it on this address cannot work. '
                                          + 'On that node, regenerate the certificate (start.sh \u2192 Security \u2192 TLS) so it includes this address, '
                                          + 'then fetch it again. On a Tailscale address, skipping verification is safe meanwhile.'}
                                      </p>
                                    )}
                                  </div>
                                )}
                              </div>
                              <input
                                type="text"
                                value={fleetForm.tls_cert}
                                onChange={e => { setFleetForm(f => ({ ...f, tls_cert: e.target.value })); setFleetProbeResult(null); }}
                                placeholder="config/tls/peers/nodename.pem"
                                className="w-full bg-slate-800 border border-slate-600 focus:border-emerald-400 rounded px-3 py-2 text-xs text-slate-200 outline-none transition font-mono"
                              />
                              <label className="flex items-start gap-2 cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={fleetForm.tls_verify === false}
                                  onChange={e => { setFleetForm(f => ({ ...f, tls_verify: !e.target.checked })); setFleetProbeResult(null); }}
                                  className="mt-0.5"
                                />
                                <span className="text-xs text-slate-400">
                                  Skip certificate verification
                                  {/* The same alarm for every address taught people to ignore it. It is
                                      true on a public address and misleading on loopback, where there is
                                      no network to attack. */}
                                  <span className={`block ${fleetReach === 'public' ? 'text-amber-400/80' : 'text-slate-500'}`}>
                                    {fleetReach === 'public'
                                      ? 'Traffic stays encrypted but is not authenticated — anything between '
                                        + 'this master and the node could impersonate it. On an address '
                                        + 'reachable from the internet, pin the certificate instead.'
                                      : fleetReach === 'loopback'
                                      ? 'Traffic stays encrypted but is not verified against a certificate. '
                                        + 'On this machine there is no network for anyone to sit in.'
                                      : 'Traffic stays encrypted but is not verified against a certificate. '
                                        + 'Reasonable on a network you control; also the way to keep a node '
                                        + 'working whose IP address changes.'}
                                  </span>
                                </span>
                              </label>
                            </div>
                          )}
                          <button onClick={handleFleetProbe} disabled={fleetProbing || !fleetForm.toolkit_url}
                            className="w-full py-2 text-xs font-semibold rounded border border-violet-500/40 bg-violet-500/10 text-violet-300 hover:bg-violet-500/20 transition disabled:opacity-40">
                            {fleetProbing ? '⟳ Testing connection…' : '⚡ Test Connection & Auto-discover'}
                          </button>

                          {/* Probe result */}
                          {fleetProbeResult && (
                            <div className={`p-3 rounded text-xs border ${fleetProbeResult.success ? 'bg-emerald-500/10 border-emerald-500/30' : 'bg-red-500/10 border-red-500/30'}`}>
                              {fleetProbeResult.success ? (
                                <div className="space-y-1">
                                  <div className="text-emerald-300 font-semibold">✓ Connection successful</div>
                                  {fleetProbeResult.identity && <div className="text-slate-400 font-mono">{fleetProbeResult.identity.slice(0,10)}…{fleetProbeResult.identity.slice(-6)}</div>}
                                  <div className="flex gap-3 text-slate-400">
                                    {fleetProbeResult.version && <span>v{fleetProbeResult.version}</span>}
                                    {fleetProbeResult.ip && <span>{fleetProbeResult.ip}</span>}
                                    {fleetProbeResult.nat && <span>NAT: {fleetProbeResult.nat}</span>}
                                  </div>
                                </div>
                              ) : (
                                <div className="text-red-300">
                                  ✗ {fleetProbeResult.error}
                                  {fleetProbeResult.suggest_url && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setFleetForm(f => ({ ...f, toolkit_url: fleetProbeResult.suggest_url }));
                                        setFleetCert({ loading: false, result: null, pin: false });
                                        setFleetProbeResult(null);
                                      }}
                                      className="ml-2 px-2 py-0.5 rounded border border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/10"
                                    >
                                      {'Use ' + fleetProbeResult.suggest_url}
                                    </button>
                                  )}
                                </div>
                              )}
                            </div>
                          )}

                          {/* Label */}
                          <div>
                            <label className="block text-xs text-slate-400 mb-1">Label</label>
                            <input
                              value={fleetForm.label}
                              onChange={e => setFleetForm(f => ({ ...f, label: e.target.value }))}
                              placeholder="My VPS Node"
                              className="w-full bg-slate-800 border border-slate-600 focus:border-violet-400 rounded px-3 py-2 text-xs text-slate-200 outline-none transition"
                            />
                            <p className="text-xs text-slate-600 mt-1">Display name in the fleet overview (auto-filled after test)</p>
                          </div>

                          {fleetSaveError && <div className="text-xs text-red-400">✗ {fleetSaveError}</div>}
                        </div>

                        {/* Modal footer */}
                        <div className="flex items-center justify-between px-5 py-4 border-t border-slate-800">
                          <div className="flex items-center gap-2">
                            <button onClick={() => setFleetModalOpen(false)}
                              className="px-4 py-2 text-xs rounded border border-slate-700 text-slate-400 hover:text-white hover:border-slate-500 transition">
                              Cancel
                            </button>
                            {fleetEditNode && (
                              <button onClick={() => { setFleetModalOpen(false); handleFleetRemove(fleetEditNode); }}
                                className="px-4 py-2 text-xs rounded border border-red-500/40 bg-red-500/10 text-red-400 hover:bg-red-500/20 transition"
                                title="Remove this node from fleet">
                                ✕ Delete Node
                              </button>
                            )}
                          </div>
                          <button onClick={handleFleetSave} disabled={fleetSaving || !fleetForm.toolkit_url || (!fleetEditNode && !fleetForm.toolkit_api_key && !(fleetForm.toolkit_username && fleetForm.toolkit_password))}
                            className="px-4 py-2 text-xs font-semibold rounded border border-violet-500/40 bg-violet-500/20 text-violet-200 hover:bg-violet-500/30 transition disabled:opacity-40">
                            {fleetSaving ? '⟳ Saving…' : fleetEditNode ? '✓ Save Changes' : '⊕ Add to Fleet'}
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </>
                <button onClick={() => {
                    try { localStorage.removeItem('myst-auth'); localStorage.removeItem('myst-backend-url'); } catch {}
                    setIsConnected(false);
                    setSetupMode('apikey_input');
                  }}
                  className="text-xs px-3 py-1.5 rounded border border-slate-700 bg-slate-800/60 text-slate-400 hover:text-white hover:border-slate-500 transition">
                  Logout
                </button>
              </div>
            </div>

            {/* Fleet aggregate bar */}
            <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-500 mb-8 pb-4 border-b border-slate-800">
              <span>Unsettled: <span className="text-emerald-400 font-semibold">{(Number(metrics.fleet.fleet_earnings?.unsettled)||0).toFixed(4)} MYST</span></span>
              <span>In-system: <span className="text-cyan-400/80 font-semibold">{((Number(metrics.fleet.fleet_earnings?.unsettled)||0) + (Number(metrics.fleet.fleet_earnings?.balance)||0)).toFixed(4)} MYST</span></span>
              <span>Net lifetime: <span className="text-slate-300">{((Number(metrics.fleet.fleet_earnings?.lifetime)||0) * 0.80).toFixed(4)} MYST</span></span>
              <span className="text-slate-700">|</span>
              <span>Gross: <span className="text-slate-500">{(Number(metrics.fleet.fleet_earnings?.lifetime)||0).toFixed(4)} MYST</span> <span className="text-slate-700 text-[10px]">(pre 20% fee)</span></span>
              {fleetMystPrice?.usd && <span>≈ <span className="text-slate-300 font-semibold">${((Number(metrics.fleet.fleet_earnings?.unsettled)||0) * fleetMystPrice.usd).toFixed(2)}</span> / <span className="text-slate-300 font-semibold">€{((Number(metrics.fleet.fleet_earnings?.unsettled)||0) * fleetMystPrice.eur).toFixed(2)}</span></span>}
              <span>Active sessions: <span className="text-slate-300">{Number(metrics.fleet.fleet_sessions?.active)||0}</span></span>
              <span>Nodes: <span className="text-slate-300">{metrics.fleet.fleet_nodes}</span></span>
            </div>

            {metrics.fleet?.self_in_fleet === false && (
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300 bg-slate-800/60 border border-slate-600/50 rounded px-3 py-2">
                <span>This toolkit's own node is not in the fleet, so it has no card here.</span>
                <button
                  disabled={selfAddBusy}
                  onClick={async () => {
                    // The full saved list goes back with the new entry — the backend
                    // refuses a save that would drop a configured node (v1.4.77).
                    // self: true lets the backend fill in its own key and certificate.
                    setSelfAddBusy(true);
                    setSelfAddNote('');
                    try {
                      const cfgR = await fetch(`${backendUrlRef.current}/fleet/config`, { headers: authHeaderRef.current });
                      if (!cfgR.ok) throw new Error('could not read the fleet list (HTTP ' + cfgR.status + ')');
                      const cfg = await cfgR.json();
                      if (!Array.isArray(cfg.nodes)) throw new Error('could not read the fleet list');
                      const keep = cfg.nodes.map(n => { const c = { ...n }; delete c.has_api_key; delete c.api_key_hint; return c; });
                      const id = keep.some(n => n.id === 'this-toolkit') ? 'this-toolkit-' + Date.now() : 'this-toolkit';
                      const entry = { id, label: 'This toolkit', toolkit_url: window.location.origin, self: true };
                      const r = await fetch(`${backendUrlRef.current}/fleet/config`, {
                        method: 'POST',
                        headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                        body: JSON.stringify({ nodes: [...keep, entry] }),
                      });
                      const d = await r.json().catch(() => ({}));
                      if (!r.ok || !d.success) throw new Error(d.error || ('HTTP ' + r.status));
                      setTimeout(fetchMetrics, 1500);
                    } catch (e) {
                      setSelfAddNote('Could not add it: ' + (e?.message || e));
                    } finally {
                      setSelfAddBusy(false);
                    }
                  }}
                  className="text-xs rounded px-2 py-1 border border-emerald-500/40 text-emerald-300 bg-emerald-500/10 hover:bg-emerald-500/20 disabled:opacity-50"
                >
                  {selfAddBusy ? 'Adding…' : '⊕ Add this toolkit\'s own node'}
                </button>
                {selfAddNote && <span className="w-full text-red-300">{selfAddNote}</span>}
              </div>
            )}
            <FleetNotices fleet={metrics.fleet} />
            {fleetRemoveError && (
              <div className="mb-3 flex items-start justify-between gap-3 text-xs text-red-300 bg-red-950/40 border border-red-500/30 rounded px-3 py-2">
                <span>✗ {fleetRemoveError}</span>
                <button onClick={() => setFleetRemoveError('')} className="text-red-400/70 hover:text-red-300" title="Dismiss">✕</button>
              </div>
            )}
            {/* v1.4.87: a toolkit installed without a node of its own starts here,
                with no nodes yet. */}
            {fleetNodes.length === 0 && (
              <div className="mb-4 p-4 rounded-xl border border-violet-500/30 bg-violet-500/5 text-sm text-slate-300">
                <div className="font-semibold text-violet-200 mb-1">No nodes yet</div>
                <div className="text-xs text-slate-400">
                  This toolkit has no node of its own. Use <strong className="text-violet-300">⊕ Add Node</strong> above
                  and enter the address and API key of the toolkit on each node machine. The API key is shown
                  at the end of setup on that machine, and in its config/setup.json (dashboard_api_key).
                </div>
              </div>
            )}
            {/* Node cards grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {fleetNodes.map(n => {
                const isOn = n.status === 'online';
                const shortW = n.wallet ? `${n.wallet.slice(0,6)}…${n.wallet.slice(-4)}` : '';
                return (
                  <button key={n.id}
                    onClick={() => {
                      setSelectedNodeId(n.id);
                      selectedNodeRef.current = n.id;
                      setArchiveOffset(0);
                      setTimeout(fetchMetrics, 50);
                    }}
                    className={`text-left p-4 rounded-xl border transition-all duration-200 hover:scale-[1.01] ${
                      isOn
                        ? 'bg-slate-800/50 border-slate-700 hover:border-violet-500/50 hover:bg-violet-500/5'
                        : 'bg-slate-900/50 border-red-500/20 hover:border-red-400/30 opacity-80'
                    }`}
                  >
                    <div className="flex items-center justify-between mb-3">
                      <div className="flex items-center gap-2">
                        <span className={`text-sm ${isOn ? 'text-emerald-400' : 'text-red-400'}`}>{isOn ? '●' : '○'}</span>
                        <span className="font-semibold text-sm text-white">{n.label || n.id}</span>
                      </div>
                      <span className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${
                        isOn ? 'bg-emerald-500/20 text-emerald-300' : 'bg-red-500/20 text-red-300'
                      }`}>{isOn ? 'Online' : 'Offline'}</span>
                    </div>
                    <div className="space-y-1.5 text-xs">
                      {shortW && <div className="font-mono text-cyan-400/80">{shortW}</div>}
                      <div className="flex gap-3 text-slate-500">
                        {n.version && <span>v{n.version}</span>}
                        {nodeUpdateInfo?.update_available && n.version === nodeUpdateInfo.current && <div className="mt-0.5"><span className="text-amber-400 border border-amber-500/40 bg-amber-500/10 rounded px-1 text-[9px]" title={`Node v${nodeUpdateInfo.latest} available`}>↑ {nodeUpdateInfo.latest}</span></div>}
                        {n.uptime && <span>up {formatUptime(n.uptime)}</span>}
                        <span>NAT: {fmtNat(n.nat, isOn)}</span>
                      </div>
                      {/* Toolkit update button per node */}
                      {nodeIsBehind(n) && (
                        <div className="mt-1" onClick={e => e.stopPropagation()}>
                          {nodeUpdateStates[n.id] === 'updating' ? (
                            <span className="text-[10px] text-amber-400 animate-pulse">⟳ Updating…</span>
                          ) : nodeUpdateStates[n.id] === 'done' ? (
                            <span className="text-[10px] text-emerald-400">✓ Update sent — restarting</span>
                          ) : nodeUpdateStates[n.id] === 'error' ? (
                            <span className="text-[10px] text-red-400" title={nodeUpdateErrors[n.id] || ''}>✗ Update failed{nodeUpdateErrors[n.id] ? ': ' + nodeUpdateErrors[n.id] : ''}</span>
                          ) : (
                            <button
                              onClick={async () => {
                                setNodeUpdateStates(s => ({ ...s, [n.id]: 'updating' }));
                                try {
                                  const url = `${backendUrlRef.current}/fleet/node/${encodeURIComponent(n.id)}/proxy/system/update`;
                                  const r = await fetch(url, { method: 'POST', headers: authHeaderRef.current || {} });
                                  const d = await r.json();
                                  setNodeUpdateStates(s => ({ ...s, [n.id]: d.success ? 'done' : 'error' }));
                                  if (!d.success) setNodeUpdateErrors(s => ({ ...s, [n.id]: d.error || 'refused' }));
                                } catch {
                                  setNodeUpdateStates(s => ({ ...s, [n.id]: 'error' }));
                                }
                              }}
                              className="text-[10px] px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 transition"
                            >{nodeSwitch(n) ? '↑ Switch to ' + nodeSwitch(n) : '↑ Update to v' + nodeLatest(n)}</button>
                          )}
                        </div>
                      )}
                      <div className="flex gap-3">
                        <span className="text-emerald-300 font-semibold">{(Number(n.earnings?.unsettled)||0).toFixed(4)} MYST</span>
                        {n.sessions?.active > 0 && <span className="text-slate-400">{n.sessions.active} sessions</span>}
                      </div>
                      {/* Today earnings + uptime + efficiency + quality */}
                      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] mt-0.5">
                        {/* v1.4.90: "Today: 0.0000" on a node whose total stands
                            still while its sessions pay is not a fact but a gap. */}
                        {n.earnings?.uncredited?.active ? (
                          <span className="text-amber-300" title="Paid sessions that the node's earnings total does not show. Not included in any earnings figure.">
                            Not credited: <span className="font-semibold">{Number(n.earnings.uncredited.total || 0).toFixed(4)}</span> MYST since {String(n.earnings.uncredited.since || '').slice(0, 10)}
                          </span>
                        ) : n.earnings?.daily != null && (
                          <span className="text-cyan-400/80">
                            Today: <span className="font-semibold">{Number(Number(n.earnings?.daily||0)).toFixed(4)}</span> MYST
                          </span>
                        )}
                        {(n.node_quality?.uptime_24h_local ?? n.node_quality?.uptime_24h_net) != null && (() => {
                          // v1.4.5 — was two separate spans, and the projection one
                          // returned null at 100% uptime. That left the Pi with a row
                          // the other cards did not have. Now one span: the projection
                          // is phrased as what the uptime costs, and only appears when
                          // it differs from Today.
                          const upPct = (n.node_quality?.uptime_24h_local ?? n.node_quality?.uptime_24h_net) ?? 0;
                          const cls = upPct >= 90 ? 'text-emerald-400/70' : upPct >= 70 ? 'text-amber-400/70' : 'text-red-400/70';
                          const up = upPct / 100;
                          const showProj = n.earnings?.daily != null && up > 0 && up < 1.0 && !n.earnings?.uncredited?.active;
                          const eff = showProj ? (Number(n.earnings.daily) / up) : 0;
                          return (
                            <span className={cls}>
                              Up: {upPct.toFixed(1)}%
                              {showProj && (
                                <span className="text-slate-500" title="Estimated daily earnings had the node been reachable all day">
                                  {' \u2192 ' + (eff || 0).toFixed(4) + '/day at 100%'}
                                </span>
                              )}
                            </span>
                          );
                        })()}
                        {/* v1.4.86: the Discovery quality score, out of 3. On 11 Nov the
                            home nodes fell from ~3 to 0.11 and the fleet page did not show it. */}
                        {(n.node_quality?.quality_score != null || n.node_quality?.monitoring_failed) && (() => {
                          const qs = n.node_quality?.quality_score;
                          const qFailed = n.node_quality?.monitoring_failed === true;
                          const qcls = qFailed || (qs != null && qs < QUALITY_B2B) ? 'text-red-400/80'
                            : qs != null && qs < QUALITY_ALL ? 'text-amber-400/80' : 'text-emerald-400/70';
                          return (
                            <span className={qcls} title={QUALITY_HELP}>
                              {'Q: ' + (qs != null ? Number(qs).toFixed(2) : '—') + (qFailed ? ' · monitoring failed' : '')}
                            </span>
                          );
                        })()}
                      </div>
                      {n.error && <div className="text-red-400/80 text-[10px]">⚠ {n.error}</div>}
                    </div>
                    <div className="mt-3 pt-2 border-t border-slate-700/50 text-[10px] text-slate-600 flex items-center justify-between">
                      {/* v1.4.6: "Peer mode" described our own plumbing rather than
                          what the operator gets. Both labels now say what data is
                          available, which is the only thing the distinction changes. */}
                      <span>{n.peer_mode ? 'Toolkit node — full history' : 'Node API only — live data'}</span>
                      <div className="flex items-center gap-2">
                        <button onClick={(e) => { e.stopPropagation(); document.querySelector(`[data-edit-node="${n.id}"]`)?.click(); }}
                          className="text-slate-600 hover:text-violet-400 transition px-1" title="Edit node">✎</button>
                        <button onClick={(e) => { e.stopPropagation(); handleFleetRemove(n); }}
                          className="text-slate-600 hover:text-red-400 transition px-1" title="Remove node from fleet">⊗</button>
                        <span className="text-violet-400">View dashboard →</span>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Footer */}
            <div className="mt-12 mb-6 text-center">
              <div className="inline-flex flex-col items-center gap-2 px-8 py-4 rounded-xl bg-slate-900/20 border border-slate-800/50 backdrop-blur">
                <div className="flex items-center gap-2 text-xs text-slate-500">
                  <span className="text-slate-600">⟨</span>
                  <span>Crafted with</span>
                  <span className="text-rose-400 animate-pulse text-sm">♥</span>
                  <span>by</span>
                  <span className="font-semibold text-emerald-400/80">Ian Johnsons</span>
                  <span className="text-slate-600">⟩</span>
                </div>
                <div className="text-xs text-slate-600 tracking-wider">
                  Mysterium Node Toolkit v{toolkitVersion} — Free &amp; Open Source (AGPL-3.0)
                </div>
              </div>
            </div>
          </div>
        </div>
      );
    }

    return (
      <div data-theme={theme} className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white font-['SF_Mono',monospace] overflow-x-hidden">

        {/* ── Degraded-state health toast ── */}
        {healthToast && (
          <div className={`fixed bottom-4 right-4 z-[100] flex items-center gap-2 px-3 py-2 rounded-lg border shadow-lg text-xs backdrop-blur cursor-pointer transition-all opacity-90 hover:opacity-100
            ${healthToast.level === 'critical' ? 'bg-red-950/80 border-red-500/40 text-red-300' : 'bg-slate-900/90 border-amber-500/30 text-amber-300'}`}
            onClick={() => { setActivePanel('health'); healthToastDismissedRef.current = healthToast.level; setHealthToast(null); }}
          >
            <span className="text-[10px]">{healthToast.level === 'critical' ? '✗' : '▲'}</span>
            <span className="font-medium">{healthToast.msg}</span>
            <span className="text-slate-500 text-[10px] ml-1">→ view</span>
            <button onClick={(e) => { e.stopPropagation(); healthToastDismissedRef.current = healthToast.level; setHealthToast(null); }}
              className="ml-1 text-slate-500 hover:text-slate-300 text-[11px]">✕</button>
          </div>
        )}
        {theme !== 'emerald' && <style>{generateThemeCSS(theme)}</style>}
        <div className="fixed inset-0 opacity-5 pointer-events-none">
          <div style={{
            backgroundImage: 'linear-gradient(90deg, #fff 1px, transparent 1px), linear-gradient(#fff 1px, transparent 1px)',
            backgroundSize: '50px 50px'
          }}></div>
        </div>

        <div className="sticky top-0 z-20 backdrop-blur bg-black/40 border-b border-slate-700/50 px-3 sm:px-6 py-3 sm:py-4">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-emerald-500/10 rounded">
                <Zap className="w-5 h-5 text-emerald-400" />
              </div>
              <div>
                <h1 className="text-lg font-bold tracking-tight">Mysterium Node <span className="text-xs font-normal text-slate-500">v{toolkitVersion}</span>
                  {updateInfo?.update_available && (() => {
                    // Was a <span> whose tooltip said "run: sudo ./update.sh" —
                    // a label that sent you to a terminal while the auto-update
                    // control right beside it was a working button. The endpoint
                    // it needs has been proxyable all along.
                    //
                    // Deliberately self-contained: nodeIsBehind and behindNodes
                    // live inside the fleet branch further up, and a const from
                    // there is not in scope here. Referencing one would build
                    // cleanly and throw at render — which is exactly how
                    // "toggleAutoUpdate is not defined" shipped in v1.4.10.
                    const st = nodeUpdateStates[selectedNodeId || '_local'];
                    if (st === 'updating') return (
                      <span className="ml-2 text-xs font-normal text-amber-400 animate-pulse">⟳ updating…</span>
                    );
                    if (st === 'done') return (
                      <span className="ml-2 text-xs font-normal text-emerald-400">✓ update sent — restarting</span>
                    );
                    if (st === 'error') return (
                      <span className="ml-2 text-xs font-normal text-red-400" title={nodeUpdateErrors[selectedNodeId || '_local'] || ''}>✗ update failed{nodeUpdateErrors[selectedNodeId || '_local'] ? ': ' + nodeUpdateErrors[selectedNodeId || '_local'] : ''}</span>
                    );
                    return (
                      <button
                        onClick={async (e) => {
                          e.stopPropagation();
                          // v1.4.68: a branch switch chosen on this install is installed by this same update.
                          const switching = !selectedNodeId && updateInfo.switch_pending;
                          const question = switching
                            ? 'Switch this install to ' + updateInfo.target_branch + ' (v' + updateInfo.latest + ')? The backend restarts and the dashboard reloads.'
                            : 'Update this node to v' + updateInfo.latest + '? The backend restarts and the dashboard reloads.';
                          if (!confirm(question)) return;
                          // Marks the restart as expected, so the waiting screen
                          // may say "update in progress" instead of guessing.
                          try { localStorage.setItem('myst-update-started', String(Date.now())); } catch {}
                          const key = selectedNodeId || '_local';
                          setNodeUpdateStates(s2 => ({ ...s2, [key]: 'updating' }));
                          try {
                            // The refs, not the props: authHeaders does not exist
                            // in this scope, and toggleAutoUpdate right beside
                            // this button reads them the same way.
                            const base = selectedNodeId
                              ? `${backendUrlRef.current}/fleet/node/${encodeURIComponent(selectedNodeId)}/proxy`
                              : backendUrlRef.current;
                            const r = await fetch(`${base}/system/update`, {
                              method: 'POST', headers: authHeaderRef.current || {},
                            });
                            const d = await r.json();
                            setNodeUpdateStates(s2 => ({ ...s2, [key]: d.success ? 'done' : 'error' }));
                            if (!d.success) setNodeUpdateErrors(s2 => ({ ...s2, [key]: d.error || 'refused' }));
                          } catch {
                            setNodeUpdateStates(s2 => ({ ...s2, [key]: 'error' }));
                          }
                        }}
                        title={`Update this node to v${updateInfo.latest}`}
                        className="ml-2 text-xs font-normal text-amber-400 border border-amber-500/40 bg-amber-500/10 rounded px-1.5 py-0.5 hover:bg-amber-500/20 transition cursor-pointer">
                        {!selectedNodeId && updateInfo.switch_pending
                          ? ('↑ ' + updateInfo.target_branch + ' v' + updateInfo.latest)
                          : ('↑ v' + updateInfo.latest)}
                      </button>
                    );
                  })()}
                  {autoUpdate?.supported && autoUpdate.status !== 'not_installed' && (
                    <button
                      onClick={toggleAutoUpdate}
                      disabled={autoUpdateBusy}
                      title={autoUpdateError || (autoUpdate.message + (autoUpdate.next_run ? ` — next run: ${autoUpdate.next_run}` : ''))}
                      className={`ml-2 text-xs font-normal rounded px-1.5 py-0.5 border transition disabled:opacity-40 ${
                        autoUpdate.enabled
                          ? 'text-emerald-400 border-emerald-500/40 bg-emerald-500/10 hover:bg-emerald-500/20'
                          : 'text-slate-400 border-slate-600 hover:bg-slate-800'
                      }`}
                    >
                      {autoUpdateBusy ? '⟳' : autoUpdateError ? '⚠ auto-update' : (autoUpdate.enabled ? '⟳ auto-update on' : '⏸ auto-update off')}
                    </button>
                  )}
                  {!selectedNodeId && isConnected && (
                    <BranchSelector
                      localUrl={backendUrlRef.current}
                      authHeaders={authHeaderRef.current}
                      onChanged={() => {
                        fetch('/api/update-check').then(r => r.ok ? r.json() : null)
                          .then(d => { if (d) setUpdateInfo(d); })
                          .catch(e => console.warn('/api/update-check failed:', e?.message || e));
                      }}
                    />
                  )}
                </h1>
                <div className="flex gap-2 items-center text-xs">
                  <p className="text-slate-400">Status:</p>
                  <div className={`w-2 h-2 rounded-full ${metrics.nodeConnected ? 'bg-emerald-400 animate-pulse' : 'bg-red-400'}`}></div>
                  <p className={metrics.nodeConnected ? 'text-emerald-400' : 'text-red-400'}>
                    {metrics.nodeConnected ? 'Connected' : 'Offline'}
                  </p>
                </div>
              </div>
            </div>

            <div className="flex items-center gap-3 ml-auto sm:ml-0">
              <div className="text-right text-xs">
                <div className="text-slate-400">Last Update</div>
                <div className="text-sm font-semibold">{lastUpdate?.toLocaleTimeString() || '—'}</div>
              </div>
              <button
                onClick={handleDisconnect}
                className="px-3 py-1.5 text-xs border border-slate-600 rounded hover:bg-slate-800 transition"
              >
                Logout Dashboard
              </button>
            </div>
          </div>
        </div>

        <div className="relative z-10 p-3 sm:p-6 max-w-7xl mx-auto">

          {/* ======= BACK BUTTON — always shown when viewing a fleet node ======= */}
          {metrics._fleet_node && (
            <div className="mb-3 flex items-center gap-3">
              <button
                onClick={() => { setSelectedNodeId(null); selectedNodeRef.current = null; setTimeout(fetchMetrics, 50); }}
                className="text-xs px-3 py-1.5 rounded border border-violet-500/40 bg-violet-500/10 text-violet-300 hover:text-violet-100 hover:border-violet-400 transition font-medium"
              >← Fleet Overview</button>
              <span className="text-xs text-violet-400">Viewing: <span className="text-violet-200 font-semibold">{metrics._node_label}</span></span>
            </div>
          )}

          {/* ======= NODE SELECTOR (fleet mode) ======= */}
          {metrics.fleet?.fleet_mode && (
            <div className="mb-5">
              <div className="flex items-center justify-between mb-2.5">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold text-violet-300 tracking-wide">⬡ Fleet</span>
                  <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                    metrics.fleet.fleet_online === metrics.fleet.fleet_nodes
                      ? 'bg-emerald-500/20 text-emerald-300'
                      : 'bg-amber-500/20 text-amber-300'
                  }`}>{metrics.fleet.fleet_online}/{metrics.fleet.fleet_nodes} online</span>
                </div>
                {metrics._fleet_node && (
                  <button
                    onClick={() => { setSelectedNodeId(null); selectedNodeRef.current = null; setTimeout(fetchMetrics, 50); }}
                    className="text-xs px-3 py-1 rounded border border-slate-600 bg-slate-800/60 text-slate-400 hover:text-slate-200 hover:border-slate-500 transition"
                  >← Overview</button>
                )}
              </div>

              {/* Node cards — click to view that node's full dashboard */}
              <div className="flex gap-2 flex-wrap">
                {metrics.fleet.nodes?.map((n) => {
                  const isOn  = n.status === 'online';
                  const isSel = selectedNodeId === n.id;
                  const shortW = n.wallet ? `${n.wallet.slice(0,6)}…${n.wallet.slice(-4)}` : '';
                  return (
                    <button key={n.id}
                      onClick={() => {
                        const next = isSel ? null : n.id;
                        setSelectedNodeId(next);
                        selectedNodeRef.current = next;
                        setArchiveOffset(0);
                        setTimeout(fetchMetrics, 50);
                      }}
                      className={`text-left px-3 py-2.5 rounded-lg border transition flex-1 min-w-[150px] max-w-[240px] ${
                        isSel
                          ? 'bg-violet-500/20 border-violet-500/50 ring-1 ring-violet-500/30'
                          : isOn
                          ? 'bg-slate-800/40 border-slate-700 hover:border-violet-500/40 hover:bg-violet-500/5'
                          : 'bg-slate-900/40 border-red-500/20 hover:border-red-400/30 opacity-75'
                      }`}
                    >
                      <div className="flex items-center gap-1.5 mb-1.5">
                        <span className={`text-[10px] font-bold ${isOn ? 'text-emerald-400' : 'text-red-400'}`}>
                          {isOn ? '●' : '○'}
                        </span>
                        <span className="text-xs font-semibold text-violet-100 truncate">{n.label || n.id}</span>
                        {isSel && <span className="text-[9px] text-violet-400 ml-auto shrink-0">viewing</span>}
                      </div>
                      <div className="text-[10px] space-y-0.5">
                        {shortW && <div className="font-mono text-cyan-400/80">{shortW}</div>}
                        <div className="flex gap-2 text-slate-500">
                          {n.version && <span>v{n.version}</span>}
                          {nodeUpdateInfo?.update_available && n.version === nodeUpdateInfo.current && <div className="mt-0.5"><span className="text-amber-400 border border-amber-500/40 bg-amber-500/10 rounded px-1 text-[9px]" title={`Node v${nodeUpdateInfo.latest} available`}>↑ {nodeUpdateInfo.latest}</span></div>}
                          {n.uptime  && <span>{formatUptime(n.uptime)}</span>}
                        </div>
                        {/* Inline on purpose. nodeIsBehind is a const inside the
                            fleet branch, which closes at line 2770; this card is
                            below it, in the node view. Calling it here built
                            cleanly and threw ReferenceError at render, taking
                            the whole dashboard down — the same mistake as
                            "toggleAutoUpdate is not defined" in v1.4.10, made
                            two lines under a comment warning against it. */}
                        {(() => {
                          const _latest = updateInfo?.latest || '';
                          const _v = n.toolkit_version || '';
                          return _latest && (_v ? _v !== _latest : !!updateInfo?.update_available);
                        })() && (
                          <div onClick={e => e.stopPropagation()}>
                            {nodeUpdateStates[n.id] === 'updating' ? (
                              <span className="text-[9px] text-amber-400 animate-pulse">⟳ updating…</span>
                            ) : nodeUpdateStates[n.id] === 'done' ? (
                              <span className="text-[9px] text-emerald-400">✓ restarting</span>
                            ) : nodeUpdateStates[n.id] === 'error' ? (
                              <span className="text-[9px] text-red-400" title={nodeUpdateErrors[n.id] || ''}>✗ failed</span>
                            ) : (
                              <button
                                onClick={async () => {
                                  setNodeUpdateStates(s => ({ ...s, [n.id]: 'updating' }));
                                  try {
                                    const url = `${backendUrlRef.current}/fleet/node/${encodeURIComponent(n.id)}/proxy/system/update`;
                                    const r = await fetch(url, { method: 'POST', headers: authHeaderRef.current || {} });
                                    const d = await r.json();
                                    setNodeUpdateStates(s => ({ ...s, [n.id]: d.success ? 'done' : 'error' }));
                                    if (!d.success) setNodeUpdateErrors(s => ({ ...s, [n.id]: d.error || 'refused' }));
                                  } catch {
                                    setNodeUpdateStates(s => ({ ...s, [n.id]: 'error' }));
                                  }
                                }}
                                className="text-[9px] px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 transition"
                              >↑ v{updateInfo.latest}</button>
                            )}
                          </div>
                        )}
                        <div className="flex gap-2 flex-wrap">
                          <span className="text-emerald-300/80 font-medium">{(Number(n.earnings?.unsettled) || 0).toFixed(4)} MYST</span>
                          {(n.sessions?.active > 0) && <span className="text-slate-400">{n.sessions.active}s</span>}
                        </div>
                        {n.error && <div className="text-red-400/80 truncate">⚠ {n.error}</div>}
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Fleet aggregate — only when no node selected */}
              {!metrics._fleet_node && (
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-slate-600">
                  <span>Fleet unsettled: <span className="text-emerald-400/80">{(Number(metrics.fleet.fleet_earnings?.unsettled)||0).toFixed(4)} MYST</span></span>
                  <span>Lifetime: <span className="text-slate-500">{(Number(metrics.fleet.fleet_earnings?.lifetime)||0).toFixed(4)} MYST</span></span>
                  <span>Active sessions: <span className="text-slate-500">{Number(metrics.fleet.fleet_sessions?.active)||0}</span></span>
                  <span className="text-slate-600 italic">Click a node to view its full dashboard</span>
                </div>
              )}

              {/* Viewing banner */}
              {metrics._fleet_node && (
                <div className="mt-2 flex items-center gap-2 text-xs">
                  <span className="text-violet-400">Viewing:</span>
                  <span className="text-violet-200 font-semibold">{metrics._node_label}</span>
                  <span className="text-slate-600">— full dashboard</span>
                </div>
              )}
            </div>
          )}

          {(metrics._shared_ip_with || []).length > 0 && (
            <div className="mb-4 text-xs px-3 py-2 rounded border border-amber-500/40 bg-amber-500/10 text-amber-200">
              This node shares its public IP with <span className="font-semibold">{metrics._shared_ip_with.join(', ')}</span>. Mysterium accepts one node per public IP; the others may show as offline and earn no rewards.
            </div>
          )}
          {!selectedNodeId && <FleetRestoreBanner restore={metrics.fleet_restore} backendUrl={backendUrlRef.current} authHeaders={authHeaderRef.current} />}
          <NodeConfigRestartBanner systemHealth={metrics.systemHealth} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-6">
            <StatusCard nodeStatus={metrics.nodeStatus} resources={metrics.resources} earnings={metrics.earnings} clients={metrics.clients} activeSessions={metrics.sessions?.active_unique_consumers ?? metrics.sessions?.active ?? 0} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} fleetNode={metrics._fleet_node} nodeLabel={metrics._node_label} nodeUpdateInfo={nodeUpdateInfo} onNodeUpdated={refreshNodeUpdateInfo} />
            <EarningsCard earnings={metrics.earnings} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />
          </div>

          {/* Settlement History — on-chain wallet balance + Polygonscan transactions */}
          <SettlementHistoryCard key={`settle-${nodeKey}`} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Node Quality — sourced from Mysterium Discovery API */}
          <NodeQualityCard key={`quality-${nodeKey}`} nodeQuality={metrics.nodeQuality} nodeStatus={metrics.nodeStatus} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} nodeUrl={metrics._fleet_node && metrics._node_id ? null : (metrics._node_toolkit_url || null)} />

          {/* Earnings History — daily/weekly/monthly/all bar chart */}
          <EarningsHistoryCard key={`earnhist-${nodeKey}`} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Data Traffic — VPN, NIC total, overhead, per tunnel */}
          <DataTrafficCard key={`traffic-${nodeKey}`} bandwidth={metrics.bandwidth} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Analytics — lifetime totals, service breakdown, consumer origin */}
          <AnalyticsCard key={`analytics-${nodeKey}`} sessions={metrics.sessions} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Service Split over Time — stacked bar per day/week */}
          <ServiceSplitChart key={`svcsplit-${nodeKey}`} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Earnings Efficiency — MYST/GB timeseries */}
          <EarningsEfficiencyChart key={`efficiency-${nodeKey}`} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Bandwidth — VPN tunnel traffic */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-6">
            {/* Card 1: VPN Traffic Today */}
            <div className="p-5 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
              <div className="flex items-center gap-2 mb-3">
                <div className="p-2 rounded bg-emerald-500/10 text-emerald-400"><Wifi className="w-4 h-4" /></div>
                <h3 className="text-xs font-semibold text-slate-300 tracking-wide">VPN Traffic Today</h3>
                <span className="ml-auto text-xs px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
                  {(metrics.bandwidth.data_source || 'vnstat').toUpperCase()}
                </span>
              </div>
              <div className="text-3xl font-bold text-emerald-400 mb-1">{formatDataSize(safeNum(metrics.bandwidth.vpn_today_total))}</div>
              <div className="flex gap-4 text-xs text-slate-400">
                <span>↑ Out to consumers: <span className="text-emerald-300 font-semibold">{formatDataSize(safeNum(metrics.bandwidth.vpn_today_out))}</span></span>
                <span>↓ In from consumers: <span className="text-emerald-300 font-semibold">{formatDataSize(safeNum(metrics.bandwidth.vpn_today_in))}</span></span>
              </div>
              {/* Per-interface breakdown — both directions */}
              {metrics.bandwidth.vpn_interfaces && Object.keys(metrics.bandwidth.vpn_interfaces).length > 0 && (
                <div className="mt-2 pt-2 border-t border-slate-700/50 flex flex-wrap gap-3 text-xs text-slate-500 max-h-24 overflow-y-auto">
                  {Object.entries(metrics.bandwidth.vpn_interfaces).map(([name, data]) => (
                    <span key={name} className="text-emerald-400/60">
                      {name}: {formatDataSize(safeNum(data.rx_mb) + safeNum(data.tx_mb))} (↑{formatDataSize(safeNum(data.tx_mb))} out · ↓{formatDataSize(safeNum(data.rx_mb))} in)
                    </span>
                  ))}
                </div>
              )}
              {/* Network total from vnstat as reference */}
              {metrics.bandwidth.vnstat_available && (
                <div className="mt-2 pt-2 border-t border-slate-700/50 text-xs text-slate-500">
                  Network ({metrics.bandwidth.vnstat_nic_name || 'NIC'}): {formatDataSize(safeNum(metrics.bandwidth.vnstat_today_total))}
                  <span className="ml-1 text-slate-600">(all interface traffic, not only VPN)</span>
                </div>
              )}
            </div>

            {/* Card 2: VPN Traffic This Month */}
            <div className="p-5 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
              <div className="flex items-center gap-2 mb-3">
                <div className="p-2 rounded bg-sky-500/10 text-sky-400"><Wifi className="w-4 h-4" /></div>
                <h3 className="text-xs font-semibold text-slate-300 tracking-wide">VPN Traffic This Month</h3>
                <span className="ml-auto text-xs px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/30">
                  {(metrics.bandwidth.data_source || 'vnstat').toUpperCase()}
                </span>
              </div>
              <div className="text-3xl font-bold text-sky-400 mb-1">
                {formatDataSize(safeNum(metrics.bandwidth.vpn_month_total))}
              </div>
              <div className="flex gap-4 text-xs text-slate-400">
                <span>↑ Out to consumers: <span className="text-sky-300 font-semibold">{formatDataSize(safeNum(metrics.bandwidth.vpn_month_out))}</span></span>
                <span>↓ In from consumers: <span className="text-slate-300 font-semibold">{formatDataSize(safeNum(metrics.bandwidth.vpn_month_in))}</span></span>
              </div>
              {/* Network total from vnstat as reference */}
              {metrics.bandwidth.vnstat_available && (
                <div className="mt-2 pt-2 border-t border-slate-700/50 text-xs text-slate-500">
                  Network ({metrics.bandwidth.vnstat_nic_name || 'NIC'}): {formatDataSize(safeNum(metrics.bandwidth.vnstat_month_total))}
                  <span className="ml-1 text-slate-600">(all interface traffic, not only VPN)</span>
                </div>
              )}
            </div>
          </div>

          {/* Metric cards row */}
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
            {/* Clickable Services card */}
            <button
              onClick={() => setActivePanel(activePanel === 'services' ? null : 'services')}
              className={`text-left p-4 bg-slate-800/30 border rounded-lg backdrop-blur transition hover:border-emerald-500/50 ${
                activePanel === 'services' ? 'border-emerald-500/50 ring-1 ring-emerald-500/20' : 'border-slate-700'
              }`}
            >
              <div className="inline-block p-2 rounded mb-3 text-emerald-400 bg-emerald-500/10 border border-emerald-500/30">
                <Shield className="w-4 h-4" />
              </div>
              <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-2">Running Services</h3>
              <div className="text-2xl font-bold mb-1">{safeNum(metrics.services.active)}</div>
              <div className="text-xs text-slate-400">Click to view</div>
            </button>

            {/* Clickable Sessions card */}
            <button
              onClick={() => setActivePanel(activePanel === 'sessions' ? null : 'sessions')}
              className={`text-left p-4 bg-slate-800/30 border rounded-lg backdrop-blur transition hover:border-emerald-500/50 ${
                activePanel === 'sessions' ? 'border-emerald-500/50 ring-1 ring-emerald-500/20' : 'border-slate-700'
              }`}
            >
              <div className="inline-block p-2 rounded mb-3 text-emerald-400 bg-emerald-500/10 border border-emerald-500/30">
                <Activity className="w-4 h-4" />
              </div>
              <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-2" title="Clients = consumer identities with a live session. A B2B client is one business identity; the users behind it are not visible. Tunnels = one per session of a tunnel service.">Clients & Tunnels</h3>
              <div className="flex items-center gap-2">
                <div className="text-2xl font-bold mb-1">{safeNum(metrics.clients?.connected || 0)}</div>
                {safeNum(metrics.clients?.connected || 0) > 0 && (
                  <div className="w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse mb-1" />
                )}
              </div>
              <div className="text-xs text-slate-400">
                {(() => {
                  // v1.4.87: three different counts. A client is one consumer
                  // wallet; it can hold several sessions; every session of a
                  // tunnel service has its own tunnel, a quic_scraping session
                  // has none. The big number is clients.
                  const tunnels  = safeNum(metrics.live_connections?.active ?? metrics.sessions?.vpn_tunnel_count ?? 0);
                  const sessions = safeNum(metrics.sessions?.active || 0);
                  const clients  = safeNum(metrics.clients?.connected || 0);
                  const noTunnel = safeNum(metrics.sessions?.active_no_tunnel_sessions || 0);
                  const probes   = safeNum(metrics.sessions?.monitoring_tunnels || 0);
                  const parts = [`${clients} client${clients !== 1 ? 's' : ''}`];
                  if (metrics.clients?.from_tunnels) parts[0] += ' (counted from tunnels)';
                  parts.push(`${sessions} session${sessions !== 1 ? 's' : ''}`);
                  parts.push(`${tunnels} tunnel${tunnels !== 1 ? 's' : ''}`);
                  if (probes > 0) parts.push(`${probes} monitoring`);
                  if (noTunnel > 0) parts.push(`${noTunnel} QUIC (no tunnel needed)`);
                  // "4 tunnels · 7 sessions · 7 clients" read as though all three
                  // described the same thing at different granularity. They do
                  // not: tunnels come from the kernel and sessions from the
                  // node's own bookkeeping, which keeps a session until it is
                  // cleanly closed. A consumer that disappears never closes
                  // cleanly, so rows outlive their tunnel — three of them at 25,
                  // 26 and 27 hours on a node that had been up 25. The kernel is
                  // the one that cannot be wrong about a tunnel existing.
                  const orphans = safeNum(metrics.sessions?.sessions_without_tunnel || 0);
                  if (orphans > 0) parts.push(`${orphans} without a tunnel`);
                  return parts.join(' · ') + ' · Click to view';
                })()}
              </div>
            </button>

            <MetricCard
              icon={<Activity className="w-4 h-4" />}
              title="Node Speed"
              value={formatSpeed(metrics.performance.speed_total)}
              subtitle={metrics.performance.idle
                ? `Idle · ${Math.max(safeNum(metrics.live_connections?.active || 0), Object.keys(metrics.bandwidth.vpn_interfaces || {}).length)} tunnels`
                : `↑ Out ${formatSpeedShort(metrics.performance.speed_out)} · ↓ In ${formatSpeedShort(metrics.performance.speed_in)}`}
              color="emerald"
            />
            {/* System NIC speed card — custom two-line layout */}
            <div className="p-4 bg-slate-800/30 border border-emerald-500/10 rounded-lg backdrop-blur">
              <div className="inline-block p-2 rounded mb-3 text-emerald-400 bg-emerald-500/10 border-emerald-500/30">
                <Zap className="w-4 h-4" />
              </div>
              <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-2">
                System ({metrics.performance.sys_nic || 'NIC'})
              </h3>
              <div className="text-2xl font-bold mb-1">
                {formatSpeed(metrics.performance.sys_speed_total)}
              </div>
              <div className="text-xs text-slate-400 mb-1">
                ↑ {formatSpeedShort(metrics.performance.sys_speed_out)} · ↓ {formatSpeedShort(metrics.performance.sys_speed_in)}
              </div>
              <div className="text-xs text-slate-400 flex items-center gap-3">
                <span>{safeNum(metrics.performance.latency)}ms</span>
                {metrics.performance.packet_loss > 0 && (
                  <span className="text-amber-400">Loss {safeNum(metrics.performance.packet_loss)}%</span>
                )}
              </div>
              {metrics.performance.packet_loss === 0 && (
                <div className="text-xs text-emerald-500/60">Loss 0%</div>
              )}
            </div>
          </div>

          {/* Expandable Services Panel */}
          {activePanel === 'services' && (
            <>
            <div className="fixed inset-0 z-40 bg-black/60 sm:hidden" onClick={() => setActivePanel(null)} />
            <div style={{ backgroundColor: panelBg }} className="fixed inset-0 z-50 overflow-y-auto p-4 pt-6
                            sm:static sm:bg-slate-800/30 sm:p-5 sm:mb-6 sm:rounded-lg sm:border sm:border-cyan-500/30 sm:backdrop-blur sm:max-h-[85vh] sm:overflow-y-auto">
              <div className="flex items-center justify-between mb-4">
                <div className="flex items-center gap-2">
                  <Shield className="w-4 h-4 text-emerald-400" />
                  <h3 className="text-sm font-semibold tracking-wide">Running Services</h3>
                  <span className="text-xs text-slate-400 ml-2">{safeNum(metrics.services.active)} active</span>
                </div>
                <button onClick={() => setActivePanel(null)} className="p-2 bg-slate-800 hover:bg-slate-700 rounded transition text-slate-300 text-sm font-semibold">✕ Close</button>
              </div>

              {(() => {
                // Static list of user-controllable service types — always shown
                const TOGGLEABLE_TYPES = [
                  { type: 'dvpn',          label: 'VPN' },
                  { type: 'wireguard',     label: 'Public' },
                  { type: 'scraping',      label: 'B2B Data Scraping' },
                  { type: 'data_transfer', label: 'B2B VPN and data transfer' },
                ];
                // Internal node-managed services — shown read-only below
                const INTERNAL_TYPES = ['noop', 'monitoring'];
                const INTERNAL_LABELS = {
                  noop:       'Noop',
                  monitoring: 'Monitoring',
                };

                const liveItems = metrics.services.items || [];
                // Build a map of type → live service entry for status lookup
                const liveByType = {};
                liveItems.forEach(s => {
                  if (!liveByType[s.type]) liveByType[s.type] = s;
                });

                // For each toggleable type, build a merged entry:
                // - if API returned it: use that (has id, status, is_active)
                // - if not: synthesise a stopped entry so it stays visible
                // quic_scraping is node-managed alongside scraping — not a separate toggle
                const quicLive = liveByType['quic_scraping'];
                const toggleRows = TOGGLEABLE_TYPES.map(({ type, label }) => {
                  const live = liveByType[type];
                  const base = live
                    ? { ...live, type, label }
                    : { id: null, type, label, status: 'stopped', is_active: false };
                  if (type === 'scraping') base.quicActive = !!(quicLive?.is_active);
                  return base;
                });

                // Internal services: only show those the API reported
                const internalRows = liveItems.filter(s => INTERNAL_TYPES.includes(s.type));

                return (
                  <div className="space-y-2">
                    {/* User-controllable services — static list */}
                    {toggleRows.map((svc, i) => (
                      svc.type === 'wireguard'
                        ? <WireguardModeSelector key="wireguard"
                            backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current}
                            isRunning={svc.is_active}
                            onChanged={() => setTimeout(fetchMetrics, 3000)} />
                        : <ServiceToggleRow key={svc.id || svc.type} svc={svc}
                            backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current}
                            onToggled={() => setTimeout(fetchMetrics, 3000)} />
                    ))}
                    {/* Divider */}
                    {internalRows.length > 0 && (
                      <div className="pt-2 mt-2 border-t border-slate-700/30">
                        <div className="text-[10px] text-slate-600 uppercase tracking-wide mb-2 px-1">Node-managed (internal)</div>
                        {internalRows.map((svc, i) => (
                          <div key={svc.id || i} className="flex items-center gap-3 text-xs px-4 py-2 rounded border bg-slate-900/20 border-slate-700/20 mb-1">
                            <div className="w-2 h-2 rounded-full bg-slate-600" />
                            <span className="flex-1 text-slate-500">{INTERNAL_LABELS[svc.type] || svc.type}</span>
                            <span className="text-slate-600 text-[10px]">{svc.status}</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {toggleRows.length === 0 && internalRows.length === 0 && (
                      <div className="text-xs text-slate-500 py-8 text-center">No services detected</div>
                    )}
                  </div>
                );
              })()}
            </div>
            </>
          )}

          {/* Expandable Sessions Panel — Tunnels / Active Sessions / History tabs */}
          {activePanel === 'sessions' && (
            <>
            <div className="fixed inset-0 z-40 bg-black/60 sm:hidden" onClick={() => setActivePanel(null)} />
            <div style={{ backgroundColor: panelBg }} className="fixed inset-0 z-50 overflow-y-auto p-4 pt-6
                            sm:static sm:bg-slate-800/30 sm:p-5 sm:mb-6 sm:rounded-lg sm:border sm:border-emerald-500/30 sm:backdrop-blur sm:max-h-[85vh] sm:overflow-y-auto">
              <div className="flex flex-col gap-3 mb-4">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Activity className="w-4 h-4 text-emerald-400" />
                    <h3 className="text-sm font-semibold tracking-wide">Connections</h3>
                  </div>
                  <button onClick={() => setActivePanel(null)} className="p-2 bg-slate-800 hover:bg-slate-700 rounded transition text-slate-300 text-sm font-semibold">✕ Close</button>
                </div>
                {/* Tab switcher — wraps on mobile */}
                <div className="flex flex-wrap gap-1.5">
                  <button
                    onClick={() => setSessionTab('live')}
                    className={`px-3 py-1.5 text-xs rounded-md transition font-medium ${
                      sessionTab === 'live'
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                        : 'bg-slate-800/60 text-slate-400 border border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    <span
                      title="Counts all active WireGuard kernel interfaces. May include stale interfaces from consumers who disconnected without proper teardown — cleaned up automatically by the Mysterium node."
                    >● Tunnels ({safeNum(metrics.live_connections?.active || 0)})</span>
                  </button>
                  <button
                    onClick={() => setSessionTab('active_sessions')}
                    className={`px-3 py-1.5 text-xs rounded-md transition font-medium ${
                      sessionTab === 'active_sessions'
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                        : 'bg-slate-800/60 text-slate-400 border border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    ◉ Active ({safeNum(metrics.sessions?.items?.filter(s => s.is_active)?.length || metrics.sessions?.observed_active_count || 0)})
                  </button>
                  <button
                    onClick={() => setSessionTab('history')}
                    className={`px-3 py-1.5 text-xs rounded-md transition font-medium ${
                      sessionTab === 'history'
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                        : 'bg-slate-800/60 text-slate-400 border border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    History ({safeNum(metrics.sessions?.total || 0)}{metrics.sessions?.history_loaded === false ? ' ⟳' : ''})
                  </button>
                  <button
                    onClick={() => setSessionTab('consumers')}
                    className={`px-3 py-1.5 text-xs rounded-md transition font-medium ${
                      sessionTab === 'consumers'
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                        : 'bg-slate-800/60 text-slate-400 border border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    Consumers ({safeNum(metrics.sessions?.unique_consumers || 0)})
                  </button>
                </div>
                {/* v1.4.76: the node answered /sessions with an error. Active and History
                    are then empty because the node cannot list its sessions, not because
                    there are none — say so instead of showing empty lists. */}
                {metrics.sessions?.list_error && (
                  <div className="p-3 rounded border border-amber-500/30 bg-amber-500/10 text-xs">
                    <p className="text-amber-300 font-semibold">
                      {'The node cannot list its sessions (HTTP ' + metrics.sessions.list_error.status + ').'}
                    </p>
                    <p className="text-slate-300 mt-1 break-words">
                      {'Node error: ' + metrics.sessions.list_error.message}
                    </p>
                    <p className="text-slate-400 mt-1">
                      Active and History stay empty until the node answers again. Tunnels and earnings are not affected.
                      This is inside the node (often its session database, myst.db), not in the toolkit.
                    </p>
                  </div>
                )}
              </div>

              {/* ======= TUNNELS TAB (myst* interfaces) ======= */}
              {sessionTab === 'live' && (
                <>
                  {(() => {
                    let peers = metrics.live_connections?.peers || [];
                    if (peers.length === 0 && metrics.bandwidth.vpn_interfaces && Object.keys(metrics.bandwidth.vpn_interfaces).length > 0) {
                      peers = Object.entries(metrics.bandwidth.vpn_interfaces).map(([name, data]) => ({
                        interface: name,
                        is_active: (safeNum(data.rx_mb) + safeNum(data.tx_mb)) > 0,
                        has_speed: false,
                        download_mb: safeNum(data.tx_mb),
                        upload_mb: safeNum(data.rx_mb),
                        total_mb: safeNum(data.rx_mb) + safeNum(data.tx_mb),
                        speed_down: 0, speed_up: 0, speed_total: 0,
                        duration: '—',
                      }));
                    }
                    const dotColor = (p) => p.has_speed ? 'bg-emerald-400 animate-pulse' : p.is_idle ? 'bg-slate-500' : p.is_active ? 'bg-cyan-400' : 'bg-slate-600';
                    const rowBg = (p) => p.has_speed ? 'bg-emerald-500/5 border-emerald-500/20' : p.is_active ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-slate-900/30 border-slate-700/30 opacity-50';
                    return peers.length > 0 ? (
                      <>
                        {/* Mobile stacked view */}
                        <div className="sm:hidden space-y-2">
                          <MobileSortBar state={tunnelSort} setState={setTunnelSort} keys={[
                            { key: 'total_mb',    label: 'Total' },
                            { key: 'download_mb', label: '↑Out' },
                            { key: 'upload_mb',   label: '↓In' },
                            { key: 'speed_total', label: 'Speed' },
                            { key: 'duration',    label: 'Uptime' },
                          ]} />
                          {sortRows(peers, tunnelSort).map((peer, i) => (
                            <div key={peer.interface || i} className={`p-3 rounded border ${rowBg(peer)}`}>
                              <div className="flex items-center justify-between mb-1">
                                <div className="flex items-center gap-2">
                                  <div className={`w-2.5 h-2.5 rounded-full flex-shrink-0 ${dotColor(peer)}`} />
                                  <span className="text-cyan-400 font-mono text-sm font-semibold">{peer.interface}</span>
                                  {peer.is_idle && <span className="text-[9px] uppercase tracking-wide text-slate-500" title="Connected but quiet: no traffic in the last minute. Not a dead tunnel — a tunnel that has stopped is not counted as live at all.">idle</span>}
                                  {typeof peer.handshake_age_s === 'number' && (peer.is_idle || peer.handshake_age_s > 180) && <span className={`text-[9px] font-mono ${peer.handshake_age_s > 180 ? 'text-amber-400/80' : 'text-slate-500'}`} title="Time since the consumer's latest WireGuard handshake. A live peer renews it about every 2 minutes; older than 3 minutes means the consumer is gone.">{'handshake ' + (peer.handshake_age_s < 120 ? peer.handshake_age_s + 's' : Math.round(peer.handshake_age_s / 60) + 'm') + ' ago'}</span>}
                                </div>
                                <span className="text-slate-300 text-xs">{peer.duration}</span>
                              </div>
                              <div className="flex flex-wrap items-center gap-x-4 gap-y-0.5 text-xs text-slate-400 mt-1">
                                <span>↑ <span className="text-emerald-300">{formatDataSize(peer.download_mb)}</span></span>
                                <span>↓ <span className="text-slate-300">{formatDataSize(peer.upload_mb)}</span></span>
                                <span>Total <span className="text-emerald-400 font-semibold">{formatDataSize(peer.total_mb)}</span></span>
                                {peer.speed_total > 0.0001 && <span className="text-slate-200">{formatSpeedShort(peer.speed_total)}</span>}
                              </div>
                            </div>
                          ))}
                        </div>
                        {/* Desktop table view */}
                        <div className="hidden sm:block space-y-1.5">
                          <div className="grid grid-cols-12 gap-2 text-xs text-slate-500 font-semibold uppercase tracking-widest px-3 py-1">
                            <div className="col-span-1">Status</div>
                            <div className={`col-span-2 ${hdrCls(tunnelSort,'interface')}`} onClick={() => mkSort(setTunnelSort)('interface')}>Tunnel <span className="text-[10px]">{sortIcon(tunnelSort,'interface')}</span></div>
                            <div className={`col-span-2 ${hdrCls(tunnelSort,'duration')}`} onClick={() => mkSort(setTunnelSort)('duration')}>Uptime <span className="text-[10px]">{sortIcon(tunnelSort,'duration')}</span></div>
                            <div className={`col-span-2 ${hdrCls(tunnelSort,'download_mb')}`} onClick={() => mkSort(setTunnelSort)('download_mb')}>↑ Out <span className="text-[10px]">{sortIcon(tunnelSort,'download_mb')}</span></div>
                            <div className={`col-span-2 ${hdrCls(tunnelSort,'upload_mb')}`} onClick={() => mkSort(setTunnelSort)('upload_mb')}>↓ In <span className="text-[10px]">{sortIcon(tunnelSort,'upload_mb')}</span></div>
                            <div className={`col-span-2 ${hdrCls(tunnelSort,'total_mb')}`} onClick={() => mkSort(setTunnelSort)('total_mb')}>Total <span className="text-[10px]">{sortIcon(tunnelSort,'total_mb')}</span></div>
                            <div className={`col-span-1 ${hdrCls(tunnelSort,'speed_total')}`} onClick={() => mkSort(setTunnelSort)('speed_total')}>Speed <span className="text-[10px]">{sortIcon(tunnelSort,'speed_total')}</span></div>
                          </div>
                          {sortRows(peers, tunnelSort).map((peer, i) => (
                            <div key={peer.interface || i} className={`grid grid-cols-12 gap-2 text-xs px-3 py-2.5 rounded border transition ${rowBg(peer)}`}>
                              <div className="col-span-1 flex items-center">
                                <div className={`w-2.5 h-2.5 rounded-full ${dotColor(peer)}`} />
                              </div>
                              <div className="col-span-2 text-cyan-400 font-mono text-xs font-semibold">{peer.interface}{peer.is_idle && <span className="ml-1.5 text-[9px] uppercase tracking-wide text-slate-500" title="Connected but quiet: no traffic in the last minute. Not a dead tunnel — a tunnel that has stopped is not counted as live at all.">idle</span>}{typeof peer.handshake_age_s === 'number' && (peer.is_idle || peer.handshake_age_s > 180) && <span className={`ml-1.5 text-[9px] font-normal ${peer.handshake_age_s > 180 ? 'text-amber-400/80' : 'text-slate-500'}`} title="Time since the consumer's latest WireGuard handshake. A live peer renews it about every 2 minutes; older than 3 minutes means the consumer is gone.">{'hs ' + (peer.handshake_age_s < 120 ? peer.handshake_age_s + 's' : Math.round(peer.handshake_age_s / 60) + 'm')}</span>}</div>
                              <div className="col-span-2 text-slate-400">{peer.duration}</div>
                              <div className="col-span-2 text-emerald-300">{formatDataSize(peer.download_mb)}</div>
                              <div className="col-span-2 text-slate-300">{formatDataSize(peer.upload_mb)}</div>
                              <div className="col-span-2 font-semibold text-emerald-400">{formatDataSize(peer.total_mb)}</div>
                              <div className="col-span-1 text-slate-300">{peer.speed_total > 0.0001 ? formatSpeedShort(peer.speed_total) : '—'}</div>
                            </div>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="text-xs text-slate-500 py-8 text-center">
                        {safeNum(metrics.sessions?.active_no_tunnel_sessions || 0) > 0
                          ? safeNum(metrics.sessions.active_no_tunnel_sessions) + ' active session(s) of a service that needs no tunnel (quic_scraping) — no tunnel to show'
                          : safeNum(metrics.clients?.connected || 0) > 0
                            ? safeNum(metrics.clients.connected) + ' client(s) connected, but no tunnel interface is visible on this machine'
                            : 'No active tunnels — waiting for consumers to connect'}
                      </div>
                    );
                  })()}
                  {(metrics.live_connections?.peers?.length > 0 || (metrics.bandwidth.vpn_interfaces && Object.keys(metrics.bandwidth.vpn_interfaces).length > 0)) && (
                    <div className="mt-3 pt-3 border-t border-slate-700/30 flex items-center justify-between text-xs text-slate-500 flex-wrap gap-2">
                      <span>
                        Tunnels: {metrics.live_connections.active} active ({metrics.live_connections.transferring || 0} transferring)
                        {metrics.live_connections.handshake === false && (
                          <span className="text-amber-500/80" title="Exact handshake-based counts need the 'wireguard-tools' package (the 'wg' command). The toolkit reads them through its helper, installed by update.sh."> · estimated (install wireguard-tools for exact counts)</span>
                        )}
                      </span>
                      <span>Service connections: {metrics.live_connections.svc_connections}</span>
                    </div>
                  )}
                </>
              )}

              {/* ======= ACTIVE SESSIONS TAB ======= */}
              {sessionTab === 'active_sessions' && (
                <>
                  {/* Live VPN traffic banner — bytes come from psutil on WireGuard interfaces,
                      NOT from TequilAPI (which only reports bytes at session close) */}
                  {(safeNum(metrics.sessions?.live_vpn_rx_mb || 0) + safeNum(metrics.sessions?.live_vpn_tx_mb || 0)) > 0 && (
                    <div className="mb-3 px-3 py-2 bg-cyan-500/5 border border-cyan-500/20 rounded text-xs text-slate-400 flex flex-wrap items-center gap-x-4 gap-y-1">
                      <span className="text-cyan-400 font-semibold">Live VPN traffic (since boot)</span>
                      <span>↑ Out: <span className="text-emerald-300 font-semibold">{formatDataSize(safeNum(metrics.sessions?.live_vpn_tx_mb || 0))}</span></span>
                      <span>↓ In: <span className="text-slate-300 font-semibold">{formatDataSize(safeNum(metrics.sessions?.live_vpn_rx_mb || 0))}</span></span>
                      <span className="text-slate-600 italic">
                        {metrics.sessions?.live_list ? 'Session bytes live from the node' : 'Session bytes shown at close'}
                      </span>
                    </div>
                  )}
                  {/* v1.4.55: "active" comes from the node's own live list. When the
                      toolkit cannot read it, say so — the stored list it falls back
                      on keeps sessions that ended without a clean close. */}
                  {metrics.sessions && metrics.sessions.live_list === false && (
                    <div className="mb-3 px-3 py-2 bg-amber-500/10 border border-amber-500/30 rounded text-xs text-amber-300">
                      {'Live session list unavailable — the count may include sessions that ended without a clean close. See the toolkit log for the reason.'}
                    </div>
                  )}
                  {(() => {
                    const activeSessions = (metrics.sessions?.items || []).filter(s => s.is_active);
                    return activeSessions.length > 0 ? (
                      <>
                        {/* Mobile stacked view */}
                        <div className="sm:hidden space-y-2">
                          <MobileSortBar state={activeSort} setState={setActiveSort} keys={[
                            { key: 'earnings_myst',    label: 'Earned' },
                            { key: 'data_out',         label: '↑Out' },
                            { key: 'data_in',          label: '↓In' },
                            { key: 'duration',         label: 'Duration' },
                            { key: 'service_type',     label: 'Type' },
                            { key: 'consumer_country', label: 'Country' },
                          ]} />
                          {sortRows((metrics.sessions?.items || []).filter(s => s.is_active), activeSort).map((s, i) => (
                            <div key={s.id || i} className="p-3 bg-emerald-500/5 border border-emerald-500/20 rounded">
                              <div className="flex items-center justify-between mb-1">
                                <CopyableId id={s.consumer_id} />
                                <span className={`text-xs font-semibold ${s.earnings_myst > 0 ? 'text-emerald-400' : 'text-slate-500'}`}>
                                  {s.earnings_myst > 0 ? `${(s.earnings_myst || 0).toFixed(4)} MYST` : '—'}
                                </span>
                              </div>
                              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-400">
                                <span>{countryFlag(s.consumer_country) || '—'}</span>
                                <span className="text-slate-300">{fmtType(s.service_type) || '—'}</span>
                                <span>{s.duration}</span>
                                <span>↑{s.bytes_pending ? <span className="text-slate-600 italic">—</span> : formatDataSize(s.data_out)}</span>
                                <span>↓{s.bytes_pending ? <span className="text-slate-600 italic">—</span> : formatDataSize(s.data_in)}</span>
                              </div>
                            </div>
                          ))}
                        </div>
                        {/* Desktop table view */}
                        <div className="hidden sm:block space-y-2">
                          <div className="grid grid-cols-12 gap-2 text-xs text-slate-500 font-semibold uppercase tracking-widest px-3 py-1">
                            <div className="col-span-1">●</div>
                            <div className={`col-span-3 ${hdrCls(activeSort,'consumer_id')}`} onClick={() => mkSort(setActiveSort)('consumer_id')} title="The identity that opened the session and pays for it. For B2B services this is the business; the users behind it are not visible to the node.">Consumer <span className="text-[10px]">{sortIcon(activeSort,'consumer_id')}</span></div>
                            <div className={`col-span-1 ${hdrCls(activeSort,'consumer_country')}`} onClick={() => mkSort(setActiveSort)('consumer_country')}>🌍 <span className="text-[10px]">{sortIcon(activeSort,'consumer_country')}</span></div>
                            <div className={`col-span-1 ${hdrCls(activeSort,'service_type')}`} onClick={() => mkSort(setActiveSort)('service_type')}>Type <span className="text-[10px]">{sortIcon(activeSort,'service_type')}</span></div>
                            <div className={`col-span-1 ${hdrCls(activeSort,'duration')}`} onClick={() => mkSort(setActiveSort)('duration')}>Dur <span className="text-[10px]">{sortIcon(activeSort,'duration')}</span></div>
                            <div className={`col-span-2 ${hdrCls(activeSort,'data_out')}`} onClick={() => mkSort(setActiveSort)('data_out')}>↑ Out <span className="text-[10px]">{sortIcon(activeSort,'data_out')}</span></div>
                            <div className={`col-span-1 ${hdrCls(activeSort,'data_in')}`} onClick={() => mkSort(setActiveSort)('data_in')}>↓ In <span className="text-[10px]">{sortIcon(activeSort,'data_in')}</span></div>
                            <div className={`col-span-2 ${hdrCls(activeSort,'earnings_myst')}`} onClick={() => mkSort(setActiveSort)('earnings_myst')}>Earned <span className="text-[10px]">{sortIcon(activeSort,'earnings_myst')}</span></div>
                          </div>
                          {sortRows((metrics.sessions?.items || []).filter(s => s.is_active), activeSort).map((s, i) => (
                            <div key={s.id || i} className="grid grid-cols-12 gap-2 text-xs px-3 py-2.5 rounded border bg-emerald-500/5 border-emerald-500/20">
                              <div className="col-span-1"><div className="w-2.5 h-2.5 rounded-full bg-cyan-400 animate-pulse mt-0.5" /></div>
                              <div className="col-span-3 min-w-0"><CopyableId id={s.consumer_id} /></div>
                              <div className="col-span-1 text-sm">{countryFlag(s.consumer_country) || '—'}</div>
                              <div className="col-span-1 text-slate-300 text-xs truncate">{fmtType(s.service_type) || '—'}</div>
                              <div className="col-span-1 text-slate-300">{s.duration}</div>
                              <div className="col-span-2 text-emerald-300">
                                {s.bytes_pending
                                  ? <span className="text-slate-600 italic" title="Bytes reported at session close by Mysterium">—</span>
                                  : formatDataSize(s.data_out)}
                              </div>
                              <div className="col-span-1 text-slate-300">
                                {s.bytes_pending
                                  ? <span className="text-slate-600 italic" title="Bytes reported at session close by Mysterium">—</span>
                                  : formatDataSize(s.data_in)}
                              </div>
                              <div className="col-span-2 text-emerald-400">{s.earnings_myst > 0
                                ? s.earnings_myst < 0.00001 ? '< 0.00001 MYST' : `${(s.earnings_myst || 0).toFixed(6)} MYST`
                                : '—'}</div>
                            </div>
                          ))}
                        </div>
                      </>
                    ) : (() => {
                      // Honest reporting: the node sometimes reports zero active sessions
                      // while WireGuard tunnels are still live. The tunnel → wallet mapping is
                      // not retrievable from any API, so instead of inventing a consumer we
                      // point to the Tunnels tab, which is the source of truth for live traffic.
                      // We DO show recently-closed sessions (real node data: wallet, time,
                      // bytes) clearly labelled as recent — not disguised as live — so the
                      // operator keeps a view of who just used the node.
                      const liveTunnels = safeNum(metrics.sessions?.tunnels_without_session
                        ?? metrics.sessions?.vpn_tunnel_count ?? 0);
                      const observed = metrics.sessions?.observed_active || [];
                      const recent = (metrics.sessions?.items || []).filter(s => s.recently_closed);
                      return (
                        <div className="space-y-2">
                          {observed.length > 0 && (
                            <>
                              <div className="text-xs text-cyan-500/80 px-1 pt-1">Observed active (seen in the node's session log, last 10 min) — real consumers, likely still connected:</div>
                              {observed.map((s, i) => (
                                <div key={s.id || `obs${i}`} className="flex flex-col sm:grid sm:grid-cols-12 gap-1 sm:gap-2 text-xs px-3 py-2.5 rounded border bg-cyan-500/5 border-cyan-500/20">
                                  <div className="flex items-center gap-2 sm:contents">
                                    <div className="sm:col-span-1"><div className="w-2.5 h-2.5 rounded-full bg-cyan-400" title="Observed active — seen in the node's session log within the last 10 minutes" /></div>
                                    <div className="sm:col-span-3 min-w-0 flex-1"><CopyableId id={s.consumer_id} /></div>
                                    <div className="sm:col-span-1 text-sm">{countryFlag(s.consumer_country) || '—'}</div>
                                  </div>
                                  <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-slate-400 pl-6 sm:pl-0 sm:contents">
                                    <div className="sm:col-span-1 text-slate-300 truncate">{fmtType(s.service_type) || '—'}</div>
                                    <div className="sm:col-span-1">{s.duration_secs ? `${Math.floor(s.duration_secs/3600).toString().padStart(2,'0')}:${Math.floor((s.duration_secs%3600)/60).toString().padStart(2,'0')}:${(s.duration_secs%60).toString().padStart(2,'0')}` : '—'}</div>
                                    <div className="sm:col-span-2 text-cyan-300">↑ {formatDataSize(s.data_out)}</div>
                                    <div className="sm:col-span-1 text-slate-300">↓ {formatDataSize(s.data_in)}</div>
                                    <div className="sm:col-span-2 text-cyan-400">{s.earnings_myst > 0
                                      ? s.earnings_myst < 0.00001 ? '< 0.00001 MYST' : `${(s.earnings_myst || 0).toFixed(6)} MYST`
                                      : '—'}</div>
                                  </div>
                                </div>
                              ))}
                            </>
                          )}
                          {liveTunnels > 0 && !metrics.sessions?.list_error && (
                            <div className="text-xs text-slate-500 py-3 text-center">
                              {observed.length > 0
                                ? <>{liveTunnels} live tunnel{liveTunnels === 1 ? ' is' : 's are'} carrying traffic without a session in the node's live list. The observed {observed.length === 1 ? 'session above is' : 'sessions above are'} the likely {observed.length === 1 ? 'consumer' : 'consumers'}.<br /></>
                                : <>The node's live list shows no active session, but {liveTunnels} live tunnel{liveTunnels === 1 ? ' is' : 's are'} carrying traffic.<br /></>}
                              <span className="text-slate-600">The node does not say which consumer is on a tunnel without a session — see the <span className="text-cyan-400">Tunnels</span> tab for what's actually flowing.</span>
                            </div>
                          )}
                          {recent.length > 0 ? (
                            <>
                              <div className="text-xs text-slate-500 px-1 pt-1">Recently closed (last 10 min) — real consumers from the node's session log:</div>
                              {sortRows(recent, activeSort).map((s, i) => (
                                <div key={s.id || i} className="flex flex-col sm:grid sm:grid-cols-12 gap-1 sm:gap-2 text-xs px-3 py-2.5 rounded border bg-slate-900/40 border-slate-700/40">
                                  <div className="flex items-center gap-2 sm:contents">
                                    <div className="sm:col-span-1"><div className="w-2.5 h-2.5 rounded-full bg-slate-500" title="Recently closed session (from the node's session log)" /></div>
                                    <div className="sm:col-span-3 min-w-0 flex-1"><CopyableId id={s.consumer_id} /></div>
                                    <div className="sm:col-span-1 text-sm">{countryFlag(s.consumer_country) || '—'}</div>
                                  </div>
                                  <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-slate-400 pl-6 sm:pl-0 sm:contents">
                                    <div className="sm:col-span-1 text-slate-300 truncate">{fmtType(s.service_type) || '—'}</div>
                                    <div className="sm:col-span-1">{s.duration}</div>
                                    <div className="sm:col-span-2 text-slate-300">↑ {formatDataSize(s.data_out)}</div>
                                    <div className="sm:col-span-1">↓ {formatDataSize(s.data_in)}</div>
                                    <div className="sm:col-span-2">{s.earnings_myst > 0
                                      ? s.earnings_myst < 0.00001 ? '< 0.00001 MYST' : `${(s.earnings_myst || 0).toFixed(6)} MYST`
                                      : '—'}</div>
                                  </div>
                                </div>
                              ))}
                            </>
                          ) : (liveTunnels === 0 && observed.length === 0) && (
                            <div className="text-xs text-slate-500 py-8 text-center">
                              No active sessions — no VPN tunnels are currently connected.
                            </div>
                          )}
                        </div>
                      );
                      })()
                    })()}
                </>
              )}

              {/* ======= HISTORY TAB ======= */}
              {sessionTab === 'history' && (
                <>
                  {/* Search bar — wallet or session id, searched server-side across the whole archive */}
                  <div className="mb-3 flex items-center gap-2">
                    <div className="relative flex-1">
                      <input
                        type="text"
                        value={archiveSearch}
                        onChange={(e) => setArchiveSearch(e.target.value)}
                        placeholder="Search wallet (0x…) or session ID…"
                        className="w-full bg-slate-900/60 border border-slate-700 rounded-lg pl-3 pr-8 py-2 text-xs font-mono text-cyan-200 placeholder:text-slate-600 focus:outline-none focus:border-cyan-600/60"
                      />
                      {archiveSearch && (
                        <button
                          onClick={() => setArchiveSearch('')}
                          className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300 text-sm"
                          title="Clear search"
                        >✕</button>
                      )}
                    </div>
                    {archiveSearch.trim() && (
                      <span className="text-[11px] text-slate-500 whitespace-nowrap">{archiveTotal} match{archiveTotal === 1 ? '' : 'es'}</span>
                    )}
                  </div>
                  {/* Export controls — CSV/TXT of the archive (frozen tokens, read-only).
                      If the search box holds a 0x wallet, the export is filtered to it. */}
                  <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
                    <span className="text-slate-500">Export:</span>
                    <select
                      value={exportDays}
                      onChange={(e) => setExportDays(parseInt(e.target.value, 10))}
                      className="bg-slate-900/60 border border-slate-700 rounded-md px-2 py-1 text-slate-200 focus:outline-none focus:border-cyan-600/60"
                    >
                      <option value={30}>Last 30 days</option>
                      <option value={90}>Last 90 days</option>
                      <option value={0}>All history</option>
                    </select>
                    <select
                      value={exportFmt}
                      onChange={(e) => setExportFmt(e.target.value)}
                      className="bg-slate-900/60 border border-slate-700 rounded-md px-2 py-1 text-slate-200 focus:outline-none focus:border-cyan-600/60"
                    >
                      <option value="csv">CSV</option>
                      <option value="txt">TXT</option>
                    </select>
                    <button
                      disabled={exportBusy}
                      onClick={async () => {
                        setExportBusy(true);
                        setExportErr('');
                        try {
                          const term = archiveSearch.trim();
                          const wq = term.startsWith('0x') ? `&wallet=${encodeURIComponent(term)}` : '';
                          const res = await fetch(
                            `${nodeAwareUrlRef.current}/export/sessions?format=${exportFmt}&days=${exportDays}${wq}`,
                            { headers: authHeaderRef.current || {} }
                          );
                          if (!res.ok) throw new Error(`HTTP ${res.status}`);
                          const blob = await res.blob();
                          // A JSON body here means the server returned an error, not a file.
                          if ((blob.type || '').includes('application/json')) {
                            const txt = await blob.text();
                            throw new Error(txt.slice(0, 120));
                          }
                          const href = URL.createObjectURL(blob);
                          const a = document.createElement('a');
                          a.href = href;
                          a.download = `mysterium_sessions_${exportDays === 0 ? 'all' : exportDays + 'd'}.${exportFmt}`;
                          document.body.appendChild(a); a.click(); a.remove();
                          URL.revokeObjectURL(href);
                        } catch (e) {
                          setExportErr('Export failed: ' + (e?.message || 'unknown error'));
                        } finally {
                          setExportBusy(false);
                        }
                      }}
                      className="px-3 py-1 rounded-md bg-cyan-600/20 border border-cyan-600/40 text-cyan-200 hover:bg-cyan-600/30 disabled:opacity-50"
                    >
                      {exportBusy ? 'Exporting…' : '↓ Download'}
                    </button>
                    {archiveSearch.trim().startsWith('0x') && (
                      <span className="text-[11px] text-slate-500">filtered to wallet</span>
                    )}
                    {exportErr && (
                      <span className="text-[11px] text-rose-400 w-full">{exportErr}</span>
                    )}
                  </div>
                  {archiveSearch.trim() ? null : (metrics.sessions.items && metrics.sessions.items.length > 0 ? (
                    <>
                      {metrics.sessions.items_truncated > 0 && (
                        <div className="text-[11px] text-slate-500 mb-2">
                          Latest {metrics.sessions.items.length} of {metrics.sessions.items_in_store} sessions the node reports — older ones are in the archive below.
                        </div>
                      )}
                      {/* Mobile stacked view */}
                      <div className="sm:hidden space-y-2">
                        <MobileSortBar state={historySort} setState={setHistorySort} keys={[
                          { key: 'earnings_myst',    label: 'Earned' },
                          { key: 'data_total',       label: 'Data' },
                          { key: 'duration_secs',    label: 'Duration' },
                          { key: 'started',          label: 'Started' },
                          { key: 'service_type',     label: 'Type' },
                          { key: 'consumer_country', label: 'Country' },
                        ]} />
                        {sortRows(metrics.sessions.items, historySort).map((s, i) => (
                          <div key={s.id || i} className={`p-3 rounded border ${
                            s.is_active
                              ? s.is_paid ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-emerald-500/5 border-emerald-500/20'
                              : 'bg-slate-900/30 border-slate-700/30'
                          }`}>
                            <div className="flex items-center justify-between mb-1">
                              <CopyableId id={s.consumer_id} />
                              <span className={`text-xs font-semibold ${s.is_paid ? 'text-emerald-400' : 'text-slate-500'}`}>
                                {s.is_paid
                                  ? s.earnings_myst < 0.00001 ? '< 0.00001 MYST' : `${(s.earnings_myst || 0).toFixed(6)} MYST`
                                  : '—'}
                              </span>
                            </div>
                            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-400">
                              <span>{countryFlag(s.consumer_country) || '—'}</span>
                              <span className="text-slate-300">{fmtType(s.service_type)}</span>
                              <span className="font-mono">
                                {/* Desktop renders an em dash with an explanation for a
                                    stale row; the mobile list printed s.duration straight
                                    through, so a phone showed a duration for a session
                                    whose real duration was never recorded. Same data,
                                    two renderers, and only one of them was corrected. */}
                                {s.is_stale
                                  ? <span className="text-amber-400/80" title="Orphaned session row — it predates the current node process. Session objects live only in node memory and cannot survive a restart, so this row's final data was never written and never will be (node-side). Real duration and bytes are unknown.">—</span>
                                  : s.duration}
                              </span>
                              <span>{formatDataSize(s.data_total)}</span>
                              {s.started_fmt && <span className="text-slate-500">{s.started_fmt}</span>}
                              {s.is_active && <span className="text-emerald-400 text-[10px]">● live</span>}
                            </div>
                            {s.id && <div className="mt-1"><CopyableId id={s.id} label="Session ID" className="text-[10px]" /></div>}
                          </div>
                        ))}
                      </div>
                      {/* Desktop table view */}
                      <div className="hidden sm:block space-y-1.5">
                        <div className="grid grid-cols-12 gap-2 text-xs text-slate-500 font-semibold uppercase tracking-widest px-3 py-1">
                          <div className="col-span-1">●</div>
                          <div className={`col-span-2 ${hdrCls(historySort,'consumer_id')}`} onClick={() => mkSort(setHistorySort)('consumer_id')}>Consumer <span className="text-[10px]">{sortIcon(historySort,'consumer_id')}</span></div>
                          <div className={`col-span-1 ${hdrCls(historySort,'consumer_country')}`} onClick={() => mkSort(setHistorySort)('consumer_country')}>🌍 <span className="text-[10px]">{sortIcon(historySort,'consumer_country')}</span></div>
                          <div className={`col-span-2 ${hdrCls(historySort,'service_type')}`} onClick={() => mkSort(setHistorySort)('service_type')}>Type <span className="text-[10px]">{sortIcon(historySort,'service_type')}</span></div>
                          <div className={`col-span-1 ${hdrCls(historySort,'duration_secs')}`} onClick={() => mkSort(setHistorySort)('duration_secs')}>Duration <span className="text-[10px]">{sortIcon(historySort,'duration_secs')}</span></div>
                          <div className={`col-span-2 ${hdrCls(historySort,'started')}`} onClick={() => mkSort(setHistorySort)('started')}>Started <span className="text-[10px]">{sortIcon(historySort,'started')}</span></div>
                          <div className={`col-span-1 ${hdrCls(historySort,'data_total')}`} onClick={() => mkSort(setHistorySort)('data_total')}>Data <span className="text-[10px]">{sortIcon(historySort,'data_total')}</span></div>
                          <div className={`col-span-1 ${hdrCls(historySort,'earnings_myst')}`} onClick={() => mkSort(setHistorySort)('earnings_myst')}>Earned <span className="text-[10px]">{sortIcon(historySort,'earnings_myst')}</span></div>
                          <div className="col-span-1 text-slate-500">Session ID</div>
                        </div>
                        {sortRows(metrics.sessions.items, historySort).map((session, i) => (
                          <div key={session.id || i} className={`grid grid-cols-12 gap-2 text-xs px-3 py-2 rounded border transition ${
                            session.is_active
                              ? session.is_paid ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-emerald-500/5 border-emerald-500/20'
                              : 'bg-slate-900/30 border-slate-700/30'
                          }`}>
                            <div className="col-span-1 flex items-center">
                              <div className={`w-2 h-2 rounded-full ${session.is_active ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`} />
                            </div>
                            <div className="col-span-2 min-w-0"><CopyableId id={session.consumer_id} /></div>
                            <div className="col-span-1 text-sm">{countryFlag(session.consumer_country) || '—'}</div>
                            <div className="col-span-2 text-slate-300 text-xs truncate">{fmtType(session.service_type)}</div>
                            <div className="col-span-1 text-slate-400 font-mono">
                              {session.is_stale
                                ? <span className="text-amber-400/80" title="Orphaned session row — it predates the current node process. Session objects live only in node memory and cannot survive a restart, so this row's final data was never written and never will be (node-side). Real duration and bytes are unknown.">—</span>
                                : session.duration}
                            </div>
                            <div className="col-span-2 text-slate-400 text-xs">{session.started_fmt || '—'}</div>
                            <div className="col-span-1 text-slate-300">{formatDataSize(session.data_total)}</div>
                            <div className={`col-span-1 font-semibold text-xs truncate ${session.is_paid ? 'text-emerald-400' : 'text-slate-500'}`}>
                              {session.is_paid
                                ? session.earnings_myst < 0.00001
                                  ? '<0.00001'
                                  : (session.earnings_myst || 0).toFixed(6)
                                : '—'}
                              {session.is_paid && session.data_total > 5 && (
                                <div className="text-[9px] text-slate-500 font-normal" title="Total earnings per GB transferred (includes time-based component — not a pure data price)">
                                  {((session.earnings_myst||0) / (session.data_total / 1024)).toFixed(4)} eff/GB
                                </div>
                              )}
                            </div>
                            <div className="col-span-1 min-w-0">
                              <CopyableId id={session.id} label="Session ID" />
                            </div>
                          </div>
                        ))}
                      </div>
                    </>
                  ) : (
                    <div className="text-xs text-slate-500 py-8 text-center">No completed sessions yet</div>
                  ))}

                  {/* ======= ARCHIVE SECTION — SessionDB history (survives node restarts) ======= */}
                  {(() => {
                    // Only show archive sessions not already in the live TequilAPI store
                    const liveIds = new Set((metrics.sessions?.items || []).map(s => s.id));
                    const archiveOnly = archiveSearch.trim()
                      ? archiveSessions
                      : archiveSessions.filter(s => !liveIds.has(s.id));

                    // Still loading — show spinner
                    if (archiveLoading && archiveOnly.length === 0) return (
                      <div className="mt-4 pt-4 border-t border-slate-700/40">
                        <span className="text-xs text-slate-500 animate-pulse">Loading archive…</span>
                      </div>
                    );

                    // Archive fetched but all sessions overlap with live store
                    if (!archiveLoading && archiveSessions.length > 0 && archiveOnly.length === 0) return (
                      <div className="mt-4 pt-4 border-t border-slate-700/40">
                        <span className="text-xs text-slate-600">
                          Archive ({archiveTotal} sessions) — all visible in live sessions above.
                        </span>
                      </div>
                    );

                    // Nothing in archive at all
                    if (!archiveLoading && archiveSessions.length === 0) return (
                      <div className="mt-4 pt-4 border-t border-slate-700/40">
                        <div className="text-xs text-slate-600">
                          {archiveSearch.trim()
                            ? 'No sessions match "' + archiveSearch.trim() + '".'
                            : 'Archive is empty — sessions older than 30 days will appear here automatically as your node keeps running.'}
                        </div>
                      </div>
                    );

                    return (
                      <div className="mt-4 pt-4 border-t border-slate-700/40">
                        <div className="flex items-center justify-between mb-2">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Archive</span>
                            <span className="text-xs text-slate-600">— from database, pre-restart sessions</span>
                            <span className="text-xs text-slate-600">({archiveTotal} total)</span>
                          </div>
                          {archiveLoading && <span className="text-xs text-slate-500 animate-pulse">Loading…</span>}
                        </div>
                        {archiveOnly.length > 0 && (
                          <>
                            {/* Mobile stacked */}
                            <div className="sm:hidden space-y-2">
                              {archiveOnly.map((s, i) => (
                                <div key={s.id || i} className="p-3 rounded border bg-slate-900/40 border-slate-700/30 opacity-80">
                                  <div className="flex items-center justify-between mb-1">
                                    <CopyableId id={s.consumer_id} />
                                    <span className={`text-xs font-semibold ${s.is_paid ? 'text-emerald-400' : 'text-slate-500'}`}>
                                      {s.is_paid ? `${(s.earnings_myst || 0).toFixed(6)} MYST` : '—'}
                                    </span>
                                  </div>
                                  <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-400">
                                    <span>{countryFlag(s.consumer_country) || '—'}</span>
                                    <span className="text-slate-300">{fmtType(s.service_type)}</span>
                                    <span className="font-mono">{s.duration}</span>
                                    <span>{formatDataSize(s.data_total)}</span>
                                    {s.started_fmt && <span className="text-slate-500">{s.started_fmt}</span>}
                                  </div>
                                </div>
                              ))}
                            </div>
                            {/* Desktop table */}
                            <div className="hidden sm:block space-y-1">
                              {sortRows(archiveOnly, historySort).map((s, i) => (
                                <div key={s.id || i} className="grid grid-cols-12 gap-2 text-xs px-3 py-1.5 rounded border bg-slate-900/30 border-slate-700/20 opacity-80 hover:opacity-100 transition">
                                  <div className="col-span-1 flex items-center"><div className="w-2 h-2 rounded-full bg-slate-600" /></div>
                                  <div className="col-span-2 min-w-0"><CopyableId id={s.consumer_id} /></div>
                                  <div className="col-span-1 text-sm">{countryFlag(s.consumer_country) || '—'}</div>
                                  <div className="col-span-2 text-slate-400 text-xs truncate">{fmtType(s.service_type)}</div>
                                  <div className="col-span-1 text-slate-500 font-mono">{s.duration}</div>
                                  <div className="col-span-2 text-slate-500 text-xs">{s.started_fmt || '—'}</div>
                                  <div className="col-span-1 text-slate-400">{formatDataSize(s.data_total)}</div>
                                  <div className={`col-span-1 font-semibold text-xs ${s.is_paid ? 'text-emerald-400/80' : 'text-slate-600'}`}>
                                    {s.is_paid ? (s.earnings_myst || 0).toFixed(6) : '—'}
                                    {s.is_paid && s.data_total > 5 && (
                                      <div className="text-[9px] text-slate-500 font-normal" title="Total earnings per GB transferred (includes time-based component — not a pure data price)">
                                        {((s.earnings_myst||0) / (s.data_total / 1024)).toFixed(4)} eff/GB
                                      </div>
                                    )}
                                  </div>
                                  <div className="col-span-1 min-w-0"><CopyableId id={s.id} label="Session ID" /></div>
                                </div>
                              ))}
                            </div>
                            {/* Load more */}
                            {(archiveOffset + ARCHIVE_PAGE) < archiveTotal && (
                              <button
                                onClick={() => { const next = archiveOffset + ARCHIVE_PAGE; setArchiveOffset(next); fetchArchive(next, false); }}
                                className="mt-2 text-xs text-slate-500 hover:text-slate-300 transition px-3 py-1 border border-slate-700 rounded"
                              >Load more ({archiveTotal - archiveSessions.length} remaining)</button>
                            )}
                          </>
                        )}
                      </div>
                    );
                  })()}
                </>
              )}


              {/* ======= CONSUMERS TAB ======= */}
              {sessionTab === 'consumers' && (() => {
                const allConsumers = consumersData?.top_consumers || [];
                // v1.4.57: grouped by what the node recorded (payment_class), not by
                // a guess at who the consumer is. Paying consumers form the main list;
                // consumers that received data and never paid are shown with the
                // traffic they got; token-amount tests and no-traffic connections are
                // folded away.
                const realConsumers = allConsumers.filter(c => !c.payment_class || c.payment_class === 'paying');
                const unpaidList   = allConsumers.filter(c => c.payment_class === 'unpaid');
                const testList     = allConsumers.filter(c => c.payment_class === 'test');
                const quietList    = allConsumers.filter(c => c.payment_class === 'no_traffic');
                const unpaidMb     = safeNum(consumersData?.unpaid_mb ?? unpaidList.reduce((t, c) => t + (c.total_data_mb || 0), 0));
                const realCount    = safeNum(consumersData?.unique_consumers ?? metrics.sessions?.unique_consumers ?? 0);

                if (consumersLoading && allConsumers.length === 0) {
                  return <div className="px-3 py-10 text-center text-sm text-slate-500">Loading consumers…</div>;
                }




                const desktopHeader = (
                  <div className="grid grid-cols-12 gap-2 text-xs text-slate-500 font-semibold uppercase tracking-widest px-3 py-1">
                    <div className="col-span-3">Consumer</div>
                    <div className="col-span-1">🌍</div>
                    <div className="col-span-2">Service</div>
                    <div className={`col-span-1 cursor-pointer select-none flex items-center gap-1 hover:text-slate-200 transition ${consumerSort.key === 'sessions' ? 'text-slate-200' : ''}`}
                      onClick={() => setConsumerSort(prev => ({ key: 'sessions', dir: prev.key === 'sessions' && prev.dir === 'desc' ? 'asc' : 'desc' }))}>
                      Sessions <span className="text-[10px]">{consumerSort.key === 'sessions' ? (consumerSort.dir === 'desc' ? '▼' : '▲') : '⇅'}</span>
                    </div>
                    <div className={`col-span-2 cursor-pointer select-none flex items-center gap-1 hover:text-slate-200 transition ${consumerSort.key === 'total_data_mb' ? 'text-slate-200' : ''}`}
                      onClick={() => setConsumerSort(prev => ({ key: 'total_data_mb', dir: prev.key === 'total_data_mb' && prev.dir === 'desc' ? 'asc' : 'desc' }))}>
                      Data <span className="text-[10px]">{consumerSort.key === 'total_data_mb' ? (consumerSort.dir === 'desc' ? '▼' : '▲') : '⇅'}</span>
                    </div>
                    <div className={`col-span-2 cursor-pointer select-none flex items-center gap-1 hover:text-slate-200 transition ${consumerSort.key === 'total_earnings' ? 'text-slate-200' : ''}`}
                      onClick={() => setConsumerSort(prev => ({ key: 'total_earnings', dir: prev.key === 'total_earnings' && prev.dir === 'desc' ? 'asc' : 'desc' }))}>
                      Earned <span className="text-[10px]">{consumerSort.key === 'total_earnings' ? (consumerSort.dir === 'desc' ? '▼' : '▲') : '⇅'}</span>
                    </div>
                    <div className="col-span-1">Status</div>
                  </div>
                );

                return (
                  <>
                    <div className="mb-3 flex flex-wrap gap-4 text-xs text-slate-400">
                      <span>Consumers: <span className="text-slate-200 font-semibold">{realCount}</span></span>
                      <span>Paying: <span className="text-emerald-300 font-semibold">{safeNum(consumersData?.paying_consumers ?? metrics.sessions?.paying_consumers ?? 0)}</span></span>
                      {unpaidList.length > 0 && (
                        <span>{'Never paid this node: '}<span className="text-amber-300 font-semibold">{unpaidList.length}</span>
                          <span className="text-slate-500">{' · free traffic served ' + unpaidMb.toFixed(1) + ' MB'}</span></span>
                      )}
                      <span>Sessions: <span className="text-slate-200">{safeNum(metrics.sessions?.total || 0)}</span></span>
                    </div>

                    {unpaidList.length > 0 && (
                      <div className="mb-3 p-2 rounded border border-amber-500/30 bg-amber-500/5">
                        <div className="text-[10px] text-amber-400/90 uppercase tracking-wider mb-1.5 px-1">
                          {'Never paid this node — data served, nothing beyond a token amount paid'}
                        </div>
                        <div className="sm:hidden space-y-1.5">
                          {sortRows(unpaidList, { key: 'total_data_mb', dir: 'desc' }).map((c, i) => <ConsumerCard key={c.consumer_id || i} c={c} onHistory={openWalletHistory} />)}
                        </div>
                        <div className="hidden sm:block space-y-1">
                          {sortRows(unpaidList, { key: 'total_data_mb', dir: 'desc' }).map((c, i) => <ConsumerRow key={c.consumer_id || i} c={c} onHistory={openWalletHistory} />)}
                        </div>
                      </div>
                    )}
                    {(testList.length > 0 || quietList.length > 0) && (
                      <details className="mb-3 p-2 rounded border border-slate-700/40 bg-slate-900/20">
                        <summary className="text-[10px] text-slate-500 uppercase tracking-wider px-1 cursor-pointer">
                          {'Connection tests: ' + testList.length + ' · No traffic: ' + quietList.length}
                        </summary>
                        {testList.length > 0 && (
                          <div className="mt-2">
                            <div className="text-[10px] text-slate-500 px-1 mb-1">{'Connection tests — a token amount at most, under 1 MB'}</div>
                            <div className="space-y-1">
                              {testList.map((c, i) => <ConsumerRow key={c.consumer_id || i} c={c} onHistory={openWalletHistory} />)}
                            </div>
                          </div>
                        )}
                        {quietList.length > 0 && (
                          <div className="mt-2">
                            <div className="text-[10px] text-slate-500 px-1 mb-1">{'No traffic — connected, nothing transferred'}</div>
                            <div className="space-y-1">
                              {quietList.map((c, i) => <ConsumerRow key={c.consumer_id || i} c={c} onHistory={openWalletHistory} />)}
                            </div>
                          </div>
                        )}
                      </details>
                    )}
                    {realConsumers.length > 0 ? (
                      <>
                        <div className="sm:hidden space-y-2">
                          <MobileSortBar state={consumerSort} setState={setConsumerSort} keys={[
                            { key: 'total_earnings', label: 'Earned' },
                            { key: 'total_data_mb',  label: 'Data' },
                            { key: 'sessions',       label: 'Sessions' },
                          ]} />
                          {sortRows(realConsumers, consumerSort).map((c, i) => <ConsumerCard key={c.consumer_id || i} c={c} onHistory={openWalletHistory} />)}
                        </div>
                        <div className="hidden sm:block space-y-1.5">
                          {desktopHeader}
                          {sortRows(realConsumers, consumerSort).map((c, i) => <ConsumerRow key={c.consumer_id || i} c={c} onHistory={openWalletHistory} />)}
                        </div>
                      </>
                    ) : (
                      <div className="text-xs text-slate-500 py-4 text-center">No consumer data available</div>
                    )}


                  </>
                );
              })()}

            </div>
            </>
          )}

          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
            {/* System CPU card — Ambient first, then CPU paired, then RAM paired */}
            <div className="min-w-[140px] flex-1 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur flex items-start gap-3">
              <div className="flex-shrink-0 mt-1"><Database className="w-4 h-4 text-emerald-400" /></div>
              <div className="flex-1 min-w-0">
                <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-1">System CPU</h3>
                {(() => {
                  const at = metrics.resources.all_temps || [];
                  const cpuPct = safeNum(metrics.resources.cpu).toFixed(1);
                  const ramPct = safeNum(metrics.resources.ram).toFixed(1);
                  const cpuTempColor = (v) => v < 60 ? 'text-green-400' : v < 80 ? 'text-yellow-400' : 'text-red-400';
                  const cpuPctColor = (v) => v < 70 ? 'text-green-400' : v < 90 ? 'text-yellow-400' : 'text-red-400';

                  if (at.length > 0) {
                    // A sensor only counts as "the CPU sensor" or "the RAM sensor" when we
                    // recognise its name. Everything else renders as ambient — temperature
                    // only. That is how a Pi ended up showing "cpu_thermal: 49°C" and no
                    // percentages at all: its sensor is called cpu_thermal, not cpu, so it
                    // fell through to the ambient branch, and CPU% and RAM% live exclusively
                    // in the two branches above it. Same for any machine whose CPU sensor is
                    // named coretemp, k10temp or Package id 0.
                    const isCpuLabel = (l) => l === 'cpu' || l.startsWith('cpu_') || l.startsWith('cpu-');
                    const isRamLabel = (l) => ['ram', 'sodimm', 'mem'].includes(l);
                    // Sort: Ambient/other first, CPU second, RAM last
                    const sortOrder = (lbl) => {
                      const l = (lbl || '').toLowerCase();
                      if (isCpuLabel(l)) return 1;
                      if (isRamLabel(l)) return 2;
                      return 0;
                    };
                    const sorted = [...at].sort((a, b) => sortOrder(a.label) - sortOrder(b.label));
                    let cpuShown = false;
                    let ramShown = false;
                    const rows = sorted.map((t, i) => {
                      const lbl = t.label || '';
                      const lblLower = lbl.toLowerCase();
                      const tc = cpuTempColor(t.value);
                      const isCpu = isCpuLabel(lblLower);
                      const isRam = isRamLabel(lblLower);
                      if (isCpu) {
                        cpuShown = true;
                        return (
                          <div key={i} className="flex items-center justify-between gap-3 mt-1">
                            <span className={`text-xs font-medium ${tc}`}>CPU: {(t.value ?? 0).toFixed(0)}°C</span>
                            <span className={`text-xs font-medium ${cpuPctColor(safeNum(metrics.resources.cpu))}`}>CPU: {cpuPct}%</span>
                          </div>
                        );
                      } else if (isRam) {
                        ramShown = true;
                        return (
                          <div key={i} className="flex items-center justify-between gap-3 mt-1">
                            <span className={`text-xs font-medium ${tc}`}>RAM: {(t.value ?? 0).toFixed(0)}°C</span>
                            <span className={`text-xs font-medium ${cpuPctColor(safeNum(metrics.resources.ram))}`}>RAM: {ramPct}%</span>
                          </div>
                        );
                      } else {
                        // Ambient or other — full-width, temp only
                        return (
                          <div key={i} className={`text-xs font-medium mt-1 ${tc}`}>{lbl}: {(t.value ?? 0).toFixed(0)}°C</div>
                        );
                      }
                    });
                    // The card is called System CPU — the percentages are the point of it,
                    // and they must not depend on a machine happening to expose a sensor
                    // under a name we recognise.
                    if (!cpuShown) {
                      rows.push(
                        <div key="cpu-pct" className={`text-xs font-medium mt-1 ${cpuPctColor(safeNum(metrics.resources.cpu))}`}>CPU: {cpuPct}%</div>
                      );
                    }
                    if (!ramShown) {
                      rows.push(
                        <div key="ram-pct" className={`text-xs font-medium mt-1 ${cpuPctColor(safeNum(metrics.resources.ram))}`}>RAM: {ramPct}%</div>
                      );
                    }
                    return rows;
                  }

                  // Fallback: no all_temps — show cpu% and ram% stacked, plus single cpu_temp if available
                  return (
                    <>
                      {metrics.resources.cpu_temp != null && (
                        <div className={`flex items-center justify-between gap-3 mt-1`}>
                          <span className={`text-xs font-medium ${cpuTempColor(metrics.resources.cpu_temp)}`}>CPU: {(metrics.resources.cpu_temp || 0).toFixed(0)}°C</span>
                          <span className={`text-xs font-medium ${cpuPctColor(safeNum(metrics.resources.cpu))}`}>CPU: {cpuPct}%</span>
                        </div>
                      )}
                      {metrics.resources.cpu_temp == null && (
                        <div className={`text-xl font-bold mt-1 ${cpuPctColor(safeNum(metrics.resources.cpu))}`}>{cpuPct}%</div>
                      )}
                      <div className={`text-xs font-medium mt-1 ${cpuPctColor(safeNum(metrics.resources.ram))}`}>RAM: {ramPct}%</div>
                    </>
                  );
                })()}
              </div>
            </div>
            <DetailCard title="Disk Usage" value={`${safeNum(metrics.resources.disk).toFixed(1)}%`} icon={<Database className="w-4 h-4 text-emerald-400" />} />

            {/* Clickable Firewall card */}
            <button
              onClick={() => setActivePanel(activePanel === 'firewall' ? null : 'firewall')}
              className={`min-w-[140px] flex-1 text-left p-4 bg-slate-800/30 border rounded-lg backdrop-blur flex items-start gap-3 transition hover:border-emerald-500/50 ${
                activePanel === 'firewall' ? 'border-emerald-500/50 ring-1 ring-emerald-500/20' : 'border-slate-700'
              }`}
            >
              <div className="flex-shrink-0 mt-1"><Shield className="w-4 h-4 text-emerald-400" /></div>
              <div className="flex-1">
                <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-1">Firewall Rules</h3>
                <div className="text-xl font-bold">{safeNum(metrics.firewall.rules)} active</div>
                <div className="text-xs text-slate-400 mt-1">{safeNum(metrics.firewall.blocked)} blocked · Click to view</div>
              </div>
            </button>

            <DetailCard
              title="Network Quality"
              value={`${safeNum(metrics.performance.latency)}ms`}
              subtitle={`Loss: ${safeNum(metrics.performance.packet_loss)}% · ${safeNum(metrics.clients?.connected || 0)} clients · Peak: ${safeNum(metrics.clients?.peak || 0)}`}
              icon={<Wifi className="w-4 h-4 text-emerald-400" />}
            />
          </div>

          {/* Firewall Details — inline expand, same pattern as System Health */}
          {activePanel === 'firewall' && (
            <div className="border border-t-0 border-emerald-500/30 rounded-b-lg bg-slate-800/30 backdrop-blur overflow-hidden mb-6 -mt-6 pt-2">
              <div className="px-5 py-3 flex items-center justify-between border-b border-slate-700/50">
                <div className="flex items-center gap-2">
                  <Shield className="w-4 h-4 text-emerald-400" />
                  <h3 className="text-sm font-semibold tracking-wide">Firewall Details</h3>
                  <span className={`text-xs px-2 py-0.5 rounded font-medium ${
                    metrics.firewall.status === 'active' ? 'bg-emerald-500/20 text-emerald-400' : 'bg-slate-700 text-slate-400'
                  }`}>{metrics.firewall.status}</span>
                  {metrics.firewall.fw_type && metrics.firewall.fw_type !== 'unknown' && (
                    <span className="text-xs text-slate-500">{metrics.firewall.fw_type}</span>
                  )}
                </div>
              </div>

              <div className="px-5 py-3 space-y-2">
                {/* Legacy ports warning */}
                {metrics.firewall.legacy_ports?.length > 0 && (
                  <div className="mb-3 p-3 bg-amber-500/10 border border-amber-500/30 rounded text-xs text-amber-300">
                    <strong>Legacy ports detected:</strong>{' '}
                    {metrics.firewall.legacy_ports.map(p => `${p.port}/${p.proto}`).join(', ')} — opened by older toolkit setup. Not needed: Mysterium dropped OpenVPN, WireGuard uses UDP 10000-60000 via NAT hole punching only.
                    <button className="ml-2 underline hover:text-amber-200 transition"
                      onClick={() => fetch(`${getNodeAwareUrl()}/firewall/remove-legacy-ports`, {
                        method: 'POST', headers: authHeaderRef.current || {}
                      }).then(() => setActivePanel(null))}>
                      Remove
                    </button>
                  </div>
                )}

                {/* iptables section */}
                <FirewallSection title="iptables" count={`${metrics.firewall.rules} rules`}>
                  {metrics.firewall.rule_details && metrics.firewall.rule_details.length > 0 ? (() => {
                    const deduped = [];
                    const seen = new Set();
                    metrics.firewall.rule_details.forEach(rule => {
                      const key = `${rule.chain}-${rule.target}-${rule.proto}-${rule.src}-${rule.dst}-${rule.details}`;
                      if (!seen.has(key)) { seen.add(key); deduped.push(rule); }
                    });
                    const dupCount = metrics.firewall.rule_details.length - deduped.length;
                    return (
                      <>
                        {dupCount > 0 && (
                          <div className="flex items-center justify-between mb-2 p-2 bg-amber-500/10 border border-amber-500/20 rounded text-xs text-amber-300">
                            <span>{dupCount} duplicate rules detected</span>
                            <button onClick={() => fetch(`${getNodeAwareUrl()}/firewall/cleanup`, {
                              method: 'POST', headers: authHeaderRef.current || {}
                            }).then(() => setActivePanel(null))}
                              className="underline hover:text-amber-200 transition">Clean up</button>
                          </div>
                        )}
                        <div className="overflow-x-auto">
                          <table className="w-full text-[10px] text-slate-400">
                            <thead><tr className="border-b border-slate-700/50 text-slate-500 uppercase tracking-wider">
                              <th className="text-left py-1 pr-3">Chain</th>
                              <th className="text-left py-1 pr-3">Action</th>
                              <th className="text-left py-1 pr-3">Proto</th>
                              <th className="text-left py-1 pr-3">Source</th>
                              <th className="text-left py-1 pr-3">Dest</th>
                              <th className="text-left py-1">Details</th>
                            </tr></thead>
                            <tbody>
                              {deduped.map((rule, i) => (
                                <tr key={i} className="border-b border-slate-800/50 hover:bg-slate-800/20">
                                  <td className="py-1 pr-3 font-mono">{rule.chain}</td>
                                  <td className="py-1 pr-3 font-mono">{rule.target}</td>
                                  <td className="py-1 pr-3">{rule.proto}</td>
                                  <td className="py-1 pr-3 font-mono">{rule.src}</td>
                                  <td className="py-1 pr-3 font-mono">{rule.dst}</td>
                                  <td className="py-1 text-slate-500 font-mono">{rule.details}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </>
                    );
                  })() : <p className="text-xs text-slate-600">No iptables rules found</p>}
                </FirewallSection>

                {/* UFW section */}
                {metrics.firewall.ufw_rules && metrics.firewall.ufw_rules.length > 0 && (
                  <FirewallSection title="UFW" count={`${metrics.firewall.ufw_rules.length} rules`}>
                    <div className="space-y-1">
                      {metrics.firewall.ufw_rules.map((rule, i) => (
                        <div key={i} className="text-xs font-mono px-2 py-1 bg-slate-900/30 border border-slate-700/30 rounded text-slate-400">{rule}</div>
                      ))}
                    </div>
                  </FirewallSection>
                )}

                {/* firewalld section — Fedora/RHEL/CentOS */}
                {metrics.firewall.fw_type === 'firewalld' && metrics.firewall.firewalld_rules && metrics.firewall.firewalld_rules.length > 0 && (
                  <FirewallSection title="firewalld" count={`${metrics.firewall.firewalld_rules.length} entries`}>
                    <div className="space-y-1">
                      {metrics.firewall.firewalld_rules.map((rule, i) => (
                        <div key={i} className="text-xs font-mono px-2 py-1 bg-slate-900/30 border border-slate-700/30 rounded text-slate-400">{rule}</div>
                      ))}
                    </div>
                  </FirewallSection>
                )}

                {/* fail2ban — status + banned IPs. Management in Security page */}
                {metrics.firewall.fail2ban?.installed ? (
                  <div className="border border-slate-700/40 rounded p-3">
                    <div className="flex items-center justify-between mb-1">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold text-slate-300">fail2ban</span>
                        <span className={`text-[9px] px-1.5 py-0.5 rounded font-medium ${metrics.firewall.fail2ban.running ? 'bg-emerald-500/20 text-emerald-400' : 'bg-red-500/20 text-red-400'}`}>
                          {metrics.firewall.fail2ban.running ? 'running' : 'stopped'}
                        </span>
                        {metrics.firewall.fail2ban.running && (
                          <span className="text-[10px] text-slate-500">
                            {metrics.firewall.fail2ban.jails.reduce((a,j)=>a+j.active_bans,0)} active bans
                          </span>
                        )}
                      </div>
                      <button onClick={()=>{ setShowSecurity(true); setTimeout(()=>{ const el=document.getElementById('security-section'); if(el) el.scrollIntoView({behavior:'smooth',block:'start'}); },100); }} className="text-[10px] text-violet-400 hover:text-violet-300 transition">🛡 Security →</button>
                    </div>
                    {metrics.firewall.fail2ban.running && metrics.firewall.fail2ban.jails?.some(j=>j.active_bans>0) && (
                      <div className="mt-2 space-y-1">
                        {metrics.firewall.fail2ban.jails.filter(j=>j.active_bans>0).map(jail=>(
                          <div key={jail.name} className="text-[10px]">
                            <span className="text-slate-500 font-mono">{jail.name}:</span> <span className="text-amber-400 font-semibold">{jail.active_bans} banned</span>
                            {(showAllBans[jail.name] ? (jail.banned_ips||[]) : (jail.banned_ips||[]).slice(0,3)).map(ip=>(
                              <div key={ip} className="pl-3 font-mono text-red-400/70">{ip}</div>
                            ))}
                            {jail.banned_ips?.length > 3 && (
                              <button onClick={()=>setShowAllBans(p=>({...p,[jail.name]:!p[jail.name]}))}
                                className="pl-3 text-slate-500 hover:text-slate-300 transition text-[10px]">
                                {showAllBans[jail.name] ? '▲ show less' : `+${jail.banned_ips.length-3} more`}
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ) : metrics.firewall.fail2ban?.installed === false ? (
                  <div className="flex items-center justify-between px-3 py-2 border border-slate-700/40 rounded">
                    <span className="text-[10px] text-slate-600">fail2ban not installed</span>
                    <button onClick={()=>{ setShowSecurity(true); setTimeout(()=>{ const el=document.getElementById('security-section'); if(el) el.scrollIntoView({behavior:'smooth',block:'start'}); },100); }} className="text-[10px] text-violet-400 hover:text-violet-300 transition">🛡 Install →</button>
                  </div>
                ) : null}
              </div>
            </div>
          )}



          {/* System Metrics History Card */}
          {/* System Metrics History Card */}
          <SystemMetricsHistoryCard key={`sysmetrics-${nodeKey}`} backendUrl={getNodeAwareUrl()} authHeaders={authHeaderRef.current} />

          {/* Payment errors — v1.4.42, split by cause in v1.4.61. The node ends a
              session when a payment step fails. Until v1.4.61 every teardown was
              presented as a Hermes problem; most are a consumer that stopped
              paying, which the node cuts off to protect the operator. Older
              backends (fleet nodes not yet updated) send no split: old wording.
              v1.4.71: one line per kind with what it means, "no answer to the first
              invoice" out of "other", information colour unless Hermes sent replies
              the node could not interpret, and the time the count was made. */}
          {paymentErrors && paymentErrors.available && paymentErrors.sessions_lost > 0 && (() => {
            const pe = paymentErrors;
            const split = typeof pe.ended_unpaid === 'number';
            const plural = (n, one, many) => (n === 1 ? one : many);
            const alarming = !split || (pe.unknown_cause || 0) > 0;
            // v1.4.75: the hint counts by reason. The node colours its journal
            // fields, and "did not get paid" carries a hashlock per session; both
            // are removed so identical reasons are counted together.
            const peCmd = 'journalctl -u mysterium-node --since "24 hours ago" -o cat --no-pager | grep "Payment engine error" | sed \'s/\\x1b\\[[0-9;]*m//g\' | grep -oE \'error="[^"]{1,90}\' | sed \'s/^error="//; s/ with hashlock.*//\' | sort | uniq -c | sort -rn';
            // v1.4.76: the Hermes retries are separate lines; this counts them per hour.
            const peRetryCmd = 'journalctl -u mysterium-node --since "24 hours ago" -o short-iso --no-pager | grep "unknown hermes error encountered" | cut -c1-13 | uniq -c';
            const countedAt = pe.counted_at
              ? new Date(pe.counted_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
              : null;
            const Row = ({ n, children }) => (
              <p className="text-sm text-slate-300">
                <span className="text-blue-300 font-semibold">{n}</span> {children}
              </p>
            );
            return (
              <div className={`mb-6 p-4 bg-slate-800/30 border rounded-lg backdrop-blur ${alarming ? 'border-amber-500/20' : 'border-blue-500/20'}`}>
                <div className="flex items-center gap-3">
                  <AlertCircle className={`w-5 h-5 ${alarming ? 'text-amber-400' : 'text-blue-400'}`} />
                  <div className="flex-1">
                    <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-1">Payment errors (last 24h)</h3>
                    {!split && (
                      <p className="text-sm text-slate-300">
                        <span className="text-amber-300 font-semibold">{pe.sessions_lost}</span> {plural(pe.sessions_lost, 'session', 'sessions')} ended early,
                        after <span className="text-amber-300 font-semibold">{pe.unknown_cause}</span> hermes {plural(pe.unknown_cause, 'reply', 'replies')} the node could not interpret.
                      </p>
                    )}
                    {split && (
                      <p className="text-xs text-slate-400 mb-1">
                        The node ended or refused these sessions because payment did not come through.
                        This is the node protecting your earnings, not a fault.
                      </p>
                    )}
                    {split && pe.ended_unpaid > 0 && (
                      <Row n={pe.ended_unpaid}>
                        {plural(pe.ended_unpaid, 'session', 'sessions')} cut off because the consumer stopped paying.
                        <span className="text-slate-500"> What was paid before the cut-off is yours.</span>
                      </Row>
                    )}
                    {split && pe.ended_first_invoice > 0 && (
                      <Row n={pe.ended_first_invoice}>
                        {plural(pe.ended_first_invoice, 'session', 'sessions')} with no answer to the first invoice.
                        <span className="text-slate-500"> The consumer never paid to start, so the session did not really begin.</span>
                      </Row>
                    )}
                    {split && pe.ended_hermes > 0 && (
                      <Row n={pe.ended_hermes}>
                        {plural(pe.ended_hermes, 'session', 'sessions')} where Hermes refused the payment.
                        <span className="text-slate-500"> Usually the consumer paid too little ("promise value too low").</span>
                      </Row>
                    )}
                    {split && pe.ended_other > 0 && (
                      <Row n={pe.ended_other}>
                        {plural(pe.ended_other, 'session', 'sessions')} ended with another payment error
                        {(pe.other_causes || []).length > 0 && <span className="text-slate-500">: {pe.other_causes.map(c => String(c).replace(/\x1b\[[0-9;]*m/g, '')).join('; ')}</span>}.
                      </Row>
                    )}
                    {split && pe.unknown_cause > 0 && (
                      <p className="text-sm text-slate-300">
                        <span className="text-amber-300 font-semibold">{pe.unknown_cause}</span> {plural(pe.unknown_cause, 'time', 'times')} Hermes gave no usable answer to a payment request
                        {typeof pe.unknown_empty === 'number' && (
                          <span className="text-slate-400">
                            {' (' + [
                              pe.unknown_empty > 0 ? pe.unknown_empty + ' empty error' : null,
                              pe.unknown_timeout > 0 ? pe.unknown_timeout + ' timed out' : null,
                              pe.unknown_other > 0 ? pe.unknown_other + ' other' : null,
                            ].filter(Boolean).join(', ') + ')'}
                          </span>
                        )}.
                        <span className="text-slate-500"> The node retried each time and ends a session only if it keeps failing. A short burst is a hiccup on the Hermes side; if it goes on for hours, tell Mysterium.</span>
                      </p>
                    )}
                    <p className="text-[10px] text-slate-500 mt-1">
                      {countedAt && <>Counted at {countedAt} from this node's journal. </>}
                      This happens inside the node's payment code, not in the toolkit — the toolkit only counts it.
                      Count by reason with: <span className="font-mono select-all break-all">{peCmd}</span>
                      {split && pe.unknown_cause > 0 && (
                        <> Hermes retries per hour: <span className="font-mono select-all break-all">{peRetryCmd}</span></>
                      )}
                    </p>
                  </div>
                </div>
              </div>
            );
          })()}

          {/* System Health Card — full width, inline expand */}
          <div className="mb-6">
            <button
              onClick={() => setActivePanel(activePanel === 'health' ? null : 'health')}
              className={`w-full text-left p-4 bg-slate-800/30 border rounded-lg backdrop-blur transition hover:border-rose-500/50 ${
                activePanel === 'health' ? 'border-rose-500/50 ring-1 ring-rose-500/20 rounded-b-none' : 'border-slate-700'
              }`}
            >
              <div className="flex items-center gap-3">
                <Heart className={`w-5 h-5 ${
                  metrics.systemHealth.overall === 'ok' ? 'text-emerald-400' :
                  metrics.systemHealth.overall === 'critical' ? 'text-red-400' : 'text-amber-400'
                }`} />
                <div className="flex-1">
                  <div className="flex items-center gap-2 mb-1">
                    <h3 className="text-xs font-semibold text-slate-300 tracking-wide">System Health</h3>
                    {(() => {
                      // v1.4.43: the badge used to be a headcount — five or more
                      // non-ok subsystems read CRITICAL regardless of what was
                      // wrong. An operator saw CRITICAL over five warnings that
                      // were all things nobody can act on, while the API said
                      // 'warning'. Severity comes from overall, which the backend
                      // already computes; the count is detail, not the verdict.
                      // Informational findings are not faults and are not counted.
                      const subs = metrics.systemHealth.subsystems || [];
                      const faults = subs.filter(s => s.status !== 'ok' && s.status !== 'info').length;
                      const overall = metrics.systemHealth.overall || (faults ? 'warning' : 'ok');
                      const cls = overall === 'ok' ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                        : overall === 'critical' ? 'bg-red-500/20 text-red-300 border border-red-500/30'
                        : faults <= 2 ? 'bg-yellow-500/20 text-yellow-300 border border-yellow-500/30'
                        : 'bg-amber-500/20 text-amber-300 border border-amber-500/30';
                      const label = overall === 'ok' ? 'OK'
                        : overall === 'critical' ? 'CRITICAL'
                        : faults <= 2 ? 'ATTENTION' : 'WARNING';
                      return (
                        <span className={`text-xs px-2 py-0.5 rounded font-semibold ${cls}`}>
                          {label}{faults > 0 && overall !== 'ok' ? ` · ${faults}` : ''}
                        </span>
                      );
                    })()}
                  </div>
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
                    {(metrics.systemHealth.subsystems || []).map((sub) => {
                      const icon = sub.status === 'ok' ? '●' : sub.status === 'info' ? 'ⓘ' : sub.status === 'warning' ? '▲' : '✗';
                      const color = sub.status === 'ok' ? 'text-emerald-400' : sub.status === 'info' ? 'text-blue-400' : sub.status === 'warning' ? 'text-amber-400' : 'text-red-400';
                      return <span key={sub.name} className={color}>{icon} {sub.title || sub.name}</span>;
                    })}
                  </div>
                </div>
                <span className="text-xs text-slate-500">{activePanel === 'health' ? '▲ collapse' : 'Click to view'}</span>
              </div>
            </button>
            {activePanel === 'health' && (
              <div className="border border-t-0 border-rose-500/30 rounded-b-lg bg-slate-800/30 backdrop-blur overflow-hidden">
                {/* Action bar */}
                <div className="px-5 py-3 border-b border-slate-700/50 flex flex-wrap items-center gap-2">
                  <button
                    onClick={async () => {
                      try {
                        setHealthBusy(true);
                        const r = await fetch(`${healthFixUrl('system-health/scan')}`, {
                          method: 'POST', headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                        });
                        if (r.ok) fetchMetrics();
                      } catch (e) { console.error(e); } finally { setHealthBusy(false); }
                    }}
                    className="px-3 py-1 text-xs bg-slate-600/30 text-slate-300 border border-slate-500/30 rounded hover:bg-slate-600/50 transition"
                  >{healthBusy ? '⟳ Scanning…' : '⟳ Scan Now'}</button>
                  <button
                    onClick={async () => {
                      try {
                        setHealthBusy(true);
                        const [fixR, persistR] = await Promise.all([
                          fetch(`${healthFixUrl('system-health/fix')}`, {
                            method: 'POST',
                            headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                            body: JSON.stringify({ subsystem: 'all' }),
                          }),
                          fetch(`${healthFixUrl('system-health/persist')}`, {
                            method: 'POST',
                            headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                          }),
                        ]);
                        if (fixR.ok) {
                          const data = await fixR.json();
                          const merged = {};
                          (data.subsystems || []).forEach(s => { merged[s.name] = s.actions || []; });
                          setFixResults(prev => ({ ...prev, ...merged }));
                          const now = new Date();
                          setFixStamp(prev => {
                            const n = { ...prev };
                            Object.keys(merged).forEach(k => { n[k] = now; });
                            return n;
                          });
                          try {
                            await fetch(`${healthFixUrl('system-health/scan')}`, {
                              method: 'POST',
                              headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                            });
                          } catch (e) { console.error('post-fix scan failed', e); }
                        }
                        fetchMetrics();
                      } catch (e) { console.error(e); } finally { setHealthBusy(false); }
                    }}
                    className="px-3 py-1 text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded hover:bg-emerald-500/30 transition font-semibold"
                    title="Apply all fixes and lock them in permanently"
                  >⚡ Optimize &amp; Lock All</button>
                  <button
                    onClick={async () => {
                      try {
                        await fetch(`${healthFixUrl('system-health/unpersist')}`, {
                          method: 'POST', headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                        });
                        setFixResults({});
                        fetchMetrics();
                      } catch (e) { console.error(e); }
                    }}
                    className="px-3 py-1 text-xs bg-amber-500/10 text-amber-400 border border-amber-500/20 rounded hover:bg-amber-500/20 transition"
                    title="Remove all persisted settings — revert to defaults on next reboot"
                  >Unpersist All</button>
                </div>
                {/* Subsystems */}
                <div className="px-5 py-4 space-y-3 max-h-[70vh] overflow-y-auto">
                  {(metrics.systemHealth.subsystems || []).map((sub) => (
                    <div key={sub.name} className={`p-3 rounded-lg border ${
                      sub.status === 'ok'      ? 'bg-emerald-500/5 border-emerald-500/20' :
                      sub.status === 'info'    ? 'bg-blue-500/5    border-blue-500/20'     :
                      sub.status === 'warning' ? 'bg-amber-500/5  border-amber-500/20'   :
                                                 'bg-red-500/5    border-red-500/20'
                    }`}>
                      <div className="flex items-center gap-2 mb-2">
                        <span className={`text-sm font-semibold flex-shrink-0 ${
                          sub.status === 'ok' ? 'text-emerald-400' : sub.status === 'info' ? 'text-blue-400' : sub.status === 'warning' ? 'text-amber-400' : 'text-red-400'
                        }`}>{sub.status === 'ok' ? '●' : sub.status === 'info' ? 'ⓘ' : sub.status === 'warning' ? '▲' : '✗'}</span>
                        <h4 className="text-xs font-semibold text-slate-200 flex-1 min-w-0 truncate">{sub.title || sub.name}</h4>
                        <span className={`text-xs px-1.5 py-0.5 rounded flex-shrink-0 ${
                          sub.status === 'ok' ? 'bg-emerald-500/10 text-emerald-400' :
                          sub.status === 'info' ? 'bg-blue-500/10 text-blue-400' : sub.status === 'warning' ? 'bg-amber-500/10 text-amber-400' : 'bg-red-500/10 text-red-400'
                        }`}>{sub.status}</span>
                      </div>
                      {/* Three subsystems report fixable:false — their fix is a
                          no-op by design. NAT Chain needs a node restart, which
                          is the operator's decision; Router Port Mapping is done
                          by the node over UPnP and the toolkit has no way in;
                          CPU Governor adjusts itself as sessions come and go.
                          They showed a Fix & Lock button anyway, which did
                          nothing when pressed — and that is how an operator
                          concludes that none of these buttons work. */}
                      {/* v1.4.40: four more subsystems report only. Switching the
                          iptables backend, creating a swapfile, installing RPS units
                          or writing scaling_governor all change the machine itself,
                          not the node — and a Fix All did exactly that on an
                          operator's Pi that had nothing wrong with it. What the
                          toolkit sees is shown below under recommendations, with
                          the command; running it stays the operator's call. */}
                      {sub.fixable === false ? (
                        <div className="text-[10px] text-slate-500 italic mb-2">
                          {sub.report_note || 'Reports only — this changes your system, so the command is yours to run.'}
                        </div>
                      ) : (
                      <div className="flex flex-wrap items-center gap-1.5 mb-2">
                        <button
                          onClick={async () => {
                            try {
                              const fixR = await fetch(`${healthFixUrl('system-health/fix')}`, {
                                method: 'POST',
                                headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                                body: JSON.stringify({ subsystem: sub.name }),
                              });
                              if (fixR.ok) {
                                const data = await fixR.json();
                                setFixResults(prev => ({ ...prev, [sub.name]: data.actions || [] }));
                              }
                              await fetch(`${healthFixUrl('system-health/persist')}`, {
                                method: 'POST',
                                headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                                body: JSON.stringify({ subsystem: sub.name }),
                              });
                              // v1.4.6: re-scan, not just re-fetch. fetchMetrics()
                              // returns the health status from the last scan, so
                              // after a fix the panel still showed the state that
                              // prompted it — a fix that had worked looked like it
                              // had failed, and one that had not looked fine. Three
                              // separate debugging sessions went down that path.
                              try {
                                await fetch(`${healthFixUrl('system-health/scan')}`, {
                                  method: 'POST',
                                  headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                                });
                              } catch (e) { console.error('post-fix scan failed', e); }
                              setFixStamp(prev => ({ ...prev, [sub.name]: new Date() }));
                              fetchMetrics();
                            } catch (e) { console.error(e); }
                          }}
                          className="px-2.5 py-1 text-xs bg-emerald-500/15 text-emerald-300 rounded hover:bg-emerald-500/25 active:bg-emerald-500/35 transition border border-emerald-500/30 font-semibold"
                          title="Fix now and persist — survives reboots"
                        >⚡ Fix &amp; Lock</button>
                        <button
                          onClick={async () => {
                            try {
                              await fetch(`${healthFixUrl('system-health/unpersist')}`, {
                                method: 'POST',
                                headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                                body: JSON.stringify({ subsystem: sub.name }),
                              });
                              setFixResults(prev => { const n = {...prev}; delete n[sub.name]; return n; });
                              fetchMetrics();
                            } catch (e) { console.error(e); }
                          }}
                          className="px-2.5 py-1 text-xs bg-amber-500/10 text-amber-400 rounded hover:bg-amber-500/20 active:bg-amber-500/30 transition border border-amber-500/20"
                          title="Remove persisted settings for this subsystem"
                        >Unpersist</button>
                        <button
                          onClick={async () => {
                            try {
                              const r = await fetch(`${healthFixUrl('system-health/fix')}`, {
                                method: 'POST',
                                headers: { ...authHeaderRef.current, 'Content-Type': 'application/json' },
                                body: JSON.stringify({ subsystem: sub.name }),
                              });
                              if (r.ok) {
                                const data = await r.json();
                                setFixResults(prev => ({ ...prev, [sub.name]: data.actions || [] }));
                              }
                              fetchMetrics();
                            } catch (e) { console.error(e); }
                          }}
                          className="px-2.5 py-1 text-xs bg-slate-600/15 text-slate-400 rounded hover:bg-slate-600/30 transition border border-slate-600/20"
                          title="Apply fix in memory only — reverts on reboot"
                        >Fix only</button>
                      </div>)}
                      <div className="space-y-1">
                        {(sub.checks || []).map((check, ci) => (
                          <div key={ci} className="flex items-start gap-2 text-xs">
                            <span className={`w-2 h-2 rounded-full flex-shrink-0 mt-1 ${
                              check.status === 'ok' ? 'bg-emerald-400' : check.status === 'info' ? 'bg-blue-400' : check.status === 'warning' ? 'bg-amber-400' : 'bg-red-400'
                            }`} />
                            <span className="text-slate-400 w-36 flex-shrink-0 leading-relaxed">{check.name}</span>
                            <span className="text-slate-500 flex-1 leading-relaxed break-words">{check.detail}</span>
                          </div>
                        ))}
                      </div>
                      {sub.recommendations && sub.recommendations.length > 0 && (
                        <div className="mt-2 pt-2 border-t border-slate-700/30 space-y-1">
                          {sub.recommendations.map((rec, ri) => (
                            <div key={ri} className={`text-xs ${sub.status === 'info' || sub.status === 'ok' ? 'text-slate-400' : 'text-amber-400/80'} flex items-start gap-1`}>
                              <span className="flex-shrink-0">→</span>
                              <span className="break-words">{rec}</span>
                            </div>
                          ))}
                        </div>
                      )}
                      {fixResults[sub.name] && fixResults[sub.name].length > 0 && (
                        <div className="mt-2 pt-2 border-t border-slate-700/40">
                          <div className="flex items-center justify-between mb-1">
                            <span className="text-xs text-slate-500 font-medium">
                              Last fix result
                              {fixStamp[sub.name] && (
                                <span className="text-slate-600 font-normal ml-1.5">
                                  {fixStamp[sub.name].toLocaleTimeString()}
                                </span>
                              )}
                            </span>
                            <button
                              onClick={() => setFixResults(prev => { const n = {...prev}; delete n[sub.name]; return n; })}
                              className="text-xs text-slate-600 hover:text-slate-400 transition"
                            >✕</button>
                          </div>
                          <div className="space-y-0.5">
                            {fixResults[sub.name].map((action, ai) => (
                              <div key={ai} className="flex items-start gap-2 text-xs">
                                <span className={`flex-shrink-0 font-bold ${action.success ? 'text-emerald-400' : 'text-red-400'}`}>
                                  {action.success ? '✓' : '✗'}
                                </span>
                                <span className={`break-words flex-1 ${action.success ? 'text-slate-400' : 'text-red-400/80'}`}>
                                  {action.action}
                                  {action.error && <span className="text-red-500/70 ml-1">({action.error})</span>}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                  {(!metrics.systemHealth.subsystems || metrics.systemHealth.subsystems.length === 0) && (
                    <div className="text-xs text-slate-500 py-8 text-center">No health data — click Scan Now</div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Data Management Card — full width */}
          <div className="mb-6">
            <button
              onClick={() => setActivePanel(activePanel === 'data' ? null : 'data')}
              className={`w-full text-left p-4 bg-slate-800/30 border rounded-lg backdrop-blur transition hover:border-emerald-500/50 ${
                activePanel === 'data' ? 'border-emerald-500/50 ring-1 ring-emerald-500/20' : 'border-slate-700'
              }`}
            >
              <div className="flex items-center gap-3">
                <Database className="w-5 h-5 text-emerald-400" />
                <div className="flex-1">
                  <div className="flex items-center gap-2 mb-1">
                    <h3 className="text-xs font-semibold text-slate-300 tracking-wide">Data Management</h3>
                    <span className="text-xs px-2 py-0.5 rounded font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">STORAGE</span>
                  </div>
                  <p className="text-xs text-slate-500">View database sizes · clear old records · manage retention across earnings, quality, system metrics, sessions and more.</p>
                </div>
                <span className="text-xs text-slate-500">Click to manage</span>
              </div>
            </button>
          </div>

          {/* Expandable Data Management Panel */}
          {activePanel === 'data' && (
            <>
            <div className="fixed inset-0 z-40 bg-black/60 sm:hidden" onClick={() => setActivePanel(null)} />
            <div style={{ backgroundColor: panelBg }} className="fixed inset-0 z-50 overflow-y-auto p-4 pt-6
                            sm:static sm:bg-slate-800/30 sm:p-5 sm:mb-6 sm:rounded-lg sm:border sm:border-emerald-500/30 sm:backdrop-blur sm:max-h-[80vh] sm:overflow-y-auto">
              <div className="flex items-center justify-between mb-4">
                <div className="flex items-center gap-2">
                  <Database className="w-4 h-4 text-emerald-400" />
                  <h3 className="text-sm font-semibold tracking-wide">Data Management</h3>
                </div>
                <button onClick={() => setActivePanel(null)} className="p-2 bg-slate-800 hover:bg-slate-700 rounded transition text-slate-300 text-sm font-semibold">✕ Close</button>
              </div>
              {/* Same routing rule as healthFixUrl and getNodeAwareUrl: a selected
                  node means the fleet proxy. metrics.fleet is null in the node view,
                  so gating on it sent every Data Manager request - delete and save
                  included - to the fleet master instead of the node (v1.0.0-v1.4.50). */}
              <DataManager
                nodeId={selectedNodeId || ''}
                nodeLabel={metrics._node_label || selectedNodeId || ''}
                isFleetMode={!!selectedNodeId}
                authHeaders={authHeaderRef.current || {}}
              />
            </div>
            </>
          )}


          {/* Pi Mode Card — only shown on Raspberry Pi or when pi_mode is active */}
          {(isPi || piMode) && (
            <div className="mb-6">
              <div className={`w-full p-4 bg-slate-800/30 border rounded-lg backdrop-blur ${piMode ? 'border-amber-500/50' : 'border-slate-700'}`}>
                <div className="flex items-center gap-3">
                  <span className="text-lg">🍓</span>
                  <div className="flex-1">
                    <div className="flex items-center gap-2 mb-1">
                      <h3 className="text-xs font-semibold text-slate-300 tracking-wide">Pi Mode</h3>
                      {isPi && <span className="text-xs px-2 py-0.5 rounded font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/30">RASPBERRY PI DETECTED</span>}
                      {piMode && <span className="text-xs px-2 py-0.5 rounded font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">ACTIVE</span>}
                    </div>
                    <p className="text-xs text-slate-500">Reduces SD card writes by setting the log level to WARNING — eliminates ~90% of log writes while keeping all errors and warnings. No restart required.</p>
                  </div>
                  <button
                    disabled={piModeLoading}
                    onClick={async () => {
                      setPiModeLoading(true);
                      try {
                        const resp = await fetch(`${backendUrlRef.current}/settings/pi-mode`, {
                          method: 'POST',
                          headers: { ...(authHeaderRef.current || {}), 'Content-Type': 'application/json' },
                          body: JSON.stringify({ enabled: !piMode }),
                        });
                        const data = await resp.json();
                        if (data.success) setPiMode(data.pi_mode);
                      } catch (e) { console.error('Pi mode toggle failed:', e); }
                      finally { setPiModeLoading(false); }
                    }}
                    className={`shrink-0 px-4 py-2 text-xs font-semibold rounded border transition disabled:opacity-40 ${
                      piMode
                        ? 'bg-amber-500/20 text-amber-300 border-amber-500/30 hover:bg-amber-500/30'
                        : 'bg-slate-600/30 text-slate-300 border-slate-600/40 hover:bg-slate-600/50'
                    }`}
                  >
                    {piModeLoading ? '…' : piMode ? 'Disable Pi Mode' : 'Enable Pi Mode'}
                  </button>
                </div>
              </div>
            </div>
          )}


          <div className="mt-8 p-4 bg-slate-800/20 border border-slate-700/30 rounded-lg flex items-center justify-between flex-wrap gap-3">
            <div className="text-xs text-slate-400">
              Last updated: <span className="text-slate-300 font-semibold">{lastUpdate ? `${Math.round((Date.now() - lastUpdate.getTime()) / 1000)}s ago` : '—'}</span>{tickCount ? '' : ''}
            </div>
            <div className="flex gap-2 items-center flex-wrap">
              <button
                onClick={() => setShowLogs(!showLogs)}
                className={`px-3 py-1 text-xs rounded border transition flex items-center gap-1 ${
                  showLogs
                    ? 'bg-cyan-500/20 border-cyan-400 text-cyan-200'
                    : 'border-slate-600 text-slate-400 hover:border-slate-500'
                }`}
              >
                <Terminal className="w-3 h-3" /> Logs
              </button>
              <button
                onClick={() => setShowHelp(!showHelp)}
                className={`px-3 py-1 text-xs rounded border transition flex items-center gap-1 ${
                  showHelp
                    ? 'bg-amber-500/20 border-amber-400 text-amber-200'
                    : 'border-slate-600 text-slate-400 hover:border-slate-500'
                }`}
              >
                ? Help
              </button>
              <button
                onClick={() => setShowSecurity(!showSecurity)}
                className={`px-3 py-1 text-xs rounded border transition flex items-center gap-1 ${
                  showSecurity
                    ? 'bg-violet-500/20 border-violet-400 text-violet-200'
                    : 'border-slate-600 text-slate-400 hover:border-slate-500'
                }`}
              >
                🛡 Security
              </button>
              <span className="text-slate-600 mx-1">|</span>
              <span className="text-xs text-slate-500 mr-1">{THEMES[theme].name}</span>
              {THEME_KEYS.map(k => (
                <button
                  key={k}
                  onClick={() => setTheme(k)}
                  title={THEMES[k].name}
                  className={`w-5 h-5 rounded-full border-2 transition-all duration-200 ${
                    theme === k
                      ? 'border-white scale-125 shadow-lg'
                      : 'border-slate-600 hover:border-slate-400 opacity-50 hover:opacity-100 hover:scale-110'
                  }`}
                  style={{ backgroundColor: THEMES[k].dot }}
                />
              ))}
            </div>
          </div>

          {/* Wallet history modal — all archived sessions for one consumer wallet.
              Uses the emerald/sky/cyan Tailwind families, which the theme engine remaps,
              so the modal follows whatever dashboard theme is active. */}
          {walletHistory && (
          <div className="fixed inset-0 z-[300] flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm"
               onClick={() => setWalletHistory(null)}>
            <div className="w-full max-w-3xl max-h-[85vh] flex flex-col bg-slate-900 border border-emerald-500/20 rounded-xl shadow-2xl"
                 onClick={e => e.stopPropagation()}>
              <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800">
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-emerald-400 flex items-center gap-2">
                    <span>Consumer history</span>
                    {walletHistory.summary?.payment_class && walletHistory.summary.payment_class !== 'paying' && (
                      <span className="text-[10px] font-normal px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300"
                            title="From the node's own records for this consumer — not a guess at who it is.">
                        {walletHistory.summary.payment_class === 'unpaid' ? 'Never paid this node'
                          : walletHistory.summary.payment_class === 'test' ? 'Connection tests' : 'No traffic'}
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-slate-400 font-mono truncate">{walletHistory.wallet}</div>
                </div>
                <button onClick={() => setWalletHistory(null)}
                        className="text-slate-400 hover:text-slate-200 text-sm px-2 py-1">✕ Close</button>
              </div>

              {walletHistoryLoading ? (
                <div className="px-5 py-10 text-center text-sm text-slate-500">Loading history…</div>
              ) : walletHistory.error ? (
                <div className="px-5 py-10 text-center text-sm text-slate-500">Could not load history for this wallet.</div>
              ) : (
                <>
                  {/* Summary */}
                  <div className="px-5 py-3 border-b border-slate-800 flex flex-wrap gap-x-6 gap-y-1 text-xs">
                    <span className="text-slate-400">Sessions: <span className="text-slate-200 font-semibold">{walletHistory.summary?.sessions ?? 0}</span></span>
                    <span className="text-slate-400">Total data: <span className="text-sky-400 font-semibold">{formatDataSize(walletHistory.summary?.data_total_mb || 0)}</span></span>
                    <span className="text-slate-400">Earned: <span className="text-emerald-400 font-semibold">{(walletHistory.summary?.earnings_myst || 0) > 0 ? `${(walletHistory.summary.earnings_myst).toFixed(6)} MYST` : '—'}</span></span>
                    {walletHistory.summary?.first_session && (
                      <span className="text-slate-400">Since: <span className="text-slate-300">{String(walletHistory.summary.first_session).slice(0,10)}</span></span>
                    )}
                  </div>

                  {/* Session rows */}
                  <div className="overflow-y-auto px-3 py-2 space-y-1">
                    {walletHistory.items.length === 0 ? (
                      <div className="px-3 py-8 text-center text-sm text-slate-500">No sessions found for this wallet in the archive.</div>
                    ) : walletHistory.items.map((s, i) => (
                      <div key={s.id || i} className="flex flex-col sm:grid sm:grid-cols-12 gap-1 sm:gap-2 text-xs px-3 py-2 rounded border bg-slate-900/40 border-slate-700/40">
                        <div className="sm:col-span-3 text-slate-300">{s.started ? String(s.started).slice(0,19).replace('T',' ') : '—'}</div>
                        <div className="sm:col-span-1 text-sm">{s.consumer_country ? countryFlag(s.consumer_country) : '—'}</div>
                        <div className="sm:col-span-2 text-slate-300 truncate">{fmtType(s.service_type) || '—'}</div>
                        <div className="sm:col-span-2 text-sky-300">↑ {formatDataSize(s.data_out)}</div>
                        <div className="sm:col-span-2 text-slate-300">↓ {formatDataSize(s.data_in)}</div>
                        <div className="sm:col-span-2 text-emerald-400">{(s.earnings_myst || 0) > 0
                          ? (s.earnings_myst < 0.00001 ? '< 0.00001 MYST' : `${s.earnings_myst.toFixed(6)} MYST`)
                          : '—'}</div>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
          )}

          {/* Logs — expandable below the footer bar */}
          {showLogs && (
          <div className="mt-2 p-6 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2">
                <Terminal className="w-4 h-4 text-slate-400" />
                <h3 className="text-sm font-semibold tracking-wide">Recent Logs</h3>
              </div>
              <button onClick={fetchMetrics} className="p-1 hover:bg-slate-700 rounded transition">
                <RefreshCw className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <div className="space-y-2 max-h-64 overflow-y-auto overflow-x-auto">
              {metrics.logs && metrics.logs.length > 0 ? (
                metrics.logs.map((log, i) => {
                  const level = log.level || 'INFO';
                  const levelColor = level === 'ERROR' || level === 'CRITICAL' ? 'text-red-400'
                    : level === 'WARNING' ? 'text-amber-400'
                    : 'text-slate-500';
                  return (
                    <div key={i} className="text-xs text-slate-400 font-mono py-1 px-2 bg-slate-900/50 rounded border border-slate-700/50">
                      <span className="text-slate-500">[{log.timestamp || '—'}]</span>
                      {' '}<span className={`font-semibold ${levelColor}`}>{level}</span>
                      {' '}{log.message || log}
                    </div>
                  );
                })
              ) : (
                <div className="text-xs text-slate-500 py-8 text-center">No logs available</div>
              )}
            </div>
          </div>
          )}

          {/* ═══ Help Section ═══ */}
          {showHelp && (
            <div className="mb-6 p-3 sm:p-5 bg-slate-800/30 border border-amber-500/30 rounded-lg backdrop-blur animate-fadeIn max-h-[70vh] overflow-y-auto">
              <div className="flex items-center justify-between mb-4">
                <h3 className="text-sm font-semibold text-emerald-400">Help — Mysterium Node Toolkit v{toolkitVersion}</h3>
                <button onClick={() => setShowHelp(false)} className="p-1 hover:bg-slate-700 rounded text-slate-400 text-xs">✕</button>
              </div>
              <div className="space-y-4 text-xs text-slate-300">

                {/* Colour Scheme */}
                <div>
                  <h4 className="text-slate-300 font-semibold mb-2 flex items-center gap-2">
                    Colour Scheme
                    <span className="text-xs font-normal text-slate-500">currently: <span className="text-slate-300">{THEMES[theme].name}</span></span>
                  </h4>
                  <div className="flex flex-wrap gap-2">
                    {THEME_KEYS.map(k => (
                      <button key={k} onClick={() => setTheme(k)}
                        className={`flex items-center gap-2 px-3 py-1.5 rounded border text-xs transition-all duration-200 ${theme === k ? 'border-white/60 bg-slate-700/60 text-slate-100 font-semibold' : 'border-slate-600 text-slate-400 hover:border-slate-400 hover:text-slate-200'}`}>
                        <span className={`w-3 h-3 rounded-full flex-shrink-0 border ${theme === k ? 'border-white/60 scale-125' : 'border-slate-500'}`} style={{ backgroundColor: THEMES[k].dot }} />
                        {THEMES[k].name}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Fleet Card Fields</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Up:</strong> — share of the last 24 hours the node was reachable. When it is below 100%, the figure after the arrow (for example <code className="bg-slate-800 px-1 rounded">Up: 85.4% → 5.0904/day at 100%</code>) is today's earnings divided by that uptime: what the day would have produced had the node been reachable throughout. It is not extra income — it is the cost of the downtime. At 100% uptime it would only repeat today's number, so it is left out. <strong className="text-slate-300">Toolkit node — full history</strong> means that node runs the toolkit as well, so history, quality and system metrics come across; <strong className="text-slate-300">Node API only — live data</strong> means just the node's own API is reachable, which gives current figures but nothing historical. <strong className="text-slate-300">MYST</strong> in bold is the unsettled balance, <strong className="text-slate-300">Today</strong> is earned since midnight in your configured timezone.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">NAT Types</h4>
                  <p className="text-slate-400">How your router exposes the node to consumers, reported by the node itself. <strong className="text-slate-300">No NAT (public)</strong> — a public IP with no translation, typical on a VPS; the node performs no detection and reports nothing. <strong className="text-slate-300">Full Cone</strong> — any external host can reach the mapped port; best case behind a router. <strong className="text-slate-300">Restricted Cone</strong> — reachable by hosts you contacted first; still fine. <strong className="text-slate-300">Port Restricted</strong> — shown in amber: usable, but hole punching succeeds less often, so you win fewer sessions. <strong className="text-slate-300">Symmetric</strong> — shown in red: a new mapping per destination, which defeats hole punching and severely limits earnings. UPnP or a manual port forward usually improves a restricted or symmetric result.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Service Types</h4>
                  <p className="text-slate-400">The node advertises four services and the toolkit shows the friendly name everywhere. <strong className="text-slate-300">Public</strong> (<code className="bg-slate-800 px-1 rounded">wireguard</code>) — open to the whole network, no access policy. <strong className="text-slate-300">VPN</strong> (<code className="bg-slate-800 px-1 rounded">dvpn</code>) — restricted to the Mysterium access policy. <strong className="text-slate-300">B2B Data Scraping</strong> and <strong className="text-slate-300">B2B VPN and data transfer</strong> — business traffic, usually long-running and the largest earners. <code className="bg-slate-800 px-1 rounded">monitoring</code> and <code className="bg-slate-800 px-1 rounded">noop</code> are internal to the node and never billed.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">System Health States</h4>
                  <p className="text-slate-400"><strong className="text-emerald-400">OK</strong> — the subsystem matches the recommended setting. <strong className="text-amber-400">Warning</strong> — it works, but a value is below what an exit node wants; <strong className="text-slate-300">Fix &amp; Lock</strong> applies the change and writes it so it survives a reboot, <strong className="text-slate-300">Fix only</strong> applies it until the next reboot, and <strong className="text-slate-300">Unpersist</strong> removes what the toolkit wrote. Some subsystems have no buttons at all and say <strong className="text-slate-300">Reports only</strong>, and their findings show in blue rather than amber because there is nothing to act on: firewall backend, swap, CPU governor, auto-RPS, router port mapping and the NAT chain change the machine rather than the node, so the toolkit shows what it sees and the command, and you run it if you agree. <strong className="text-red-400">Critical</strong> — something is actively degrading the node. Targets scale with load rather than being fixed: connection tracking, for instance, asks for 128K below five tunnels, 256K up to nineteen and 512K above that, so a quiet node is not told to reserve memory it will never use.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Traffic Explained</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">↑ Out to consumers</strong> = content forwarded (earns MYST). <strong className="text-slate-300">↓ In from consumers</strong> = their requests (small). <strong className="text-slate-300">NIC total</strong> = everything the physical interface carried, which on a busy machine is far more than the VPN: SSH, package updates, fleet polling and anything else running there. <strong className="text-slate-300">Internet side</strong> is what the node fetched from the internet and forwarded on a consumer’s behalf — the other half of every transfer, and the work you are paid for rather than waste. It is an estimate: each VPN byte crosses the NIC twice, once encrypted through the tunnel and once in the clear to or from the internet. <strong className="text-slate-300">Encapsulation</strong> is the real transport overhead — WireGuard adds 60 bytes to every packet on the 1420-byte tunnel MTU, about 4.2%. <strong className="text-slate-300">Other traffic</strong> is what is left after subtracting both, and on a fleet master it is normally the largest figure. <strong className="text-slate-300">VNSTAT</strong> = persistent counters (survive reboot). <strong className="text-slate-300">PSUTIL</strong> = since-boot fallback.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Sessions &amp; Consumers</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Consumer</strong> — the identity (0x…) that opened the session and pays for it. For a VPN user that is the user's own identity; for a B2B service (B2B VPN, scraping, data transfer) it is the identity of the business, and the people or systems that business sends through the tunnel cannot be seen by the node or the toolkit. The node keeps one session per consumer per service: a new session closes the consumer's earlier one on the same service, so one consumer holds two sessions at once only on two different services. <strong className="text-slate-300">↑ Out / ↓ In</strong> — every list counts from this node's side: Out is what the node sent to the consumer, In what it received, the same as the tunnel counters. <strong className="text-slate-300">Tunnels</strong> — Mysterium creates one WireGuard interface (myst0, myst1…) per session of a tunnel service (B2B quic_scraping uses none), and the count reflects interfaces whose peer handshaked in the last ~3 minutes (the true "connected now" signal), so it tracks consumers coming and going. If the handshakes cannot be read (the toolkit helper is not installed yet — run <code className="bg-slate-800 px-1 rounded">./update.sh</code>), the count falls back to recent traffic and is marked "estimated". <strong className="text-slate-300">Active</strong> — the sessions the node itself has live in memory (its <code className="bg-slate-800 px-1 rounded">/events/state</code> stream), with their running traffic and earnings. If that stream cannot be read, the card says so and falls back to the stored session list. <strong className="text-slate-300">History</strong> — all pages loaded at startup and kept current: a session the node closes after it has left the newest page is re-read with its final record. Use the search box to find any wallet or session ID across the whole archive, and the Export controls to download the archive (or a single wallet's sessions) as CSV or TXT for the last 30/90 days or all history. <strong className="text-slate-300">Consumers</strong> — grouped by wallet, sortable, and sorted into groups by what the node recorded for them: paying consumers form the main list; <strong className="text-slate-300">Never paid this node</strong> lists consumers that received data (1 MB or more) and paid nothing beyond a token amount, with the total free traffic served; <strong className="text-slate-300">Connection tests</strong> (a token amount at most, under 1 MB) and <strong className="text-slate-300">No traffic</strong> (nothing paid, nothing transferred) are folded away. Many sessions per consumer over time is normal — Mysterium reconnects frequently. All tabs are sortable.</p>
                </div>

                <div>
                  <h4 className="text-amber-400 font-semibold mb-1">Long-Running Sessions, 0-Byte Rows &amp; Lost Data (node-side)</h4>
                  <p className="text-slate-400">The Mysterium node writes a provider session to its stored list at two moments only: when it starts (0 bytes, status <code className="bg-slate-800 px-1 rounded">New</code>) and when it closes cleanly (final bytes and tokens, <code className="bg-slate-800 px-1 rounded">Completed</code>). In between, traffic and tokens live only in the node's memory. That is why the toolkit takes active sessions, with their running traffic and earnings, from the node's live list rather than the stored one. A multi-day B2B session (dvpn, scraping, data_transfer) shows <code className="bg-slate-800 px-1 rounded">New</code> / 0 bytes / 0 tokens in the stored list for its whole life while it earns. A session that ends without a clean close — at a node crash or restart, or when the node drops the final write — keeps its <code className="bg-slate-800 px-1 rounded">New</code> row there for good. Rows that predate the current node process are shown as <span className="text-amber-400">ended at node restart</span> and never count as active; anything else counts as active only while the node has it live. Related: every session's first invoice is literally 1 wei (the node's hardcoded lenient first invoice) — sessions showing exactly 1 wei paid only that — and the session archive's token sum is structurally lower than real on-chain settlements because sessions that never close cleanly never get their totals written.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Earnings &amp; Settle</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Unsettled</strong> = earned but not yet settled on-chain. Auto-settles at your configured threshold (set via <strong className="text-slate-300">⚙ Config</strong>). After a settle — manual or automatic — the unsettled balance refreshes within ~2 minutes instead of waiting for the next 10-minute poll. <strong className="text-slate-300">Lifetime Gross (pre-fee)</strong> = all-time earnings before 20% Hermes fee — never decreases. <strong className="text-slate-300">Net Earned (after 20% Hermes)</strong> = Lifetime × 0.80 — what you effectively received. The 20% Hermes fee is deducted by the Hermes smart contract at settlement — compare Gross vs Net to verify it never exceeds 20%. <strong className="text-slate-300">Hermes Channel</strong> = settled MYST in the internal channel, not yet in your Polygon wallet. Shows 0.0000 when funds already moved to external wallet — correct. <strong className="text-slate-300">Daily/Weekly/Monthly</strong> = delta between snapshots in earnings_history.db, recorded every 10 minutes. <strong className="text-slate-300">Fleet bar</strong>: Unsettled = total pending, In-system = unsettled + Hermes buffer, Net lifetime = gross × 0.80, Gross shown for full transparency. Fiat value = unsettled × live MYST price.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">MYST Token Price</h4>
                  <p className="text-slate-400">Live MYST/EUR and MYST/USD shown next to your unsettled balance. Fetched every 5 minutes from <strong className="text-slate-300">CoinPaprika</strong> (USD price) and <strong className="text-slate-300">Frankfurter ECB</strong> (EUR rate) — both completely free, no account, no API key. If unavailable the last known price is shown as <strong className="text-slate-300">(stale)</strong>. Also shown per day/week/month when history is tracked.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Earnings History Chart</h4>
                  <p className="text-slate-400">Bar chart built from snapshots recorded every 10 minutes. <strong className="text-slate-300">Daily</strong> = last 30 daily bars. <strong className="text-slate-300">Weekly/Monthly/All</strong> = aggregated from all stored snapshots. Today highlighted in cyan. <strong className="text-slate-300">Hatched amber</strong> = a day on which paid sessions ran while the node's earnings total did not rise; the height is what those sessions recorded. Corrupt snapshots (from rate-limited sessions) are auto-detected and removed. Use the <strong className="text-slate-300">⚙ Data</strong> button to selectively delete corrupted periods (first week, first month, etc.) — requires two-click confirmation.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Not Credited</h4>
                  <p className="text-slate-400">Every earnings figure is the rise of the node's own lifetime total. That total can stand still while paid sessions go on: the node refuses a payment promise lower than the one it already holds, and does not report it. When the total has not risen for 24 hours while sessions recorded at least 0.01 MYST, the earnings card, the fleet overview and the terminal dashboard show <strong className="text-amber-300">NOT CREDITED</strong> with the amount from the session records and the date the total stopped. The amount is never added to your earnings. Whether it is still paid out is decided by the payment server (Hermes), not by the node or the toolkit.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Data Management &amp; Retention</h4>
                  <p className="text-slate-400">The <strong className="text-slate-300">Data Management</strong> panel (below System Health) shows all 7 databases with record counts and date ranges. Use it to manually delete data older than N days or wipe a type entirely — two-click confirmation required.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Auto-retention is off until you turn it on</strong> — nothing is deleted until you save retention in this panel once. The windows shown there before that are defaults offered for editing, not a schedule that is running. Saving is what starts the daily prune, and the panel says which of the two states it is in.</p>
                  <p className="text-slate-400 mt-1">Once enabled, each database is pruned once per calendar day to the window you set. The defaults are earnings 365d · sessions 90d · traffic 730d · quality 90d · system 30d · services 30d · uptime 90d, but they only apply after a save.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Lifetime totals never shrink</strong> — total earnings, data, sessions and the service breakdown are kept in a permanent daily rollup (<code className="bg-slate-800 px-1 rounded">earnings_rollup.db</code>) that is <strong className="text-slate-300">never pruned</strong>. Pruning old sessions frees space without ever reducing your lifetime figures. A full data reset (Data Management → delete sessions/all with no date limit) clears the rollup too, so "start from zero" really starts from zero.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Override retention</strong> — add a <code className="bg-slate-800 px-1 rounded">data_retention</code> object to <code className="bg-slate-800 px-1 rounded">config/setup.json</code> to change any window (in days):<br/>
                  <code className="bg-slate-800 px-1 rounded text-cyan-300">{`"data_retention": {"earnings": 730, "sessions": 180}`}</code><br/>
                  Only the keys you specify are overridden. Restart the backend after editing.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Period selectors</strong> — all history cards use uniform buttons: <strong className="text-slate-300">7d · 30d · 90d · 1y · All</strong>. The buttons auto-scale to your retention setting — if you set quality to 90d, the 1y button disappears automatically.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Analytics Charts</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Service Split Over Time</strong> — stacked bar chart showing daily earnings split by service type (B2B scraping, VPN, Public, QUIC). Reveals trends: if scraping share drops suddenly, check service config. <strong className="text-slate-300">Earnings Efficiency</strong> — Mysterium pays you twice for the same session: a rate per GiB and a rate per hour. Every service type pays the same hourly rate, while the data rate differs by up to a factor of eighteen between them. Dividing total earnings by bytes hands the hourly pay to the data, which on a long-running low-traffic service is most of the figure — a 300-hour scraping session moving 0.15 GiB reported over eleven times the advertised rate. Since v1.4.13 the card shows the <strong className="text-slate-300">data rate per GiB with the hourly component removed</strong>, <strong className="text-slate-300">+X% time</strong> for the share of earnings paid for uptime, and your node’s own current list price in brackets for comparison. The combined average below is still gross and labelled as such. Rates come from the node’s live pricing, so applying them to older sessions is an approximation — prices track the exchange rate. Both charts use <strong className="text-slate-300">7d · 30d · 90d · 1y · All</strong>.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Node Analytics</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">API cache row</strong> (grey) — live session data. Earnings are low because Mysterium zeroes token values after settlement. <strong className="text-slate-300">Archive row</strong> (green) — from sessions_history.db. Token values are frozen at fetch time before zeroing, giving accurate historical earnings. Includes service type breakdown and consumer origin. The <strong className="text-slate-300">Consumers</strong> tab, top earners and paying-consumer count also use these frozen values, so a real consumer whose sessions already settled still shows their true earnings instead of zero.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Service types</strong> — reported directly by the Mysterium TequilAPI. <strong className="text-slate-300">B2B VPN and data transfer</strong> = B2B streaming/data traffic (access policy: mysterium). <strong className="text-slate-300">B2B Data Scraping</strong> = B2B scraping traffic including QUIC variant (access policy: mysterium). <strong className="text-slate-300">VPN</strong> = Mysterium VPN app users (access policy: mysterium). <strong className="text-slate-300">Public</strong> = wireguard service with configurable access mode — see below. <strong className="text-slate-300">Monitoring</strong> = Mysterium network probe sessions, excluded from analytics.</p>
                  <p className="text-slate-400 mt-2"><strong className="text-slate-300">Public service modes</strong> — the access policy of the Public (<code className="bg-slate-800 px-1 rounded">wireguard</code>) service. <strong className="text-slate-300 text-emerald-400">Open</strong> = no access policy: anyone can connect, including Mysterium Dark and 3rd party apps. <strong className="text-amber-400">Verified</strong> = access policy <code className="bg-slate-800 px-1 rounded">mysterium</code>: only consumers on Mysterium's own access list. Most paying Public consumers are not on it: measured on one node, Public sessions fell from 35–100 a week to 0–2 within days of switching to Verified, paid ones included, while nodes left on Open kept theirs. Verified is close to Off for Public income. <strong className="text-slate-400">Off</strong> = the Public service is stopped; the other services keep running and the node keeps Public off after a restart. The card shows the policy of the service the node is running, not a config value. The node's own web UI always describes Public as open to the whole network, also when the service runs as Verified — trust this card for what is enforced. The node reads the policy only when the service starts, so switching between Open and Verified restarts the Public service, and Off stops it: in both cases the Public sessions active at that moment end. The toolkit also stores the policy in the node config (<code className="bg-slate-800 px-1 rounded">wireguard.access-policies</code>) so a node restart keeps the mode; when the node config would bring Public back in another mode, the card says so and the active button turns into <strong className="text-slate-300">Save</strong>, which stores the running mode in the config without restarting anything. That is not possible for Open while the general node setting <code className="bg-slate-800 px-1 rounded">access-policy.list</code> is set: the node falls back to that list whenever the Public setting is empty. Individual consumer blocking is not possible at the node API level; Verified is the only restriction the node offers, at the cost described above.</p>
                  <p className="text-slate-400 mt-2"><strong className="text-slate-300">How consumers pay</strong> — the node sends invoices during a session; the consumer answers each with a signed promise to pay, which the node later redeems through Hermes. The first invoice is 1 wei, and the tunnel only opens once it is answered. The node accepts a correctly signed promise before Hermes has confirmed it, so when Hermes does not honour a consumer's promises the node keeps serving while it retries, and only ends the session after repeated failures. A consumer can therefore receive data without paying. The toolkit does not guess why: it shows those consumers under <strong className="text-slate-300">Never paid this node</strong> in the Consumers tab, with the traffic they received.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Node Quality &amp; Online Time</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Quality Score</strong> — Mysterium's score from 0 to 3: the average of connection success, bandwidth, latency and uptime, times 3. At 1.8 or higher a node serves all services; at 0.5 or higher it still carries business (B2B) traffic; a node without enough data is set to 1.5. Green, amber and red follow these two thresholds. <strong className="text-slate-300">24h net</strong> = % time Discovery monitoring agent reached your node (matches mystnodes.com). <strong className="text-slate-300">Net Loss</strong> = % of monitoring probe packets dropped by Mysterium's Discovery agent — a network quality measurement, not an API error. <strong className="text-slate-300">Connected %</strong> = 100 − pkt loss (matches mystnodes.com connected bar). <strong className="text-slate-300">24h/30d local</strong> = toolkit-observed poll cycles. <strong className="text-slate-300">(Xd of 30)</strong> shows how many days of local data have built up. <strong className="text-slate-300">⚡ Test Node</strong> = live fresh probe, bypasses 10-minute cache.</p>
                </div>

                <div>
                  <h4 className="text-slate-300 font-semibold mb-1">Data Traffic Card</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Today</strong> = live from vnstat. <strong className="text-slate-300">7d · 30d · 90d · 1y · All</strong> = from traffic_history.db (SQLite). At first start, all historical vnstat monthly data is auto-imported — history goes back to when vnstat was installed. The database grows ~1 KB/day and is migrated automatically between versions. The NIC figures count the physical interfaces only and name the one that carried the most this month; Tailscale, Docker, bridges and other tunnels are left out, because their traffic also crosses the physical interface. VPN figures are the node's own myst tunnels.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Fleet Monitor (Multi-Node) <span className="text-amber-400 font-normal text-[10px] ml-1">BETA</span></h4>
                  <p className="text-slate-400">
                    Monitor multiple Mysterium nodes from one central dashboard. Each node keeps its own data — nothing is ever mixed between nodes.<br/><br/>

                    <strong className="text-slate-300">How to build a fleet:</strong><br/>
                    <strong className="text-slate-300">1</strong> — Install the toolkit on every node machine with <code className="bg-slate-800 px-1 rounded">sudo ./setup.sh</code>. There are no install types: setup detects the node itself. A machine without a node can be a fleet master too — choose "no node here" when setup asks.<br/>
                    <strong className="text-slate-300">2</strong> — On the machine you want as your control screen, use <strong className="text-violet-300">⊕ Add Node</strong> in the fleet header. Enter the other machine's toolkit address, <code className="bg-slate-800 px-1 rounded">http://NODE_IP:5000</code> (just the IP works too), and its <strong className="text-slate-300">toolkit API key</strong> — shown at the end of setup on that machine, and in its <code className="bg-slate-800 px-1 rounded">config/setup.json</code> → <code className="bg-slate-800 px-1 rounded">dashboard_api_key</code>. <strong className="text-slate-300">⚡ Test Connection</strong> checks both. The fleet view opens by itself after the first node is added.<br/>
                    <strong className="text-slate-300">3</strong> — Connect the machines over your LAN or Tailscale. Do not forward port 5000 on your router: the fleet traffic carries API keys.<br/><br/>
                    A toolkit set up with a username and password is added with that login instead of a key. A node gives its fleet data only to a master that sends its key or login — on the local network too.<br/>
                    <strong className="text-slate-300">One node per public IP</strong> — Mysterium accepts one node per public IP address; the others on it may show as offline and earn no rewards. The address that counts is the one the internet sees (your router's), not a Tailscale or LAN address. When two or more nodes report the same public IP, the fleet page names them.<br/>
                    The list is kept in <code className="bg-slate-800 px-1 rounded">config/nodes.json</code> on the master (mode 600 — it holds the keys; hot-reloaded within 30s if you edit it by hand), with a safety copy outside the install directory.<br/>
                    <span className="text-amber-400">Fleet mode is in beta — verify port reachability before relying on it in production.</span>
                  </p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Node Control &amp; Config</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Restart</strong> — tries systemd → service → Docker → docker-compose → TequilAPI stop. <strong className="text-slate-300">Settle</strong> — fetches hermes_id from identity endpoint, calls /transactor/settle/sync. 20% Hermes fee deducted automatically. Hermes rate-limits settlements: if you settle too often in a short window you'll see a "limit reached" notice — your earnings are safe and the node settles automatically once the window clears, so there's no need to keep clicking. <strong className="text-slate-300">⚙ Config</strong> — the auto-settle threshold, supported above 0 and below 20 MYST. Max Unsettled and Max Settle Fee are kept at the node defaults (20 and 0.05) by the toolkit itself. <span className="text-amber-400">Only works when the toolkit runs on the same machine as the node</span> — requires <code className="bg-slate-800 px-1 rounded">myst</code> binary in PATH and passwordless sudo. Node restart required after applying.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Setup &amp; Kernel Tuning</h4>
                  <p className="text-slate-400">Setup (<code className="bg-slate-800 px-1 rounded">sudo ./setup.sh</code>) checks the node first: running → it installs the toolkit; installed but stopped → it offers to start it; none → install one now, or use this toolkit only to watch other nodes. The node is installed from Mysterium's official package, and the toolkit never installs a kernel, a boot loader or a kernel module: when apt wants one for the node's WireGuard dependency, setup stops and offers the Docker install instead. It then asks two things — how you log in and whether to use HTTPS — and does the rest: firewall rules, the service that starts the toolkit at boot, the privileged helper and sudoers, and the hourly auto-update. Near the end it offers the recommended system settings, the same as <strong className="text-slate-300">Fix All</strong> below; in a container these are skipped entirely: the kernel belongs to the host, so writing sysctl there either fails or reaches outside the container. Creates: <code className="bg-slate-800 px-1 rounded">/etc/sysctl.d/99-mysterium-node.conf</code> (kernel network params) and <code className="bg-slate-800 px-1 rounded">tcp_bbr.conf</code> (BBR on boot). Both survive reboot. Since v1.4.40 setup no longer installs a CPU governor service or RPS units: pinning every core to performance on boot and installing RPS scripts changes the machine rather than the node, and neither has a measured benefit for a node that spends its time waiting on packets. If an older version installed them, Unpersist removes them. If you skipped setup or upgraded from an older version, use the System Health panel to apply and persist the fixes that remain.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Running setup again</strong> — on an existing install setup offers <strong className="text-slate-300">Update this install</strong> (keeps the configuration and runs every other step) or <strong className="text-slate-300">Start over</strong> (deletes the configuration, the venv and the frontend build; tracked data and the fleet list stay).</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">nodes.json migration</strong> — when setup.sh detects a previous toolkit installation, it automatically copies <code className="bg-slate-800 px-1 rounded">config/nodes.json</code> (fleet node list) alongside earnings, sessions and traffic databases. On update via update.sh, nodes.json is backed up before git pull and restored if the pull would overwrite it.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Autostart</strong> — setup installs and enables the service <code className="bg-slate-800 px-1 rounded">mysterium-toolkit</code>: it starts the backend at every boot, <strong className="text-slate-300">after</strong> the Mysterium node service, and restarts it after a crash. <code className="bg-slate-800 px-1 rounded">./start.sh</code> → Autostart on Boot switches it off and on.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Three secrets</strong> — the <strong className="text-slate-300">NodeUI password</strong> (chosen in NodeUI's onboarding) is how the toolkit reads the node. The <strong className="text-slate-300">MMN API key</strong> from mystnodes.com is entered in NodeUI only; the toolkit never needs it. The <strong className="text-slate-300">toolkit API key</strong> is your login for this dashboard and what a fleet master uses to read this machine.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Health &amp; System (15 subsystems)</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">⚡ Fix &amp; Lock</strong> = apply + persist (survives reboot). <strong className="text-slate-300">Fix only</strong> = live fix, resets on reboot. <strong className="text-slate-300">Fix All</strong> only touches subsystems that report a problem — it will not re-apply anything that is already healthy. <strong className="text-slate-300">NIC Checksum</strong> — smart: if fix already applied (rx off), historical error counter is silently ignored — no false alarm after fixing. <strong className="text-slate-300">BBR</strong> — TCP congestion control for better VPN throughput. Temps: green &lt;60°C, amber &lt;80°C, red ≥80°C.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">CPU Governor (adaptive)</strong> — adjusts automatically every 10 minutes based on active session count: 0 sessions → powersave · 1–5 → schedutil (kernel-managed) · 6+ → performance. No manual action needed. Keeps CPU cool at idle, fast under load.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Firewall Rules</strong> — the Mysterium node manages its own iptables rules. It creates a <code className="bg-slate-800 px-1 rounded">MYST</code> chain in the NAT table (blackholes private networks 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8 → 240.0.0.1 so consumers can't reach your LAN), and adds <code className="bg-slate-800 px-1 rounded">FORWARD --source 10.182.x.x/24 ACCEPT</code> rules per consumer session. The toolkit never modifies these rules. <strong className="text-slate-300">Firewall Cleanup</strong> removes duplicate FORWARD rules that accumulate when consumers disconnect without proper teardown. It also migrates any <code className="bg-slate-800 px-1 rounded">MYSTERIUM-FORWARD</code> chain (created by older toolkit versions) back to the correct structure. Run cleanup monthly or when duplicate rules are shown.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Connection Tracking (adaptive)</strong> — conntrack table auto-scales with VPN tunnel count: 0–4 tunnels → 128K · 5–19 → 256K · 20+ → 512K. Applied automatically every 10 minutes. The CPU governor is no longer adjusted with it: since v1.4.41 that only happens when <code className="bg-slate-800 px-1 rounded">manage_cpu_governor</code> is set to true in config/setup.json, because re-clocking the host affects every workload on it, not just the node.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Sudoers</strong> — setup.sh (on every install) and update.sh write <code className="bg-slate-800 px-1 rounded">/etc/sudoers.d/mysterium-toolkit</code> with three passwordless entries: the toolkit helper (<code className="bg-slate-800 px-1 rounded">/usr/local/lib/mysterium-toolkit/toolkit-helper</code>, a root-owned script with a closed list of checked actions that every health fix, firewall and fail2ban change goes through), <code className="bg-slate-800 px-1 rounded">update.sh</code> and <code className="bg-slate-800 px-1 rounded">bin/node_update.sh</code>. Nothing else runs as root. These rules never expire — health fixes work permanently without a timeout.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Updating the Toolkit</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">Fleet update button</strong> — in the fleet dashboard, each node card shows an <strong className="text-slate-300">↑ Update</strong> button when a newer version exists on the branch <em>that node</em> is on — each node reports this itself, so a node on main is never offered a dev version, and a node newer than the master is never offered an older one. Clicking it triggers a remote update on that node: git pull → pip deps → frontend rebuild → service restart. On an install that runs as a user it starts the same service the hourly timer starts, so its output is in that journal; if it cannot start, the button says why. Only a new version number starts an update — a commit that keeps the number is installed with the next release, or with <code className="bg-slate-800 px-1 rounded">./update.sh</code> by hand. An <strong className="text-slate-300">↑ Update All</strong> button updates all nodes in parallel. <strong className="text-slate-300">Automatic updates</strong> — a systemd timer checks hourly whether the VERSION on your branch differs from the installed one, and runs the update if it does. It follows the branch the install is checked out on, so an install on <code className="bg-slate-800 px-1 rounded">main</code> only moves when a release is merged there. Since v1.4.23 it states in the journal what it decided — <code className="bg-slate-800 px-1 rounded">journalctl -u mysterium-toolkit-update</code> — rather than reporting success over work it skipped. Turn it off with the auto-update toggle in the header.</p>
                  <p className="text-slate-400 mt-1"><strong className="text-slate-300">Manual update</strong> — run <code className="bg-slate-800 px-1 rounded">./update.sh</code> from the toolkit directory. It runs its system steps as root by itself and everything else — git, pip, npm, the backend — as you; with sudo it does the same. If it updates itself it re-runs with the new version, so seeing the banner twice is expected. <code className="bg-slate-800 px-1 rounded">config/setup.json</code> and <code className="bg-slate-800 px-1 rounded">config/nodes.json</code> are backed up before pull and restored automatically.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Security Tab — fail2ban &amp; Tailscale</h4>
                  <p className="text-slate-400">
                    The Security tab (scroll down or click 🛡 Security) has three sections: <strong className="text-slate-300">fail2ban</strong>, <strong className="text-slate-300">Tailscale</strong>, and <strong className="text-slate-300">UFW firewall rules</strong>.<br/><br/>

                    <strong className="text-slate-300">Login lockout</strong> — built in since v1.4.65: after 5 wrong logins within 15 minutes an address is locked out for 15 minutes (HTTP 429), on every install. Change or switch it off with <code className="bg-slate-800 px-1 rounded">auth_lockout_attempts</code> / <code className="bg-slate-800 px-1 rounded">auth_lockout_minutes</code> in setup.json (0 attempts = off).<br/><br/>
                    <strong className="text-slate-300">fail2ban</strong> — an extra on top of the lockout: bans in the firewall and survives restarts; mainly useful when port 5000 is reachable from the internet. Protects port 5000 against brute force login attempts. The toolkit manages one jail: <code className="bg-slate-800 px-1 rounded">mysterium-dashboard</code>. No other jails are created or touched — existing jails from other tools (sshd, nginx, etc.) are shown read-only and never modified.<br/><br/>

                    <strong className="text-slate-300">Toolkit managed toggle</strong> — turn this OFF to make the toolkit read-only: it shows jail status but writes nothing. Leaving it on is safe even when another tool manages fail2ban, because the toolkit only ever writes its own file.<br/><br/>

                    <strong className="text-slate-300">Custom jails</strong> — the toolkit manages only <code className="bg-slate-800 px-1 rounded">mysterium-dashboard</code>, and keeps it in its own file <code className="bg-slate-800 px-1 rounded">/etc/fail2ban/jail.d/zz-mysterium-toolkit.conf</code>. Add other jails anywhere else; nothing outside that one file is read or written. The name starts with zz- deliberately: fail2ban merges <code className="bg-slate-800 px-1 rounded">jail.d/</code> alphabetically per key, so a file sorting later would otherwise override the port this jail bans on.<br/><br/>

                    <strong className="text-slate-300">Tailscale</strong> — creates a private network between your devices. Once connected, the dashboard is reachable via your Tailscale IP (<code className="bg-slate-800 px-1 rounded">100.x.x.x:5000</code>) without exposing it to the internet. Install via the CLI menu → Security &amp; Upgrades → Tailscale (the number differs per install type, so look for the name), or run <code className="bg-slate-800 px-1 rounded">curl -fsSL https://tailscale.com/install.sh | sh</code>. After connecting, the Security tab shows your Tailscale IP and optional UFW commands to block port 5000 from the public internet — only do this after confirming Tailscale works. Note that the CLI menu numbering shifts with your install type — look for <em>Security &amp; Upgrades</em>.<br/><br/>

                    <strong className="text-slate-300">TLS / HTTPS</strong> — encrypts the dashboard, and for a fleet also the traffic between master and nodes. Without it, the API key travels in clear text over any network the connection crosses. Setup generates a self-signed certificate locally: no domain name, no Let's Encrypt, no reverse proxy. Setup suggests it on a machine with a public address and no Tailscale. Turn it on or renew the certificate afterwards in a terminal, in the toolkit folder: <code className="bg-slate-800 px-1 rounded">./setup.sh --tls-only</code>, or <code className="bg-slate-800 px-1 rounded">./start.sh</code> → Security &amp; Upgrades → TLS (regenerate, turn off, or show the fingerprint). The toolkit uses a new setting after it restarts: <code className="bg-slate-800 px-1 rounded">sudo systemctl stop mysterium-toolkit &amp;&amp; sudo systemctl start mysterium-toolkit</code>. Your browser warns once about each new certificate — that is expected for a self-signed one and you can accept it permanently. <strong className="text-slate-300">Fleet:</strong> to pin a node's certificate on the master, open Fleet → ✎ on that node → <em>Fetch certificate</em>, check the fingerprint matches the one on that node's Toolkit card, and save with "Pin" ticked. Over Tailscale the connection is already encrypted and authenticated, so <em>Skip certificate verification</em> is a sound choice there. A fleet may mix http and https nodes.<br/><br/>

                    <strong className="text-slate-300">Certificates and changing IP addresses</strong> — a certificate is only valid for the addresses and names it was issued for. Setup includes every address of the machine — LAN, Tailscale and public — and the Toolkit card in System Health shows the fingerprint and names any current address the certificate does not cover; <code className="bg-slate-800 px-1 rounded">./setup.sh --tls-only</code> then offers a new one. If your provider changes your IP, the certificate stops matching and a master that pinned it can no longer reach that node. Give the node a hostname that always points to it and enter that during setup, or set <code className="bg-slate-800 px-1 rounded">tls_verify: false</code> for that node — traffic stays encrypted but is no longer authenticated, so only do that on a network you trust.<br/><br/>

                    <strong className="text-slate-300">Auto-update</strong> — the toolkit checks hourly whether a newer version exists on the branch this install is on, and updates itself if so. The toggle next to the version number in the header turns that off; the timer state is shown there along with when it runs next. With it off, update manually with <code className="bg-slate-800 px-1 rounded">./update.sh</code>.
                  </p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Log Level &amp; Debug Mode</h4>
                  <p className="text-slate-400">
                    Set during the setup wizard or changed later in <code className="bg-slate-800 px-1 rounded">config/setup.json</code> → restart the backend to apply.<br/><br/>
                    <strong className="text-slate-300">INFO</strong> (default) — normal operation, all events logged.<br/>
                    <strong className="text-slate-300">WARNING</strong> — only warnings and errors. Recommended on Raspberry Pi to reduce SD card writes (~90% fewer log writes).<br/>
                    <strong className="text-slate-300">DEBUG</strong> — very detailed output. Use only for troubleshooting — creates large log files fast.<br/><br/>
                    <strong className="text-slate-300">Debug mode</strong> — separate from log level. Enables Flask debug output. Only useful for development — never enable on a production node.
                  </p>

                  <h4 className="text-emerald-400 font-semibold mb-1">CLI Menu — Security, Upgrades &amp; Node Installer</h4>
                  <p className="text-slate-400">
                    Already installed the toolkit but skipped fail2ban or Tailscale during setup? No need to reinstall. Run <code className="bg-slate-800 px-1 rounded">./start.sh</code> and choose <strong className="text-slate-300">Security &amp; Upgrades</strong> at any time after installation — the number shifts with your install type, so look for the name rather than the digit.<br/><br/><strong className="text-slate-300">Option N — Mysterium Node</strong> installs or reinstalls the node itself (apt, docker, script or deb), detecting an existing install first. Before v1.4.12 this was only reachable while running setup on a machine with no node at all, so switching install method or adding a node to a dashboard-only machine meant re-running the whole setup.<br/><br/>
                    <strong className="text-slate-300">1. fail2ban</strong> — install fail2ban if not present; if installed, directs to the dashboard Security tab for configuration.<br/>
                    <strong className="text-slate-300">2. Tailscale</strong> — installs Tailscale and runs <code className="bg-slate-800 px-1 rounded">sudo tailscale up</code> to connect.<br/>
                    <strong className="text-slate-300">3. Reconfigure sudoers</strong> — re-runs <code className="bg-slate-800 px-1 rounded">update.sh</code> to write the latest sudoers rules. Useful after OS updates or permission issues.
                  </p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Pi Mode 🍓</h4>
                  <p className="text-slate-400">
                    Pi Mode reduces SD card writes by setting the log level to WARNING — eliminates ~90% of log writes while keeping all errors and warnings captured. Recommended on Raspberry Pi where SD card longevity matters.<br/><br/>
                    The Pi Mode card appears automatically when a Raspberry Pi is detected. Toggle it on or off without restarting the backend — takes effect immediately. The setting persists in <code className="bg-slate-800 px-1 rounded">config/setup.json</code> as <code className="bg-slate-800 px-1 rounded">pi_mode: true</code>.
                  </p>
                </div>

                <div>
                  <h4 className="text-slate-400 font-semibold mb-1">CLI, Mobile &amp; Phone Access</h4>
                  <p className="text-slate-400">CLI has 2 pages: <strong className="text-slate-300">1 Status</strong> (node info, resources, quality, uptime) and <strong className="text-slate-300">2 Earnings</strong> (balance, net earned after 20% Hermes fee, live fiat price, daily/weekly/monthly, history chart). Auto-adapts to screen size: full mode (≥90×27), compact mode (&lt;90 cols or &lt;27 rows). Keys: <strong className="text-slate-300">?</strong>=help, <strong className="text-slate-300">w</strong>=restart, <strong className="text-slate-300">$</strong>=settle, <strong className="text-slate-300">T</strong>=test node, <strong className="text-slate-300">t</strong>=theme, <strong className="text-slate-300">r</strong>=refresh, <strong className="text-slate-300">+/-</strong>=interval, <strong className="text-slate-300">Tab</strong>=next page. <strong className="text-slate-300">Phone/LAN:</strong> open <code className="bg-slate-800 px-1 rounded">http://&lt;your-ip&gt;:5000</code>. Ensure ufw allows port 5000.</p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">Dashboard Authentication</h4>
                  <p className="text-slate-400">
                    Two auth modes — set during <code className="bg-slate-800 px-1 rounded">setup.sh</code>, stored in <code className="bg-slate-800 px-1 rounded">.env</code> and <code className="bg-slate-800 px-1 rounded">config/setup.json</code>.<br/>
                    <strong className="text-slate-300">API Key mode</strong> — paste a Bearer token in the login screen. <span className="text-amber-400">Always copy/paste — never type the key manually</span> (one wrong character = locked out). Key is in <code className="bg-slate-800 px-1 rounded">.env</code> as <code className="bg-slate-800 px-1 rounded">DASHBOARD_API_KEY</code>.<br/>
                    <strong className="text-slate-300">Admin + Password mode</strong> — username is always <code className="bg-slate-800 px-1 rounded">admin</code>, password set during setup. Find it in <code className="bg-slate-800 px-1 rounded">.env</code> as <code className="bg-slate-800 px-1 rounded">DASHBOARD_PASSWORD</code>.<br/>
                    <strong className="text-slate-300">Localhost bypass</strong> — 127.0.0.1 always bypasses auth (no login needed locally).<br/>
                    <strong className="text-slate-300">Session</strong> — auth is stored in localStorage; closing the tab does not log you out.
                  </p>
                </div>

                <div>
                  <h4 className="text-emerald-400 font-semibold mb-1">On-Chain Wallet</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">MYST balance on Polygon</strong> — fetched live from Polygonscan API. Shows your actual on-chain wallet balance. <strong className="text-slate-300">Beneficiary</strong> = the Polygon wallet address where your settled MYST lands — set during setup or via the node's own UI. <strong className="text-slate-300">Settlement history</strong> = every on-chain settlement with date, amount, and a direct Polygonscan link. <strong className="text-slate-300">Polygonscan API key</strong> — free at etherscan.io → My Account → API Keys. Without it: balance refreshes once per hour. With it: refreshes on demand after each settlement. Add it to <code className="bg-slate-800 px-1 rounded">config/setup.json</code> as <code className="bg-slate-800 px-1 rounded">polygonscan_api_key</code> or re-run the setup wizard. <strong className="text-slate-300">Note:</strong> Polygon and Ethereum are separate chains — the balance shown is MYST on Polygon only.</p>
                </div>

                <div>
                  <h4 className="text-slate-400 font-semibold mb-1">npm &amp; node_modules</h4>
                  <p className="text-slate-400"><strong className="text-slate-300">npm</strong> is a system package. Setup installs Node.js and npm when they are missing (each checked on its own); the toolkit never removes them. <strong className="text-slate-300">node_modules/</strong> is built during setup and not stored in the repository. On a fresh clone, <code className="bg-slate-800 px-1 rounded">setup.sh</code> installs and builds everything automatically. On update via <code className="bg-slate-800 px-1 rounded">update.sh</code>, the frontend is rebuilt from source.</p>
                </div>

                <div>
                  <h4 className="text-slate-400 font-semibold mb-1">Compatibility</h4>
                  <p className="text-slate-400">Python 3.8+. CLI needs: python3, psutil, requests. Web needs: Node.js 18+ + npm (auto-installed). Optional: vnstat, ethtool, ufw, docker. Works on: Debian, Ubuntu, Parrot, Fedora, Arch, Alpine. Environments: bare metal, Docker, LXC, Proxmox.</p>
                </div>

              </div>
            </div>
          )}

          {/* ═══ Security Section ═══ */}
          {showSecurity && (
            <SecurityPage
              backendUrl={getNodeAwareUrl()}
              localUrl={backendUrlRef.current}
              authHeaders={authHeaderRef.current}
              firewallData={metrics.firewall}
            />
          )}

          {/* ═══ Credit Footer ═══ */}
          <div className="mt-12 mb-6 text-center">
            <div className="inline-flex flex-col items-center gap-2 px-8 py-4 rounded-xl bg-slate-900/20 border border-slate-800/50 backdrop-blur">
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <span className="text-slate-600">⟨</span>
                <span>Crafted with</span>
                <span className="text-rose-400 animate-pulse text-sm">♥</span>
                <span>by</span>
                <span className="font-semibold text-emerald-400/80">Ian Johnsons</span>
                <span className="text-slate-600">⟩</span>
              </div>
              <div className="text-xs text-slate-600 tracking-wider">
                Mysterium Node Toolkit v{toolkitVersion} — Free &amp; Open Source (AGPL-3.0)
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ============ FALLBACK: Error State ============
  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-slate-800 text-white flex items-center justify-center p-6">
      <div className="max-w-md text-center">
        <div className="inline-block p-4 rounded-lg bg-amber-500/10 border border-amber-500/30 mb-6">
          <AlertCircle className="w-8 h-8 text-amber-400" />
        </div>
        <h1 className="text-2xl font-bold mb-4">Unexpected State</h1>
        <p className="text-slate-400 mb-6">Something went wrong during initialization.</p>
        <button
          onClick={() => { setSetupMode('loading'); loadConfig(); }}
          className="px-6 py-2 bg-emerald-500 hover:bg-emerald-600 text-white rounded font-semibold transition"
        >
          Retry
        </button>
      </div>
    </div>
  );
};

// ============ COMPONENTS ============

// ---- Service Split Chart (Feature 2) ----
const SERVICE_COLORS = {
  wireguard:     { hex: 'rgb(52,211,153)',  cls: 'text-emerald-400' },
  scraping:      { hex: 'rgb(56,189,248)',  cls: 'text-sky-400' },
  dvpn:          { hex: 'rgb(251,191,36)',  cls: 'text-amber-400' },
  data_transfer: { hex: 'rgb(99,102,241)',  cls: 'text-indigo-400' },
};
const svcColor = (t) => SERVICE_COLORS[t] || { hex: 'rgb(148,163,184)', cls: 'text-slate-400' };

const ServiceSplitChart = ({ backendUrl, authHeaders }) => {
  const [data, setData]   = useState([]);
  const [days, setDays]   = useState(30);
  const [open, setOpen]   = useState(false);
  const [loading, setLoading] = useState(false);

  const DAY_OPTIONS = [7, 30, 90, 365];

  const load = useCallback(() => {
    if (!open) return;
    setLoading(true);
    fetch(`${backendUrl}/analytics/service-split?days=${days === 0 ? 3650 : days}`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => { setData(d.data || []); setLoading(false); })
      .catch(() => setLoading(false));
  }, [open, days, backendUrl, authHeaders]);

  useEffect(() => { load(); }, [load]);

  // Aggregate by date → [{date, perType: {wireguard: N, scraping: N}}]
  const dates = [...new Set(data.map(r => r.date))].sort();
  const types = [...new Set(data.map(r => r.service_type))];
  const byDate = {};
  data.forEach(r => {
    if (!byDate[r.date]) byDate[r.date] = {};
    byDate[r.date][r.service_type] = r.earnings_myst;
  });
  const maxTotal = Math.max(...dates.map(d => types.reduce((s, t) => s + (byDate[d]?.[t] || 0), 0)), 0.0001);

  const W = 600; const H = 80; const barW = Math.max(2, Math.floor(W / Math.max(dates.length, 1)) - 1);

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <button onClick={() => setOpen(o => !o)} className="w-full flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-slate-300 tracking-wide text-left">Service Split Over Time</h3>
          <p className="text-[10px] text-slate-600 mt-0.5 text-left">Daily earnings by service type</p>
        </div>
        <span className="text-xs text-slate-500">{open ? '▲ collapse' : '▼ expand'}</span>
      </button>

      {open && (
        <div className="mt-3">
          <div className="flex gap-1 flex-wrap mb-3">
            {DAY_OPTIONS.map(d => (
              <button key={d} onClick={() => setDays(d)}
                className={`px-2 py-0.5 text-xs rounded border transition ${days === d
                  ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>{d}d</button>
            ))}
            <button onClick={() => setDays(0)}
              className={`px-2 py-0.5 text-xs rounded border transition ${days === 0
                ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>All</button>
            {loading && <span className="text-xs text-slate-600 ml-2">loading…</span>}
          </div>
          <div className="flex gap-3 flex-wrap mb-2">
            {types.map(t => (
              <span key={t} className="text-[10px] flex items-center gap-1" style={{color: svcColor(t).hex}}>
                <span style={{background: svcColor(t).hex}} className="inline-block w-2 h-2 rounded-sm" />
                {fmtType(t)}
              </span>
            ))}
          </div>

          {dates.length === 0 && !loading && (
            <div className="text-xs text-slate-500 py-4 text-center">No data for this period</div>
          )}

          {dates.length > 0 && (
            <svg viewBox={`0 0 ${W} ${H}`} className="w-full" style={{height: '80px'}} preserveAspectRatio="none">
              {dates.map((date, i) => {
                const x = (i / Math.max(dates.length - 1, 1)) * (W - barW);
                let yOff = H;
                return types.map(t => {
                  const val = byDate[date]?.[t] || 0;
                  if (!val) return null;
                  const barH = (val / maxTotal) * H;
                  yOff -= barH;
                  return (
                    <rect key={`${date}-${t}`} x={x} y={yOff} width={barW} height={barH}
                      fill={svcColor(t).hex} opacity="0.8">
                      <title>{date} · {fmtType(t)}: {(val || 0).toFixed(4)} MYST</title>
                    </rect>
                  );
                });
              })}
            </svg>
          )}

          {/* X-axis labels */}
          {dates.length > 0 && (
            <div className="flex justify-between text-[9px] text-slate-600 mt-1">
              <span>{dates[0]}</span>
              {dates.length > 2 && <span>{dates[Math.floor(dates.length / 2)]}</span>}
              <span>{dates[dates.length - 1]}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

// ---- Earnings Efficiency Chart (Feature 5) ----
const EarningsEfficiencyChart = ({ backendUrl, authHeaders }) => {
  const [data, setData]     = useState([]);
  const [byType, setByType] = useState({});
  const [days, setDays]     = useState(30);
  const [open, setOpen]     = useState(false);
  const [loading, setLoading] = useState(false);
  const [nodePrices, setNodePrices] = useState({});
  // Live rates from the node (/v2/prices/current), forwarded by the backend, so the
  // card can show the data rate separately from the hourly rate instead of one
  // figure that silently mixes them.
  const [livePrices, setLivePrices] = useState({});
  const [priceBasis, setPriceBasis] = useState('unavailable');

  const DAY_OPTIONS = [7, 30, 90, 365];

  // Service type display config — matches SERVICE_COLORS. v1.4.63: the names
  // the node's own web UI uses, as everywhere else in the dashboard.
  const SVC_DISPLAY = {
    wireguard:     { label: 'Public',                    hex: 'rgb(52,211,153)'  },
    dvpn:          { label: 'VPN',                       hex: 'rgb(251,191,36)'  },
    scraping:      { label: 'B2B Data Scraping',         hex: 'rgb(56,189,248)'  },
    data_transfer: { label: 'B2B VPN and data transfer', hex: 'rgb(99,102,241)'  },
  };

  const load = useCallback(() => {
    if (!open) return;
    setLoading(true);
    fetch(`${backendUrl}/analytics/earnings-efficiency?days=${days === 0 ? 3650 : days}`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => {
        setData(d.data || []);
        setByType(d.by_type || {});
        setLivePrices(d.prices || {});
        setPriceBasis(d.price_basis || 'unavailable');
        setLoading(false);
      })
      .catch(() => setLoading(false));

    // Fetch configured node prices from /services
    fetch(`${backendUrl}/services`, { headers: authHeaders || {} })
      .then(r => r.ok ? r.json() : [])
      .then(svcs => {
        const prices = {};
        (Array.isArray(svcs) ? svcs : svcs.services || []).forEach(s => {
          const svc = s.type === 'quic_scraping' ? 'scraping' : s.type;
          const pergib = s.proposal?.price?.per_gib_tokens?.ether;
          if (pergib && !prices[svc]) prices[svc] = parseFloat(pergib);
        });
        setNodePrices(prices);
      })
      .catch(e => console.warn('request failed:', e?.message || e));
  }, [open, days, backendUrl, authHeaders]);

  useEffect(() => { load(); }, [load]);

  const W = 600; const H = 80;

  const buildPolyline = (points, allDates) => {
    if (!points || points.length < 2) return '';
    const dateMap = {};
    points.forEach(p => { dateMap[p.date] = p.myst_per_gb; });
    const vals = allDates.map(d => dateMap[d]).filter(v => v != null);
    if (!vals.length) return '';
    const mn = Math.min(...vals) * 0.9;
    const mx = Math.max(...vals) * 1.1 || 1;
    return points.map((p, i) => {
      const x = (allDates.indexOf(p.date) / Math.max(allDates.length - 1, 1)) * W;
      const y = H - ((p.myst_per_gb - mn) / (mx - mn || 1)) * H;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
  };

  const allDates = data.map(d => d.date);
  // Volume-weighted blended rate: total earnings / total data across the whole window.
  // A plain mean of per-day ratios over-weights low-volume high-rate days (e.g. a day with
  // a few MB of Public traffic at ~3 MYST/GB counts as much as a day with 50 GB of B2B at
  // ~0.08 MYST/GB), inflating the figure. Weighting by data reflects the true earned rate.
  const totMyst = data.reduce((a, d) => a + (d.earnings_myst || 0), 0);
  const totGbAvg = data.reduce((a, d) => a + (d.data_mb || 0), 0) / 1024;
  const avg = totGbAvg > 0 ? (totMyst / totGbAvg).toFixed(4) : null;

  // Build per-type polylines with shared y-scale across all types
  const allVals = Object.values(byType).flatMap(pts => pts.map(p => p.myst_per_gb)).filter(Boolean);
  const globalMn = allVals.length ? Math.min(...allVals) * 0.9 : 0;
  const globalMx = allVals.length ? Math.max(...allVals) * 1.1 : 1;

  const buildTypeLine = (pts) => {
    if (!pts || pts.length < 2) return '';
    return pts.map(p => {
      const x = (allDates.indexOf(p.date) / Math.max(allDates.length - 1, 1)) * W;
      const y = H - ((p.myst_per_gb - globalMn) / (globalMx - globalMn || 1)) * H;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
  };

  const hasTypeData = Object.keys(byType).length > 0;

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <button onClick={() => setOpen(o => !o)} className="w-full flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-slate-300 tracking-wide text-left">Earnings Efficiency</h3>
          <p className="text-[10px] text-slate-600 mt-0.5 text-left">MYST earned per GB transferred — split by service type</p>
        </div>
        <span className="text-xs text-slate-500">{open ? '▲ collapse' : '▼ expand'}</span>
      </button>

      {open && (
        <div className="mt-3">
          <div className="flex gap-1 flex-wrap mb-3">
            {DAY_OPTIONS.map(d => (
              <button key={d} onClick={() => setDays(d)}
                className={`px-2 py-0.5 text-xs rounded border transition ${days === d
                  ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>{d}d</button>
            ))}
            <button onClick={() => setDays(0)}
              className={`px-2 py-0.5 text-xs rounded border transition ${days === 0
                ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>All</button>
            {loading && <span className="text-xs text-slate-600 ml-2">loading…</span>}
          </div>

          {/* Per-service-type legend with configured price */}
          {hasTypeData && (
            <div className="flex flex-wrap gap-x-4 gap-y-1 mb-2">
              {Object.entries(byType).map(([svc, pts]) => {
                const cfg = SVC_DISPLAY[svc] || { label: svc, hex: 'rgb(148,163,184)' };
                const svcVals = pts.map(p => p.myst_per_gb).filter(Boolean);
                const svcAvg = svcVals.length ? (svcVals.reduce((a,b)=>a+b,0)/svcVals.length).toFixed(4) : null;
                const cfgPrice = nodePrices[svc];
                // Mysterium pays per GiB and per hour for the same session. The
                // gross figure above divides everything by bytes, which hands the
                // hourly component to the data and overstates a long-running
                // low-traffic service by an order of magnitude. These two are the
                // data share on its own and how much of the earnings came from
                // time instead.
                const dataVals = pts.map(p => p.data_myst_per_gib).filter(v => v != null);
                const dataAvg = dataVals.length ? (dataVals.reduce((a,b)=>a+b,0)/dataVals.length).toFixed(4) : null;
                const timeVals = pts.map(p => p.pct_from_time).filter(v => v != null);
                const timePct = timeVals.length ? Math.round(timeVals.reduce((a,b)=>a+b,0)/timeVals.length) : null;
                const listed = livePrices[svc] || livePrices[svc === 'scraping' ? 'quic_scraping' : ''];
                return (
                  <span key={svc} className="text-[10px] flex items-center gap-1" style={{color: cfg.hex}}>
                    <span style={{background: cfg.hex}} className="inline-block w-2 h-2 rounded-sm flex-shrink-0" />
                    {cfg.label}
                    {dataAvg
                      ? <span className="font-semibold" title="Data earnings per GiB, with the hourly component removed">{dataAvg}/GiB</span>
                      : svcAvg && <span className="font-semibold" title="Gross earnings divided by data — includes the hourly component">{svcAvg}/GB gross</span>}
                    {timePct != null && timePct > 0 && (
                      <span className="opacity-60 ml-0.5" title="Share of earnings paid for uptime rather than data">
                        +{timePct}% time
                      </span>
                    )}
                    {listed && <span className="opacity-50 ml-0.5" title="Current node price per GiB">(list: {listed.per_gib.toFixed(3)})</span>}
                    {!listed && cfgPrice && <span className="opacity-50 ml-0.5" title="Configured node price">(cfg: {cfgPrice.toFixed(3)})</span>}
                  </span>
                );
              })}
            </div>
          )}

          {/* Combined summary */}
          {avg && (
            <div className="flex gap-4 text-xs mb-2">
              <span className="text-slate-600">Combined avg: <span className="text-slate-400 font-semibold">{avg} MYST/GB</span> <span className="opacity-60">gross</span></span>
              {priceBasis === 'current' && (
                <span className="text-slate-700" title="Per-service data rates use today's node pricing applied to past sessions — an approximation, since prices track the exchange rate">
                  per-service rates exclude the hourly component (current pricing)
                </span>
              )}
              {priceBasis !== 'current' && (
                <span className="text-amber-600/70" title="The node did not return /v2/prices/current, so the hourly component cannot be separated">
                  node pricing unavailable — figures include uptime pay
                </span>
              )}
            </div>
          )}

          {data.length === 0 && !loading && (
            <div className="text-xs text-slate-500 py-4 text-center">No data for this period</div>
          )}

          {/* Per-type chart */}
          {allDates.length > 1 && hasTypeData && (
            <>
              <svg viewBox={`0 0 ${W} ${H}`} className="w-full" style={{height: '80px'}} preserveAspectRatio="none">
                {Object.entries(byType).map(([svc, pts]) => {
                  const cfg = SVC_DISPLAY[svc] || { hex: 'rgb(148,163,184)' };
                  const line = buildTypeLine(pts);
                  return line ? (
                    <polyline key={svc} points={line} fill="none"
                      stroke={cfg.hex} strokeWidth="1.5" strokeOpacity="0.85" />
                  ) : null;
                })}
              </svg>
              <div className="flex justify-between text-[9px] text-slate-600 mt-1">
                <span>{allDates[0]}</span>
                {allDates.length > 2 && <span>{allDates[Math.floor(allDates.length / 2)]}</span>}
                <span>{allDates[allDates.length - 1]}</span>
              </div>
            </>
          )}

          {/* Fallback: combined line if no type breakdown */}
          {allDates.length > 1 && !hasTypeData && (
            <>
              <svg viewBox={`0 0 ${W} 60`} className="w-full" style={{height: '60px'}} preserveAspectRatio="none">
                <polyline points={buildPolyline(data.filter(d=>d.myst_per_gb!=null), allDates)}
                  fill="none" stroke="rgb(52,211,153)" strokeWidth="1.5" />
              </svg>
              <div className="flex justify-between text-[9px] text-slate-600 mt-1">
                <span>{allDates[0]}</span>
                <span>{allDates[allDates.length - 1]}</span>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
};

// ---- Analytics Card ----
const EarningsHistoryCard = ({ backendUrl, authHeaders }) => {
  const [data, setData] = useState(null);
  const [view, setView] = useState('daily');
  const [loading, setLoading] = useState(false);
  const [loadErr, setLoadErr] = useState('');


  const loadChart = useCallback(() => {
    if (!backendUrl) return;
    setLoading(true);
    setLoadErr('');
    fetch(`${backendUrl}/earnings/chart`, { headers: authHeaders || {} })
      .then(r => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then(d => { setData(d); setLoading(false); })
      .catch(e => {
        // v1.4.5: never keep showing the previous payload. When this card is
        // viewing a fleet node and the proxy call fails, the old numbers belong
        // to a DIFFERENT machine — leaving them on screen under this node's name
        // is worse than showing nothing. Drop them and say what went wrong.
        setData(null);
        setLoadErr(String(e.message || e));
        setLoading(false);
      });
  }, [backendUrl]);

  useEffect(() => { loadChart(); }, [loadChart]);

  if (loading) return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className="text-xs text-slate-500">Loading earnings history…</div>
    </div>
  );

  if (loadErr) return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-amber-700/50 rounded-lg backdrop-blur">
      <div className="flex items-center justify-between mb-1">
        <h3 className="text-sm font-semibold text-slate-300 tracking-wide">Earnings History</h3>
      </div>
      <div className="text-xs text-amber-400/80 py-3 text-center">
        Could not load earnings for this node ({loadErr}).<br/>
        No figures shown rather than figures from another node.
      </div>
    </div>
  );

  if (!data || !data.daily || data.daily.length === 0) return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className="flex items-center justify-between mb-1">
        <h3 className="text-sm font-semibold text-slate-300 tracking-wide">Earnings History</h3>
        </div>
      <div className="text-xs text-slate-600 py-3 text-center">
        No snapshots yet — the toolkit records one every 10 minutes.<br/>Check back after 24h for the first daily bar.
      </div>
    </div>
  );

  const allDaily = data.daily || [];
  // The node's own date (v1.4.90). The browser's UTC date is still yesterday in the
  // first hours after midnight east of Greenwich.
  const today = data.today || new Date().toISOString().slice(0, 10);
  const totalCalendarDays = data.days || allDaily.length;

  // Auto-aggregation thresholds for the All tab
  // < 60 days  → daily bars (as-is)
  // 60–180 days → weekly bars
  // > 180 days  → monthly bars
  const allAutoGranularity = totalCalendarDays < 60 ? 'day'
                           : totalCalendarDays < 180 ? 'week'
                           : 'month';

  const _round4 = (v) => Math.round(v * 10000) / 10000;
  const _addDay = (map, key, d) => {
    const bar = map[key] || (map[key] = { earned: 0, uncredited: 0 });
    bar.earned += d.earned;
    bar.uncredited += d.uncredited || 0;
  };
  const _asBars = (map) => Object.entries(map).map(([date, b]) => ({
    date, earned: _round4(b.earned), uncredited: _round4(b.uncredited) }));

  const _aggregateWeekly = (days) => {
    const wkMap = {};
    days.forEach(d => {
      const dt = new Date(d.date);
      const jan1 = new Date(dt.getFullYear(), 0, 1);
      const wkNum = Math.ceil(((dt - jan1) / 86400000 + jan1.getDay() + 1) / 7);
      const wk = `${dt.getFullYear()}-W${String(wkNum).padStart(2, '0')}`;
      _addDay(wkMap, wk, d);
    });
    return _asBars(wkMap);
  };

  const _aggregateMonthly = (days) => {
    const mMap = {};
    days.forEach(d => {
      const mo = d.date.slice(0, 7);
      _addDay(mMap, mo, d);
    });
    return _asBars(mMap);
  };

  // Build view-specific chart data
  let chartDays;
  if (view === 'daily') {
    // Last 30 calendar days — based on actual date, not array slice
    const cutoff = new Date(today + 'T12:00:00Z');
    cutoff.setUTCDate(cutoff.getUTCDate() - 29);
    const cutoffStr = cutoff.toISOString().slice(0, 10);
    chartDays = allDaily.filter(d => d.date >= cutoffStr);
  } else if (view === 'weekly') {
    chartDays = _aggregateWeekly(allDaily);
  } else if (view === 'monthly') {
    chartDays = _aggregateMonthly(allDaily);
  } else {
    // All tab — auto granularity based on history length
    if (allAutoGranularity === 'week') {
      chartDays = _aggregateWeekly(allDaily);
    } else if (allAutoGranularity === 'month') {
      chartDays = _aggregateMonthly(allDaily);
    } else {
      chartDays = allDaily;
    }
  }

  // Subtitle: show the actual range visible in the current view
  const visibleOldest = chartDays.length > 0 ? chartDays[0].date : data.oldest;
  const visibleNewest = chartDays.length > 0 ? chartDays[chartDays.length - 1].date : data.newest;
  const allGranularityLabel = allAutoGranularity === 'week' ? 'weekly bars'
                            : allAutoGranularity === 'month' ? 'monthly bars'
                            : 'daily bars';
  // What one bar represents. The All tab aggregates by itself — weekly past 60
  // days, monthly past 180 — while the Peak and Avg labels fell back to "day",
  // so a monthly average was captioned "Avg day". The figure was right; the word
  // under it was not, and the word is the only way to tell 190 MYST a month from
  // 190 MYST a day.
  const barUnit = view === 'weekly'  ? 'week'
                : view === 'monthly' ? 'month'
                : view === 'daily'   ? 'day'
                : allAutoGranularity;   // 'day' | 'week' | 'month'

  const visibleDays = view === 'daily' ? 'last 30 days'
                    : view === 'all'   ? `${data.days} calendar days · ${allGranularityLabel}`
                    : `${data.days} calendar days`;

  // v1.4.90: a bar is what reached the node's total plus, hatched on top, what its
  // sessions recorded on days the total stood still. The sums below keep them apart.
  const maxEarned = Math.max(...chartDays.map(d => d.earned), 0.0001);
  const maxBar = Math.max(...chartDays.map(d => d.earned + (d.uncredited || 0)), 0.0001);
  const totalShown = chartDays.reduce((s, d) => s + d.earned, 0);
  const totalMissed = chartDays.reduce((s, d) => s + (d.uncredited || 0), 0);

  // Fix 5: always use days-with-data as divisor (non-gap days), all views
  const daysWithData = chartDays.filter(d => !d.gap && d.earned > 0).length;

  // Fix 6: tracked label per view
  const allDaysWithData = allDaily.filter(d => !d.gap).length;
  const trackedLabel = view === 'daily'
    ? `${chartDays.filter(d => !d.gap).length} / 30`
    : view === 'all'
    ? `${allDaysWithData} / ${data.days}`
    : null;
  // Fix 4: older data exists beyond daily 30-day window
  const hasOlderData = view === 'daily' && allDaily.length > chartDays.length;

  const tabs = [
    { key: 'daily',   label: 'Daily',   title: 'One bar per day — last 30 days' },
    { key: 'weekly',  label: 'Weekly',  title: 'One bar per week — full history' },
    { key: 'monthly', label: 'Monthly', title: 'One bar per month — full history' },
    { key: 'all',     label: 'All',     title: `Full history — auto scale (${allGranularityLabel})` },
  ];

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      {/* Header */}
      <div className="flex items-start justify-between mb-3 gap-2 flex-wrap">
        <div>
          <h3 className="text-sm font-semibold text-slate-300 tracking-wide">Earnings History</h3>
          <div className="text-[10px] text-slate-600 mt-0.5">
            {visibleOldest} → {visibleNewest} · {visibleDays}
          </div>
        </div>
        <div className="flex gap-1 flex-shrink-0 flex-wrap items-center">
          {tabs.map(tab => (
            <button key={tab.key} onClick={() => setView(tab.key)} title={tab.title}
              className={`px-2 py-1 text-[10px] rounded font-medium transition ${view === tab.key
                ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                : 'bg-slate-800/60 text-slate-500 border border-slate-700 hover:text-slate-300'}`}>
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Bar chart — fixed height, bars flex to fill width */}
      <div className="relative h-28 w-full">
        <div className="flex items-end gap-px h-full w-full">
          {chartDays.map((d, i) => {
            const missedMyst = d.uncredited || 0;
            const hPct = Math.max(missedMyst > 0 && d.earned === 0 ? 0 : 2, (d.earned / maxBar) * 100);
            const isToday = d.date === today;
            const isEmpty = d.earned === 0;
            return (
              <div key={i} className="flex-1 flex flex-col justify-end h-full min-w-[2px] group relative">
                {missedMyst > 0 && (
                  <div
                    className="w-full rounded-t-sm border border-amber-400/70"
                    style={{
                      height: `${Math.max(3, (missedMyst / maxBar) * 100)}%`,
                      backgroundImage: 'repeating-linear-gradient(45deg, rgba(251,191,36,0.55) 0 2px, rgba(251,191,36,0.10) 2px 6px)',
                    }}
                  />
                )}
                <div
                  className={`w-full rounded-t-sm ${isToday ? 'bg-cyan-400' : isEmpty ? 'bg-slate-700/30' : 'bg-emerald-500/70 group-hover:bg-emerald-400'}`}
                  style={{ height: `${hPct}%` }}
                />
                {/* Hover tooltip */}
                <div className="absolute bottom-full mb-1 left-1/2 -translate-x-1/2 hidden group-hover:flex flex-col items-center bg-slate-900 border border-slate-700 rounded px-2 py-1 text-[10px] text-slate-200 whitespace-nowrap z-20 pointer-events-none shadow-lg">
                  <span className="text-slate-400">{d.date}{isToday ? ' (today)' : ''}</span>
                  <span className="text-emerald-300 font-semibold">{(d.earned||0).toFixed(4)} MYST{isToday ? ' so far' : ''}</span>
                  {missedMyst > 0 && (
                    <span className="text-amber-300">+ {missedMyst.toFixed(4)} in sessions, not credited</span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* X-axis */}
      {chartDays.length > 1 && (
        <div className="flex justify-between text-[9px] text-slate-700 mt-1">
          <span>{chartDays[0]?.date}</span>
          {chartDays.length > 6 && <span>{chartDays[Math.floor(chartDays.length / 2)]?.date}</span>}
          <span>{chartDays[chartDays.length - 1]?.date}</span>
        </div>
      )}

      {totalMissed > 0 && (
        <div className="flex items-start gap-2 text-[11px] text-amber-300 mt-2">
          <span className="inline-block w-3 h-3 mt-0.5 shrink-0 rounded-sm border border-amber-400/70"
            style={{ backgroundImage: 'repeating-linear-gradient(45deg, rgba(251,191,36,0.55) 0 2px, rgba(251,191,36,0.10) 2px 6px)' }} />
          <span>{totalMissed.toFixed(4)} MYST in paid sessions while the node's earnings total did not rise. Not included in the totals below.</span>
        </div>
      )}

      {/* Fix 4: note when daily view hides older data */}
      {hasOlderData && (
        <div className="text-[10px] text-slate-600 mt-1">
          Showing last 30 days. Switch to <button onClick={() => setView('all')} className="text-emerald-500 hover:text-emerald-400 underline">All</button> for full history ({data.days} days, {totalShown < allDaily.reduce((s,d) => s+d.earned,0) ? allDaily.reduce((s,d) => s+d.earned,0).toFixed(4) : totalShown.toFixed(4)} MYST).
        </div>
      )}

      {/* Summary */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-3 pt-3 border-t border-slate-700/40 text-xs">
        <div>
          <div className="text-slate-500">Period total</div>
          <div className="text-emerald-300 font-semibold">{totalShown.toFixed(4)} MYST</div>
        </div>
        <div>
          <div className="text-slate-500">Peak {barUnit}</div>
          <div className="text-slate-300 font-medium">{maxEarned.toFixed(4)} MYST</div>
        </div>
        <div>
          <div className="text-slate-500">Avg {barUnit}</div>
          {/* Fix 5: always divide by days with actual data */}
          <div className="text-slate-300 font-medium">{daysWithData > 0 ? (totalShown / daysWithData).toFixed(4) : '—'} MYST</div>
        </div>
        <div>
          <div className="text-slate-500">
            {barUnit === 'week' ? 'Weeks'
           : barUnit === 'month' ? 'Months'
           : <span title="Days in the last 30 days where an earnings snapshot was recorded. Grows by 1 each day the toolkit runs.">Tracked</span>}
          </div>
          {/* Fix 6: show "X days with data / Y calendar days" for daily/all-daily */}
          <div className="text-slate-300 font-medium" title={
            (view === 'daily' || (view === 'all' && allAutoGranularity === 'day'))
              ? `${chartDays.filter(d => !d.gap).length} days with earnings snapshots out of the last 30 days. Increases by 1 each day the toolkit is running.`
              : undefined
          }>
            {trackedLabel !== null && (view === 'daily' || (view === 'all' && allAutoGranularity === 'day'))
              ? trackedLabel
              : chartDays.length}
          </div>
        </div>
      </div>
    </div>
  );
};

const DataTrafficCard = ({ bandwidth, backendUrl, authHeaders }) => {
  const bw  = bandwidth || {};
  const nic = bw.vnstat_nic_name || 'NIC';
  const src = (bw.data_source || 'vnstat').toUpperCase();

  const [view, setView]       = useState('today');
  const [histData, setHistData] = useState(null);
  const [loading, setLoading] = useState(false);


  // Fetch history when view changes to anything other than today
  useEffect(() => {
    if (view === 'today') { setHistData(null); return; }
    if (!backendUrl) return;
    const rangeMap = { '7d': '7d', '30d': '30d', '90d': '90d', '1y': '1y', 'all': 'all' };
    const r = rangeMap[view] || 'all';
    setLoading(true);
    fetch(`${backendUrl}/traffic/history?range=${r}`, { headers: authHeaders || {} })
      .then(res => res.json())
      .then(d => { setHistData(d); setLoading(false); })
      .catch(() => setLoading(false));
  }, [view, backendUrl]);

  const MB  = 1;            // already in MB from backend
  const fmtGB = (mb) => {
    if (!mb || mb === 0) return '0 MB';
    if (mb >= 1024 * 1024) return `${(mb / 1024 / 1024).toFixed(2)} TiB`;
    if (mb >= 1024)        return `${(mb / 1024).toFixed(2)} GiB`;
    if (mb >= 1)           return `${mb.toFixed(1)} MB`;
    return `${(mb * 1024).toFixed(0)} KB`;
  };

  // Current period data from live bandwidth metrics
  const live = {
    today: {
      vpn_rx: bw.vpn_today_in    || 0,
      vpn_tx: bw.vpn_today_out   || 0,
      vpn_tot: bw.vpn_today_total|| 0,
      nic_rx: bw.vnstat_today_rx || 0,
      nic_tx: bw.vnstat_today_tx || 0,
      nic_tot: bw.vnstat_today_total || 0,
    },
    month: {
      vpn_rx: bw.vpn_month_in    || 0,
      vpn_tx: bw.vpn_month_out   || 0,
      vpn_tot: bw.vpn_month_total|| 0,
      nic_rx: bw.vnstat_month_rx || 0,
      nic_tx: bw.vnstat_month_tx || 0,
      nic_tot: bw.vnstat_month_total || 0,
    },
  };

  // For history views, sum from SQLite rows
  const hist = histData ? {
    vpn_rx:  histData.period_vpn_rx  || 0,
    vpn_tx:  histData.period_vpn_tx  || 0,
    vpn_tot: histData.period_vpn_total || 0,
    nic_rx:  histData.period_nic_rx  || 0,
    nic_tx:  histData.period_nic_tx  || 0,
    nic_tot: histData.period_nic_total || 0,
  } : null;

  const alltime = histData?.alltime;

  const d = view === 'today' ? live.today : hist;

  const tabs = [
    { key: 'today', label: 'Today' },
    { key: '7d',    label: '7d' },
    { key: '30d',   label: '30d' },
    { key: '90d',   label: '90d' },
    { key: '1y',    label: '1y' },
    { key: 'all',   label: 'All' },
  ];

  // Today and Month come from live vnstat (bandwidth prop).
  // 3 Months / Year / All Time come from SQLite history endpoint.
  // The history endpoint now supplements the current month with live vnstat data
  // so "3 Months" >= "Month" always holds.

  const StatRow = ({ label, tx, rx, total, color }) => (
    <div className="grid grid-cols-4 gap-1 py-1.5 border-b border-slate-700/30 text-xs last:border-0 items-center">
      <div className="text-slate-400 truncate">{label}</div>
      <div className={`${color || 'text-emerald-300'} font-semibold text-right tabular-nums`}>{fmtGB(tx)}</div>
      <div className="text-slate-400 text-right tabular-nums">{fmtGB(rx)}</div>
      <div className="text-slate-300 font-semibold text-right tabular-nums">{fmtGB(total)}</div>
    </div>
  );

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      {/* Header */}
      <div className="flex items-start justify-between mb-3 gap-2 flex-wrap">
        <div>
          <h3 className="text-sm font-semibold text-slate-300 tracking-wide">Data Traffic</h3>
          <div className="text-[10px] text-slate-600 mt-0.5">{nic} · {src}
            {alltime?.oldest && <span className="ml-1">· history from {alltime.oldest}</span>}
          </div>
        </div>
        <div className="flex gap-1 flex-wrap justify-end items-center">
          {tabs.map(t => (
            <button key={t.key} onClick={() => setView(t.key)}
              className={`px-2 py-1 text-[10px] rounded font-medium transition ${view === t.key
                ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/30'
                : 'bg-slate-800/60 text-slate-500 border border-slate-700 hover:text-slate-300'}`}>
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {/* Column headers */}
      {/* Column headers */}
      <div className="grid grid-cols-4 gap-1 mb-1 text-[10px] text-slate-600 uppercase tracking-wider">
        <div></div>
        <div className="text-right">↑ Out</div>
        <div className="text-right">↓ In</div>
        <div className="text-right">Total</div>
      </div>

      {loading ? (
        <div className="text-xs text-slate-500 py-4 text-center">Loading…</div>
      ) : !d ? (
        <div className="text-xs text-slate-600 py-4 text-center">No data yet for this period</div>
      ) : (
        <>
          <StatRow label="VPN traffic"     tx={d.vpn_tx}  rx={d.vpn_rx}  total={d.vpn_tot}  color="text-emerald-300" />
          <StatRow label={`${nic} total`}   tx={d.nic_tx}  rx={d.nic_rx}  total={d.nic_tot}  color="text-cyan-300" />
          {d.nic_tot > 0 && d.vpn_tot > 0 && (() => {
            // v1.4.6: this row was labelled "Overhead" and showed nic_tot − vpn_tot,
            // which is not tunnel overhead at all — it is everything else the machine
            // does. On a fleet master (SSH, apt, the polls to other nodes, Tailscale)
            // that read 12.93 GiB against 238.9 MB of VPN traffic, which invited the
            // conclusion that the tunnels were wasting fifty times their own volume.
            // Tunnel overhead is roughly the VPN volume itself, because each byte
            // crosses the NIC twice; the rest belongs under its own name.
            // v1.4.16: this row was labelled "Tunnel overhead" and showed the whole
            // VPN volume, on the reasoning that every byte crosses the NIC twice.
            // The arithmetic is right and the word is wrong. The second crossing is
            // the internet side of the same transaction — what the node fetched on
            // the consumer's behalf and forwarded. That is the work being paid for,
            // not waste, and calling 23.55 GiB of it "overhead" suggested the
            // tunnels were burning bandwidth.
            //
            // Real overhead is WireGuard's encapsulation: 60 bytes per packet on
            // the 1420-byte MTU the myst interfaces use, so about 4.2% — one GiB
            // where the old row claimed twenty-three.
            const internetSide = Math.min(d.vpn_tot, d.nic_tot);
            const encapsulation = d.vpn_tot * (WG_HEADER_BYTES / MYST_MTU);
            const other  = Math.max(0, d.nic_tot - d.vpn_tot * 2);
            return (
              <>
                <div className="grid grid-cols-4 gap-1 py-1 text-xs">
                  <div className="text-slate-600">Internet side</div>
                  <div className="col-span-2 text-slate-700 text-[10px] self-center">fetched and forwarded on behalf of consumers — the other half of each transfer</div>
                  <div className="text-slate-500 text-right tabular-nums">≈ {fmtGB(internetSide)}</div>
                </div>
                <div className="grid grid-cols-4 gap-1 py-1 text-xs">
                  <div className="text-slate-600">Encapsulation</div>
                  <div className="col-span-2 text-slate-700 text-[10px] self-center">WireGuard headers — {WG_HEADER_BYTES} bytes per packet at MTU {MYST_MTU}</div>
                  <div className="text-slate-500 text-right tabular-nums">≈ {fmtGB(encapsulation)} ({(WG_HEADER_BYTES / MYST_MTU * 100).toFixed(1)}%)</div>
                </div>
                {other > 0 && (
                  <div className="grid grid-cols-4 gap-1 py-1 text-xs">
                    <div className="text-slate-600">Other traffic</div>
                    <div className="col-span-2 text-slate-700 text-[10px] self-center">everything not carried by the tunnels</div>
                    <div className="text-slate-500 text-right tabular-nums">{fmtGB(other)}</div>
                  </div>
                )}
              </>
            );
          })()}

          {/* All-time summary strip */}
          {alltime && alltime.days > 0 && (
            <div className="mt-3 pt-3 border-t border-slate-700/40 grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
              <div>
                <div className="text-slate-600 text-[10px]">All-time VPN</div>
                <div className="text-emerald-300 font-semibold">{fmtGB(alltime.vpn_rx_mb + alltime.vpn_tx_mb)}</div>
              </div>
              <div>
                <div className="text-slate-600 text-[10px]">All-time NIC</div>
                <div className="text-cyan-300 font-semibold">{fmtGB(alltime.nic_rx_mb + alltime.nic_tx_mb)}</div>
              </div>
              <div>
                <div className="text-slate-600 text-[10px]" title="Number of daily rows recorded in the database — not calendar days">
                  Recorded days
                </div>
                <div className="text-slate-300 font-medium">{alltime.days}</div>
              </div>
              <div>
                <div className="text-slate-600 text-[10px]">Since</div>
                <div className="text-slate-400 font-medium">{alltime.oldest || '—'}</div>
              </div>
            </div>
          )}
          {/* Fix 8: note when all history fits within the selected window */}
          {histData && alltime && (view === '3month' || view === 'year') && (() => {
            const oldestDate = alltime.oldest ? new Date(alltime.oldest) : null;
            if (!oldestDate) return null;
            const windowDays = view === '3month' ? 92 : 366;
            const windowStart = new Date();
            windowStart.setDate(windowStart.getDate() - windowDays);
            if (oldestDate >= windowStart) {
              return (
                <div className="mt-2 text-[10px] text-slate-600 italic">
                  All recorded history fits within this window — totals match All Time.
                </div>
              );
            }
            return null;
          })()}
        </>
      )}

      {/* Per-tunnel breakdown — today only */}
      {view === 'today' && bw.vpn_interfaces && Object.keys(bw.vpn_interfaces).length > 0 && (
        <div className="mt-3 pt-3 border-t border-slate-700/40">
          {/* These totals are psutil counters, read from the interface itself and
              running since that interface came up. Everything above them is
              vnstat over the selected window. Under a "Today" heading they
              therefore do not add up to the VPN row — one node showed 7.72 GiB
              above and 3.68 GiB here — and the card said nothing about why.
              Naming the period is enough; converting them to today's slice is
              not possible, because a tunnel that appeared an hour ago has no
              earlier history to subtract. */}
          <div className="text-[10px] text-slate-600 uppercase tracking-wider mb-1">
            Per tunnel <span className="text-slate-700 normal-case tracking-normal">
              · since each tunnel came up, not today — these do not sum to the row above
            </span>
          </div>
          <div className="space-y-1">
            {Object.entries(bw.vpn_interfaces).map(([name, iface]) => {
              const rx = iface.rx_mb || 0;
              const tx = iface.tx_mb || 0;
              return (
                <div key={name} className="flex items-center gap-2 text-xs">
                  <span className="text-slate-500 w-10 font-mono text-[10px]">{name}</span>
                  <span className="text-slate-400 text-[10px]">↑{fmtGB(tx)}</span>
                  <span className="text-slate-600 text-[10px]">↓{fmtGB(rx)}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};


const AnalyticsCard = ({ sessions, backendUrl, authHeaders }) => {
  const sb = sessions?.service_breakdown || [];
  const cb = sessions?.country_breakdown || [];
  const lt = sessions?.lifetime_totals || { sessions: 0, earnings_myst: 0, data_gb: 0 };
  const hasData = sb.length > 0 || cb.length > 0;

  const [dbStats, setDbStats] = useState(null);
  const [showAllCountries, setShowAllCountries] = useState(false);
  useEffect(() => {
    if (!backendUrl) return;
    fetch(`${backendUrl}/sessions/db/stats`, { headers: authHeaders || {} })
      .then(r => r.json()).then(setDbStats).catch(e => console.warn('/sessions/db/stats failed:', e?.message || e));
  }, [backendUrl]);

  const BarRow = ({ label, pct, value, hex }) => (
    <div className="flex items-center gap-2 py-0.5">
      <span className="text-xs w-32 flex-shrink-0 truncate" style={{color: hex || 'rgb(148,163,184)'}} title={label}>{label}</span>
      <div className="flex-1 h-1.5 bg-slate-700/60 rounded-full overflow-hidden">
        <div className="h-full rounded-full transition-all" style={{ width: `${Math.min(100, pct || 0)}%`, background: hex || 'rgb(148,163,184)' }} />
      </div>
      <span className="text-xs text-slate-300 w-10 text-right font-medium">{(pct || 0).toFixed(1)}%</span>
      <span className="text-xs text-slate-500 w-28 text-right">{value}</span>
    </div>
  );

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className="flex items-center gap-2 mb-4">
        <h3 className="text-sm font-semibold text-slate-300 tracking-wide">Node Analytics</h3>
        <span className="text-xs text-slate-600">— node statistics</span>
      </div>



      {hasData ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {/* Service breakdown */}
          {sb.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Service Type — % of Earnings</div>
              {sb.map((s, i) => (
                <BarRow
                  key={i}
                  label={fmtType(s.service_type)}
                  pct={s.pct_earnings}
                  value={`${s.sessions} · ${(s.earnings_myst || 0).toFixed(4)} MYST`}
                  hex={svcColor(s.service_type).hex}
                />
              ))}
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-0.5 text-[10px] text-slate-600">
                {sb.map((s, i) => (
                  <span key={i}>
                    <span className="text-slate-500">{fmtType(s.service_type)}</span>
                    <span className="text-slate-700"> — </span>
                    <span>{(s.pct_data||0).toFixed(1)}% data</span>
                    <span className="text-slate-700"> · </span>
                    <span>{(s.pct_sessions||0).toFixed(1)}% sessions</span>
                  </span>
                ))}
              </div>
              {sessions?.monitoring_sessions > 0 && (
                <div className="mt-1 text-[10px] text-slate-700">
                  + {sessions.monitoring_sessions} monitoring probe sessions excluded (infrastructure only)
                </div>
              )}
            </div>
          )}

          {/* Country breakdown */}
          {cb.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">
                Consumer Origin — % of Sessions
                <span className="font-normal text-slate-700 ml-1">({cb.length} {cb.length === 1 ? 'country' : 'countries'})</span>
              </div>
              <div className={`${showAllCountries ? '' : 'max-h-64'} overflow-y-auto pr-1 space-y-0`}>
                {(showAllCountries ? cb : cb.slice(0, 20)).map((c, i) => (
                  <BarRow
                    key={i}
                    label={c.country === '—' ? 'Unknown' : c.country}
                    pct={c.pct_sessions}
                    value={`${c.sessions} · ${(c.earnings_myst || 0).toFixed(4)} MYST`}
                    color={i === 0 ? 'bg-amber-500' : i < 3 ? 'bg-amber-400/70' : 'bg-slate-600'}
                  />
                ))}
              </div>
              {cb.length > 20 && (
                <button
                  onClick={() => setShowAllCountries(v => !v)}
                  className="mt-1 text-[10px] text-slate-500 hover:text-slate-300 transition"
                >
                  {showAllCountries ? '▲ show less' : `+${cb.length - 20} more countries — click to expand`}
                </button>
              )}
            </div>
          )}
        </div>
      ) : (
        <>
          <div className="text-xs text-slate-600 text-center py-2">Analytics populate as session history loads — check back shortly</div>
          <div className="mt-1 text-[10px] text-slate-700 text-center">Data from node memory — reflects all sessions since node was installed</div>
        </>
      )}
    </div>
  );
};

// ---- Node Quality Card ----

// ============ QUALITY HISTORY SPARKLINE ============
const QualityHistorySparkline = ({ backendUrl, authHeaders }) => {
  const [history, setHistory]       = useState([]);
  const [loading, setLoading]       = useState(false);
  const [open, setOpen]             = useState(false);
  const [days, setDays]             = useState(30);
  const [retentionDays, setRetentionDays] = useState(null);

  // Fetch retention config once when component first opens
  useEffect(() => {
    if (!open || retentionDays !== null || !backendUrl) return;
    fetch(`${backendUrl}/data/retention`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => setRetentionDays(d?.retention?.quality || 90))
      .catch(() => setRetentionDays(90));
  }, [open, backendUrl, authHeaders, retentionDays]);

  // Build dynamic day buttons: fixed milestones up to retention max + All
  const DAY_MILESTONES = [7, 30, 90, 365];
  const maxDays = retentionDays || 90;
  const dayOptions = DAY_MILESTONES.filter(d => d <= maxDays);

  const load = useCallback(() => {
    if (!open) return;
    setLoading(true);
    const fetchDays = days === 0 ? 3650 : days;
    fetch(`${backendUrl}/data/quality/history?days=${fetchDays}`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => { setHistory(d.history || []); setLoading(false); })
      .catch(() => setLoading(false));
  }, [open, days, authHeaders, backendUrl]);

  useEffect(() => { load(); }, [load]);

  const Sparkline = ({ data, key1, key2, label1, label2, color1, color2, unit }) => {
    if (!data || data.length < 2) return null;
    const v1 = data.map(d => d[key1]).filter(v => v != null);
    const v2 = key2 ? data.map(d => d[key2]).filter(v => v != null) : [];
    const allV = [...v1, ...v2];
    if (!allV.length) return null;
    const mn = Math.min(...allV) * 0.9;
    const mx = Math.max(...allV) * 1.1 || 1;
    const range = mx - mn || 1;
    const W = 300; const H = 48;
    const px = (i) => (i / (data.length - 1)) * W;
    const py = (v) => H - ((v - mn) / range) * H;
    const pts1 = data.map((d, i) => d[key1] != null ? `${px(i).toFixed(1)},${py(d[key1]).toFixed(1)}` : null)
                      .filter(Boolean).join(' ');
    const pts2 = key2 ? data.map((d, i) => d[key2] != null ? `${px(i).toFixed(1)},${py(d[key2]).toFixed(1)}` : null)
                              .filter(Boolean).join(' ') : '';
    const last1 = v1[v1.length - 1];
    const last2 = v2.length ? v2[v2.length - 1] : null;
    return (
      <div className="mb-3">
        <div className="flex items-center justify-between mb-1">
          <div className="flex items-center gap-3 text-xs">
            <span className={`${color1} font-medium`}>{label1}: {last1 != null ? `${typeof last1 === 'number' ? last1.toFixed(1) : last1}${unit}` : '—'}</span>
            {last2 != null && <span className={`${color2} font-medium`}>{label2}: {last2.toFixed(1)}{unit}</span>}
          </div>
        </div>
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-12" preserveAspectRatio="none">
          {pts1 && <polyline points={pts1} fill="none" stroke="currentColor" strokeWidth="1.5"
            className={color1.replace('text-', 'text-')} style={{color: color1.includes('emerald') ? 'rgb(52,211,153)' : color1.includes('amber') ? 'rgb(251,191,36)' : color1.includes('sky') ? 'rgb(56,189,248)' : 'rgb(167,139,250)'}} />}
          {pts2 && <polyline points={pts2} fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="3,2"
            style={{color: color2?.includes('amber') ? 'rgb(251,191,36)' : 'rgb(167,139,250)'}} />}
        </svg>
      </div>
    );
  };

  return (
    <div className="mt-3 pt-3 border-t border-slate-700/50">
      <button onClick={() => setOpen(o => !o)}
        className="flex items-center gap-2 text-xs text-slate-400 hover:text-slate-200 transition-colors w-full">
        <svg className="w-3 h-3 text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 12l3-3 3 3 4-4" />
        </svg>
        <span className="font-medium text-slate-300">Quality History</span>
        {history.length > 0 && <span className="text-slate-600">{history.length} snapshots</span>}
        <span className="ml-auto">{open ? '▲' : '▼'}</span>
      </button>

      {open && (
        <div className="mt-3">
          <div className="flex gap-1 flex-wrap mb-3">
            {dayOptions.map(d => (
              <button key={d} onClick={() => setDays(d)}
                className={`px-2 py-0.5 text-xs rounded border transition ${days === d
                  ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>
                {d}d
              </button>
            ))}
            <button onClick={() => setDays(0)}
              className={`px-2 py-0.5 text-xs rounded border transition ${days === 0
                ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>
              All
            </button>
            {loading && <span className="text-xs text-slate-600 ml-2">loading…</span>}
          </div>

          {history.length === 0 && !loading && (
            <div className="text-xs text-slate-600 py-4 text-center">
              No quality history yet — snapshots recorded every 10 minutes.
            </div>
          )}

          {history.length > 0 && (
            <>
              <Sparkline data={history} key1="quality_score" label1="Quality" color1="text-emerald-400" unit="" />
              <Sparkline data={history} key1="latency_ms" key2={null} label1="Latency" color1="text-amber-400" unit="ms" />
              <Sparkline data={history} key1="bandwidth_mbps" label1="Bandwidth" color1="text-sky-400" unit=" Mbps" />
            </>
          )}
        </div>
      )}
    </div>
  );
};

// ============ SYSTEM METRICS HISTORY CARD ============
const SystemMetricsHistoryCard = ({ backendUrl, authHeaders }) => {
  const [history, setHistory]             = useState([]);
  const [loading, setLoading]             = useState(false);
  const [open, setOpen]                   = useState(false);
  const [days, setDays]                   = useState(7);
  const [retentionDays, setRetentionDays] = useState(null);

  // Fetch retention config once when component first opens
  useEffect(() => {
    if (!open || retentionDays !== null || !backendUrl) return;
    fetch(`${backendUrl}/data/retention`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => setRetentionDays(d?.retention?.system || 30))
      .catch(() => setRetentionDays(30));
  }, [open, backendUrl, authHeaders, retentionDays]);

  // Build dynamic day buttons: fixed milestones up to retention max + All
  const DAY_MILESTONES = [7, 30, 90, 365];
  const maxDays = retentionDays || 30;
  const dayOptions = DAY_MILESTONES.filter(d => d <= maxDays);

  const load = useCallback(() => {
    if (!open) return;
    setLoading(true);
    const fetchDays = days === 0 ? 3650 : days;
    fetch(`${backendUrl}/data/system/history?days=${fetchDays}`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => { setHistory(d.history || []); setLoading(false); })
      .catch(() => setLoading(false));
  }, [open, days, authHeaders, backendUrl]);

  useEffect(() => { load(); }, [load]);

  const Spark = ({ data, yKey, label, colorClass, hexColor, unit = '%' }) => {
    const vals = data.map(d => d[yKey]).filter(v => v != null);
    if (!vals.length) return null;
    const mn = 0; const mx = Math.max(...vals, 1) * 1.1;
    const W = 300; const H = 40;

    // v1.4.6: this used to place points by array index and join them into a single
    // polyline, dropping nulls with .filter(Boolean). Two consequences, both of them
    // a chart stating something untrue: a period when the toolkit was not running
    // produced no rows at all, so the line ran straight across the gap as though the
    // machine had been measured throughout; and because x came from the index rather
    // than the timestamp, an hour and a week occupied the same horizontal distance.
    // Position by time, and break the line wherever the interval jumps.
    const times = data.map(d => {
      const t = Date.parse(d.time || d.timestamp || '');
      return Number.isNaN(t) ? null : t;
    });
    const known = times.filter(t => t != null);
    const t0 = known.length ? known[0] : 0;
    const t1 = known.length ? known[known.length - 1] : 1;
    const span = Math.max(t1 - t0, 1);

    // Median interval is the yardstick: a gap of more than three times the normal
    // sampling distance is missing data, not a slow sample. The median is capped
    // because a series that is mostly gaps would otherwise raise its own threshold
    // until nothing counts as a gap any more — the writer samples every few minutes,
    // so anything beyond an hour is missing data regardless of what the median says.
    const deltas = [];
    for (let i = 1; i < known.length; i++) deltas.push(known[i] - known[i - 1]);
    const sorted = [...deltas].sort((a, b) => a - b);
    const median = sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0;
    const gapLimit = median > 0 ? Math.min(median * 3, 3600000) : Infinity;

    const segments = [];
    let current = [];
    data.forEach((d, i) => {
      const t = times[i];
      const v = d[yKey];
      const broken = v == null || t == null ||
        (current.length && t - current[current.length - 1].t > gapLimit);
      if (broken) {
        if (current.length) segments.push(current);
        current = [];
        if (v == null || t == null) return;
      }
      const x = known.length > 1 ? ((t - t0) / span) * W : (i / Math.max(data.length - 1, 1)) * W;
      const y = H - ((v - mn) / (mx - mn || 1)) * H;
      current.push({ t, x, y });
    });
    if (current.length) segments.push(current);

    const polylines = segments
      .filter(seg => seg.length > 1)
      .map(seg => seg.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' '));
    // A lone reading between two gaps would otherwise be invisible: no segment of
    // one point can be drawn as a line.
    const dots = segments.filter(seg => seg.length === 1).map(seg => seg[0]);

    const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
    const last = vals[vals.length - 1];
    const peak = Math.max(...vals);
    const gapCount = Math.max(segments.length - 1, 0);
    return (
      <div className="flex items-center gap-3">
        <div className={`text-xs w-28 flex-shrink-0 ${colorClass}`}>
          <span className="font-semibold">{label}</span>
          <div className="text-[10px] text-slate-500 font-mono leading-tight">
            avg <span className={colorClass}>{avg.toFixed(1)}{unit}</span>
            <span className="text-slate-700 mx-1">·</span>
            peak {peak.toFixed(1)}{unit}
            {gapCount > 0 && (
              <span className="text-slate-600" title="Periods with no measurements — the line is broken rather than drawn through them">
                <span className="text-slate-700 mx-1">·</span>{gapCount} gap{gapCount > 1 ? 's' : ''}
              </span>
            )}
          </div>
        </div>
        <svg viewBox={`0 0 ${W} ${H}`} className="flex-1 h-8" preserveAspectRatio="none">
          {polylines.map((pts, i) => (
            <polyline key={i} points={pts} fill="none" strokeWidth="1.5" style={{ stroke: hexColor }} />
          ))}
          {dots.map((p, i) => (
            <circle key={`d${i}`} cx={p.x} cy={p.y} r="1.5" style={{ fill: hexColor }} />
          ))}
        </svg>
        <span className="text-[10px] text-slate-600 w-12 text-right font-mono">{last.toFixed(1)}{unit}</span>
      </div>
    );
  };

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <button onClick={() => setOpen(o => !o)}
        className="w-full flex items-center justify-between">
        <h3 className="text-xs font-semibold text-slate-300 tracking-wide flex items-center gap-2">
          <svg className="w-4 h-4 text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
          </svg>
          System Metrics History
          {history.length > 0 && <span className="text-xs font-normal text-slate-500">{history.length} snapshots · 5 min interval</span>}
        </h3>
        <span className="text-xs text-slate-500">{open ? '▲ collapse' : '▼ expand'}</span>
      </button>

      {open && (
        <div className="mt-3">
          <div className="flex gap-1 flex-wrap mb-3">
            {dayOptions.map(d => (
              <button key={d} onClick={() => setDays(d)}
                className={`px-2 py-0.5 text-xs rounded border transition ${days === d
                  ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>
                {d}d
              </button>
            ))}
            <button onClick={() => setDays(0)}
              className={`px-2 py-0.5 text-xs rounded border transition ${days === 0
                ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                : 'border-slate-700 text-slate-500 hover:text-slate-300'}`}>
              All
            </button>
            {loading && <span className="text-xs text-slate-600 ml-2">loading…</span>}
          </div>

          {history.length === 0 && !loading && (
            <div className="text-xs text-slate-500 py-4 text-center">
              No snapshots yet — recording every 5 minutes. Check back shortly.
            </div>
          )}

          {history.length > 0 && (
            <div className="space-y-2">
              <Spark data={history} yKey="cpu_pct"  label="CPU"  colorClass="text-emerald-400" hexColor="rgb(52,211,153)" />
              <Spark data={history} yKey="ram_pct"  label="RAM"  colorClass="text-sky-400"     hexColor="rgb(56,189,248)" />
              <Spark data={history} yKey="disk_pct" label="Disk" colorClass="text-amber-400"   hexColor="rgb(251,191,36)" />
              {history.some(d => d.cpu_temp != null) && (
                <Spark data={history} yKey="cpu_temp"     label="CPU Temp" colorClass="text-rose-400"    hexColor="rgb(251,113,133)" unit="°C" />
              )}
              {history.some(d => d.ambient_temp != null) && (
                <Spark data={history} yKey="ambient_temp" label="Ambient"  colorClass="text-amber-400"   hexColor="rgb(251,191,36)"  unit="°C" />
              )}
              {history.some(d => d.ram_temp != null) && (
                <Spark data={history} yKey="ram_temp"     label="RAM Temp" colorClass="text-rose-400"    hexColor="rgb(251,113,133)" unit="°C" />
              )}
              {history.some(d => d.tunnel_count != null) && (
                <Spark data={history} yKey="tunnel_count"    label="Tunnels"   colorClass="text-violet-400" hexColor="rgb(167,139,250)" unit="" />
              )}
              {history.some(d => d.node_speed_mbps != null) && (
                <Spark data={history} yKey="node_speed_mbps" label="VPN Speed" colorClass="text-cyan-400"   hexColor="rgb(34,211,238)"  unit=" MB/s" />
              )}
              {history.some(d => d.sys_speed_mbps != null) && (
                <Spark data={history} yKey="sys_speed_mbps"  label="NIC Speed" colorClass="text-sky-400"    hexColor="rgb(56,189,248)"  unit=" MB/s" />
              )}
              {history.some(d => d.latency_ms != null) && (
                <Spark data={history} yKey="latency_ms"      label="Latency"   colorClass="text-emerald-400" hexColor="rgb(52,211,153)" unit="ms" />
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

const NodeQualityCard = ({ nodeQuality: q, nodeStatus, backendUrl, authHeaders, nodeUrl }) => {
  const nq = q || {};
  const available = nq.available;
  const score = nq.quality_score;
  const latency = nq.latency_ms;
  const bw = nq.bandwidth_mbps;
  const monFail = nq.monitoring_failed;
  const upNet = nq.uptime_24h_net;
  const up24 = nq.uptime_24h_local;
  const up30 = nq.uptime_30d_local;
  const since = nq.tracking_since;
  const trackingDays = nq.tracking_days ?? 0;
  const services = nq.services || [];
  const error = nq.error;

  const plNet = nq.packet_loss_net;  // Discovery monitoring agent packet loss (%)

  const [testResult, setTestResult] = useState(null);
  const [testing, setTesting] = useState(false);

  const handleTest = async () => {
    if (!backendUrl) return;
    setTesting(true);
    setTestResult(null);
    try {
      const resp = await fetch(`${backendUrl}/node/test`, {
        method: 'POST',
        headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
        body: JSON.stringify(nodeUrl ? { toolkit_url: nodeUrl } : {}),
      });
      const data = await resp.json();
      setTestResult(data);
    } catch (e) {
      setTestResult({ visible: false, error: e.message });
    }
    setTesting(false);
  };

  // Quality score colour — Mysterium's thresholds, see QUALITY_ALL / QUALITY_B2B
  const scoreColor = qualityClass(score);

  // Score bars (0=none, 1=1bar, 2=2bars, 3=3bars — NodeUI thresholds)
  const scoreBars = score == null ? 0 : score > 2 ? 3 : score > 1 ? 2 : score > 0 ? 1 : 0;
  const Bar = ({ active }) => (
    <div className={`w-3 h-4 rounded-sm ${active ? (scoreBars === 3 ? 'bg-green-400' : scoreBars === 2 ? 'bg-amber-400' : 'bg-red-400') : 'bg-slate-700'}`} />
  );

  // Two sources feed this card: monitoring_failed arrives with the metrics poll,
  // the Discovery Check button fetches separately. When the poll has no current
  // data — `available` is false, which is also what prints "Quality data not yet
  // available" below — a green badge is the last successful answer, not this
  // one. Shown beside a proxy error and an empty card it reads as three parts
  // disagreeing, and an operator stops believing any of them.
  const monitoringBadge = (monFail === null || !available) ? (
    monFail === null ? null
      : <span className="text-xs px-2 py-0.5 rounded font-semibold bg-slate-700/40 text-slate-400 border border-slate-600/40"
              title="No current quality data — this is the last known state, not a live check">
          Monitoring — stale
        </span>
  ) : monFail
      ? <span className="text-xs px-2 py-0.5 rounded font-semibold bg-red-500/20 text-red-300 border border-red-500/30">Monitoring Failed</span>
      : <span className="text-xs px-2 py-0.5 rounded font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">Monitoring OK</span>;

  const UptimeBar = ({ pct, label }) => {
    if (pct == null) return null;
    // Grey when 0% — no data yet (new node). Color only when tracking has started.
    const color = pct === 0 ? 'bg-slate-600' : pct >= 90 ? 'bg-green-500' : pct >= 70 ? 'bg-amber-500' : 'bg-red-500';
    const textColor = pct === 0 ? 'text-slate-500' : pct >= 90 ? 'text-green-400' : pct >= 70 ? 'text-amber-400' : 'text-red-400';
    return (
      <div className="flex items-center gap-2 mt-1">
        <span className="text-xs text-slate-400 w-16 flex-shrink-0">{label}</span>
        <div className="flex-1 h-1.5 bg-slate-700 rounded-full overflow-hidden">
          <div className={`h-full ${color} rounded-full`} style={{ width: `${Math.min(100, pct)}%` }} />
        </div>
        <span className={`text-xs font-medium w-10 text-right ${textColor}`}>{pct.toFixed(1)}%</span>
      </div>
    );
  };

  // Always label this metric "30d local" — it IS the 30d local metric.
  // How much data we actually have is shown in the footer "(Xd of 30)".
  const localLabel30d = '30d local';

  const isDiscoveryOffline = !available && (
    (error && (error.toLowerCase().includes('not found') || error.toLowerCase().includes('not registered') || error.toLowerCase().includes('no proposals')))
    || (monFail === true && score == null && upNet == null)
  );

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-slate-300 tracking-wide flex items-center gap-2">
          <svg className="w-4 h-4 text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
          </svg>
          Node Quality
          <span className="text-xs font-normal text-slate-500">— Mysterium Discovery Network</span>
        </h3>
        <div className="flex items-center gap-2">
          {monitoringBadge}
          <button
            onClick={handleTest}
            disabled={testing}
            className="px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-normal bg-cyan-500/20 text-cyan-300 border border-cyan-500/30 rounded hover:bg-cyan-500/30 transition disabled:opacity-50"
            title="Live probe via Mysterium Discovery network — bypasses 10-minute cache"
          >
            {testing ? '⟳ Checking…' : '⚡ Discovery Check'}
          </button>
        </div>
      </div>

      {isDiscoveryOffline && (
        <div className="mb-3 px-3 py-2.5 rounded text-xs border bg-amber-500/10 border-amber-500/30 text-amber-300 flex items-start gap-2">
          <span className="text-amber-400 mt-0.5">⚠</span>
          {/* v1.4.86: a fresh node is missing from discovery because its identity is
              not registered yet — "start VPN" sent its operator the wrong way. */}
          {nodeStatus?.registration_status && nodeStatus.registration_status !== 'Registered' ? (
            <span>
              <strong>Identity not registered yet</strong> ({nodeStatus.registration_status}) — the node joins the
              Mysterium network once its identity is registered. Finish the onboarding in NodeUI (port 4449 on the
              node's machine); registration can take a few minutes after that.
            </span>
          ) : (
            <span>
              <strong>Discovery monitoring unavailable</strong> — the node is not listed in the Mysterium discovery network.
              This typically happens when the <strong>VPN (dvpn)</strong> service is stopped. Start VPN to restore quality tracking and discovery visibility.
            </span>
          )}
        </div>
      )}

      {/* Discovery Check result popup */}
      {testResult && (
        <div className={`mb-3 px-3 py-2 rounded text-xs border ${testResult.visible ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300' : 'bg-red-500/10 border-red-500/30 text-red-300'}`}>
          {testResult.visible ? (
            <div>
              <div className="flex items-center gap-2 flex-wrap mb-1">
                <span className="text-emerald-400 font-semibold">✓ Visible on Discovery</span>
                {testResult.monitoring_ok != null && (
                  <span className={`px-1.5 py-0.5 rounded ${testResult.monitoring_ok ? 'bg-emerald-500/20 text-emerald-300' : 'bg-red-500/20 text-red-300'}`}>
                    Monitoring {testResult.monitoring_ok ? 'OK' : 'FAILED'}
                  </span>
                )}
                <span className="text-slate-500 ml-auto">{testResult.timestamp}</span>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-2">
                {testResult.quality_score != null && (
                  <div className="bg-slate-800/50 rounded p-1.5">
                    <div className="text-slate-400 text-xs">Score</div>
                    <div className={`font-semibold ${qualityClass(testResult.quality_score)}`} title={QUALITY_HELP}>
                      {testResult.quality_score.toFixed(2)} / 3.00
                    </div>
                   </div>

                )}
                {testResult.uptime_24h_net != null && (
                  <div className="bg-slate-800/50 rounded p-1.5">
                    <div className="text-slate-400 text-xs">24h Uptime</div>
                    <div className="text-slate-200 font-semibold">{testResult.uptime_24h_net.toFixed(1)}%</div>
                  </div>
                )}
                {testResult.latency_ms != null && (
                  <div className="bg-slate-800/50 rounded p-1.5">
                    <div className="text-slate-400 text-xs">Latency</div>
                    <div className="text-slate-200 font-semibold">{testResult.latency_ms} ms</div>
                  </div>
                )}
                {testResult.bandwidth_mbps != null && (
                  <div className="bg-slate-800/50 rounded p-1.5">
                    <div className="text-slate-400 text-xs">Bandwidth</div>
                    <div className="text-slate-200 font-semibold">{testResult.bandwidth_mbps.toFixed(1)} Mbit/s</div>
                  </div>
                )}
              </div>
              {testResult.services && testResult.services.length > 0 && (
                <div className="mt-2">
                  <div className="text-slate-400 mb-1">Services</div>
                  <div className="flex flex-wrap gap-1">
                    {testResult.services.map((s, i) => (
                      <span key={i} className={`px-1.5 py-0.5 rounded text-xs ${s.monitoring_failed ? 'bg-red-500/20 text-red-300' : 'bg-slate-700 text-slate-300'}`}>
                        {fmtType(s.service_type)} {s.quality_score != null ? `· ${s.quality_score.toFixed(2)}` : ''} {s.monitoring_failed ? '⚠' : ''}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <span>
              {testResult.node_online && <span className="text-emerald-400 mr-1">✓ Node online locally · </span>}
              ✗ {testResult.error || 'Node not found in Discovery network'}
            </span>
          )}
        </div>
      )}

      {!available && (
        <div className="text-xs text-slate-500 italic">{error || 'Quality data not yet available — fetched every 10 minutes'}</div>
      )}

      {available && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">

          {/* Quality Score */}
          <div>
            <div className="text-xs text-slate-500 mb-1">Quality Score</div>
            <div className={`text-2xl font-bold ${scoreColor}`}>{score != null ? score.toFixed(2) : '—'}</div>
            <div className="text-xs text-slate-500">/ 3.00</div>
            <div className="flex gap-1 mt-1.5">
              <Bar active={scoreBars >= 1} />
              <Bar active={scoreBars >= 2} />
              <Bar active={scoreBars >= 3} />
            </div>
          </div>

          {/* Latency */}
          <div>
            <div className="text-xs text-slate-500 mb-1">Network Latency</div>
            <div className={`text-2xl font-bold ${latency == null ? 'text-slate-500' : latency < 100 ? 'text-green-400' : latency < 300 ? 'text-amber-400' : 'text-red-400'}`}>
              {latency != null && latency > 0 ? `${Math.round(latency)}` : '—'}
            </div>
            <div className="text-xs text-slate-500">ms{latency === 0 ? ' (no data yet)' : ''}</div>
          </div>

          {/* Bandwidth */}
          <div>
            <div className="text-xs text-slate-500 mb-1">Monitored Link Speed</div>
            <div className={`text-2xl font-bold ${bw == null ? 'text-slate-500' : bw >= 10 ? 'text-green-400' : bw >= 2 ? 'text-amber-400' : 'text-red-400'}`}>
              {bw != null ? bw.toFixed(1) : '—'}
            </div>
            <div className="text-xs text-slate-500">Mbit/s</div>
            <div className="text-[10px] text-slate-600 mt-0.5 leading-tight">speed test by<br/>Discovery API</div>
          </div>

          {/* Online Time + Packet Loss — combined in one column */}
          <div>
            <div className="text-xs text-slate-500 mb-2">Online Time</div>
            {upNet != null && <UptimeBar pct={upNet} label="24h net" />}
            {up24 != null && <UptimeBar pct={up24} label="24h local" />}
            {up30 != null && <UptimeBar pct={up30} label={localLabel30d} />}
            {/* v1.4.89: MystNodes rewards give uptime points from 14 hours a day (help.mystnodes.com, rewards system). */}
            {(upNet ?? up24) != null && (() => {
              const hrs = (upNet ?? up24) * 24 / 100;
              const ok = hrs >= 14;
              return (
                <div className={`text-[10px] mt-1 ${ok ? 'text-slate-500' : 'text-amber-400/80'}`}
                     title="MystNodes rewards: a node earns uptime points when it is online at least 14 hours a day.">
                  {ok ? '✓' : '⚠'} {hrs.toFixed(1)} h online in 24 h — rewards need 14 h a day
                </div>
              );
            })()}
            {/* Packet Loss + Connected % — two rows */}
            {plNet != null && (() => {
              const connPct = Math.max(0, 100 - plNet);
              const plColor = plNet === 0 ? 'bg-green-500' : plNet < 2 ? 'bg-emerald-500' : plNet < 5 ? 'bg-amber-500' : 'bg-red-500';
              const plTextColor = plNet === 0 ? 'text-green-400' : plNet < 2 ? 'text-emerald-400' : plNet < 5 ? 'text-amber-400' : 'text-red-400';
              return (
                <>
                  {/* Packet Loss row */}
                  <div className="flex items-center gap-2 mt-1">
                    <span className="text-[10px] text-slate-500 w-14 flex-shrink-0">net loss</span>
                    <div className="flex-1 h-1.5 bg-slate-700/60 rounded-full overflow-hidden">
                      <div className={`h-full ${plColor} rounded-full`} style={{ width: `${Math.min(100, plNet)}%` }} />
                    </div>
                    <span className={`text-[10px] font-medium w-10 text-right ${plTextColor}`}>{plNet.toFixed(1)}%</span>
                  </div>
                  {/* Connected % row */}
                  <div className="flex items-center gap-2 mt-1">
                    <span className="text-[10px] text-slate-500 w-14 flex-shrink-0">connected</span>
                    <div className="flex-1 h-1.5 bg-slate-700/60 rounded-full overflow-hidden">
                      <div className={`h-full ${plColor} rounded-full`} style={{ width: `${connPct}%` }} />
                    </div>
                    <span className={`text-[10px] font-medium w-10 text-right ${plTextColor}`}>{connPct.toFixed(1)}%</span>
                  </div>
                </>
              );
            })()}
            {since && (
              <div className="text-xs text-slate-600 mt-1.5">
                tracking since {since.split('T')[0]}
                {trackingDays < 30 && <span className="text-slate-700"> ({trackingDays}d of 30)</span>}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Per-service breakdown if multiple services */}
      {available && services.length > 1 && (
        <div className="mt-3 pt-3 border-t border-slate-700/50">
          <div className="text-xs text-slate-500 mb-2">Per service</div>
          <div className="flex flex-wrap gap-2">
            {(() => {
              // Discovery returns separate proposals for service types that share one
              // display name (e.g. 'scraping' and 'quic_scraping' both render as
              // "B2B Data Scraping"), which showed as duplicate chips. Dedupe on the
              // display label, keeping the first (values are identical per node).
              const seen = new Set();
              return services.filter(s => {
                const label = fmtType(s.service_type);
                if (seen.has(label)) return false;
                seen.add(label);
                return true;
              });
            })().map((s, i) => (
              <div key={fmtType(s.service_type) || i} className="text-xs bg-slate-800 border border-slate-700 rounded px-2 py-1">
                <span className="text-slate-400 mr-1">{fmtType(s.service_type)}</span>
                {s.quality_score != null && <span className={`font-medium mr-1 ${qualityClass(s.quality_score)}`} title={QUALITY_HELP}>{s.quality_score.toFixed(2)}</span>}
                {s.latency_ms != null && s.latency_ms > 0 && <span className="text-slate-500">{Math.round(s.latency_ms)}ms</span>}
                {s.uptime_net_pct != null && <span className="text-slate-500 ml-1">{s.uptime_net_pct.toFixed(0)}%↑</span>}
                {s.monitoring_failed && <span className="text-red-500 ml-1">✗</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Quality History Sparkline */}
      <QualityHistorySparkline backendUrl={backendUrl} authHeaders={authHeaders} />
    </div>
  );
};

// ─── Fleet restore banner (v1.4.59) ────────────────────────────────────────
// Shown when this toolkit runs without a fleet while the safety copy outside
// the install directory still holds nodes — what a reinstall or a fresh clone
// leaves behind. The backend only sends fleet_restore in that state, so the
// banner needs no logic of its own. Always talks to this toolkit's own backend,
// never through the fleet proxy: the copy belongs to this machine.
// v1.4.90: what the fleet overview has to say about its nodes as a group. It sits
// above the node cards. In v1.4.89 the shared-IP notice was in the bar of the
// single-node page, which hides fleet data, so nobody saw it for longer than the
// half second a node page takes to load.
const FleetNotices = ({ fleet }) => {
  const groups = fleet?.shared_ip_groups || [];
  const stalled = (fleet?.nodes || []).filter(x => x.earnings?.uncredited?.active);
  if (!groups.length && !stalled.length) return null;
  const box = 'mb-3 text-xs px-3 py-2 rounded border border-amber-500/40 bg-amber-500/10 text-amber-200';
  return (
    <>
      {stalled.map(x => (
        <div key={'uncredited-' + x.id} className={box}>
          <span className="font-semibold">{x.label || x.id}</span>: paid sessions are not reaching its earnings total. The node recorded {Number(x.earnings.uncredited.total || 0).toFixed(4)} MYST in {x.earnings.uncredited.sessions || 0} sessions since {String(x.earnings.uncredited.since || '').slice(0, 10)}, and the total has not risen since. Open the node for the days concerned.
        </div>
      ))}
      {groups.map(g => (
        <div key={g.ip} className={box}>
          <span className="font-semibold">{g.nodes.join(', ')}</span> share one public IP ({g.ip}). Mysterium accepts one node per public IP; the others may show as offline and earn no rewards. The address that counts is the one the internet sees — Tailscale or LAN addresses do not change it.
        </div>
      ))}
    </>
  );
};

const FleetRestoreBanner = ({ restore, backendUrl, authHeaders }) => {
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [hidden, setHidden] = useState(false);
  if (hidden || (!restore && !status)) return null;

  const doRestore = async () => {
    if (!backendUrl || busy) return;
    setBusy(true);
    setStatus('Restoring…');
    try {
      const resp = await fetch(backendUrl + '/fleet/restore', { method: 'POST', headers: authHeaders || {} });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.success) {
        const missing = (data.certs_missing || []).length;
        setStatus('✓ Fleet restored — ' + data.nodes + ' node(s)'
          + (data.certs_restored ? ', ' + data.certs_restored + ' pinned certificate(s)' : '')
          + '. The fleet view appears within a few seconds.'
          + (missing ? ' ' + missing + ' pinned certificate(s) were not in the copy — use Fetch certificate in the fleet form for those nodes.' : ''));
      } else {
        setStatus('✗ ' + (data.error || ('HTTP ' + resp.status)));
        setBusy(false);
      }
    } catch (e) {
      setStatus('✗ ' + e.message);
      setBusy(false);
    }
  };

  const names = restore && Array.isArray(restore.labels) && restore.labels.length
    ? ' (' + restore.labels.filter(Boolean).join(', ') + (restore.nodes > restore.labels.length ? ', …' : '') + ')'
    : '';

  return (
    <div className="mb-4 px-4 py-3 rounded-lg border border-amber-500/40 bg-amber-500/10 flex flex-wrap items-start gap-3 text-xs">
      <span className="text-amber-400 flex-shrink-0">⚠</span>
      <div className="flex-1 min-w-0 text-slate-300 leading-relaxed">
        {restore ? (
          <span>
            <span className="text-amber-300 font-semibold">Fleet configuration missing.</span>{' '}
            This dashboard managed a fleet of {restore.nodes} node{restore.nodes === 1 ? '' : 's'}{names}, but its fleet file is gone — usually after a reinstall. A saved copy from {restore.saved_at} can put it back.
          </span>
        ) : null}
        {status && <span className={'block mt-1 ' + (status.startsWith('✗') ? 'text-rose-400' : 'text-slate-400')}>{status}</span>}
      </div>
      <div className="flex items-center gap-2 flex-shrink-0">
        {restore && (
          <button onClick={doRestore} disabled={busy}
            className="px-3 py-1 text-xs bg-amber-500/20 text-amber-300 border border-amber-500/30 rounded hover:bg-amber-500/30 transition disabled:opacity-50">
            Restore fleet
          </button>
        )}
        <button onClick={() => setHidden(true)} title="Hide until the page is reloaded"
          className="px-2 py-1 text-xs bg-slate-600/30 text-slate-400 border border-slate-600/30 rounded hover:bg-slate-600/50 transition">
          ✕
        </button>
      </div>
    </div>
  );
};

// ─── Node config restart banner (v1.4.46) ──────────────────────────────────
// Shown only on a node where the toolkit removed a payment setting that takes
// effect at the next node start (invoice-frequency, or a max-amount / max-fee
// other than the node default). It goes away on its own once the backend sees
// the node has started after the removal, or when dismissed with ✕ — then it
// stays away in this browser for that removal. A later removal shows it again.
const NodeConfigRestartBanner = ({ systemHealth, backendUrl, authHeaders }) => {
  const sub = (systemHealth?.subsystems || []).find(s => s.name === 'NodeConfig');
  const pending = Array.isArray(sub?.pending_restart) ? sub.pending_restart : [];
  const [dismissed, setDismissed] = useState(() => {
    try { return JSON.parse(localStorage.getItem('myst-nodecfg-dismissed') || '[]'); } catch { return []; }
  });
  const [restartStatus, setRestartStatus] = useState(null);
  const idOf = (p) => (p.node || '') + '|' + p.key + '|' + p.removed_at;
  const visible = pending.filter(p => !dismissed.includes(idOf(p)));
  if (visible.length === 0) return null;

  const dismiss = () => {
    const next = [...dismissed, ...visible.map(idOf)].slice(-50);
    setDismissed(next);
    try { localStorage.setItem('myst-nodecfg-dismissed', JSON.stringify(next)); } catch { /* private mode: dismissal lasts this page only */ }
  };
  const restart = async () => {
    if (!backendUrl || !confirm('Restart the Mysterium node now? All active sessions will be dropped.')) return;
    setRestartStatus('restarting…');
    try {
      const resp = await fetch(backendUrl + '/node/restart', { method: 'POST', headers: authHeaders || {} });
      const data = await resp.json();
      setRestartStatus(data.success ? '✓ Restarting…' : '✗ ' + (data.message || data.error || ('HTTP ' + resp.status)));
    } catch (e) { setRestartStatus('✗ ' + e.message); }
  };
  const hasInvoice = visible.some(p => p.costs_payments);
  const was = visible.map(p => (p.node ? p.node + ': ' : '') + p.label + ' ' + p.value + ' → ' + p.node_default).join(', ');

  return (
    <div className="mb-4 px-4 py-3 rounded-lg border border-sky-500/30 bg-sky-500/10 flex flex-wrap items-start gap-3 text-xs">
      <span className="text-sky-400 flex-shrink-0">ⓘ</span>
      <div className="flex-1 min-w-0 text-slate-300 leading-relaxed">
        Payment settings on this node were set back to the node defaults ({was}). They take effect at the next node start — restart when it suits you.
        {hasInvoice && <span className="text-slate-400"> The old invoice frequency was read by the node as nanoseconds and cost payments, so this restart is worth doing soon.</span>}
        {restartStatus && <span className="ml-2 text-slate-400">{restartStatus}</span>}
      </div>
      <div className="flex items-center gap-2 flex-shrink-0">
        <button onClick={restart}
          className="px-3 py-1 text-xs bg-amber-500/20 text-amber-300 border border-amber-500/30 rounded hover:bg-amber-500/30 transition">
          Restart node
        </button>
        <button onClick={dismiss} title="Hide this notice"
          className="px-2 py-1 text-xs bg-slate-600/30 text-slate-400 border border-slate-600/30 rounded hover:bg-slate-600/50 transition">
          ✕
        </button>
      </div>
    </div>
  );
};

// ─── Node Payment Config Modal ─────────────────────────────────────────────
// v1.4.44: one key. Same text and range as NODE_CONFIG_KEYS in backend/app.py,
// which is what the CLI reads. Kept local here rather than taken from the
// backend so a fleet master never offers a key an older fleet node would
// still accept. invoice-frequency is gone: the node reads it as a duration and
// the bare "60" / "300" this panel wrote became 60 and 300 nanoseconds.
const NODE_CONFIG_KEYS_META = [
  {
    key: 'payments.zero-stake-unsettled-amount',
    label: 'Auto-Settle Threshold',
    unit: 'MYST',
    group: 'settlement',
    min: 0,
    max: 20,
    desc: 'Unsettled MYST at which the node settles automatically, once the blockchain fee is below 5% of the amount. Node default: 5. Supported: above 0 and below 20. From 20 MYST the node always settles regardless of fee, so a threshold of 20 or more has no effect. Hermes takes a fixed 20% at settlement: 12.5 arrives as about 10 MYST.',
  },
];

const PRESETS = {
  defaults: {
    label: 'Standard · Node default',
    color: 'slate',
    values: {
      'payments.zero-stake-unsettled-amount': '5.0',
    }
  },
};

const NodeConfigModal = ({ backendUrl, authHeaders, onClose }) => {
  const theme = (() => { try { return localStorage.getItem('myst-theme') || 'emerald'; } catch { return 'emerald'; } })();
  const modalBg = THEMES[theme]?.bg?.[0] ?? '#0a0a0a';
  const [phase, setPhase] = useState(1); // 1=read, 2=edit
  const [acknowledged, setAcknowledged] = useState(false);
  const [scrolledToBottom, setScrolledToBottom] = useState(false);
  const [currentValues, setCurrentValues] = useState({});
  const [pendingValues, setPendingValues] = useState({});
  const [loading, setLoading] = useState(true);
  const [applying, setApplying] = useState({});
  const [results, setResults] = useState({});
  const [tomlPath, setTomlPath] = useState('/etc/mysterium-node/config-mainnet.toml');
  // v1.4.44: payment keys the node holds that this panel does not set.
  const [advisories, setAdvisories] = useState([]);
  const [advisoriesError, setAdvisoriesError] = useState('');
  const [currentError, setCurrentError] = useState('');
  const [restoreResults, setRestoreResults] = useState({});
  const scrollRef = useRef(null);

  useEffect(() => {
    const fetchCurrent = async () => {
      setLoading(true);
      try {
        const resp = await fetch(`${backendUrl}/node/config/current`, { headers: authHeaders || {} });
        const data = await resp.json();
        if (data.success) {
          setCurrentValues(data.current || {});
          setPendingValues({ ...data.current });
          if (data.toml_path) setTomlPath(data.toml_path);
          setAdvisories(Array.isArray(data.advisories) ? data.advisories : []);
          setAdvisoriesError(data.advisories_error || '');
          setCurrentError(data.current_error || '');
        }
      } catch (e) {
        console.error('Config fetch failed:', e);
      } finally {
        setLoading(false);
      }
    };
    fetchCurrent();
  }, [backendUrl]);

  const handleScroll = (e) => {
    const el = e.target;
    if (el.scrollHeight - el.scrollTop <= el.clientHeight + 40) {
      setScrolledToBottom(true);
    }
  };

  const applyOne = async (key) => {
    const value = pendingValues[key];
    if (!value) return;
    setApplying(p => ({ ...p, [key]: true }));
    try {
      const resp = await fetch(`${backendUrl}/node/config/set`, {
        method: 'POST',
        headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
        body: JSON.stringify({ key, value }),
      });
      const data = await resp.json();
      setResults(p => ({ ...p, [key]: data.success ? 'ok' : (data.error || 'failed') }));
      if (data.success) setCurrentValues(p => ({ ...p, [key]: value }));
    } catch (e) {
      setResults(p => ({ ...p, [key]: e.message }));
    } finally {
      setApplying(p => ({ ...p, [key]: false }));
      setTimeout(() => setResults(p => { const n = { ...p }; delete n[key]; return n; }), 6000);
    }
  };

  const applyAll = async () => {
    for (const meta of NODE_CONFIG_KEYS_META) {
      await applyOne(meta.key);
    }
  };

  const loadPreset = (presetKey) => {
    setPendingValues({ ...PRESETS[presetKey].values });
    setResults({});
  };

  const resetOne = async (key) => {
    setApplying(p => ({ ...p, [key]: true }));
    try {
      const resp = await fetch(`${backendUrl}/node/config/reset`, {
        method: 'POST',
        headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
        body: JSON.stringify({ key }),
      });
      const data = await resp.json();
      if (data.success) {
        const defVal = PRESETS.defaults.values[key];
        setPendingValues(p => ({ ...p, [key]: defVal }));
        setCurrentValues(p => ({ ...p, [key]: defVal }));
        setResults(p => ({ ...p, [key]: 'reset to default' }));
      } else {
        setResults(p => ({ ...p, [key]: data.error || 'reset failed' }));
      }
    } catch (e) {
      setResults(p => ({ ...p, [key]: e.message }));
    } finally {
      setApplying(p => ({ ...p, [key]: false }));
      setTimeout(() => setResults(p => { const n = { ...p }; delete n[key]; return n; }), 6000);
    }
  };

  // v1.4.44: remove a key the node holds with a non-default value, so the node
  // falls back to its own default at the next start. The backend reads the
  // config back before it reports success.
  const restoreDefault = async (key) => {
    setRestoreResults(p => ({ ...p, [key]: 'busy' }));
    try {
      const resp = await fetch(`${backendUrl}/node/config/restore-default`, {
        method: 'POST',
        headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
        body: JSON.stringify({ key }),
      });
      const data = await resp.json();
      if (data.success) {
        setAdvisories(Array.isArray(data.advisories) ? data.advisories : []);
        setRestoreResults(p => ({ ...p, [key]: 'ok' }));
      } else {
        setRestoreResults(p => ({ ...p, [key]: data.error || ('HTTP ' + resp.status) }));
      }
    } catch (e) {
      setRestoreResults(p => ({ ...p, [key]: e.message }));
    }
  };

  const groups = {
    settlement: { label: 'Settlement Threshold', keys: NODE_CONFIG_KEYS_META.filter(m => m.group === 'settlement') },
  };

  return (
    <>
      {/* Backdrop */}
      <div className="fixed inset-0 z-40 bg-black/70 backdrop-blur-sm" onClick={onClose} />
      {/* Modal */}
      <div className="fixed inset-x-3 top-4 bottom-4 z-50 flex flex-col max-w-2xl mx-auto
                      border border-emerald-500/30 rounded-xl shadow-2xl overflow-hidden"
           style={{ background: modalBg }}>

        {/* Header */}
        <div className="flex-shrink-0 px-5 py-4 border-b border-slate-700/50 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="text-emerald-400 text-sm">⚙</span>
            <h3 className="text-sm font-semibold tracking-wide">Payment Config Tuner</h3>
            <span className="text-xs px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
              {phase === 1 ? 'Read First' : 'Edit Mode'}
            </span>
          </div>
          <button onClick={onClose}
            className="px-3 py-1 text-xs bg-slate-700/50 text-slate-300 border border-slate-600/30 rounded hover:bg-slate-600/50 transition font-semibold">
            ✕ Close
          </button>
        </div>

        {/* Phase 1 — Explanation */}
        {phase === 1 && (
          <div className="flex flex-col flex-1 overflow-hidden">
            <div ref={scrollRef} onScroll={handleScroll}
              className="flex-1 overflow-y-auto px-5 py-4 space-y-4 text-xs text-slate-400 leading-relaxed">

              <div className="p-3 bg-amber-500/10 border border-amber-500/30 rounded-lg">
                <p className="text-amber-300 font-semibold mb-1">⚠ Hermes always takes a fixed 20%</p>
                <p>Every settlement deducts exactly <strong className="text-slate-300">20%</strong> — a 12.5 MYST threshold arrives as ~10 MYST. This never varies and none of the settings below change it.</p>
              </div>

              <div className="space-y-1">
                <p className="text-slate-300 font-semibold uppercase tracking-wider text-[10px]">How the node settles</p>
                <p>Once the unsettled amount reaches the Auto-Settle Threshold, the node settles as soon as the blockchain fee is below 5% of that amount — a gas-efficiency check, unrelated to the 20% above. From 20 MYST it settles regardless of fee. Both of those limits are node defaults and are not offered here. The threshold is the one setting supported: above 0 and below 20 MYST. A higher threshold means fewer settlements and more MYST held unsettled; Mysterium advises settling as often as possible, and Hermes can refuse new payments when the unsettled balance runs high. A small Polygon fee (a few cents) applies separately when withdrawing your Balance to an external wallet.</p>
              </div>

              <div className="space-y-1">
                <p className="text-slate-300 font-semibold uppercase tracking-wider text-[10px]">Other payment keys on this node</p>
                <p>Max Unsettled and Max Settle Fee are kept at the node defaults (20 MYST and 0.05) by the toolkit itself: a different value is removed from the node config and shown under System Health, and it takes effect at the next node start. An Invoice Frequency written with a unit is listed under the setting with a button to restore the node default.</p>
              </div>

              <div className="space-y-1">
                <p className="text-slate-300 font-semibold uppercase tracking-wider text-[10px]">How changes are applied</p>
                <p>Written through the node API (<code className="bg-slate-800 px-1 rounded">/config/user</code>), which stores it in <code className="bg-slate-800 px-1 rounded">{tomlPath}</code>, and read back before it is reported as saved. <strong className="text-amber-300">Requires a node restart to take effect</strong> — use the Restart button after applying.</p>
              </div>

              {/* Scroll sentinel */}
              <div className="h-px" />
            </div>

            <div className="flex-shrink-0 px-5 py-4 border-t border-slate-700/50 space-y-3">
              {!scrolledToBottom && (
                <p className="text-xs text-slate-500 text-center">↓ Scroll to bottom to acknowledge</p>
              )}
              <label className={`flex items-center gap-3 cursor-pointer select-none transition ${scrolledToBottom ? 'opacity-100' : 'opacity-30 pointer-events-none'}`}>
                <input type="checkbox" checked={acknowledged} onChange={e => setAcknowledged(e.target.checked)}
                  className="w-4 h-4 rounded accent-violet-500" />
                <span className="text-xs text-slate-300">I have read and understood the above</span>
              </label>
              <button
                disabled={!acknowledged}
                onClick={() => setPhase(2)}
                className="w-full py-2 text-sm font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded-lg hover:bg-emerald-500/30 transition disabled:opacity-30 disabled:pointer-events-none">
                Unlock Controls →
              </button>
            </div>
          </div>
        )}

        {/* Phase 2 — Edit */}
        {phase === 2 && (
          <div className="flex flex-col flex-1 overflow-hidden">
            {/* Preset bar */}
            <div className="flex-shrink-0 px-5 py-3 border-b border-slate-700/50 flex items-center gap-2 flex-wrap">
              <span className="text-xs text-slate-500 mr-1">Load preset:</span>
              {Object.entries(PRESETS).map(([pk, pv]) => (
                <button key={pk} onClick={() => loadPreset(pk)}
                  className="px-3 py-1 text-xs border rounded transition bg-slate-600/30 text-slate-300 border-slate-500/30 hover:bg-slate-600/50">
                  {pv.label}
                </button>
              ))}
              <span className="text-xs text-slate-600 ml-auto hidden sm:block">Values loaded into fields — click Apply to save</span>
            </div>

            {/* Restart warning */}
            <div className="flex-shrink-0 px-5 py-2 bg-amber-500/10 border-b border-amber-500/20 flex items-center gap-2">
              <span className="text-amber-400 text-xs">⚠</span>
              <span className="text-xs text-amber-300 font-semibold">All changes require a node restart to take effect</span>
            </div>

            {/* Settings list */}
            <div className="flex-1 overflow-y-auto px-5 py-4 space-y-5">
              {loading && <p className="text-xs text-slate-500 text-center py-8">Loading current values…</p>}
              {!loading && currentError && (
                <p className="text-[10px] text-amber-400">Current value could not be read: {currentError}</p>
              )}
              {!loading && Object.entries(groups).map(([gk, g]) => (
                <div key={gk}>
                  <p className="text-[10px] font-semibold uppercase tracking-widest text-slate-500 mb-2">{g.label}</p>
                  <div className="space-y-2">
                    {g.keys.map(meta => {
                      const cur = currentValues[meta.key] ?? '—';
                      const pending = pendingValues[meta.key] ?? '';
                      const isDirty = String(pending) !== String(cur);
                      const res = results[meta.key];
                      const busy = applying[meta.key];
                      return (
                        <div key={meta.key} className={`p-3 rounded-lg border transition ${
                          res === 'ok' ? 'border-emerald-500/40 bg-emerald-500/5' :
                          res && res !== 'ok' ? 'border-red-500/40 bg-red-500/5' :
                          isDirty ? 'border-emerald-500/30 bg-emerald-500/5' :
                          'border-slate-700/50 bg-slate-800/20'
                        }`}>
                          <div className="flex items-start justify-between gap-2 mb-1">
                            <div>
                              <span className="text-xs font-semibold text-slate-200">{meta.label}</span>
                              <span className="text-[10px] text-slate-500 ml-2">({meta.unit})</span>
                              {isDirty && !res && <span className="text-[10px] text-emerald-400 ml-2">● modified</span>}
                              {res === 'ok' && <span className="text-[10px] text-emerald-400 ml-2">✓ applied</span>}
                              {res && res !== 'ok' && <span className="text-[10px] text-red-400 ml-2">✗ {res}</span>}
                            </div>
                            <span className="text-[10px] text-slate-500 shrink-0">current: <span className="text-slate-300 font-mono">{cur}</span></span>
                          </div>
                          <p className="text-[10px] text-slate-500 mb-2 leading-relaxed">{meta.desc}</p>
                          <div className="flex items-center gap-2">
                            <input
                              type="number"
                              step={meta.unit === 'MYST' ? '0.01' : '1'}
                              min={meta.min}
                              max={meta.max}
                              value={pending}
                              onChange={e => setPendingValues(p => ({ ...p, [meta.key]: e.target.value }))}
                              className="flex-1 min-w-0 px-2 py-1 text-xs font-mono bg-slate-900 border border-slate-600/50 rounded text-slate-200 focus:outline-none focus:border-emerald-500/60"
                            />
                            <button onClick={() => applyOne(meta.key)} disabled={!!busy}
                              className="px-3 py-1 text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded hover:bg-emerald-500/30 transition disabled:opacity-40 shrink-0">
                              {busy ? '…' : 'Apply'}
                            </button>
                            <button onClick={() => resetOne(meta.key)} disabled={!!busy}
                              className="px-2 py-1 text-xs bg-slate-600/30 text-slate-400 border border-slate-600/30 rounded hover:bg-slate-600/50 transition disabled:opacity-40 shrink-0"
                              title="Reset to node default">↺</button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ))}
              {!loading && advisoriesError && (
                <p className="text-[10px] text-amber-400">Other payment keys on this node could not be checked: {advisoriesError}</p>
              )}
              {!loading && advisories.length > 0 && (
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-widest text-slate-500 mb-2">Other payment keys on this node</p>
                  <div className="space-y-2">
                    {advisories.map(adv => {
                      const rr = restoreResults[adv.key];
                      return (
                        <div key={adv.key} className="p-3 rounded-lg border border-sky-500/20 bg-sky-500/5">
                          <div className="flex items-start justify-between gap-2 mb-1">
                            <span className="text-xs font-semibold text-slate-200">{adv.label}</span>
                            <span className="text-[10px] text-slate-500 shrink-0">set to: <span className="text-slate-300 font-mono">{adv.value}</span></span>
                          </div>
                          <p className="text-[10px] text-slate-500 mb-2 leading-relaxed">{adv.advice}</p>
                          {adv.restorable && (
                            <div className="flex items-center gap-2">
                              <button onClick={() => restoreDefault(adv.key)} disabled={rr === 'busy'}
                                className="px-3 py-1 text-xs bg-slate-600/30 text-slate-300 border border-slate-500/30 rounded hover:bg-slate-600/50 transition disabled:opacity-40">
                                {rr === 'busy' ? '…' : 'Restore node default'}
                              </button>
                              {rr && rr !== 'busy' && rr !== 'ok' && <span className="text-[10px] text-red-400">✗ {rr}</span>}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
              {Object.values(restoreResults).includes('ok') && (
                <p className="text-[10px] text-emerald-400">✓ Node default restored — takes effect at the next node start.</p>
              )}
            </div>

            {/* Footer actions */}
            <div className="flex-shrink-0 px-5 py-4 border-t border-slate-700/50 flex items-center gap-2 flex-wrap">
              <button onClick={applyAll}
                className="px-4 py-2 text-xs font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded hover:bg-emerald-500/30 transition">
                Apply All Changes
              </button>
              <NodeRestartButton backendUrl={backendUrl} authHeaders={authHeaders} />
              <button onClick={() => { setPendingValues({ ...currentValues }); setResults({}); }}
                className="px-3 py-1.5 text-xs bg-slate-600/30 text-slate-400 border border-slate-600/30 rounded hover:bg-slate-600/50 transition ml-auto">
                Reset Fields
              </button>
            </div>
          </div>
        )}
      </div>
    </>
  );
};

// Small inline restart button used inside NodeConfigModal footer
const NodeRestartButton = ({ backendUrl, authHeaders }) => {
  const [status, setStatus] = useState(null);
  const handle = async () => {
    if (!backendUrl || !confirm('Restart the Mysterium node now? All active sessions will be dropped.')) return;
    setStatus('restarting…');
    try {
      const resp = await fetch(`${backendUrl}/node/restart`, { method: 'POST', headers: authHeaders || {} });
      const data = await resp.json();
      // `error` is a code — "refused", "no_response". Showing it alone told the
      // operator nothing; `message` carries what actually happened and what to
      // do, including the PID holding port 4050.
      setStatus(data.success ? '✓ Restarting' : `✗ ${data.message || data.error}`);
    } catch (e) { setStatus(`✗ ${e.message}`); }
    setTimeout(() => setStatus(null), 30000);
  };
  return (
    <button onClick={handle} disabled={!!status}
      className="px-3 py-1.5 text-xs bg-amber-500/20 text-amber-300 border border-amber-500/30 rounded hover:bg-amber-500/30 transition disabled:opacity-50">
      {status || '⟳ Restart Node Now'}
    </button>
  );
};

const StatusCard = ({ nodeStatus, resources, earnings, clients, activeSessions, backendUrl, authHeaders, fleetNode, nodeLabel, nodeUpdateInfo, onNodeUpdated }) => {
  const [restartStatus, setRestartStatus] = useState(null);
  const [showConfig, setShowConfig] = useState(false);
  // v1.4.8: null → idle, 'confirm' → armed, 'running' → installing,
  // {done, text} → finished. Declared with the other hooks so it can never end up
  // after an early return.
  const [nodeUpdate, setNodeUpdate] = useState(null);
  const status = nodeStatus?.status || 'offline';
  const uptime = nodeStatus?.uptime || '0s';
  const nodesOnline = nodeStatus?.nodes_online || 0;
  const nodesTotal = nodeStatus?.nodes_total || 1;
  const isOnline = status === 'online';
  const isMultiNode = nodesTotal > 1;
  const allTemps = resources?.all_temps || [];
  const natType = nodeStatus?.nat_type || '';
  const publicIp = nodeStatus?.public_ip || '';
  const nodeVersion = nodeStatus?.version || '';
  const wallet = earnings?.wallet_address || '';
  const shortWallet = wallet ? `${wallet.slice(0, 6)}...${wallet.slice(-4)}` : '';
  const connected = clients?.connected || 0;

  const handleRestart = async () => {
    if (!backendUrl || !confirm('Restart the Mysterium node? This will temporarily disconnect all clients.')) return;
    setRestartStatus('restarting...');
    try {
      const resp = await fetch(`${backendUrl}/node/restart`, { method: 'POST', headers: authHeaders || {} });
      const data = await resp.json();
      setRestartStatus(data.success ? '✓ Restarting...' : `✗ ${data.message || data.error}`);
    } catch (e) { setRestartStatus(`✗ ${e.message}`); }
    // A refusal explains a situation that needs acting on; eight seconds is not
    // enough to read it, let alone copy the command out of it.
    setTimeout(() => setRestartStatus(null), 30000);
  };

  return (
    <>
    {showConfig && <NodeConfigModal backendUrl={backendUrl} authHeaders={authHeaders} onClose={() => setShowConfig(false)} />}
    <div className="p-4 sm:p-6 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className="flex items-start justify-between mb-3">
        <h2 className="text-sm font-semibold tracking-wide">Node Status</h2>
        <div className="flex items-center gap-2">
          <button onClick={() => setShowConfig(true)}
            className="px-2 py-1 text-xs font-semibold uppercase tracking-wider bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded hover:bg-emerald-500/30 transition"
            title="Payment Config Tuner">
            ⚙ Config
          </button>
          <button onClick={handleRestart} disabled={!!restartStatus}
            className="px-2 py-1 text-xs font-semibold uppercase tracking-wider bg-amber-500/20 text-amber-300 border border-amber-500/30 rounded hover:bg-amber-500/30 transition disabled:opacity-50">
            {restartStatus || '⟳ Restart'}
          </button>
          {isOnline ? (
            <CheckCircle2 className="w-5 h-5 text-emerald-400" />
          ) : (
            <AlertCircle className="w-5 h-5 text-red-400" />
          )}
        </div>
      </div>
      <div className={`text-2xl sm:text-3xl font-bold mb-2 ${isOnline ? 'text-emerald-400' : 'text-red-400'}`}>
        {isOnline ? 'Online' : 'Offline'}
      </div>
      {allTemps.length > 0 && (
        <div className="flex flex-wrap gap-x-3 gap-y-1 mb-3">
          {allTemps.map((t, i) => {
            const tc = t.value < 60 ? 'text-emerald-300' : t.value < 80 ? 'text-amber-300' : 'text-red-400';
            return (
              <span key={i} className={`text-xs font-semibold ${tc}`} title={`${t.sensor}: ${t.label}`}>
                {t.label}: {(t.value ?? 0).toFixed(0)}°C
              </span>
            );
          })}
        </div>
      )}
      <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-slate-400">
        <div>Uptime: <span className="text-slate-300 font-semibold">{formatUptime(uptime)}</span></div>
        {/* Always rendered, including at zero. This is a two-column grid that
            fills left to right, so a conditional cell shifts every field after
            it between the columns — with clients the version block sits left,
            without them it sits right, and the self-updater badge nested inside
            it travels along and lands beside a blank half-row. Keeping the cell
            costs one line and is the more honest reading anyway: a missing row
            and a row saying zero looked identical. */}
        <div>Clients: <span className={(activeSessions || clients?.connected)
          ? "text-emerald-300 font-semibold" : "text-slate-500 font-semibold"}>
          {activeSessions || clients?.connected || 0}</span></div>
        {nodeVersion && nodeVersion !== 'unknown' && (
          <div>
            <div>Version: <span className="text-slate-300">{nodeVersion}</span></div>
            {nodeUpdateInfo?.update_available && (
              <div className="mt-0.5">
                <span className="text-xs text-amber-400 border border-amber-500/40 bg-amber-500/10 rounded px-1.5 py-0.5"
                      title={updaterBadge(nodeUpdateInfo).title}>
                  ↑ {nodeUpdateInfo.latest}{updaterBadge(nodeUpdateInfo).suffix}
                </span>
              </div>
            )}
            {/* v1.4.6: node 1.39.x updates itself on a timer. Show the state so the
                operator knows whether the version can change unannounced, but do not
                offer to change it here: the config file belongs to the node package,
                writing it needs a sudo right on /etc/default that the toolkit has no
                other reason to hold, and the format is theirs to change. Turning it
                off is one sed line, documented in the reference.
                v1.4.8: state and APT candidate folded into one line — see
                updaterLine(). Amber only when a release is actually out of reach. */}
            {updaterLine(nodeUpdateInfo) && (
              <div className="mt-0.5">
                <span className={`text-[10px] rounded px-1.5 py-0.5 border ${
                    updaterLine(nodeUpdateInfo).tone === 'ok'
                      ? 'text-emerald-400/70 border-emerald-500/30'
                      : updaterLine(nodeUpdateInfo).tone === 'warn'
                        ? 'text-amber-400/80 border-amber-500/40'
                        : 'text-slate-500 border-slate-700'}`}
                  title={updaterTitle(nodeUpdateInfo)}
                >
                  {updaterLine(nodeUpdateInfo).text}
                </span>
              </div>
            )}
            {/* v1.4.8: the deliberate override, on every node tab. backendUrl is
                already node-aware, so this lands on the node being viewed: locally
                when that is this machine, through the proxy when it is not. The
                remote toolkit then runs sudo on its own machine, the same way
                /system/update has always worked. Two clicks, because it restarts
                the node and drops whatever sessions are open — and the second click
                names the node, so a mis-click on the wrong tab is visible before it
                happens rather than after. */}
            {nodeUpdateInfo?.update_available && nodeUpdateInfo?.latest && (
              <div className="mt-1">
                <button
                  onClick={() => {
                    if (nodeUpdate !== 'confirm') { setNodeUpdate('confirm'); return; }
                    setNodeUpdate('running');
                    fetch(`${backendUrl}/api/node-update`, {
                      method: 'POST',
                      headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
                      body: JSON.stringify({ version: nodeUpdateInfo.latest }),
                    })
                      .then(r => r.json().then(d => ({ ok: r.ok, d })))
                      .then(({ d }) => {
                        setNodeUpdate(d?.ok
                          ? { done: true, text: 'installed ' + (d.installed || nodeUpdateInfo.latest) }
                          : { done: false, text: (d?.error || 'update failed') });
                        // The node restarts, so give it a moment before asking it
                        // what version it is now. Without this the block keeps
                        // offering an update that has already been installed.
                        if (d?.ok && onNodeUpdated) setTimeout(onNodeUpdated, 6000);
                      })
                      .catch(e => setNodeUpdate({ done: false, text: String(e) }));
                  }}
                  disabled={nodeUpdate === 'running' || (nodeUpdate && nodeUpdate.done !== undefined)}
                  className={`text-[10px] rounded px-1.5 py-0.5 border transition text-left ${
                    nodeUpdate === 'confirm'
                      ? 'text-amber-300 border-amber-500/50 bg-amber-500/10'
                      : nodeUpdate && nodeUpdate.done === false
                        ? 'text-red-300 border-red-500/40'
                        : 'text-emerald-300 border-emerald-500/40 hover:bg-emerald-500/10'}`}
                  title={githubInstallTitle(nodeUpdateInfo)}
                >
                  {nodeUpdate === 'running'
                    ? 'installing ' + nodeUpdateInfo.latest + ' on ' + (nodeLabel || 'this node') + '…'
                    : nodeUpdate === 'confirm'
                      ? 'confirm — restarts ' + (nodeLabel || 'this node') +
                        (clients ? ', drops ' + clients + ' session' + (clients === 1 ? '' : 's') : '') +
                        (Number(earnings?.unsettled) > 0
                          ? ', settles ' + Number(earnings.unsettled).toFixed(4) + ' MYST'
                          : '')
                      : nodeUpdate && nodeUpdate.done !== undefined
                        ? nodeUpdate.text
                        : 'install ' + nodeUpdateInfo.latest + ' from GitHub'}
                </button>
              </div>
            )}
            {nodeUpdateInfo?.custom_build?.reason === 'pending_restart' && (
              <div className="mt-0.5">
                <span className="text-xs text-slate-500 border border-slate-700 rounded px-1.5 py-0.5" title={nodeUpdateInfo.custom_build_note || ''}>
                  {'running ' + nodeUpdateInfo.custom_build.version + ', package ' + nodeUpdateInfo.custom_build.package + ' — next restart starts the package'}
                </span>
              </div>
            )}
            {nodeUpdateInfo?.custom_build && nodeUpdateInfo.custom_build.reason !== 'pending_restart' && nodeUpdateInfo?.latest && nodeUpdateInfo.latest !== nodeUpdateInfo.current && (
              <div className="mt-0.5">
                <span className="text-xs text-slate-500 border border-slate-700 rounded px-1.5 py-0.5" title={nodeUpdateInfo.custom_build_note || ''}>
                  {nodeUpdateInfo.latest} released — this node runs its own build ({nodeUpdateInfo.custom_build.binary})
                </span>
              </div>
            )}
            {nodeUpdateInfo?.pending_release && (
              <div className="mt-0.5">
                <span className="text-xs text-slate-500 border border-slate-700 rounded px-1.5 py-0.5" title="The release is tagged but carries no installable files yet, and may not be in the package repository either. Nothing to do — it will install normally once published.">
                  {nodeUpdateInfo.latest} tagged, not published yet
                </span>
              </div>
            )}
          </div>
        )}
        {isOnline && (() => {
          const NAT_COLORS = {
            none:      'text-emerald-300',
            fullcone:  'text-emerald-300',
            rcone:     'text-emerald-300',
            prcone:    'text-amber-300',
            symmetric: 'text-red-400',
          };
          const nt   = (natType || '').toLowerCase();
          const label = fmtNat(natType);
          const color = NAT_COLORS[nt] || (natType && natType !== 'unknown' ? 'text-slate-300' : 'text-slate-500');
          return (
            <div>NAT: <span className={`font-semibold ${color}`}>{label}</span></div>
          );
        })()}
        {publicIp && (
          <div>IP: <span className="text-cyan-300 font-mono text-xs">{publicIp}</span></div>
        )}
        {shortWallet && (
          <div className="col-span-2">Identity: <span className="text-cyan-300 font-mono text-xs">{shortWallet}</span></div>
        )}
      </div>
      {isMultiNode && (
        <div className="text-xs text-slate-400 mt-2">
          Nodes: <span className={`font-semibold ${nodesOnline === nodesTotal ? 'text-emerald-300' : 'text-yellow-300'}`}>{nodesOnline}/{nodesTotal} online</span>
        </div>
      )}
    </div>
    </>
  );
};

// v1.4.53: the toolkit serves this page itself, so the page's own origin is the
// backend — on any host, over http or https. Until v1.4.53 opening the dashboard
// on the machine itself (localhost / 127.0.0.1) always used http:// (and the
// TequilAPI host), which fails once TLS is on. Only the Vite dev server, on
// another port, needs the backend's address spelled out.
const toolkitBaseUrl = (port) => {
  const loc = window.location;
  const host = loc.hostname || 'localhost';
  const pagePort = loc.port || (loc.protocol === 'https:' ? '443' : '80');
  if ((host !== 'localhost' && host !== '127.0.0.1') || String(pagePort) === String(port || 5000)) {
    return `${loc.protocol}//${loc.host}`;
  }
  return `http://${host}:${port || 5000}`;
};

const EarningsCard = ({ earnings, backendUrl, authHeaders }) => {
  const [settleStatus, setSettleStatus] = useState(null);
  const [settleDetail, setSettleDetail] = useState(null);
  const [mystPrice, setMystPrice] = useState(null);

  // Fetch MYST token price — refreshes every 5 minutes (matches backend cache TTL)
  useEffect(() => {
    if (!backendUrl) return;
    const fetchPrice = () => {
      fetch(`${localBase(backendUrl)}/myst-price`, { headers: authHeaders || {} })
        .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
        .then(d => { if (d.usd || d.eur) setMystPrice(d); })
        .catch(e => console.warn('myst-price fetch failed:', e.message));
    };
    fetchPrice();
    const id = setInterval(fetchPrice, 300_000);
    return () => clearInterval(id);
  }, [backendUrl]);

  const safeEarnings = {
    balance: Number(earnings?.balance) || 0,
    unsettled: Number(earnings?.unsettled) || 0,
    lifetime: Number(earnings?.lifetime) || 0,
    session_total: Number(earnings?.session_total) || 0,
    // Keep null as null — null means "not enough history yet", 0 means genuinely zero
    daily:   earnings?.daily   != null ? Number(earnings.daily)   : null,
    weekly:  earnings?.weekly  != null ? Number(earnings.weekly)  : null,
    monthly: earnings?.monthly != null ? Number(earnings.monthly) : null,
  };
  const walletAddr = earnings?.wallet_address || '';
  // v1.4.52: the node settles per Hermes channel. A refused settlement never
  // reaches the node's history, so these are what makes one visible.
  const settleChannels = Array.isArray(earnings?.channels) ? earnings.channels : [];
  const feeQuote = earnings?.fee_quote || null;
  const fmtSpan = (s) => (s >= 3600 ? Math.round(s / 3600) + ' h' : Math.max(1, Math.round(s / 60)) + ' min');
  const shortWallet = walletAddr ? `${walletAddr.slice(0, 6)}...${walletAddr.slice(-4)}` : '';
  const earningsSource = earnings?.earnings_source || 'building';
  const isTracked = earningsSource === 'delta';
  // v1.4.90: paid sessions the node's total does not show. Null on a node whose
  // toolkit is older; then nothing changes here.
  const missed = earnings?.uncredited || null;
  const notCredited = isTracked && !!missed?.active;
  const missedLine = (v) => Number(v) > 0 && (
    <div className="text-[10px] text-amber-300 mt-0.5" title="Recorded in paid sessions, not in the node's earnings total. Not included in the figure above.">
      + {Number(v).toFixed(4)} not credited
    </div>
  );
  const isRateLimited = earningsSource === 'rate_limited';
  const displayUnsettled = safeEarnings.unsettled;
  // Only fall back to the inflated cumulative session_total when the identity API was
  // genuinely unreachable (rate-limited/blocked) — never on a real unsettled of 0, which
  // is the normal, correct state right after a settlement. The previous condition
  // (unsettled <= 0) fired on every real settle, replacing "0 MYST, just settled" with a
  // raw 30-day token sum (can be 20, 100, 200+ MYST) labelled as if it were still owed.
  const showSessionFallback = isRateLimited && safeEarnings.session_total > 0;

  const earningLabel = (val) => val != null
    ? <span className="text-emerald-300 font-semibold">{(val || 0).toFixed(4)}</span>
    : <span className="text-slate-500 font-semibold">— <span className="font-normal text-slate-600 text-[10px]">building</span></span>;

  const handleSettle = async () => {
    if (!backendUrl) return;
    setSettleStatus('settling...');
    setSettleDetail(null);
    try {
      const resp = await fetch(`${backendUrl}/node/settle`, { method: 'POST', headers: authHeaders || {} });
      const data = await resp.json();
      if (data.success) {
        setSettleStatus('✓ sent');
        setSettleDetail({ ok: true, text: data.message, hint: data.hint });
      } else {
        setSettleStatus('✗ failed');
        setSettleDetail({ ok: false, text: data.error, hint: data.hint });
      }
    } catch (e) {
      setSettleStatus('✗ failed');
      setSettleDetail({ ok: false, text: e.message });
    }
    // Reset the button label sooner; keep the detail line longer so the hint can be read.
    setTimeout(() => setSettleStatus(null), 6000);
    setTimeout(() => setSettleDetail(null), 16000);
  };

  return (
    <div className="p-6 bg-gradient-to-br from-emerald-500/10 to-slate-800/30 border border-emerald-500/30 rounded-lg backdrop-blur">
      <div className="flex items-start justify-between mb-1">
        <h2 className="text-sm font-semibold tracking-wide">Unsettled Earnings</h2>
        <button onClick={handleSettle} disabled={!!settleStatus}
          className="px-2 py-1 text-xs font-semibold uppercase tracking-wider bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded hover:bg-emerald-500/30 transition disabled:opacity-50">
          {settleStatus || 'Settle'}
        </button>
      </div>
      {settleDetail && (
        <div className={`text-[11px] mb-2 leading-relaxed ${settleDetail.ok ? 'text-emerald-300/80' : 'text-amber-400'}`}>
          {settleDetail.ok ? '✓ ' : '⚠ '}{settleDetail.text}
          {settleDetail.hint && (
            <span className="block text-slate-400 mt-0.5">{settleDetail.hint}</span>
          )}
        </div>
      )}
      <div className={showSessionFallback ? "text-xl font-semibold text-amber-400 mb-1" : "text-4xl font-bold text-emerald-400 mb-1"}>
        {showSessionFallback
          ? <span>~{safeEarnings.session_total.toFixed(4)} <span className="text-sm text-amber-400/70">MYST</span></span>
          : <span>{displayUnsettled.toFixed(4)} <span className="text-lg text-emerald-400/60">MYST</span></span>
        }
      </div>
      {showSessionFallback && (
        <div className="text-xs text-amber-400/80 mb-2 -mt-1">
          ⚠ Approximate, session-based estimate — the real balance is temporarily unreachable (identity API rate-limited). This can be lower than your true earnings: sessions that never closed cleanly on the node don't get their final amount recorded. Not your real total — the real figure returns automatically once reachable.
        </div>
      )}
      {/* Fiat value of unsettled + live token price */}
      <div className="flex items-center gap-3 mb-3 text-xs">
        {mystPrice?.eur != null ? (
          <span className="text-slate-300 font-semibold">
            ≈ €{(displayUnsettled * mystPrice.eur).toFixed(2)}
            <span className="text-slate-600 ml-1 font-normal">/ ${(displayUnsettled * mystPrice.usd).toFixed(2)}</span>
          </span>
        ) : (
          <span className="text-slate-600">fiat value loading…</span>
        )}
        {mystPrice?.eur != null && (
          <span className="text-slate-600 ml-auto">
            1 MYST = €{mystPrice.eur.toFixed(4)}
            <span className="text-slate-700 ml-1">/ ${mystPrice.usd.toFixed(4)}</span>
            {mystPrice.stale && <span className="text-amber-600 ml-1">(stale)</span>}
          </span>
        )}
      </div>
      <div className="grid grid-cols-2 gap-3 text-xs mb-3 pb-3 border-b border-slate-600/40">
        <div>
          <div className="text-slate-400">Lifetime Gross <span className="text-slate-600 text-[10px]">(pre-fee)</span></div>
          <div className="text-emerald-300 font-semibold">{safeEarnings.lifetime > 0 ? safeEarnings.lifetime.toFixed(4) + ' MYST' : '—'}</div>
        </div>
        <div>
          <div className="text-slate-400">Net Earned <span className="text-slate-600 text-[10px]">(after 20% Hermes)</span></div>
          <div className="text-emerald-300 font-semibold">{safeEarnings.lifetime > 0 ? (safeEarnings.lifetime * 0.80).toFixed(4) + ' MYST' : '—'}</div>
        </div>
        <div>
          <div className="text-slate-400">Hermes Channel <span className="text-slate-600 text-[10px]">(settled buffer)</span></div>
          <div className="text-emerald-300 font-semibold">
            {safeEarnings.balance > 0
              ? safeEarnings.balance.toFixed(4) + ' MYST'
              : <span className="text-slate-500 text-xs">0.0000 <span className="text-slate-600 text-[10px]">— settled to wallet ↓</span></span>
            }
          </div>
        </div>
      </div>
      {settleChannels.length > 0 && (
        <div className="mb-2 space-y-0.5 text-[11px]">
          {settleChannels.map((c) => (
            <div key={(c.node || '') + c.hermes_id} className="flex flex-wrap gap-x-2 text-slate-400">
              <span className="font-mono text-slate-500">{'Channel ' + String(c.hermes_id).slice(0, 6) + '…' + String(c.hermes_id).slice(-4)}</span>
              <span className="text-slate-300">{Number(c.unsettled).toFixed(4) + ' MYST'}</span>
              {c.threshold != null && <span className="text-slate-600">{'auto-settle at ' + c.threshold}</span>}
              {c.due_secs != null && c.due_secs >= 3600 && (
                <span className="w-full text-amber-400">
                  {'Auto-settle due for ' + fmtSpan(c.due_secs) + ' and not done — the node log shows why (search it for "Could not settle promise").'}
                </span>
              )}
            </div>
          ))}
        </div>
      )}
      {feeQuote && feeQuote.expired_secs != null && feeQuote.expired_secs >= 1800 && (
        <div className="mb-2 p-2 bg-amber-500/10 border border-amber-500/30 rounded text-xs text-amber-300">
          {'Transactor fee quote expired ' + fmtSpan(feeQuote.expired_secs) + ' ago — settlements are refused network-wide until Mysterium fixes it; nothing to fix on this node.'}
        </div>
      )}
      {isRateLimited && (
        <div className="mb-2 p-2 bg-red-500/10 border border-red-500/30 rounded text-xs text-red-300">
          ⚠ Identity API rate-limited — blockchain data unavailable. Showing cached session tokens only.
          Daily/weekly/monthly paused until API recovers. No snapshot recorded during this period.
        </div>
      )}
      {/* v1.4.86: only when the identity API really did not answer. Zero unsettled and
          zero session tokens is what a new node looks like. Older backends do not
          send identity_reachable: keep their behaviour. */}
      {!isRateLimited && (earnings?.identity_reachable === false
        || (earnings?.identity_reachable === undefined && safeEarnings.unsettled <= 0 && safeEarnings.session_total <= 0)) && (
        <div className="mb-2 p-2 bg-amber-500/10 border border-amber-500/30 rounded text-xs text-amber-300">
          ⚠ Identity API unavailable. Check node connectivity.
        </div>
      )}
      {!isRateLimited && earnings?.identity_reachable === true && safeEarnings.unsettled <= 0
        && safeEarnings.session_total <= 0 && Number(safeEarnings.lifetime || 0) <= 0 && (
        <div className="mb-2 p-2 bg-slate-700/30 border border-slate-600/40 rounded text-xs text-slate-400">
          No earnings yet — normal for a new node. They appear after its first paid sessions.
        </div>
      )}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 sm:gap-4 text-xs mb-2 pb-3 border-b border-slate-600/40">
        <div>
          <div className="text-slate-400">{isTracked ? 'Daily' : isRateLimited ? 'Session (cached)' : 'Session tokens (30d)'}</div>
          {isTracked
            ? earningLabel(safeEarnings.daily)
            : isRateLimited
              ? <span className="text-amber-400 font-semibold">{safeEarnings.session_total != null ? safeEarnings.session_total.toFixed(4) : '—'}</span>
              : <span className="text-emerald-300 font-semibold">{safeEarnings.session_total != null ? safeEarnings.session_total.toFixed(4) : '—'}</span>
          }
          {mystPrice?.eur != null && isTracked && safeEarnings.daily != null && (
            <div className="text-[10px] text-slate-600 mt-0.5">≈ €{(safeEarnings.daily * mystPrice.eur).toFixed(3)}</div>
          )}
          {isTracked && missedLine(missed?.daily)}
        </div>
        <div>
          <div className="text-slate-400">Weekly</div>
          {earningLabel(isTracked ? safeEarnings.weekly : null)}
          {mystPrice?.eur != null && isTracked && safeEarnings.weekly != null && (
            <div className="text-[10px] text-slate-600 mt-0.5">≈ €{(safeEarnings.weekly * mystPrice.eur).toFixed(3)}</div>
          )}
          {isTracked && missedLine(missed?.weekly)}
        </div>
        <div>
          <div className="text-slate-400">Monthly</div>
          {earningLabel(isTracked ? safeEarnings.monthly : null)}
          {mystPrice?.eur != null && isTracked && safeEarnings.monthly != null && (
            <div className="text-[10px] text-slate-600 mt-0.5">≈ €{(safeEarnings.monthly * mystPrice.eur).toFixed(3)}</div>
          )}
          {isTracked && missedLine(missed?.monthly)}
        </div>
      </div>
      <div className="flex items-center gap-2 text-xs text-slate-500 mb-2">
        <span className={`px-1.5 py-0.5 rounded font-semibold uppercase tracking-wider whitespace-nowrap ${
          notCredited
            ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40'
            : isTracked
            ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/30'
            : isRateLimited
              ? 'bg-red-500/20 text-red-400 border border-red-500/30'
              : 'bg-amber-500/20 text-amber-400 border border-amber-500/30'
        }`}>{notCredited ? 'NOT CREDITED' : isTracked ? 'TRACKED' : isRateLimited ? 'RATE LIMITED' : 'BUILDING HISTORY'}</span>
        <span className={notCredited ? 'text-slate-300' : ''}>{notCredited
          ? `The node recorded ${Number(missed.total || 0).toFixed(4)} MYST in ${missed.sessions || 0} paid sessions since ${String(missed.since || '').slice(0, 10)} (last one ${String(missed.last_paid_at || '').slice(0, 10)}), but its earnings total has not risen since. Whether they are still paid out is decided by the payment server (Hermes), not by the toolkit.`
          : isTracked
          ? 'Daily/weekly/monthly from balance history'
          : isRateLimited
            ? 'Identity API blocked — history paused, no bad data recorded'
            : 'Daily after 24h · Weekly after 7d · Monthly after 30d'
        }</span>
      </div>
    </div>
  );
};

const SettlementHistoryCard = ({ backendUrl, authHeaders }) => {
  const [data, setData]           = useState(null);
  const [loading, setLoading]     = useState(false);
  const [error, setError]         = useState(null);
  const [open, setOpen]           = useState(false);
  const [mystPrice, setMystPrice] = useState(null);

  const load = () => {
    if (!backendUrl || loading) return;
    setLoading(true);
    setError(null);
    fetch(`${backendUrl}/settle/history`, { headers: authHeaders || {} })
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(d => { setData(d); setLoading(false); })
      .catch(e => { setError(e.message); setLoading(false); });
  };

  useEffect(() => {
    if (backendUrl) {
      load();
      // Fetch MYST price for wallet value display — local backend, see localBase()
      fetch(`${localBase(backendUrl)}/myst-price`, { headers: authHeaders || {} })
        .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
        .then(d => { if (d.usd || d.eur) setMystPrice(d); })
        .catch(e => console.warn('myst-price fetch failed:', e.message));
    }
  }, [backendUrl]);

  // v1.4.85: the backend answers at once and refreshes the Polygon data in the
  // background. Ask again while it does — at most six times, four seconds apart —
  // so the card fills in by itself instead of waiting for a click on ↻.
  const walletPollsRef = useRef(0);
  useEffect(() => {
    if (!data?.wallet_refreshing) { walletPollsRef.current = 0; return; }
    if (walletPollsRef.current >= 6) return;
    const t = setTimeout(() => { walletPollsRef.current += 1; load(); }, 4000);
    return () => clearTimeout(t);
  }, [data]);

  // Prefer on-chain transactions (Polygonscan) over TequilAPI settlements.
  // Show only incoming transfers (actual settlements into the wallet); outgoing
  // transfers — e.g. moving MYST out to another wallet to top up a service — are not
  // settlements and would otherwise distort the list and count.
  const onchainTxs    = (data?.onchain_txs || []).filter(t => t.direction === 'in');
  const hasOnchain    = onchainTxs.length > 0;
  const displayTxs    = hasOnchain ? onchainTxs : (data?.settlements || []);
  const totalDisplay  = hasOnchain ? (data?.total_onchain || 0) : (data?.total_settled || 0);
  const txSource      = hasOnchain ? 'on-chain (Polygonscan)' : 'TequilAPI settle history';
  // v1.4.84: say why Polygon data is old or missing. Etherscan sometimes hangs; the
  // backend then keeps the last good list and reports the reason.
  const etherscanWhy  = (r) => r === 'no_key' ? 'add polygonscan_api_key to setup.json'
    : r === 'rate_limit' ? 'Etherscan rate limit — try again in a few minutes'
    : r === 'timeout' ? 'Etherscan not responding — try again later'
    : 'Etherscan request failed — try again later';
  const onchainAsOf   = data?.onchain_as_of
    ? new Date(data.onchain_as_of * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : null;
  const onchainNote   = data?.onchain_error
    ? (hasOnchain && onchainAsOf
        ? `as of ${onchainAsOf} — ${etherscanWhy(data.onchain_error)}`
        : etherscanWhy(data.onchain_error))
    : null;
  const txCount       = hasOnchain ? onchainTxs.length : (data?.settlements?.length || 0);
  const walletBalance = data?.wallet_balance;
  const beneficiary   = data?.beneficiary || '';
  const shortBen      = beneficiary
    ? `${beneficiary.slice(0, 8)}...${beneficiary.slice(-6)}`
    : '';
  const polyWalletUrl = data?.polygonscan_wallet;
  const hasData       = data !== null;
  const rewardsTxs    = data?.rewards_txs || [];
  const totalRewards  = data?.total_rewards || 0;

  return (
    <div className="mb-6 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-slate-300 tracking-wide">On-Chain Wallet</h3>
        <div className="flex gap-2">
          <button onClick={load} disabled={loading}
            className="text-[10px] text-slate-600 hover:text-slate-300 px-2 py-1 rounded border border-slate-700 hover:border-slate-500 transition disabled:opacity-40"
            title="Refresh wallet balance">
            {loading ? '⟳' : '↻'}
          </button>
          <button onClick={() => setOpen(o => !o)}
            className="text-[10px] text-slate-500 hover:text-slate-300 px-2 py-1 rounded border border-slate-700 hover:border-slate-500 transition">
            {open ? 'Hide history' : `Show history (${txCount})`}
          </button>
        </div>
      </div>

      {/* Wallet balance + address */}
      <div className="grid grid-cols-2 gap-3 text-xs mb-3">
        <div>
          <div className="text-slate-500 mb-0.5">MYST balance on Polygon</div>
          {loading && !hasData
            ? <div className="text-slate-600 text-xs">loading…</div>
            : walletBalance != null
              ? <>
                  <div className="text-emerald-300 font-bold text-lg">{walletBalance.toFixed(4)} <span className="text-xs text-slate-500">MYST</span></div>
                  {mystPrice?.eur != null && (
                    <div className="text-slate-400 text-xs mt-0.5">
                      ≈ <span className="text-slate-300 font-semibold">€{(walletBalance * mystPrice.eur).toFixed(2)}</span>
                      <span className="text-slate-600 ml-1">/ ${(walletBalance * mystPrice.usd).toFixed(2)}</span>
                    </div>
                  )}
                  {/* v1.4.89: MystNodes rewards give holding points from 100 MYST in the
                      wallet connected to the MystNodes account (help.mystnodes.com). */}
                  <div className="text-[10px] text-slate-600 mt-0.5"
                       title="MystNodes rewards: holding points need at least 100 MYST in the wallet connected to your MystNodes account. This is the node's payout wallet; it counts only if it is that wallet.">
                    {walletBalance >= 100 ? '✓ 100 MYST or more' : 'under 100 MYST'} — the holding minimum for MystNodes rewards
                  </div>
                </>
              : hasData
                ? <div className="text-slate-500 text-xs">
                    unavailable
                    <span className="block text-slate-700 text-[10px]">{data?.wallet_refreshing ? 'loading Polygon data…' : etherscanWhy(data?.wallet_error)}</span>
                    {beneficiary && (
                      <a href={polyWalletUrl || `https://polygonscan.com/token/0x1379e8886a944d2d9d440b3d88df536aea08d9f3?a=${beneficiary}`}
                        target="_blank" rel="noreferrer"
                        className="text-cyan-600 hover:text-cyan-400 text-[10px]">View on Polygonscan ↗</a>
                    )}
                  </div>
                : <div className="text-slate-600 text-xs">—</div>
          }
        </div>
        <div>
          <div className="text-slate-500 mb-0.5">Beneficiary wallet</div>
          {beneficiary
            ? <div className="font-mono text-[10px] text-cyan-400 break-all">
                {shortBen}
                {polyWalletUrl && (
                  <a href={polyWalletUrl} target="_blank" rel="noreferrer"
                    className="ml-1 text-slate-500 hover:text-cyan-300 transition">↗</a>
                )}
              </div>
            : <div className="text-slate-600 text-xs">—</div>
          }
        </div>
      </div>

      {/* Total settled summary */}
      {data && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500 mb-3 pb-3 border-b border-slate-700/40">
          <span>{txCount} transactions</span>
          <span>·</span>
          <span>Total: <span className="text-emerald-300 font-semibold">{totalDisplay.toFixed(4)} MYST</span></span>
          <span className="text-slate-700">({txSource})</span>
          {onchainNote && <span className="text-amber-500/80 text-[10px]">{onchainNote}</span>}
          {data?.wallet_refreshing && <span className="text-slate-600 text-[10px]">updating Polygon data…</span>}
        </div>
      )}

      {/* Network Rewards section */}
      {rewardsTxs.length > 0 && (
        <div className="mt-3 mb-2 px-3 py-2.5 rounded border bg-violet-500/5 border-violet-500/20">
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-xs font-semibold text-violet-300">Network Rewards</span>
            <span className="text-xs font-semibold text-violet-300">{totalRewards.toFixed(4)} MYST</span>
          </div>
          <p className="text-[10px] text-slate-500 mb-2">
            Incoming MYST from the MystNodes monthly reward pool. Based on Polygon
            transaction history. Accurate even if wallet was emptied.
          </p>
          <div className="space-y-1 max-h-32 overflow-y-auto">
            {rewardsTxs.map((tx, i) => (
              <div key={i} className="flex items-center justify-between text-[10px] text-slate-400">
                <span className="text-slate-600">{tx.date}</span>
                <span className="text-violet-300 font-semibold">+{tx.amount_myst.toFixed(4)} MYST</span>
                <span className="text-slate-700 font-mono">{tx.from ? `${tx.from.slice(0,8)}…` : '—'}</span>
                {tx.polygonscan_url && (
                  <a href={tx.polygonscan_url} target="_blank" rel="noopener noreferrer"
                    className="text-slate-600 hover:text-violet-400 transition">↗</a>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Settlement history table */}
      {open && (
        <div className="space-y-1 max-h-64 overflow-y-auto pr-1">
          {displayTxs.length === 0 && (
            <div className="text-xs text-slate-600 text-center py-4">
              {data
                ? (data.onchain_error || data.wallet_error === 'no_key'
                    ? `No transactions found — ${etherscanWhy(data.onchain_error || data.wallet_error)}`
                    : 'No transactions found')
                : 'Loading…'}
            </div>
          )}
          {displayTxs.length > 0 && !hasOnchain && displayTxs.every(t => (t.amount_myst || 0) === 0) && (
            <div className="text-xs text-slate-600 mt-2 pt-2 border-t border-slate-700/30">
              ⚠ TequilAPI returns 0.0000 for these entries — this is normal for fee-only settlements.
              Add <code className="bg-slate-800 px-1 rounded">polygonscan_api_key</code> to <code className="bg-slate-800 px-1 rounded">config/setup.json</code> to see real on-chain amounts.
            </div>
          )}
          {displayTxs.map((tx, i) => {
            // Support both on-chain (date, direction) and TequilAPI (settled_at, error) format
            const dateStr    = tx.date || tx.settled_at || '—';
            const amtMyst    = tx.amount_myst || 0;
            const txHash     = tx.tx_hash || '';
            const polyUrl    = tx.polygonscan_url || (txHash ? `https://polygonscan.com/tx/${txHash}` : null);
            const isIn       = tx.direction === 'in' || !tx.direction;
            const hasError   = !!tx.error;
            const isZeroAmt  = amtMyst === 0 && !hasError;
            return (
              <div key={i} className={`flex items-center gap-2 text-xs py-1.5 border-b border-slate-700/20 last:border-0 ${hasError ? 'opacity-50' : ''} ${isZeroAmt ? 'opacity-40' : ''}`}>
                <div className="text-slate-500 w-36 flex-shrink-0">{dateStr}</div>
                <div className={`font-semibold w-24 ${hasError ? 'text-red-400' : isZeroAmt ? 'text-slate-600' : isIn ? 'text-emerald-300' : 'text-amber-300'}`}>
                  {hasError ? 'Failed' : isZeroAmt ? 'fee-only' : `${isIn ? '+' : '−'}${amtMyst.toFixed(4)}`}
                </div>
                <div className="flex-1 truncate">
                  {txHash
                    ? <a href={polyUrl} target="_blank" rel="noreferrer"
                        className="font-mono text-[10px] text-cyan-400/70 hover:text-cyan-300 transition">
                        {txHash.slice(0, 10)}…{txHash.slice(-6)} ↗
                      </a>
                    : <span className="text-slate-700 text-[10px]">no tx hash</span>
                  }
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

const WireguardModeSelector = ({ backendUrl, authHeaders, isRunning, onChanged }) => {
  // v1.4.62: the mode shown is the policy of the service the node is running,
  // not a config value, and a change only reports ✓ once the node confirms it.
  const [info, setInfo] = useState(null);      // GET /services/wireguard-mode response
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);  // { ok, text }
  const [confirm, setConfirm] = useState(null); // mode pending confirmation
  const mode = info ? info.mode : null;          // 'open'|'verified'|'custom'|'off'

  const loadMode = () => {
    if (!backendUrl) return Promise.resolve();
    return fetch(`${backendUrl}/services/wireguard-mode`, { headers: authHeaders || {} })
      .then(r => r.json())
      .then(d => {
        if (d.success) setInfo(d);
        else setStatus({ ok: false, text: d.error || 'Could not read the Public mode' });
      })
      .catch(e => console.warn('/services/wireguard-mode failed:', e?.message || e));
  };

  useEffect(() => { loadMode(); }, [backendUrl]);

  // v1.4.63: when the node config would bring Public back in another mode, the
  // active button stores the running mode in the config. The service already
  // runs in that mode, so nothing restarts and no confirmation is needed.
  const canSave = !!(info && info.restart_saveable && info.restart_note);
  const applyMode = async (newMode) => {
    const saveOnly = mode === newMode;
    if (busy || (saveOnly && !canSave)) return;
    // Every real change stops or restarts the Public service, so always confirm.
    if (!saveOnly && confirm !== newMode) {
      setConfirm(newMode);
      setTimeout(() => setConfirm(c => (c === newMode ? null : c)), 5000);
      return;
    }
    setConfirm(null);
    setBusy(true);
    setStatus(null);
    try {
      const r = await fetch(`${backendUrl}/services/wireguard-mode`, {
        method: 'POST',
        headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: newMode }),
      });
      const d = await r.json();
      if (d.success) {
        setStatus({ ok: !d.warning, text: d.message || '✓' });
        if (onChanged) onChanged();
      } else {
        setStatus({ ok: false, text: d.error || 'failed' });
      }
    } catch (e) {
      setStatus({ ok: false, text: e.message });
    }
    await loadMode();
    setBusy(false);
    setTimeout(() => setStatus(null), 10000);
  };

  const modeConfig = {
    open:     { label: 'Open',     desc: 'Everyone (incl. Mysterium Dark)', color: 'emerald' },
    verified: { label: 'Verified', desc: "Mysterium's access list only — most paying Public consumers are not on it", color: 'amber' },
    off:      { label: 'Off',      desc: 'No connections',                   color: 'slate'   },
  };

  const btnCls = (m) => {
    const isActive = mode === m;
    const isPending = confirm === m;
    const c = modeConfig[m].color;
    if (isPending) return `px-3 py-1 text-xs rounded border font-semibold animate-pulse bg-red-500/20 text-red-300 border-red-500/40`;
    if (isActive) return `px-3 py-1 text-xs rounded border font-semibold bg-${c}-500/20 border-${c}-500/40` + (c === 'emerald' ? ' text-emerald-300' : c === 'amber' ? ' text-amber-300' : ' text-slate-400');
    return `px-3 py-1 text-xs rounded border font-semibold bg-slate-800/40 border-slate-700 text-slate-500 hover:text-slate-300 hover:border-slate-500 transition`;
  };

  const policyText = info && info.policies && info.policies.length ? info.policies.join(',') : 'none';

  return (
    <div className="flex flex-col gap-1.5 px-4 py-3 rounded border bg-slate-800/30 border-slate-700/50">
      <div className="flex items-start justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-semibold text-slate-200 text-sm">Public</span>
          <span className="text-[10px] text-slate-500">(wireguard)</span>
          {mode && <span className={`text-[10px] px-1.5 py-0.5 rounded border ${
            mode === 'off' ? 'text-slate-500 border-slate-600 bg-slate-800/40'
            : mode === 'verified' ? 'text-amber-400 border-amber-500/30 bg-amber-500/10'
            : mode === 'custom' ? 'text-sky-400 border-sky-500/30 bg-sky-500/10'
            : 'text-emerald-400 border-emerald-500/30 bg-emerald-500/10'
          }`}>{mode === 'off' ? 'Stopped' : 'Running'}</span>}
        </div>
        <div className="flex items-center gap-1 flex-wrap">
          {busy && <span className="text-xs text-slate-400">applying…</span>}
          {(['open','verified','off']).map(m => (
            <button key={m} onClick={() => applyMode(m)} disabled={busy}
              className={btnCls(m)}
              title={confirm === m ? 'Click again to confirm'
                : (mode === m && canSave) ? 'Store this mode in the node config — nothing restarts'
                : modeConfig[m].desc}>
              {confirm === m ? `✓ ${modeConfig[m].label}`
                : (mode === m && canSave) ? `Save ${modeConfig[m].label}` : modeConfig[m].label}
            </button>
          ))}
        </div>
      </div>
      {/* Context line — what the node is running right now */}
      <div className="text-[10px] text-slate-600 leading-relaxed">
        {mode === 'open' && '● Open — all consumers, including Mysterium Dark and 3rd party apps. Running service has no access policy.'}
        {mode === 'verified' && '● Verified — only consumers on Mysterium\'s access list. Running service has access policy "mysterium". Most paying Public consumers are not on that list: expect little or no Public income in this mode. The node\'s own web UI still describes Public as open to everyone; this card shows what the service enforces.'}
        {mode === 'custom' && `● Custom — the running service has access policy "${policyText}". Pick Open or Verified to replace it.`}
        {mode === 'off' && '● Off — the Public service is stopped. The node keeps it off after a restart.'}
        {mode === null && 'Loading…'}
      </div>
      {info && info.restart_note && (
        <div className="text-[10px] text-amber-400/80 leading-relaxed">
          ⚠ {info.restart_note}
          {canSave && mode && modeConfig[mode] && (' Click Save ' + modeConfig[mode].label + ' to store the running mode — nothing restarts.')}
        </div>
      )}
      {status && (
        <div className={`text-[10px] leading-relaxed ${status.ok ? 'text-emerald-400' : 'text-red-400'}`}>
          {status.ok ? '✓ ' : '✗ '}{status.text}
        </div>
      )}
      {confirm && (
        <div className="text-[10px] text-amber-400 mt-0.5">
          {confirm === 'off'
            ? '⚠ Stopping Public ends the Public sessions that are active now. Click Off again to proceed.'
            : `⚠ Switching to ${modeConfig[confirm].label} restarts the Public service — active Public sessions are dropped. Click ${modeConfig[confirm].label} again to proceed.`}
        </div>
      )}
    </div>
  );
};


const ServiceToggleRow = ({ svc, backendUrl, authHeaders, onToggled }) => {
  const [status, setStatus]         = useState(null);
  const [busy, setBusy]             = useState(false);
  const [confirm, setConfirm]       = useState(false);
  // Local override: after toggle, hold the new state for 30s to prevent
  // metrics refresh from flipping it back before the node has time to react
  const [localActive, setLocalActive] = useState(null);
  const localOverrideRef = useRef(null);

  const isActive = localActive !== null ? localActive : svc.is_active;

  const CORE_SERVICES = [];  // No core services — wireguard is internal, not user-toggleable
  const isCore = CORE_SERVICES.includes((svc.type || '').toLowerCase());
  const SERVICE_LABELS_TOGGLE = {
    wireguard:      'WireGuard (tunnel)',
    dvpn:           'VPN',
    public:         'Public',
    data_transfer:  'B2B VPN and data transfer',
    scraping:       'B2B Data Scraping',
    quic_scraping:  'B2B Data Scraping',
  };
  const typeLabel = svc.label || SERVICE_LABELS_TOGGLE[svc.type] || svc.type;

  const handleToggle = async () => {
    if (!backendUrl) return;
    if (isActive && !confirm) {
      setConfirm(true);
      setTimeout(() => setConfirm(false), 4000);
      return;
    }
    setConfirm(false);
    setBusy(true);
    setStatus(null);
    try {
      let resp, data;
      if (isActive) {
        if (!svc.id) { setStatus('✗ service not running'); setBusy(false); return; }
        resp = await fetch(`${backendUrl}/services/${svc.id}/stop`, {
          method: 'POST',
          headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
          body: JSON.stringify({ service_type: svc.type }),
        });
      } else {
        resp = await fetch(`${backendUrl}/services/start`, {
          method: 'POST',
          headers: { ...(authHeaders || {}), 'Content-Type': 'application/json' },
          body: JSON.stringify({ service_type: svc.type }),
        });
      }
      data = await resp.json();
      if (data.success) {
        const newState = !isActive;
        setLocalActive(newState);
        setStatus('✓ done');
        if (onToggled) onToggled();
        // Hold local override for 30s then release back to server state
        if (localOverrideRef.current) clearTimeout(localOverrideRef.current);
        localOverrideRef.current = setTimeout(() => setLocalActive(null), 30000);
      } else {
        setStatus(`✗ ${data.error}`);
      }
    } catch (e) {
      setStatus(`✗ ${e.message}`);
    }
    setBusy(false);
    setTimeout(() => setStatus(null), 5000);
  };

  return (
    <div className={`flex items-center gap-3 text-sm px-4 py-3 rounded border ${
      isActive ? 'bg-emerald-500/5 border-emerald-500/20' : 'bg-slate-900/30 border-slate-700/30'
    }`}>
      {/* Toggle switch */}
      <button
        onClick={handleToggle}
        disabled={busy}
        title={isCore && isActive ? `Warning: stopping ${typeLabel} will disconnect active consumers` : ''}
        className={`relative inline-flex h-5 w-9 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 focus:outline-none disabled:opacity-40 ${
          confirm ? 'bg-red-500 animate-pulse' : isActive ? 'bg-emerald-500' : 'bg-slate-600'
        }`}
      >
        <span className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition duration-200 ${
          isActive ? 'translate-x-4' : 'translate-x-0'
        }`} />
      </button>
      <div className="flex-1">
        <span className="font-semibold text-slate-200">{typeLabel}</span>
        {svc.type === 'scraping' && (
          <span className={`ml-2 text-[10px] px-1.5 py-0.5 rounded border ${
            svc.quicActive
              ? 'text-emerald-400 border-emerald-500/30 bg-emerald-500/10'
              : 'text-slate-500 border-slate-600 bg-slate-800/40'
          }`}>QUIC {svc.quicActive ? 'Running' : 'Stopped'}</span>
        )}
        {svc.type === 'wireguard' && !isActive && (
          <span className="ml-2 text-[10px] text-slate-500">existing connections stay active until they disconnect</span>
        )}
        {busy && <span className="ml-2 text-xs text-slate-400">…</span>}
        {confirm && <span className="ml-2 text-xs text-red-400">Click again to stop</span>}
        {status && <span className={`ml-2 text-xs ${status.startsWith('✓') ? 'text-emerald-400' : 'text-red-400'}`}>{status}</span>}
      </div>
      <span className={`text-xs px-2 py-0.5 rounded ${
        isActive
          ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
          : 'bg-slate-700/50 text-slate-400 border border-slate-600'
      }`}>{isActive ? 'Running' : 'Stopped'}</span>
    </div>
  );
};

const MetricCard = ({ icon, title, value, subtitle, color }) => {
  const colorClasses = {
    emerald: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30',
    amber: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30',
    purple: 'text-purple-400 bg-purple-500/10 border-purple-500/30',
  };

  return (
    <div className="p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur">
      <div className={`inline-block p-2 rounded mb-3 ${colorClasses[color]}`}>
        {icon}
      </div>
      <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-2">{title}</h3>
      <div className="text-2xl font-bold mb-1">{value}</div>
      <div className="text-xs text-slate-400">{subtitle}</div>
    </div>
  );
};

const DetailCard = ({ title, value, subtitle, icon }) => {
  return (
    <div className="min-w-[140px] flex-1 p-4 bg-slate-800/30 border border-slate-700 rounded-lg backdrop-blur flex items-start gap-3">
      <div className="flex-shrink-0 mt-1">{icon}</div>
      <div className="flex-1 min-w-0">
        <h3 className="text-xs font-semibold text-slate-300 tracking-wide mb-1">{title}</h3>
        <div className="text-xl font-bold">{value}</div>
        {subtitle && <div className="text-xs text-slate-400 mt-1 truncate">{subtitle}</div>}
      </div>
    </div>
  );
};

const formatUptime = (uptime) => {
  // Handle string format from TequilAPI (e.g., "16h26m41.464696505s")
  if (typeof uptime === 'string') {
    const dayMatch = uptime.match(/(\d+)d/);
    const hourMatch = uptime.match(/(\d+)h/);
    const minMatch = uptime.match(/(\d+)m/);

    const days = dayMatch ? parseInt(dayMatch[1]) : 0;
    const hours = hourMatch ? parseInt(hourMatch[1]) : 0;
    const mins = minMatch ? parseInt(minMatch[1]) : 0;

    if (days > 0) return `${days}d ${hours}h`;
    if (hours > 0) return `${hours}h ${mins}m`;
    if (mins > 0) return `${mins}m`;
    return uptime || '0s';
  }

  // Handle numeric seconds
  const seconds = parseInt(uptime) || 0;
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
  return `${Math.floor(seconds / 86400)}d ${Math.floor((seconds % 86400) / 3600)}h`;
};

export { ErrorBoundary };
export default MysteriumDashboard;
