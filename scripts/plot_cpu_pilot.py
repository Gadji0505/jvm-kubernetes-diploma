"""CPU pilot figure with no-GC windows displayed as unestimated percentiles."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/analysis'))
from plot_pressure_pilot import PlotFigure
import matplotlib
from matplotlib import rcParams
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.ticker import NullFormatter


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    source = ROOT / 'docs/evidence/phase-7-cpu-pilot'
    proof_path, csv_path = source / 'cpu-proof.json', source / 'cpu-pilot.csv'
    proof = cast(dict[str, object], json.loads(proof_path.read_bytes()))
    proof_hash, csv_hash = digest(proof_path), digest(csv_path)
    assert proof['status'] == 'PASS' and proof['workload_kind'] == 'cpu'
    trials = cast(list[dict[str, object]], proof['trials'])
    with csv_path.open(encoding='utf-8', newline='') as file:
        rows = list(csv.DictReader(file))
    fields = ('arrival_rps', 'p95_ms', 'p99_ms', 'cpu_mean_cores', 'gc_pause_p99_ms', 'throttled_fraction', 'gc_events_increase')
    values = {name: [float(row[name]) for row in rows] for name in fields}
    assert len(rows) == len(trials) == 5
    for name in fields:
        assert values[name] == [float(cast(float, row[name])) for row in trials]
    output = ROOT / 'artifacts/figures/cpu-pilot'
    output.mkdir(parents=True, exist_ok=True)
    rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
        'axes.spines.top': False, 'axes.spines.right': False, 'svg.fonttype': 'none'})
    native = Figure(figsize=(11.8, 8.4), facecolor='white')
    FigureCanvasAgg(native)
    figure = cast(PlotFigure, native)
    figure.subplots_adjust(left=.085, right=.975, bottom=.15, top=.825, wspace=.30, hspace=.48)
    axes = [figure.add_subplot(2, 2, index) for index in range(1, 5)]
    rates = values['arrival_rps']
    for axis in axes:
        axis.set_xscale('log', base=2)
        axis.set_xticks(rates, labels=[str(int(rate)) for rate in rates])
        axis.xaxis.set_minor_formatter(NullFormatter())
        axis.set_xlim(min(rates) / 1.2, max(rates) * 1.2)
        axis.set_xlabel('Заданная интенсивность, запросов/с', fontsize=9)
        axis.grid(axis='y', color='#d8dee5', linewidth=.7)
        axis.set_axisbelow(True)
    axes[0].plot(rates, values['p95_ms'], 'o-', color='#17639b', label='HTTP p95', linewidth=1.8)
    axes[0].plot(rates, values['p99_ms'], 's--', color='#bc671b', label='HTTP p99', linewidth=1.5)
    axes[0].set_title('HTTP: сырые client-side задержки', loc='left', fontsize=11)
    axes[0].set_ylabel('Задержка, мс')
    axes[0].set_ylim(0, math.ceil(max(values['p99_ms']) * 1.2))
    axes[0].legend(frameon=False, fontsize=9, loc='upper right')
    axes[1].plot(rates, values['cpu_mean_cores'], 'o-', color='#17639b', linewidth=1.8)
    axes[1].set_title('CPU: средняя сумма двух контейнеров', loc='left', fontsize=11)
    axes[1].set_ylabel('CPU, ядра')
    axes[1].set_ylim(0, math.ceil(max(values['cpu_mean_cores']) * 12.5) / 10)
    percent = f"{100 * values['cpu_mean_cores'][-1] / 2:.1f}".replace('.', ',')
    axes[1].annotate(percent + '% от общего CPU limit', xy=(rates[-1], values['cpu_mean_cores'][-1]),
        xytext=(-145, 20), textcoords='offset points', fontsize=9,
        arrowprops={'arrowstyle': '-', 'color': '#485565'}, color='#344254')
    gc_visible = [pause if events > 0 else float('nan') for pause, events in
        zip(values['gc_pause_p99_ms'], values['gc_events_increase'], strict=True)]
    axes[2].plot(rates, gc_visible, 'D-', color='#2a7d60', linewidth=1.8)
    axes[2].set_title('GC p99: только окна с GC-событиями', loc='left', fontsize=11)
    axes[2].set_ylabel('GC pause p99, мс')
    axes[2].set_ylim(0, math.ceil(max(values['gc_pause_p99_ms']) * 1.3))
    throttle = [100 * value for value in values['throttled_fraction']]
    axes[3].plot(rates, throttle, 'x-', color='#9a5a27', linewidth=1.8)
    axes[3].set_title('CPU: максимум доли throttled periods', loc='left', fontsize=11)
    axes[3].set_ylabel('Доля периодов, %')
    axes[3].set_ylim(-.05, max(1, max(throttle) * 1.3))
    figure.suptitle('CPU-пилот: 1 000 000 итераций на запрос', x=.085, y=.97, ha='left', fontsize=17, fontweight='bold')
    figure.text(.085, .914, 'Одна warmed JVM cohort · CPU 25–400 RPS · 40 с прогрев / 60 с измерение · общий CPU limit: 2 ядра', fontsize=10)
    count = f"{int(cast(float, proof['total_arrivals'])):,}".replace(',', ' ')
    figure.text(.085, .882, 'Payload: 0 KiB · Xms128 / Xmx512 MiB на Pod · p95 SLO: 200 мс · ' + count + ' успешных запросов (прогрев + измерение)', fontsize=9, color='#465264')
    figure.text(.085, .067, 'При 25 RPS прирост GC counters равен 0: p99 не оценивается, точка не рисуется. Это не пауза 0 мс.', fontsize=9)
    figure.text(.085, .039, 'Один восходящий sweep; rate и время JVM смешаны. Независимых repeats и доверительных интервалов нет.', fontsize=9, color='#465264')
    figure.savefig(output / 'cpu-pilot.png', dpi=300)
    figure.savefig(output / 'cpu-pilot.svg')
    assert digest(proof_path) == proof_hash and digest(csv_path) == csv_hash
    provenance = {'status': 'PASS', 'scope': 'One audited CPU sweep; zero GC events displayed without a percentile point',
        'source_proof_sha256': proof_hash, 'source_csv_sha256': csv_hash, 'script_sha256': digest(Path(__file__)),
        'typed_style_boundary_sha256': digest(ROOT / 'scripts/plot_pressure_pilot.py'),
        'matplotlib': matplotlib.__version__, 'numeric_series': values,
        'gc_percentile_unestimated_rates': [rate for rate, events in zip(rates, values['gc_events_increase'], strict=True) if events == 0],
        'figure_files': {p.name: digest(p) for p in (output / 'cpu-pilot.png', output / 'cpu-pilot.svg')}}
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2, allow_nan=False) + '\n', encoding='utf-8', newline='\n')
    print('PASS CPU PNG/SVG from audited values; confirmed no-GC window has no p99 point; source unchanged')


if __name__ == '__main__':
    main()
