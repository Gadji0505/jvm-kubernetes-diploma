"""Standalone scientific figure from audited real data; no smoothing or invented CI."""
from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import json
import sys
from pathlib import Path
from typing import Protocol, cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/analysis'))
import matplotlib
from matplotlib import rcParams
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import NullFormatter
from matplotlib.axis import XAxis


class PlotAxes(Protocol):
    """Narrow typed boundary for Matplotlib's unannotated style **kwargs."""
    @property
    def xaxis(self) -> XAxis: ...
    def set_xscale(self, value: str, *, base: int) -> None: ...
    def set_xticks(self, ticks: list[float], *, labels: list[str]) -> object: ...
    def set_xlim(self, left: float, right: float) -> object: ...
    def set_ylim(self, bottom: float = 0, top: float | None = None) -> object: ...
    def set_xlabel(self, text: str, *, fontsize: int) -> object: ...
    def set_ylabel(self, text: str) -> object: ...
    def set_title(self, text: str, *, loc: str, fontsize: int) -> object: ...
    def set_axisbelow(self, value: bool) -> None: ...
    def grid(self, *, axis: str, color: str, linewidth: float) -> None: ...
    def plot(self, x: list[float], y: list[float], fmt: str, *, color: str,
             linewidth: float, label: str | None = None) -> object: ...
    def legend(self, *, frameon: bool, fontsize: int, loc: str) -> object: ...
    def annotate(self, text: str, *, xy: tuple[float, float], xytext: tuple[int, int],
                 textcoords: str, fontsize: int, arrowprops: dict[str, str], color: str) -> object: ...


