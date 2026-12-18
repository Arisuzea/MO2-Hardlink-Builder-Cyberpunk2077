import html as _html
import json
from collections import defaultdict
from pathlib import Path
from datetime import datetime


def _esc(value):
    """HTML-escape any value for safe embedding in markup."""
    return _html.escape(str(value), quote=True)


# Column indexes of the per-mod counters used by the Summary view.
_T, _HL, _CP, _FA, _DE, _OV, _EX, _UN = range(8)


_CSS = """
    :root {
        color-scheme: light;
        --canvas: #f1f5fa; --surface: #ffffff; --subtle: #f6f8fc; --hover: #edf2f9;
        --text: #17243a; --muted: #4c5d73; --line: #d7e0eb; --control: #a9b9cd;
        --accent: #1d4f95; --accent-text: #ffffff; --focus: #2563eb;
        --success: #156047; --danger: #a12638; --warning: #875010; --override: #6c3a94;
        --info: #1e5689; --danger-bg: #fdf1f3; --warning-bg: #fff7e6;
    }
    :root[data-theme="dark"] {
        color-scheme: dark;
        --canvas: #111827; --surface: #1a2537; --subtle: #202d41; --hover: #26364e;
        --text: #f1f5fb; --muted: #b6c4d8; --line: #34445b; --control: #596d88;
        --accent: #a9cdff; --accent-text: #122238; --focus: #93c5fd;
        --success: #8cdbb5; --danger: #ffaab4; --warning: #ffd08c; --override: #e0b8ff;
        --info: #a9cdff; --danger-bg: #34242f; --warning-bg: #332d25;
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    body { margin: 0; background: var(--canvas); color: var(--text); font: 15px/1.45 "Segoe UI", system-ui, sans-serif; }
    .container { width: min(1440px, calc(100% - 64px)); margin: 0 auto; padding: 40px 0 48px; }
    .header { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; flex-wrap: wrap; margin-bottom: 24px; }
    h1 { margin: 0 0 6px; font-size: clamp(27px, 3.4vw, 38px); letter-spacing: -.035em; line-height: 1.2; }
    h2 { margin: 0 0 12px; font-size: 21px; letter-spacing: -.025em; }
    .metadata, .note { color: var(--muted); margin: 0; }
    .stats-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 12px; margin: 0 0 20px; }
    .stat-card { margin: 0; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 14px; }
    .stat-card dt { color: var(--muted); font-size: 13px; font-weight: 600; }
    .stat-card dd { margin: 4px 0 0; font-size: clamp(23px, 2.4vw, 30px); font-weight: 700; font-variant-numeric: tabular-nums; }
    .notice { border: 1px solid var(--line); border-radius: 10px; background: var(--subtle); padding: 12px 16px; margin-bottom: 16px; overflow-wrap: anywhere; }
    .notice h2 { font-size: 16px; margin: 0; }
    .notice ul { margin: 6px 0 0; padding-left: 20px; }
    .notice.warning { background: var(--warning-bg); color: var(--warning); }
    .notice.error { background: var(--danger-bg); color: var(--danger); }
    .workspace { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; padding: 20px; }
    .mode-bar { display: flex; gap: 6px; margin-bottom: 16px; }
    .theme-picker { display: flex; gap: 4px; padding: 4px; background: var(--surface); border: 1px solid var(--line); border-radius: 10px; }
    .control, .search-box { font: inherit; color: var(--text); background: var(--surface); border: 1px solid var(--control); border-radius: 7px; }
    .control { padding: 6px 11px; cursor: pointer; white-space: nowrap; }
    .control:hover:not(:disabled) { background: var(--hover); }
    .control[aria-pressed="true"], .control[aria-current="page"] { color: var(--accent-text); background: var(--accent); border-color: var(--accent); }
    .control:disabled { opacity: .55; cursor: default; }
    .theme-picker .control { padding: 4px 12px; border-color: transparent; }
    .mode-bar .control { min-width: 96px; font-weight: 600; }
    :where(button, input, .table-wrap):focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
    .search-box { width: 100%; max-width: 370px; min-width: 0; padding: 8px 10px; }
    .search-box::placeholder { color: var(--muted); }
    .search-row, .filter-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 12px; }
    .filter-bar .control { font-size: 13px; }
    .nav-bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin: 12px 0; }
    .pagination-info { color: var(--muted); font-size: 13px; }
    .page-controls, #pageNumbers { display: flex; flex-wrap: wrap; gap: 4px; }
    .page-controls .control { font-size: 13px; }
    .table-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 9px; }
    table { width: 100%; min-width: 780px; border-collapse: collapse; table-layout: fixed; }
    th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--line); }
    th { background: var(--subtle); color: var(--muted); font-size: 13px; font-weight: 650; }
    td { font-size: 13px; overflow-wrap: anywhere; }
    tbody tr:hover { background: var(--hover); }
    tbody tr:last-child td { border-bottom: 0; }
    #summaryTable :is(th, td):not(:first-child) { text-align: right; font-variant-numeric: tabular-nums; }
    #summaryTable tbody tr[data-mod] { cursor: pointer; }
    #summaryTable tfoot td { background: var(--subtle); font-weight: 650; border-top: 1px solid var(--line); border-bottom: 0; }
    #summaryTable .empty { text-align: left; }
    .text-button { font: inherit; font-weight: inherit; color: inherit; padding: 0; background: transparent; border: 0; text-align: inherit; cursor: pointer; }
    .text-button:hover { text-decoration: underline; }
    .mod-button { color: var(--accent); }
    .empty, .zero { color: var(--muted); }
    .empty { padding: 20px 12px; }
    .note { font-size: 13px; margin-top: 10px; }
    .status { display: inline-block; font-weight: 650; }
    .status-success { color: var(--success); }
    .status-failed { color: var(--danger); }
    .status-deleted, .status-excluded { color: var(--warning); }
    .status-override { color: var(--override); }
    .status-unchanged { color: var(--info); }
    .method-tag { display: inline-block; color: var(--muted); background: var(--subtle); border: 1px solid var(--line); border-radius: 5px; padding: 1px 6px; }
    @media (max-width: 970px) { .stats-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
    @media (max-width: 570px) {
        .container { width: calc(100% - 24px); padding-top: 22px; }
        .workspace { padding: 12px; }
        .stats-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }
"""


