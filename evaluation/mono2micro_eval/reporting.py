"""English offline reports from stored results; no source data access."""
import csv
import json
from pathlib import Path
from .packet import load_packet, validate_packet
from .contracts import InputError, PreflightError
from .presentation import render

def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")

def write_packet(out, manifest, rows):
    out = Path(out)
    validate_packet(manifest, rows)
    with (out/'results.jsonl').open('w', encoding='utf-8', newline='\n') as f:
        for row in rows: f.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n')
    fields = ['result_id','run_id','method_id','subject_id','condition','runtime','candidate_id','view_id','unit','K_active','base_count','scored_count','family','component','metric_id','value','raw_value','status','reason_code','scope_status','main_table_eligible','comparability_key']
    with (out/'metrics.csv').open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for row in rows:
            v = manifest['views'][row['view_id']]
            writer.writerow({k: row.get(k, v.get(k)) for k in fields})
    if manifest.get('study_policy'):
        from .dual_reporting import render_dual, write_panel_csv
        write_panel_csv(out/'PANEL_RESULTS.csv', manifest, rows)
        html = render_dual(manifest, rows)
    elif manifest.get('profile_id') == 'mono2micro_static_candidate_v1.3':
        from .alignment_reporting import render_alignment, write_tables
        write_tables(out, manifest, rows)
        html = render_alignment(manifest, rows)
    else: html = render(manifest, rows)
    (out/'report.html').write_text(html, encoding='utf-8')
    write_json(out/'manifest.json', manifest)  # Completion is written last.

def render_report(manifest, rows):
    if manifest.get('study_policy'):
        from .dual_reporting import render_dual as renderer
    elif manifest['profile_id'] == 'mono2micro_native_cover_v1':
        from .cover_reporting import render_cover as renderer
    elif manifest['profile_id'] == 'mono2micro_static_candidate_v1.3':
        from .alignment_reporting import render_alignment as renderer
    else:
        renderer = render
    try:
        return renderer(manifest, rows)
    except InputError as exc:
        raise PreflightError(exc.reason, exc.detail, exc.status) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise PreflightError('INVALID_REPORT_PACKET', str(exc)) from exc


def report_only(packet, destination):
    destination = Path(destination)
    if destination.exists():
        raise PreflightError('OUTPUT_ALREADY_EXISTS', str(destination))
    manifest, rows, _ = load_packet(packet)
    html = render_report(manifest, rows)
    try:
        with destination.open('x', encoding='utf-8') as stream:
            stream.write(html)
    except FileExistsError as exc:
        raise PreflightError('OUTPUT_ALREADY_EXISTS', str(destination)) from exc