class PlotFigure(Protocol):
    def subplots_adjust(self, *, left: float, right: float, bottom: float, top: float,
                         wspace: float, hspace: float) -> None: ...
    def add_subplot(self, rows: int, columns: int, index: int) -> PlotAxes: ...
    def suptitle(self, text: str, *, x: float, y: float, ha: str, fontsize: int, fontweight: str) -> object: ...
    def text(self, x: float, y: float, text: str, *, fontsize: int, color: str = 'black') -> object: ...
    def savefig(self, path: Path, *, dpi: int = 300) -> None: ...


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    source = ROOT / 'docs/evidence/phase-7-pressure-pilot'
    proof_path, csv_path = source / 'pressure-proof.json', source / 'pressure-pilot.csv'
    proof_hash, csv_hash = digest(proof_path), digest(csv_path)
    proof = cast(dict[str, object], json.loads(proof_path.read_bytes()))
    assert proof['status'] == 'PASS'
    trials = cast(list[dict[str, object]], proof['trials'])
    with csv_path.open(encoding='utf-8', newline='') as file:
        rows = list(csv.DictReader(file))
    fields = ('arrival_rps', 'p95_ms', 'p99_ms', 'cpu_mean_cores', 'gc_pause_p99_ms', 'throttled_fraction')
    values = {name: [float(row[name]) for row in rows] for name in fields}
    assert len(rows) == len(trials) == 5
    for name in fields:
        assert values[name] == [float(cast(float, trial[name])) for trial in trials]
    output = ROOT / 'artifacts/figures/pressure-pilot'
    output.mkdir(parents=True, exist_ok=True)
    rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
        'axes.spines.top': False, 'axes.spines.right': False,
        'svg.fonttype': 'none', 'pdf.fonttype': 42})
    native_figure = Figure(figsize=(11.8, 8.4), facecolor='white')
    FigureCanvasAgg(native_figure)
    figure = cast(PlotFigure, native_figure)
    figure.subplots_adjust(left=.085, right=.975, bottom=.15, top=.825, wspace=.30, hspace=.48)
    axes = [figure.add_subplot(2, 2, index) for index in range(1, 5)]
    rates = values['arrival_rps']
    for ax in axes:
        ax.set_xscale('log', base=2)
        ax.set_xticks(rates, labels=[str(int(rate)) for rate in rates])
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.set_xlim(42, 950)
        ax.set_ylim(bottom=0)
        ax.set_xlabel('Заданная интенсивность, запросов/с', fontsize=9)
        ax.grid(axis='y', color='#d8dee5', linewidth=.7)
        ax.set_axisbelow(True)
    axes[0].plot(rates, values['p95_ms'], 'o-', color='#17639b', label='HTTP p95', linewidth=1.8)
    axes[0].plot(rates, values['p99_ms'], 's--', color='#bc671b', label='HTTP p99', linewidth=1.5)
    axes[0].set_title('HTTP: сырые client-side задержки', loc='left', fontsize=11)
    axes[0].set_ylabel('Задержка, мс')
    axes[0].set_ylim(0, 6)
    axes[0].legend(frameon=False, fontsize=9, loc='upper right')
    axes[1].plot(rates, values['cpu_mean_cores'], 'o-', color='#17639b', linewidth=1.8)
    axes[1].set_title('CPU: средняя сумма двух контейнеров', loc='left', fontsize=11)
    axes[1].set_ylabel('CPU, ядра')
    axes[1].set_ylim(0, .52)
    cpu_percent = f"{100 * values['cpu_mean_cores'][-1] / 2:.1f}".replace('.', ',')
    axes[1].annotate(cpu_percent + '% от общего CPU limit', xy=(rates[-1], values['cpu_mean_cores'][-1]),
        xytext=(-145, 20), textcoords='offset points', fontsize=9,
        arrowprops={'arrowstyle': '-', 'color': '#485565'}, color='#344254')
    axes[2].plot(rates, values['gc_pause_p99_ms'], 'D-', color='#2a7d60', linewidth=1.8)
    axes[2].set_title('GC: p99 из объединённой гистограммы', loc='left', fontsize=11)
    axes[2].set_ylabel('GC pause p99, мс')
    axes[2].set_ylim(0, 4.8)
    axes[3].plot(rates, [100 * value for value in values['throttled_fraction']], 'x-', color='#9a5a27', linewidth=1.8)
    axes[3].set_title('CPU: максимум доли throttled periods', loc='left', fontsize=11)
    axes[3].set_ylabel('Доля периодов, %')
    axes[3].set_ylim(0, 4.2)
    figure.suptitle('Пилот MIXED: 50–800 запросов/с', x=.085, y=.97, ha='left', fontsize=17, fontweight='bold')
    figure.text(.085, .914, 'Одна конфигурация и JVM cohort · 40 с прогрев / 60 с измерение · CPU limit: 2 ядра суммарно', fontsize=10)
    arrivals_label = f"{int(cast(float, proof['total_arrivals'])):,}".replace(',', ' ')
    figure.text(.085, .882, 'Xms128 / Xmx512 MiB на Pod · HTTP p95 SLO: 200 мс · ' + arrivals_label
        + ' успешных warmup + measured запросов', fontsize=9, color='#465264')
    figure.text(.085, .067, 'Одна восходящая серия, одно окно на интенсивность: нагрузка и время работы JVM смешаны.', fontsize=9)
    figure.text(.085, .039, 'Доверительные интервалы не рассчитывались. Этот пилот не доказывает преимущество алгоритма.', fontsize=9, color='#465264')
    figure.savefig(output / 'pressure-pilot.png', dpi=300)
    figure.savefig(output / 'pressure-pilot.svg')
    versions = sorted(f'{distribution.metadata["Name"]}=={distribution.version}'
        for distribution in importlib.metadata.distributions(path=[str(ROOT / '.tools/analysis')]))
    (output / 'requirements.lock').write_text('\n'.join(versions) + '\n', encoding='utf-8')
    provenance = {'status': 'PASS', 'scope': 'Audited ascending pilot data; no resampling, smoothing or confidence interval',
        'source_proof_sha256': proof_hash, 'source_csv_sha256': csv_hash,
        'script_sha256': digest(Path(__file__)), 'matplotlib': matplotlib.__version__, 'rates': rates,
        'numeric_series': values, 'figure_files': {path.name: digest(path) for path in
            (output / 'pressure-pilot.png', output / 'pressure-pilot.svg')}}
    assert digest(proof_path) == proof_hash and digest(csv_path) == csv_hash
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')
    print('PASS PNG/SVG from 25 exact audited values; source hashes unchanged; visual inspection required')


if __name__ == '__main__':
    main()