_VIEWS_HTML = """
    <section class="workspace" aria-label="Deployment results">
        <div class="mode-bar" role="group" aria-label="Report view">
            <button type="button" class="control" id="mode-summary" aria-pressed="true" aria-controls="view-summary" onclick="showMode('summary')">Summary</button>
            <button type="button" class="control" id="mode-details" aria-pressed="false" aria-controls="view-details" onclick="showMode('details')">Details</button>
        </div>
        <div id="view-summary">
            <div class="search-row">
                <input type="search" id="summarySearch" class="search-box" aria-label="Search mods" placeholder="Search mods">
            </div>
            <div class="table-wrap" tabindex="0" role="region" aria-label="Results by mod">
                <table id="summaryTable" aria-label="Results by mod">
                    <thead><tr id="summaryHead"></tr></thead>
                    <tbody id="summaryBody"></tbody>
                    <tfoot id="summaryFoot"></tfoot>
                </table>
            </div>
            <p id="summaryNote" class="note" hidden>Update totals include files that needed no changes.</p>
        </div>
        <div id="view-details" hidden>
            <div class="search-row">
                <input type="search" id="searchInput" class="search-box" aria-label="Search files or reasons" placeholder="Search files or reasons">
                <input type="search" id="modFilter" class="search-box" list="modList" aria-label="Filter by mod" placeholder="Filter by mod">
                <datalist id="modList"></datalist>
                <button type="button" class="control" onclick="clearModFilter()">Clear mod</button>
            </div>
            <div class="filter-bar" id="filters" role="group" aria-label="Filter results"></div>
            <nav class="nav-bar" aria-label="Report pages">
                <div class="pagination-info" id="pageInfo" role="status"></div>
                <div class="page-controls">
                    <button type="button" class="control" id="firstBtn" onclick="goToPage(0)">First</button>
                    <button type="button" class="control" id="prevBtn" onclick="goToPage(currentPage - 1)">Previous</button>
                    <div id="pageNumbers"></div>
                    <button type="button" class="control" id="nextBtn" onclick="goToPage(currentPage + 1)">Next</button>
                    <button type="button" class="control" id="lastBtn" onclick="goToPage(pageCount() - 1)">Last</button>
                </div>
            </nav>
            <div class="table-wrap" tabindex="0" role="region" aria-label="File results">
                <table id="reportTable" aria-label="File results">
                    <thead><tr>
                        <th scope="col" style="width: 33%">File</th>
                        <th scope="col" style="width: 19%">Mod</th>
                        <th scope="col" style="width: 12%">Status</th>
                        <th scope="col" style="width: 10%">Method</th>
                        <th scope="col" style="width: 26%">Reason</th>
                    </tr></thead>
                    <tbody id="tableBody"></tbody>
                </table>
            </div>
        </div>
    </section>
"""


