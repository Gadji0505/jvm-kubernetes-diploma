"""Publication export of observed reference-window diagnostics, without fitted curves."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol, cast

from analysis.warmup_statistics import ROOT, require, sha


class FigureStyle(Protocol):
    """Typed boundary for upstream Matplotlib's unannotated style kwargs."""
    def legend(self, handles: list[Any], labels: list[str], *, loc: str,
               bbox_to_anchor: tuple[float, float], ncol: int, frameon: bool) -> object: ...
    def suptitle(self, text: str, *, y: float, fontsize: int) -> object: ...
    def text(self, x: float, y: float, text: str, *, fontsize: int) -> object: ...
    def savefig(self, path: Path, *, dpi: int, metadata: dict[str, str]) -> None: ...


def figure_data(root: Path = ROOT) -> dict[str, Any]:
    paths = [root / 'outputs/historical-telemetry-audit/audit.json',
             root / 'outputs/warmup-diagnostics/diagnostics.json']
    audit, diagnostics = [json.loads(path.read_bytes()) for path in paths]
    require(audit['status'] == diagnostics['status'] == 'PASS', 'Unaudited figure input')
    for document, source in [(audit, 'analysis/audit_historical_telemetry.py'),
                             (diagnostics, 'analysis/warmup_diagnostics.py')]:
        require(sha(root / source) == document['analysis_source_sha256'], 'Changed analysis recipe')
        for relative, expected in document['sources_sha256'].items():
            require(sha(root / relative) == expected, 'Changed underlying figure input')
    lookup = {r['ordinal']: r for r in diagnostics['runs']}
    result: list[dict[str, Any]] = []
    for run in audit['runs']:
        original = lookup[run['ordinal']]
        require(run['workload'] == original['workload'] and run['block'] == original['block'], 'Figure treatment mismatch')
        start = original['measurement_summary']['started_at']
        end = original['measurement_summary']['offered_end_at']
        members = [s for s in run['series'] if s['metric'] == 'jvm_compilation_time_ms_total']
        require(len(members) == 2, 'Missing compiler series')
        samples = [{p['evaluation_at']: p['value'] for p in member['points'] if start <= p['scrape_at'] <= end}
                   for member in members]
        times = sorted(set(samples[0]) & set(samples[1]))
        require(len(times) >= 2, 'Insufficient compiler curve')
        baseline = sum(values[min(values)] for values in samples)
        increments = [sum(values[t] for values in samples) - baseline for t in times]
        require(abs(increments[-1] - run['counter_summaries']['jvm_compilation_time_ms_total']['measure']['observed_delta_sum']) < 1e-8,
                'Compiler curve differs from independent counter audit')
        bins = [b for b in original['bins'] if b['phase'] == 'measure']
        require(len(bins) == 6, 'Expected six HTTP bins')
        points = original['metric_points']
        result.append(dict(ordinal=run['ordinal'], workload=run['workload'], block=run['block'],
            http_x=[b['offset_start_s'] + 5 for b in bins], http_p95_ms=[b['p95_ms'] for b in bins],
            compilation_x=[t - start for t in times], compilation_delta_ms=increments,
            throttle_x=[p['offset_s'] for p in points],
            throttle_fraction=[p['max_pod_throttled_periods_fraction'] for p in points]))
    require(len(result) == 10, 'Missing reference curve')
    return dict(runs=result, source_sha256={p.relative_to(root).as_posix(): sha(p) for p in paths})


def main() -> None:
    import importlib.metadata
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    data = figure_data()
    output = ROOT / 'artifacts/figures/warmup-reference-diagnostics'
    output.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'svg.hashsalt': 'jvm-reference-diagnostics'})
    fig, axes = plt.subplots(2, 3, figsize=(14.2, 7.1), sharex=True)
    figure = cast(FigureStyle, fig)
    colors = ['#0072B2', '#D55E00', '#009E73', '#CC79A7', '#E69F00']
    titles = ['HTTP p95: 10 s scheduled-time bins', 'Compilation: observed cumulative increment', 'Max Pod throttled-period fraction']
    for row, workload in enumerate(('CPU', 'ALLOCATION')):
        for run in sorted(data['runs'], key=lambda r: r['block']):
            if run['workload'] != workload:
                continue
            color = colors[int(run['block']) - 1]
            axes[row, 0].plot(run['http_x'], run['http_p95_ms'], 'o-', ms=3, lw=1.2, color=color, label=f"Block {run['block']}")
            axes[row, 1].plot(run['compilation_x'], run['compilation_delta_ms'], '.-', ms=3, lw=1.2, color=color)
            axes[row, 2].plot(run['throttle_x'], run['throttle_fraction'], '.-', ms=3, lw=1.2, color=color)
        axes[row, 0].set_ylabel(('CPU 2M / 400 RPS' if workload == 'CPU' else 'Allocation 16 MiB / 200 RPS') + '\nHTTP p95, ms')
        axes[row, 1].set_ylabel('Approx. compilation elapsed, ms\nsum of two JVM counter increments')
        axes[row, 2].set_ylabel('Throttled periods / total periods')
        axes[row, 0].set_ylim(0, 60 if workload == 'CPU' else 10)
        axes[row, 1].set_ylim(0, 1100)
        axes[row, 2].set_ylim(0, 1)
        for column in range(3):
            ax = axes[row, column]
            ax.set_xlim(0, 60)
            ax.set_xticks([0, 15, 30, 45, 60])
            ax.grid(alpha=.22)
            ax.spines[['top', 'right']].set_visible(False)
            if row == 0:
                ax.set_title(titles[column], fontsize=10)
            else:
                ax.set_xlabel('Seconds since measurement start')
    handles, labels = axes[0, 0].get_legend_handles_labels()
    figure.legend(handles, labels, loc='upper center', bbox_to_anchor=(.5, .93), ncol=5, frameon=False)
    figure.suptitle('Reference-window diagnostics: 160 s warmup, five fresh deployments per workload', y=.98, fontsize=13)
    figure.text(.05, .045, 'Post-hoc descriptive evidence; lines connect observed points. Compilation baselines are the first retained in-window scrapes per JVM.', fontsize=9)
    figure.text(.05, .02, 'Throttle uses overlapping 30 s rates on a 5 s grid; compilation elapsed is not CPU usage. No causal inference or independent-bin interpretation.', fontsize=9)
    fig.subplots_adjust(top=.82, bottom=.14, left=.07, right=.985, hspace=.28, wspace=.36)
    files: list[dict[str, str]] = []
    for extension in ('png', 'svg'):
        path = output / ('reference-diagnostics.' + extension)
        figure.savefig(path, dpi=300, metadata={'Creator': 'JVM research analysis'})
        files.append(dict(path=path.name, sha256=sha(path)))
    plt.close(fig)
    provenance = dict(scope='Observed post-hoc reference diagnostics; no fitted curves or causal claim',
        source_sha256=data['source_sha256'], producer_sha256=sha(Path(__file__)), outputs=files,
        dependencies={name: importlib.metadata.version(name) for name in ('matplotlib', 'numpy')})
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')
    print('PASS ten source-bound curves; PNG300dpi/SVG exported; visual QA required')


if __name__ == '__main__':
    main()
