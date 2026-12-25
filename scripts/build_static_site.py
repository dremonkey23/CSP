from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from csp_radar.dashboard import build_payload, list_reports


def make_static_html(source: str) -> str:
    html = source
    html = html.replace(
        "    async function loadReports() {\n",
        "    const RAW_PAGES_ROOT = 'https://raw.githubusercontent.com/dremonkey23/CSP/gh-pages/';\n"
        "    let dataSource = 'dashboard';\n\n"
        "    async function fetchFreshStatic(path) {\n"
        "      const stamp = Date.now();\n"
        "      const urls = [\n"
        "        { source: 'live branch', url: RAW_PAGES_ROOT + path + '?v=' + stamp },\n"
        "        { source: 'dashboard', url: path + '?v=' + stamp },\n"
        "      ];\n"
        "      const attempts = await Promise.all(urls.map(async candidate => {\n"
        "        try {\n"
        "          const res = await fetch(candidate.url, { cache: 'no-store' });\n"
        "          if (!res.ok) throw new Error('HTTP ' + res.status);\n"
        "          return { ...candidate, data: await res.json() };\n"
        "        } catch (error) {\n"
        "          return { ...candidate, error };\n"
        "        }\n"
        "      }));\n"
        "      const valid = attempts.filter(candidate => candidate.data);\n"
        "      if (!valid.length) {\n"
        "        throw attempts[0].error || attempts[1].error || new Error('Failed loading dashboard data');\n"
        "      }\n"
        "      const timestamp = candidate => {\n"
        "        const data = candidate.data;\n"
        "        return String(Array.isArray(data) ? (data[0]?.updated_at || '') : (data.updated_at || ''));\n"
        "      };\n"
        "      valid.sort((a, b) => timestamp(b).localeCompare(timestamp(a)));\n"
        "      const selected = valid[0];\n"
        "      dataSource = selected.source;\n"
        "      return { ok: true, json: async () => selected.data };\n"
        "    }\n\n"
        "    async function loadReports() {\n",
    )
    html = html.replace("fetch('/api/reports')", "fetchFreshStatic('data/reports.json')")
    html = html.replace(
        "fetch('/api/report' + qs)",
        "fetchFreshStatic(date ? 'data/report-' + encodeURIComponent(date) + '.json' : 'data/report-latest.json')",
    )
    html = html.replace(
        "setStatus('Loaded ' + payload.date);",
        "setStatus('Loaded ' + payload.date + (dataSource === 'live branch' ? ' · live branch' : ''));",
    )
    html = html.replace(
        'Private cash-secured put dashboard. Read-only. Ranks opportunity quality; cash required is metadata, not a filter.',
        'Read-only snapshot · Alpaca indicative quotes, estimated delta and IV. Earnings may be estimated or missing. Check quotes and liquidity with your broker before trading.',
    )
    # Remove any legacy backend-only scan handler if older HTML is used.
    html = re.sub(
        r"\n    el\('scanBtn'\)\.addEventListener\('click', async \(\) => \{.*?\n    \}\);\n",
        "\n",
        html,
        flags=re.S,
    )
    return html


def load_json_source(source: str | None) -> dict | None:
    if not source:
        return None
    try:
        if source.startswith(('http://', 'https://')):
            with urlopen(source, timeout=20) as resp:
                return json.loads(resp.read().decode('utf-8'))
        path = Path(source)
        if path.exists() and path.stat().st_size > 0:
            return json.loads(path.read_text())
    except Exception as exc:
        print(f"previous snapshot unavailable: {exc}")
    return None


def row_key(row: dict) -> tuple:
    return (
        row.get('ticker'),
        row.get('expiry'),
        row.get('strike'),
        round(float(row.get('total_score') or 0), 4),
        round(float(row.get('premium_received') or 0), 4),
        round(float(row.get('day_change_pct') or 0), 5),
        row.get('delta'),
        row.get('open_interest'),
        row.get('reject_reason'),
    )


def top_symbols(payload: dict, section: str = 'best_overall', limit: int = 10) -> list[str]:
    return [f"{r.get('ticker')} {r.get('strike')}P {r.get('expiry')}" for r in (payload.get('sections', {}).get(section) or [])[:limit]]