_JS_BODY = """
    const PAGE_SIZE = 200;
    const number = n => n.toLocaleString();
    const byId = id => document.getElementById(id);
    const columns = ['Mod', 'Total', 'Hardlinks', 'Copies', 'Failed', 'Deleted', 'Overrides', 'Excluded', 'Unchanged'];
    const categories = ['failed', 'success', 'unchanged', 'excluded', 'override', 'deleted'];
    const labels = ['Failed', 'Deployed', 'Unchanged', 'Excluded', 'Override', 'Deleted'];
    const methods = ['Hardlink', 'Copy', '—', 'Unlink'];
    const filters = ['all', 'success', 'deleted', 'failed', 'unchanged', 'excluded', 'override', 'hardlink', 'copy'];
    const filterLabels = ['All', 'Deployed', 'Deleted', 'Failed', 'Unchanged', 'Excluded', 'Overrides', 'Hardlinks', 'Copies'];
    let currentPage = 0;
    let currentFilter = 'all';
    let filteredData = DATA;
    let exactMod = false;
    let sumSort = {col: 4, dir: -1};
    let searchTimer;

    function esc(value) {
        return String(value).replace(/[&<>"']/g, c => (
            {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    }

    function setTheme(theme) {
        document.documentElement.dataset.theme = theme;
        byId('theme-light').setAttribute('aria-pressed', theme === 'light');
        byId('theme-dark').setAttribute('aria-pressed', theme === 'dark');
    }

    function showMode(mode) {
        for (const name of ['summary', 'details']) {
            byId('view-' + name).hidden = name !== mode;
            byId('mode-' + name).setAttribute('aria-pressed', name === mode);
        }
    }

    function sortSummary(col) {
        sumSort = {col, dir: sumSort.col === col ? -sumSort.dir : (col === 0 ? 1 : -1)};
        renderSummary();
    }

    function renderSummary() {
        const query = byId('summarySearch').value.trim().toLowerCase();
        const rows = SUMMARY.filter(row => row[0].toLowerCase().includes(query));
        const {col, dir} = sumSort;
        rows.sort((a, b) => {
            const primary = col === 0 ? a[0].localeCompare(b[0]) : a[col] - b[col];
            return (primary * dir) || (b[1] - a[1]) || a[0].localeCompare(b[0]);
        });
        const totals = new Array(8).fill(0);
        const accents = {4: 'failed', 5: 'deleted', 6: 'override', 7: 'excluded', 8: 'unchanged'};
        byId('summaryBody').innerHTML = rows.map(row => {
            const mod = esc(row[0]);
            const values = row.slice(1).map((count, i) => {
                totals[i] += count;
                const color = count ? 'status-' + (accents[i + 1] || 'neutral') : 'zero';
                return `<td class="${color}">${number(count)}</td>`;
            }).join('');
            return `<tr data-mod="${mod}"><td><button type="button" class="text-button mod-button">${mod}</button></td>${values}</tr>`;
        }).join('') || '<tr><td colspan="9" class="empty">No matching mods.</td></tr>';
        byId('summaryFoot').innerHTML = rows.length ? `<tr><td>${number(rows.length)} ${rows.length === 1 ? 'mod' : 'mods'}</td>${totals.map(count => `<td>${number(count)}</td>`).join('')}</tr>` : '';
        columns.forEach((label, i) => {
            const th = byId('sh-' + i);
            const button = th.firstElementChild;
            th.removeAttribute('aria-sort');
            if (i === col) th.setAttribute('aria-sort', dir === 1 ? 'ascending' : 'descending');
            button.textContent = label + (i === col ? (dir === 1 ? ' ↑' : ' ↓') : '');
        });
    }

    function recompute() {
        clearTimeout(searchTimer);
        const mod = byId('modFilter').value.trim().toLowerCase();
        const query = byId('searchInput').value.trim().toLowerCase();
        const category = categories.indexOf(currentFilter);
        const method = ['hardlink', 'copy'].indexOf(currentFilter);
        filteredData = DATA.filter(([file, cat, how, owner, reason]) => {
            if (category !== -1 && category !== cat) return false;
            if (method !== -1 && method !== how) return false;
            const name = owner.toLowerCase();
            if (mod && !(exactMod ? name === mod : name.includes(mod))) return false;
            return !query || file.toLowerCase().includes(query) || reason.toLowerCase().includes(query);
        });
        goToPage(0);
    }

    function applyFilter(filter) {
        currentFilter = filter;
        for (const name of filters) byId('filter-' + name).setAttribute('aria-pressed', name === filter);
        recompute();
    }

    function goToMod(name) {
        byId('modFilter').value = name;
        byId('searchInput').value = '';
        exactMod = true;
        showMode('details');
        applyFilter('all');
        byId('modFilter').focus();
    }

    function clearModFilter() {
        byId('modFilter').value = '';
        exactMod = false;
        recompute();
    }

    function pageCount() {
        return Math.ceil(filteredData.length / PAGE_SIZE);
    }

    function goToPage(page) {
        const total = filteredData.length;
        const pages = pageCount();
        currentPage = Math.max(0, Math.min(page, pages - 1));
        const start = currentPage * PAGE_SIZE;
        const end = Math.min(start + PAGE_SIZE, total);
        const empty = currentFilter === 'unchanged' && UNCHANGED_COUNT
            ? 'Unchanged files from Update are counted in Summary.' : 'No matching files.';
        byId('tableBody').innerHTML = filteredData.slice(start, end).map(([file, cat, how, mod, reason]) => `
            <tr>
                <td>${esc(file)}</td><td>${esc(mod)}</td>
                <td><span class="status status-${categories[cat]}">${labels[cat]}</span></td>
                <td><span class="method-tag">${methods[how]}</span></td><td>${reason ? esc(reason) : '—'}</td>
            </tr>`).join('') || `<tr><td colspan="5" class="empty">${empty}</td></tr>`;
        byId('pageInfo').textContent = total ? `${number(start + 1)}–${number(end)} of ${number(total)} files` : '0 files';
        byId('firstBtn').disabled = byId('prevBtn').disabled = currentPage === 0;
        byId('lastBtn').disabled = byId('nextBtn').disabled = currentPage >= pages - 1;
        const firstButton = Math.max(0, Math.min(currentPage - 2, pages - 5));
        let buttons = '';
        for (let i = firstButton; i < Math.min(pages, firstButton + 5); i++) {
            const active = i === currentPage ? ' aria-current="page"' : '';
            buttons += `<button type="button" class="control" aria-label="Page ${i + 1}"${active} onclick="goToPage(${i}); byId('pageNumbers').querySelector('[aria-current]').focus()">${number(i + 1)}</button>`;
        }
        byId('pageNumbers').innerHTML = buttons;
    }

    byId('summaryHead').innerHTML = columns.map((label, col) =>
        `<th scope="col" id="sh-${col}"${col === 0 ? ' style="width: 28%"' : ''}><button type="button" class="text-button" onclick="sortSummary(${col})">${label}</button></th>`).join('');
    byId('summaryNote').hidden = !UNCHANGED_COUNT;
    byId('summarySearch').addEventListener('input', renderSummary);
    byId('summaryBody').addEventListener('click', event => {
        const row = event.target.closest('tr[data-mod]');
        if (row) goToMod(row.dataset.mod);
    });
    byId('filters').innerHTML = filters.map((name, i) =>
        `<button type="button" class="control" id="filter-${name}" aria-pressed="${i === 0}" onclick="applyFilter('${name}')">${filterLabels[i]}</button>`).join('');
    byId('modList').innerHTML = SUMMARY.map(r => '<option value="' + esc(r[0]) + '"></option>').join('');
    byId('modFilter').addEventListener('input', () => { exactMod = false; queueSearch(); });
    byId('searchInput').addEventListener('input', queueSearch);
    function queueSearch() {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(recompute, 120);
    }
    renderSummary();
    goToPage(0);
"""


