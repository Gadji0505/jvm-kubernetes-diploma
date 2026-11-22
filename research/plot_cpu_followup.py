"""Plot deployment-level p95 and paired ratios from the audited CPU summary."""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import NullFormatter, ScalarFormatter

from analysis.study_bundle import document

LABELS = ['640/160 с при 1000m', '640/160 с при 2000m',
          '2000/1000m при 160 с', '2000/1000m при 640 с']
BLOCK_COLORS = ['#2a5376', '#b24a22', '#1d785d', '#764c91', '#9b6412']


def plot(summary: Path, output: Path) -> None:
    report = document(summary.read_bytes())
    fig, (treatments, ratios) = plt.subplots(1, 2, figsize=(11.4, 4.6), layout='constrained')
    treatment_rows = report['treatments']
    for index, treatment in enumerate(treatment_rows):
        points = [row for row in report['rows'] if
                  (row['warmup_s'], row['cpu_limit_m']) ==
                  (treatment['warmup_s'], treatment['cpu_limit_m'])]
        for row in points:
            if row.get('p95_ms') is not None:
                block = row['block']
                treatments.scatter(index + (block - 3) * .10, row['p95_ms'], s=38,
                                   color=BLOCK_COLORS[block - 1])
    treatments.set_xticks(range(len(treatment_rows)), [
        f"{row['warmup_s']} с\n{row['cpu_limit_m']}m · {row['n']}/5"
        for row in treatment_rows])
    treatments.set_yscale('log')
    treatments.set_yticks([5, 10, 20, 40])
    treatments.yaxis.set_major_formatter(ScalarFormatter())
    treatments.yaxis.set_minor_formatter(NullFormatter())
    treatments.set_ylabel('Задержка p95, мс')
    treatments.set_title('Измерения по условиям')

    for index, contrast in enumerate(report['contrasts']):
        for pair in contrast['pairs']:
            block = pair['block']
            if pair['ratio'] is not None:
                ratios.scatter(pair['ratio'], index + (block - 3) * .09, s=33,
                               color=BLOCK_COLORS[block - 1], zorder=3)
        center = contrast['geometric_ratio']
        confidence = contrast['nominal_ci95']
        if confidence:
            ratios.hlines(index + .30, *confidence, color='#252525', lw=1.1)
        ratios.scatter(center, index + .30, marker='D', s=24, color='#252525', zorder=4)
    ratios.axvline(1, linestyle='--', color='#666666', lw=1)
    ratios.set_yticks(range(len(LABELS)), LABELS)
    ratios.set_ylim(3.55, -.45)
    ratios.set_xscale('log')
    ratios.set_xticks([.1, .2, .5, 1, 2], ['0,1', '0,2', '0,5', '1', '2'])
    ratios.xaxis.set_minor_formatter(NullFormatter())
    ratios.set_xlabel('Отношение p95 · ромб — геометрическое среднее')
    ratios.set_title('Парные сравнения')
    treatments.grid(axis='y', alpha=.23)
    ratios.grid(axis='x', alpha=.23)
    from matplotlib.lines import Line2D
    handles = [Line2D([], [], ls='', marker='o', color=color, label=f'Блок {block}')
               for block, color in enumerate(BLOCK_COLORS, start=1)]
    fig.legend(handles=handles, loc='outside lower center', ncols=5, frameon=False)
    with matplotlib.rc_context({'svg.hashsalt': 'cpu-followup-v1', 'svg.fonttype': 'none'}):
        fig.savefig(output, metadata={'Date': None})
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    plot(args.summary, args.output)
