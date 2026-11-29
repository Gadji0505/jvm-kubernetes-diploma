"""Draw paired resource and latency results from the audited summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

METHODS = (('direct-static', 'Фиксированные', '#67758b'),
           ('direct-random', 'Случайный поиск', '#aa651d'),
           ('bo-hybrid', 'Байесовский поиск', '#176858'))


def plot(summary: Path, output: Path) -> None:
    data = json.loads(summary.read_bytes())
    rows = {(row['block'], row['method']): row for row in data['campaigns']}
    figure, (resources, latency) = plt.subplots(1, 2, figsize=(10, 4), layout='constrained')
    blocks = [1, 2, 3]
    for index, (method, label, color) in enumerate(METHODS):
        locations = [block + (index - 1) * .24 for block in blocks]
        resources.bar(locations, [rows[block, method]['resource'] for block in blocks],
                      width=.21, color=color, label=label)
        for position, block in zip(locations, blocks, strict=True):
            low, high = [window['p95_ms'] for window in rows[block, method]['windows']]
            latency.plot([position, position], [low, high], color=color, linewidth=2)
            latency.scatter([position, position], [low, high], color=color, s=21)
    resources.set(title='Запрошенные ресурсы', ylabel='Ресурсный компонент R', ylim=(0, .46))
    latency.set(title='Два независимых окна на метод', ylabel='Задержка p95, мс', ylim=(5.18, 5.45))
    for axis in (resources, latency):
        axis.set_xticks(blocks, [f'Блок {block}' for block in blocks])
        axis.grid(axis='y', alpha=.23)
        axis.set_axisbelow(True)
    figure.legend(*resources.get_legend_handles_labels(), loc='outside lower center', ncols=3, frameon=False)
    figure.savefig(output, dpi=180)
    plt.close(figure)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    plot(args.summary, args.output)