def attach_change_summary(payload: dict, previous: dict | None) -> dict:
    current_stats = payload.get('stats', {})
    if not previous:
        payload['change_summary'] = {
            'available': False,
            'note': 'No previous published snapshot available for comparison.',
        }
        return payload

    prev_stats = previous.get('stats', {})
    sections = ['best_overall', 'highest_premium', 'best_assignment', 'rejects']
    changed_visible_rows = 0
    section_changes: dict[str, int] = {}
    for section in sections:
        cur_rows = payload.get('sections', {}).get(section) or []
        prev_rows = previous.get('sections', {}).get(section) or []
        count = 0
        for i in range(max(len(cur_rows), len(prev_rows))):
            cur_key = row_key(cur_rows[i]) if i < len(cur_rows) else None
            prev_key = row_key(prev_rows[i]) if i < len(prev_rows) else None
            if cur_key != prev_key:
                count += 1
        section_changes[section] = count
        changed_visible_rows += count

    cur_top = top_symbols(payload)
    prev_top = top_symbols(previous)
    new_top = [x for x in cur_top if x not in prev_top]
    dropped_top = [x for x in prev_top if x not in cur_top]

    payload['change_summary'] = {
        'available': True,
        'previous_updated_at': previous.get('updated_at'),
        'changed_visible_rows': changed_visible_rows,
        'section_changes': section_changes,
        'accepted_delta': int(current_stats.get('accepted_count', 0)) - int(prev_stats.get('accepted_count', 0)),
        'rejected_delta': int(current_stats.get('reject_count', 0)) - int(prev_stats.get('reject_count', 0)),
        'symbols_delta': int(current_stats.get('symbols_count', 0)) - int(prev_stats.get('symbols_count', 0)),
        'new_top_10': new_top,
        'dropped_top_10': dropped_top,
        'materially_unchanged': changed_visible_rows == 0,
    }
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='public', help='Output directory for static GitHub Pages assets')
    parser.add_argument('--web', default='web/index.html', help='Source dashboard HTML')
    parser.add_argument('--previous', default=None, help='Previous published report-latest.json file or URL for change comparison')
    args = parser.parse_args()

    out = Path(args.out)
    data_dir = out / 'data'
    if out.exists():
        shutil.rmtree(out)
    data_dir.mkdir(parents=True, exist_ok=True)

    reports = list_reports()
    if not reports:
        raise SystemExit('No reports found. Run the scanner first.')

    previous = load_json_source(args.previous)

    latest_payload = None
    static_reports = []
    for report in reports:
        payload = build_payload(report['date'])
        if latest_payload is None:
            payload = attach_change_summary(payload, previous)
            latest_payload = payload
        (data_dir / f"report-{payload['date']}.json").write_text(json.dumps(payload, indent=2) + '\n')
        static_reports.append({
            'date': payload['date'],
            'file': payload.get('source_file') or report.get('file'),
            'bytes': report.get('bytes'),
            'updated_at': payload.get('updated_at') or report.get('updated_at'),
        })

    if latest_payload is None:
        raise SystemExit('No payload generated.')

    latest_date = latest_payload['date']
    if not any(r.get('date') == latest_date for r in static_reports):
        static_reports.insert(0, {
            'date': latest_date,
            'file': latest_payload.get('source_file'),
            'bytes': None,
            'updated_at': latest_payload.get('updated_at'),
        })

    # Keep the reports list compact and static-friendly. Build it from the
    # actual generated payloads so it cannot lag behind report-latest.json.
    reports_path = data_dir / 'reports.json'
    reports_path.write_text(json.dumps(static_reports, indent=2) + '\n')
    written_reports = json.loads(reports_path.read_text())
    written_dates = [r.get('date') for r in written_reports]
    if latest_date not in written_dates:
        raise SystemExit(f'reports.json missing latest report date {latest_date}; dates={written_dates}')
    (data_dir / 'report-latest.json').write_text(json.dumps(latest_payload, indent=2) + '\n')

    source_html = Path(args.web).read_text()
    static_html = make_static_html(source_html)
    required_static_fragments = (
        'RAW_PAGES_ROOT',
        "fetchFreshStatic('data/reports.json')",
        "fetchFreshStatic(date ? 'data/report-'",
    )
    missing_fragments = [fragment for fragment in required_static_fragments if fragment not in static_html]
    if missing_fragments:
        raise SystemExit(f'static dashboard freshness fallback missing: {missing_fragments}')
    if "fetch('/api/" in static_html:
        raise SystemExit('static dashboard still contains backend API fetches')
    (out / 'index.html').write_text(static_html)
    (out / '.nojekyll').write_text('')
    try:
        from momentum import build as add_momentum
        add_momentum(out, latest_payload['date'])
    except Exception as error:
        print('Momentum panel skipped:', type(error).__name__)

    change = latest_payload.get('change_summary', {})
    change_msg = f"changes={change.get('changed_visible_rows')}" if change.get('available') else 'changes=baseline'
    print(f"built static site in {out} from {len(reports)} report(s); latest={latest_payload['date']}; report_dates={written_dates}; {change_msg}")


if __name__ == '__main__':
    main()
