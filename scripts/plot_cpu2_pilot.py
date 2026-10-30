"""Scientific CPU2M figure: completion loss remains visible beside latency."""
from __future__ import annotations

import csv
import importlib.metadata
import json
import math
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/analysis'))
from plot_pressure_pilot import PlotFigure, digest
import matplotlib
from matplotlib import rcParams
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.ticker import NullFormatter


def main() -> None:
    source = ROOT / 'docs/evidence/phase-7-cpu2-pilot'
    proof_path, csv_path = source / 'cpu2-proof.json', source / 'cpu2-pilot.csv'
    proof_hash, csv_hash = digest(proof_path), digest(csv_path)
    proof = cast(dict[str, object], json.loads(proof_path.read_bytes()))
    assert proof['status'] == 'PASS'
    trials = cast(list[dict[str, object]], proof['trials'])
    with csv_path.open(encoding='utf-8', newline='') as file:
        rows = list(csv.DictReader(file))
    fields = ('arrival_rps', 'p95_ms', 'p99_ms', 'cpu_mean_cores', 'throttled_fraction',
        'scheduled', 'started', 'succeeded', 'failed', 'dropped')
    values = {name: [float(row[name]) for row in rows] for name in fields}
    assert len(rows) == len(trials) and 1 <= len(rows) <= 3
    for name in fields:
        assert values[name] == [float(cast(float, row[name])) for row in trials]
        assert all(math.isfinite(value) for value in values[name])
    categories = [str(row['category']) for row in trials]
    assert [row['category'] for row in rows] == categories
    values['completion_percent'] = [100 * success / scheduled for success, scheduled in
        zip(values['succeeded'], values['scheduled'], strict=True)]
    values['goodput_rps'] = [success / 60 for success in values['succeeded']]
    output = ROOT / 'artifacts/figures/cpu2-pilot'
    output.mkdir(parents=True, exist_ok=True)
    rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
        'axes.spines.top': False, 'axes.spines.right': False, 'svg.fonttype': 'none'})
    native = Figure(figsize=(11.8, 8.4), facecolor='white')
    FigureCanvasAgg(native)
    figure = cast(PlotFigure, native)
    figure.subplots_adjust(left=.085, right=.975, bottom=.16, top=.825, wspace=.30, hspace=.48)
    axes = [figure.add_subplot(2, 2, index) for index in range(1, 5)]
    rates = values['arrival_rps']
    limits = [min(rates) / 1.2, max(rates) * 1.2]
    for axis in axes:
        axis.set_xscale('log', base=2)
        axis.set_xticks(rates, labels=[str(int(rate)) for rate in rates])
        axis.xaxis.set_minor_formatter(NullFormatter())
        axis.set_xlim(*limits)
        axis.set_xlabel('Заданная интенсивность, запросов/с', fontsize=9)
        axis.grid(axis='y', color='#d8dee5', linewidth=.7)
        axis.set_axisbelow(True)
    axes[0].plot(rates, values['p95_ms'], 'o-', color='#17639b', label='HTTP p95', linewidth=1.8)
    axes[0].plot(rates, values['p99_ms'], 's--', color='#bc671b', label='HTTP p99', linewidth=1.5)
    axes[0].plot(limits, [200, 200], '--', color='#ad4040', label='SLO p95: 200 мс', linewidth=1)
    axes[0].set_title('HTTP: задержки начатых запросов', loc='left', fontsize=11)
    axes[0].set_ylabel('Задержка, мс')
    axes[0].set_ylim(0, max(220, max(values['p99_ms']) * 1.2))
    axes[0].legend(frameon=False, fontsize=9, loc='center left')
    axes[1].plot(rates, values['cpu_mean_cores'], 'o-', color='#17639b', linewidth=1.8)
    axes[1].plot(limits, [2, 2], '--', color='#ad4040', label='Суммарный CPU limit', linewidth=1)
    axes[1].set_title('CPU: средняя сумма двух контейнеров', loc='left', fontsize=11)
    axes[1].set_ylabel('CPU, ядра')
    axes[1].set_ylim(0, 2.2)
    axes[1].legend(frameon=False, fontsize=9, loc='lower right')
    axes[2].plot(rates, values['completion_percent'], 'o-', color='#17639b', linewidth=1.8)
    axes[2].plot(limits, [99, 99], '--', color='#ad4040', label='SLO completion: 99%', linewidth=1)
    for rate, percent, category in zip(rates, values['completion_percent'], categories, strict=True):
        if category == 'slo_rejected':
            axes[2].plot([rate], [percent], 'x', color='#ad4040', linewidth=2)
            axes[2].annotate(f'{percent:.2f}%: калибровка отклонена', xy=(rate, percent),
                xytext=(-170, -22), textcoords='offset points', fontsize=9,
                arrowprops={'arrowstyle': '-', 'color': '#ad4040'}, color='#ad4040')
    axes[2].set_title('Выполнено от всех запланированных', loc='left', fontsize=11)
    axes[2].set_ylabel('Успешные / scheduled, %')
    axes[2].set_ylim(max(0, min(values['completion_percent']) - 10), 104)
    axes[2].legend(frameon=False, fontsize=9, loc='upper right')
    axes[3].plot(rates, [100 * v for v in values['throttled_fraction']], 'x-', color='#9a5a27', linewidth=1.8)
    axes[3].set_title('CPU: максимум доли throttled periods', loc='left', fontsize=11)
    axes[3].set_ylabel('Доля периодов, %')
    axes[3].set_ylim(0, 110)
    figure.suptitle('CPU-пилот: 2 000 000 итераций на запрос', x=.085, y=.97, ha='left', fontsize=17, fontweight='bold')
    figure.text(.085, .914, 'Одна warmed JVM cohort · 200–800 RPS · 40 с прогрев / 60 с измерение · CPU limit: 2 ядра', fontsize=10)
    figure.text(.085, .882, 'Payload: 0 KiB · Xms128 / Xmx512 MiB на Pod · ресурсы постоянны · остановка при первом rejected baseline', fontsize=9, color='#465264')
    figure.text(.085, .075, 'Dropped arrivals не входят в HTTP percentile; потеря completion показана отдельно. Линии лишь соединяют точки.', fontsize=9)
    figure.text(.085, .044, 'Один восходящий sweep: rate и время JVM смешаны; независимых repeats, CI и доказательства превосходства нет.', fontsize=9, color='#465264')
    paths = (output / 'cpu2-pilot.png', output / 'cpu2-pilot.svg')
    figure.savefig(paths[0], dpi=300)
    figure.savefig(paths[1])
    assert digest(proof_path) == proof_hash and digest(csv_path) == csv_hash
    lock_source = ROOT / 'artifacts/figures/cpu-pilot/requirements.lock'
    lock = lock_source.read_text(encoding='utf-8')
    for line in lock.splitlines():
        package, version = line.split('==')
        assert importlib.metadata.version(package) == version
    (output / 'requirements.lock').write_text(lock, encoding='utf-8', newline='\n')
    provenance = {'status': 'PASS', 'source_proof_sha256': proof_hash, 'source_csv_sha256': csv_hash,
        'script_sha256': digest(Path(__file__)), 'typed_style_boundary_sha256': digest(ROOT / 'scripts/plot_pressure_pilot.py'),
        'matplotlib': matplotlib.__version__, 'numeric_series': values, 'categories': categories,
        'figure_files': {p.name: digest(p) for p in paths},
        'scope': 'Observed CPU2M prefix; latency excludes dropped arrivals, completion includes them. No smoothing or invented CI.'}
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2, allow_nan=False) + '\n',
        encoding='utf-8', newline='\n')
    print('PASS CPU2M PNG/SVG from audited values; completion loss explicit; source unchanged')


if __name__ == '__main__':
    main()
