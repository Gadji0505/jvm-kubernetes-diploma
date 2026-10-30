"""Scientific allocation figure, with event frequency separate from pause percentile."""
from __future__ import annotations

import importlib.metadata
import json
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/analysis'))
from allocation_plot_data import digest, load
from plot_pressure_pilot import PlotFigure
import matplotlib
from matplotlib import rcParams
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.ticker import NullFormatter


def main() -> None:
    summary = ROOT / 'docs/evidence/phase-7-allocation-summary.json'
    csv = ROOT / 'outputs/allocation-analysis/allocation-calibration.csv'
    before = {'summary_sha256': digest(summary), 'csv_sha256': digest(csv)}
    values = load(ROOT, summary, csv)
    output = ROOT / 'artifacts/figures/allocation-pilot'
    output.mkdir(parents=True, exist_ok=True)
    rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
        'axes.spines.top': False, 'axes.spines.right': False, 'svg.fonttype': 'none'})
    native = Figure(figsize=(11.8, 8.4), facecolor='white')
    FigureCanvasAgg(native)
    figure = cast(PlotFigure, native)
    figure.subplots_adjust(left=.085, right=.975, bottom=.16, top=.825, wspace=.30, hspace=.48)
    axes = [figure.add_subplot(2, 2, i) for i in range(1, 5)]
    sizes = values['allocation_mib']
    for axis in axes:
        axis.set_xscale('log', base=2)
        axis.set_xticks(sizes, labels=['1', '4', '16'])
        axis.xaxis.set_minor_formatter(NullFormatter())
        axis.set_xlim(.8, 20)
        axis.set_xlabel('Заданный payload на запрос, МиБ', fontsize=9)
        axis.grid(axis='y', color='#d8dee5', linewidth=.7)
        axis.set_axisbelow(True)
    axes[0].plot(sizes, values['p95_ms'], 'o-', color='#17639b', label='HTTP p95', linewidth=1.8)
    axes[0].plot(sizes, values['p99_ms'], 's--', color='#bc671b', label='HTTP p99', linewidth=1.5)
    axes[0].set_title('HTTP: client-side задержки', loc='left', fontsize=11)
    axes[0].set_ylabel('Задержка, мс')
    axes[0].set_ylim(0, 8)
    axes[0].legend(frameon=False, fontsize=9, loc='upper left')
    axes[1].plot(sizes, values['cpu_mean_cores'], 'o-', color='#17639b', linewidth=1.8)
    axes[1].set_title('CPU: средняя сумма двух контейнеров', loc='left', fontsize=11)
    axes[1].set_ylabel('CPU, ядра')
    axes[1].set_ylim(0, .8)
    axes[1].annotate('30,3% от CPU limit 2 ядра', xy=(16, values['cpu_mean_cores'][-1]),
        xytext=(-160, 20), textcoords='offset points', fontsize=9,
        arrowprops={'arrowstyle': '-', 'color': '#485565'}, color='#344254')
    axes[2].plot(sizes, values['gc_events_increase'], 'D-', color='#2a7d60', linewidth=1.8)
    axes[2].set_title('GC: прирост счётчика за окно 60 с', loc='left', fontsize=11)
    axes[2].set_ylabel('Оценка количества событий')
    axes[2].set_ylim(0, 1800)
    axes[3].plot(sizes, values['gc_pause_p99_ms'], 'D-', color='#9a5a27', linewidth=1.8)
    axes[3].set_title('GC p99: оценка pooled histogram', loc='left', fontsize=11)
    axes[3].set_ylabel('GC pause p99, мс')
    axes[3].set_ylim(0, 4)
    figure.suptitle('Аллокации JVM: частота GC и длительность пауз', x=.085, y=.97, ha='left', fontsize=17, fontweight='bold')
    figure.text(.085, .914, '200 запросов/с · 40 с прогрев / 60 с измерение · блоки 64 КиБ · retain 0 · G1 · две JVM', fontsize=10)
    figure.text(.085, .882, 'Xms128 / Xmx512 МиБ на Pod · 36 000 измеренных successes · completion 100% · все три baseline приняты', fontsize=9, color='#465264')
    figure.text(.085, .075, 'GC count — extrapolated estimate, не целое число событий; GC p99 не суммарная стоимость GC.', fontsize=9)
    figure.text(.085, .044, 'Одна возрастающая warmed серия: размер смешан со временем JVM. Независимых повторов и CI нет.', fontsize=9, color='#465264')
    files = (output / 'allocation-pilot.png', output / 'allocation-pilot.svg')
    figure.savefig(files[0], dpi=300)
    figure.savefig(files[1])
    assert before == {'summary_sha256': digest(summary), 'csv_sha256': digest(csv)}
    lock = (ROOT / 'artifacts/figures/cpu-pilot/requirements.lock').read_text(encoding='utf-8')
    for line in lock.splitlines():
        name, version = line.split('==')
        assert importlib.metadata.version(name) == version
    (output / 'requirements.lock').write_text(lock, encoding='utf-8', newline='\n')
    provenance = {'status': 'PASS', **before, 'numeric_series': values, 'script_sha256': digest(Path(__file__)),
        'data_binding_sha256': digest(ROOT / 'scripts/allocation_plot_data.py'),
        'matplotlib': matplotlib.__version__, 'figure_files': {p.name: digest(p) for p in files},
        'scope': 'Three audited exploratory windows; source unchanged, no smoothing or invented CI'}
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2, allow_nan=False) + '\n', encoding='utf-8', newline='\n')
    print('PASS allocation PNG/SVG from independently bound CSV/raw Prometheus values; source unchanged')


if __name__ == '__main__':
    main()