def _json_for_script(data):
    """Serialize data for an inline script in the standalone report."""
    return json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")


def _method_id(method):
    if method == "hardlink":
        return 0
    if "copy" in method:
        return 1
    return 3 if method == "unlink" else 2


class ReportGenerator:
    def __init__(self, manifest_path, report_path, output_html):
        self.manifest_path = Path(manifest_path)
        self.report_path = Path(report_path)
        self.output_html = Path(output_html)

    def generate(self, verification_results=None, override_results=None,
                 build_strategy=None, launcher_type=None, base_failures=()):
        """Generate a self-contained build report with per-mod and per-file views."""
        if self.report_path.is_file():
            execution = json.loads(self.report_path.read_text(encoding="utf-8"))
        else:
            execution = {}
        manifest = {}
        if self.manifest_path.is_file():
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            manifest = manifest.get("mapping", manifest) if isinstance(manifest, dict) else {}
            if not isinstance(manifest, dict):
                manifest = {}

        # File rows hold the path, category, method, mod name and reason.
        groups = [[] for _ in range(6)]
        for target, reason in base_failures:
            groups[0].append([target, 0, 2, "Base game", reason])
        for target, entry in execution.items():
            status = entry.get("status", "")
            category = entry.get("category", "")
            reason = entry.get("reason") or ""
            if "FAIL" in status:
                cat = 0
                reason = reason or entry.get("error") or "Deployment failed."
            elif status == "DELETED":
                cat = 5
            elif category == "Override":
                cat = 4
            elif category == "Excluded" or status == "EXCLUDED":
                cat = 3
                reason = reason or "Excluded by a filter."
            elif category == "Unchanged" or status == "SKIPPED_UNCHANGED":
                cat = 2
            else:
                cat = 1
            groups[cat].append([
                target, cat, _method_id(entry.get("method") or ""),
                str(entry.get("mod") or "Unknown"), str(reason),
            ])

        for entry in (override_results or {}).get("files", []):
            cat = 4 if entry.get("category") == "Override" else 0
            groups[cat].append([
                entry.get("path", "?"), cat, _method_id(entry.get("method") or ""),
                str(entry.get("mod") or "standalone_generated_files"),
                str(entry.get("reason") or ("Generated file." if cat == 4 else "Override failed.")),
            ])

        details = [row for cat in (0, 5, 4, 1, 3, 2) for row in groups[cat]]
        stats = defaultdict(lambda: [0] * 8)
        for _, cat, method, mod, _ in details:
            counts = stats[mod]
            counts[_T] += 1
            if cat in (1, 4):
                if method == 0:
                    counts[_HL] += 1
                elif method == 1:
                    counts[_CP] += 1
            if cat != 1:
                counts[(_FA, _T, _UN, _EX, _OV, _DE)[cat]] += 1

        # Update only records the files it deployed, deleted or otherwise processed.
        unchanged = 0
        if build_strategy == "INCREMENTAL":
            recorded_paths = {name.lower().replace("\\", "/") for name in execution}
            for key, entry in manifest.items():
                if not isinstance(entry, dict):
                    continue
                preferred = str(entry.get("preferred_path") or key).lower().replace("\\", "/")
                if preferred in recorded_paths:
                    continue
                counts = stats[str(entry.get("mod_origin") or "Unknown")]
                counts[_T] += 1
                counts[_UN] += 1
                unchanged += 1

        summary = [[mod, *counts] for mod, counts in stats.items()]
        metrics = (
            ("Target files", len(manifest), ""),
            ("Deployed", len(groups[1]), "success"),
            ("Deleted", len(groups[5]), "deleted"),
            ("Unchanged", len(groups[2]) + unchanged, "unchanged"),
            ("Excluded", len(groups[3]), "excluded"),
            ("Overrides", len(groups[4]), "override"),
            ("Failed", len(groups[0]), "failed"),
        )
        cards = "\n".join(
            f'<dl class="stat-card"><dt>{label}</dt><dd class="status-{style}">{count:,}</dd></dl>'
            for label, count, style in metrics
        )
        now = datetime.now().astimezone()
        build_label = "Update" if build_strategy == "INCREMENTAL" else "Full build"
        notices = []
        if launcher_type == "BAT":
            notices.append('<aside class="notice warning">Use the generated <code>.bat</code> file to launch.</aside>')
        elif launcher_type == "None":
            notices.append('<aside class="notice warning">No standalone launcher was created.</aside>')
        verification = verification_results or {}
        warnings = []
        for name, label in (("missing", "Missing files"), ("size", "Size mismatches"), ("hash", "Hash mismatches")):
            paths = verification.get(name) or []
            if paths:
                sample = ", ".join(_esc(path) for path in paths[:4])
                extra = f" +{len(paths) - 4:,} more" if len(paths) > 4 else ""
                warnings.append(f"<li><strong>{label} ({len(paths):,})</strong> · {sample}{extra}</li>")
        if warnings:
            notices.append('<aside class="notice error"><h2>File verification</h2><ul>'
                           + "".join(warnings) + '</ul></aside>')

        html = f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Build Report | MO2 Hardlink Builder</title>
    <style>{_CSS}</style>
</head>
<body>
<main class="container">
    <header class="header">
        <div>
            <h1>Build report</h1>
            <p class="metadata">MO2 Hardlink Builder · {build_label} · <time datetime="{now.isoformat()}">{now:%d %b %Y, %H:%M}</time></p>
        </div>
        <div class="theme-picker" role="group" aria-label="Color theme">
            <button type="button" class="control" id="theme-light" aria-pressed="true" onclick="setTheme('light')">Light</button>
            <button type="button" class="control" id="theme-dark" aria-pressed="false" onclick="setTheme('dark')">Dark</button>
        </div>
    </header>
    <section class="stats-grid" aria-label="Build totals">{cards}</section>
    {''.join(notices)}
    {_VIEWS_HTML}
</main>
<script>
const SUMMARY = {_json_for_script(summary)};
const DATA = {_json_for_script(details)};
const UNCHANGED_COUNT = {unchanged};
{_JS_BODY}
</script>
</body>
</html>
"""
        self.output_html.write_text(html, encoding="utf-8")
