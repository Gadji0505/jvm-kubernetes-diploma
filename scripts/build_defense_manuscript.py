"""Rebuild the defense DOCX from the preserved semester manuscript and results.

Requirements: Python 3, python-docx, lxml, Pandoc, and (for PDF) LibreOffice.
Run from the repository root. See outputs/semester/README-defense.md.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import re
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs' / 'semester'
DEFAULT_NAME = 'Основная часть диплома — к защите'
MATH_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/math'
FORMULAS = {
    'configuration': r'x=(X_{ms},X_{mx},C_r,C_l,M_r,M_l)',
    'context': r'z_t',
    'constraints': r'X_{ms}\le X_{mx},\quad C_r\le C_l,\quad M_r\le M_l,\quad X_{mx}+H\le M_l',
    'objective': r'f(x,z_t)=w_C\frac{C_r}{C_0}+w_M\frac{M_r}{M_0}+w_L\frac{L_{95}(x,z_t)}{L_0}',
    'observed': r'y_t=f(x_t,z_t)+\varepsilon_t',
    'posterior': r'K_y=K(U,U)+\sigma_n^2I,\quad \mu(u)=k(u,U)K_y^{-1}y',
    'variance': r's^2(u)=k(u,u)-k(u,U)K_y^{-1}k(U,u)',
    'ei': r'\mathrm{EI}=(f^*-\mu-\xi)\Phi(Z)+s\phi(Z),\quad Z=\frac{f^*-\mu-\xi}{s}',
    'resource': r'R=0{,}4\frac{C_r}{1000}+0{,}4\frac{M_r}{1024}',
    'cpu': r'C_r',
    'memory': r'M_r',
    'reduction': r'\Delta_{A\rightarrow B}=100\,\frac{R_A-R_B}{R_A}\,\%',
}
TOC = ('Введение', '1 Теоретические основы', '2 Архитектура и алгоритмы',
       '3 Эксперименты и результаты', 'Заключение', 'Список источников')


def make_math() -> dict[str, etree._Element]:
    with tempfile.TemporaryDirectory() as work:
        file = Path(work) / 'formulae.docx'
        latex = '\n\n'.join(f'${value}$' for value in FORMULAS.values())
        subprocess.run(
            ['pandoc', '--from=markdown+tex_math_dollars', '--to=docx', '-o', str(file)],
            input=latex, text=True, check=True, capture_output=True,
        )
        with ZipFile(file) as package:
            root = etree.fromstring(package.read('word/document.xml'))
        eqs = root.xpath('//m:oMath', namespaces={'m': MATH_NS})
    if len(eqs) != len(FORMULAS):
        raise ValueError(f'Pandoc did not generate all editable formulas: {len(eqs)}')
    return dict(zip(FORMULAS, eqs, strict=True))


def change(paragraph, *parts, math, center=False):
    paragraph.clear()
    if center:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.first_line_indent = Cm(0)
    for part in parts:
        if isinstance(part, tuple):
            paragraph._p.append(deepcopy(math[part[0]]))
        else:
            paragraph.add_run(part)


def link(paragraph, label, url):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    hyperlink = OxmlElement('w:hyperlink')
    hyperlink.set(qn('r:id'), paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True))
    run = OxmlElement('w:r')
    props = OxmlElement('w:rPr')
    style = OxmlElement('w:rStyle')
    style.set(qn('w:val'), 'Hyperlink')
    props.append(style)
    run.append(props)
    text = OxmlElement('w:t')
    text.text = label
    run.append(text)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def build(template, filename, project, toc_pages, title):
    doc = Document(template)
    pp = doc.paragraphs
    if pp[37].text != 'Формализация задачи' or not pp[100].text.startswith('Ресурсный компонент'):
        raise ValueError('The preserved Word manuscript does not match the reviewed edition')
    math = make_math()

    # Working cover only. Formal title-page fields are intentionally omitted.
    change(pp[0], title, math=math)
    change(pp[1], 'Основная часть исследования', math=math)
    for paragraph in pp[2:4]:
        paragraph._p.getparent().remove(paragraph._p)
    pp[98].paragraph_format.keep_with_next = True
    # Keep the pilot and conclusion flowing; no nearly empty page for one tail paragraph.
    pp[103].clear()
    pp[103].paragraph_format.space_before = Pt(0)
    pp[103].paragraph_format.space_after = Pt(0)
    pp[103].paragraph_format.line_spacing = Pt(3)
    core_table = doc.tables[0]
    core_caption = pp[97].insert_paragraph_before(
        'Таблица 1. Конфигурации и два независимых окна для каждого метода', style='Caption')
    core_table._tbl.addprevious(core_caption._p)
    core_caption.paragraph_format.keep_with_next = True
    core_header = core_table.rows[0]
    core_header.cells[0].text = '№'
    core_header._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for row in core_table.rows:
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
    for row_i, row in enumerate(core_table.rows):
        for cell_i, cell in enumerate(row.cells):
            for para in cell.paragraphs:
                para.paragraph_format.first_line_indent = Cm(0)
                if cell_i != 1:
                    para.alignment = WD_ALIGN_PARAGRAPH.CENTER if row_i == 0 else WD_ALIGN_PARAGRAPH.RIGHT
    for run in core_header.cells[0].paragraphs[0].runs:
        run.bold = True
        run.font.size = Pt(10)

    # Preserve the existing editable TOC field, bookmarks and hierarchy, but refresh cached pages.
    if toc_pages:
        pages = [int(x) for x in toc_pages.split(',')]
        if len(pages) != len(TOC) or any(x < 3 for x in pages):
            raise ValueError('Pass six actual pages of the final headings')
        for paragraph, heading, page in zip(pp[6:12], TOC, pages, strict=True):
            if not paragraph.text.startswith(heading):
                raise ValueError('Unexpected TOC entry: ' + paragraph.text)
            paragraph._p.xpath('.//w:t')[-1].text = str(page)
    settings = doc.settings.element
    field_update = settings.find(qn('w:updateFields'))
    if field_update is None:
        field_update = OxmlElement('w:updateFields')
        settings.append(field_update)
    field_update.set(qn('w:val'), 'true')

    change(pp[17], 'Объект исследования: контейнеризированный Java HTTP-сервис в Kubernetes. '
           'Предмет исследования: последовательный подбор параметров памяти JVM и ресурсов '
           'контейнера по измерениям производительности при ограничениях качества обслуживания.', math=math)
    change(pp[18], 'Цель работы: разработать и экспериментально оценить систему совместной '
           'оптимизации параметров JVM и ресурсов подов Kubernetes на основе байесовской '
           'оптимизации с обновлением модели после новых измерений и гибридным метаэвристическим поиском.', math=math)
    change(pp[38], 'Пусть ', ('configuration',), ' обозначает дискретную конфигурацию, а ',
           ('context',), ' задаёт контекст нагрузки в момент t. Для CPU используется m '
           '(тысячная доля ядра), для памяти MiB. Допустимые настройки удовлетворяют следующим ограничениям:', math=math)
    change(pp[39], ('constraints',), '   (1)', math=math, center=True)
    change(pp[41], 'Целевая функция объединяет три нормированные составляющие:', math=math)
    change(pp[42], ('objective',), '   (2)', math=math, center=True)
    change(pp[43], 'Веса неотрицательны и в сумме равны единице. Нормировщики фиксируются '
           'до сравнения. Отношения в (2) безразмерны; ресурсную часть и задержку '
           'дополнительно сохраняют раздельно. Изменение весов требует отдельного анализа '
           'чувствительности, поскольку изменение предпочтений может поменять порядок решений.', math=math)
    change(pp[46], 'Наблюдение с шумом записывается как ', ('observed',), '. '
           'Гауссовский процесс (GP) задаёт распределение по неизвестной функции. '
           'Условное среднее и дисперсия латентной функции в новой точке u рассчитываются '
           'по обучающим точкам U, ковариационному ядру и шумовой дисперсии [5]:', math=math)
    change(pp[47], ('posterior',), '   (3)', math=math, center=True)
    change(pp[48], ('variance',), '   (4)', math=math, center=True)
    change(pp[53], ('ei',), '   (5)', math=math, center=True)
    pp[54].insert_paragraph_before(
        'Здесь Φ и φ обозначают функцию распределения и плотность стандартного нормального '
        'распределения; ξ задаёт требуемое улучшение, а s обозначает стандартное отклонение '
        'прогноза. Формула (5) записана для s > 0.')
    change(pp[100], 'Ресурсный компонент рассчитывался на контейнер по формуле (6). '
           'В ней ', ('cpu',), ' выражается в тысячных долях ядра, а ', ('memory',),
           ' в MiB. Парные проценты рассчитывались по формуле (7) внутри каждого блока, '
           'до округления. Для BO относительно фиксированных настроек они составили '
           '26,25%, 27,50% и 27,50%; относительно случайного поиска 13,24%, 19,44% '
           'и 6,45%. Медианы трёх пар равны 27,50% и 13,24% соответственно.', math=math)
    eq_at = pp[101]
    change(eq_at.insert_paragraph_before(), ('resource',), '   (6)', math=math, center=True)
    change(eq_at.insert_paragraph_before(), ('reduction',), '   (7)', math=math, center=True)
    eq_at.insert_paragraph_before('В (7) A обозначает метод сравнения, B обозначает байесовскую '
                                  'оптимизацию; положительное значение соответствует снижению R.')
    change(pp[95], 'В трёх блоках сравнивались фиксированные настройки, случайный поиск '
           'и байесовская оптимизация с гибридным поиском по функции приобретения. '
           'В каждой кампании было 12 физических попыток. Перед кампанией восстанавливали '
           'общую исходную конфигурацию и проверяли идентификаторы свежих JVM. При 250 '
           'запросах в секунду прогрев занимал 160 с, отдельное измерение 120 с. Из 108 '
           'поисковых попыток 104 дали наблюдения. Четыре сбоя телеметрии вошли в бюджет: '
           'один у фиксированного метода, два у случайного и один у байесовского.', math=math)
    change(pp[96], 'Последнюю принятую контроллером конфигурацию каждого метода проверяли '
           'дважды в каждом блоке со свежими JVM и новыми начальными значениями генератора. '
           'Порог p95 составлял 200 мс, доля ошибок не должна была превышать 1%, полнота '
           'завершения нагрузки должна была быть не ниже 99%. Проверялись пригодность '
           'телеметрии, отсутствие OOM и рестартов. Все 18 независимых измерительных окон '
           'выполнили требования: в каждом успешно обработаны 30 000 из 30 000 запросов. '
           'Эти числа не включают трафик прогрева.', math=math)
    pp[102].clear()
    link(pp[102], 'Закреплённый план', 'https://github.com/Gadji0505/jvm-kubernetes-diploma/blob/main/docs/evidence/core-comparison-plan/plan.json')
    pp[102].add_run(', ')
    link(pp[102], 'сводка и контрольные суммы', 'https://github.com/Gadji0505/jvm-kubernetes-diploma/blob/main/outputs/core-comparison/summary.json')
    pp[102].add_run('.')
    change(pp[105], 'Разработана система последовательного подбора параметров JVM и ресурсов '
           'подов для контейнеризированного Java-сервиса. Контур ищет допустимую конфигурацию '
           'размеров кучи, запросов и лимитов CPU и памяти. Целевая функция учитывает ресурсы '
           'и задержку, а ограничения задают требования к качеству и пригодности измерений.', math=math)
    change(pp[106], 'Вероятностная модель обновляется по новым измерениям. Реализованы '
           'функции приобретения EI и LCB, а также гибрид PSO/BFO. Вычислительный поиск '
           'по функции приобретения отделён от физических испытаний на Kubernetes.', math=math)
    change(pp[107], 'На стенде проверены последовательные предложения, фактическое '
           'применение конфигураций, запись измерений и обновление истории. В отдельных '
           'сценариях проверены недоступность Prometheus, восстановление незавершённой попытки '
           'и обработка OOM. Результаты функциональных проверок не доказывают сравнительной '
           'эффективности настройки.', math=math)
    change(pp[108], 'Первичная калибровка дала 30 пригодных измерений, включая четыре '
           'окна с нарушением SLO. Для CPU-нагрузки 160 с прогрева не удовлетворили '
           'критерию стабильности p95. Дополнительная блокированная серия показала '
           'зависимость результата от CPU-лимита и условий стенда.', math=math)

    pilot = json.loads((project / 'outputs' / 'axis-pilot' / 'summary.json').read_text(encoding='utf-8'))
    assert pilot['blocks'] == 1 and pilot['search_attempts'] == 12 and pilot['validation_windows'] == 6
    modes = {row['mode']: row for row in pilot['results']}
    mode_labels = {'bo-hybrid-jvm-only': 'Только JVM',
                   'bo-hybrid-resources-only': 'Только ресурсы',
                   'bo-hybrid-joint': 'Совместно'}
    anchor = pp[103]
    pilot_heading = anchor.insert_paragraph_before('Пилот совместной и раздельной настройки', style='Heading 2')
    pilot_heading.paragraph_format.keep_with_next = True
    anchor.insert_paragraph_before(
        'В отдельном пилоте использован один блок. Три режима отличались набором '
        'настраиваемых параметров. Каждый получил четыре поисковые попытки и два '
        'независимых проверочных окна. Всего проведены 12 попыток и шесть окон. '
        'Все окна прошли аудит и SLO; в каждом измерительном окне, без учёта прогрева, '
        'успешно выполнены 30 000 из 30 000 запросов.')
    caption = anchor.insert_paragraph_before('Таблица 2. Итоги одного блока пилота', style='Caption')
    caption.paragraph_format.keep_with_next = True
    tbl = doc.add_table(rows=1, cols=4)
    if doc.tables[0] != tbl:
        tbl.style = doc.tables[0].style
    tbl.autofit = False
    for col, width in zip(tbl.columns, (4.9, 2.0, 4.1, 4.0), strict=True):
        col.width = Cm(width)
    hdr = tbl.rows[0]
    hdr._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for i, label in enumerate(('Режим', 'R', 'Снижение R', 'Окна с SLO')):
        hdr.cells[i].text = label
        for run in hdr.cells[i].paragraphs[0].runs:
            run.bold = True
    for key, label in mode_labels.items():
        row = modes[key]
        wins = row['windows']
        assert len(wins) == 2 and all(w['feasible'] and w['succeeded'] == w['scheduled'] == 30000 for w in wins)
        values = (label, f"{row['resource']:.3f}".replace('.', ','),
                  f"{row['reduction_from_fixed_pct']:.1f}%".replace('.', ','), f'{len(wins)}/{len(wins)}')
        cells = tbl.add_row().cells
        for i, value in enumerate(values):
            cells[i].text = value
    for row in tbl.rows:
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
        for i, cell in enumerate(row.cells):
            cell.width = Cm((4.9, 2.0, 4.1, 4.0)[i])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            for para in cell.paragraphs:
                para.paragraph_format.first_line_indent = Cm(0)
                para.paragraph_format.space_before = Pt(2)
                para.paragraph_format.space_after = Pt(2)
                if i:
                    para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in para.runs:
                    run.font.size = Pt(11)
    anchor._p.addprevious(tbl._tbl)
    pilot_result = anchor.insert_paragraph_before(
        'Совместная настройка и настройка только ресурсов дали одинаковое снижение R на 7,5% '
        'относительно исходной конфигурации, хотя выбрали разные запросы CPU и памяти. '
        'Настройка только JVM не могла снизить R при фиксированных requests. '
        'Один блок не позволяет обобщить результат или установить дополнительное '
        'преимущество совместной настройки. ')
    link(pilot_result, 'Сводка и идентификаторы проверочных окон',
         'https://github.com/Gadji0505/jvm-kubernetes-diploma/tree/main/outputs/axis-pilot')
    pilot_result.add_run('.')

    pp[111].insert_paragraph_before(
        'Одноблочный пилот подтвердил выполнимость проверки трёх режимов. '
        'Дополнительное преимущество совместной настройки против настройки только ресурсов не установлено. '
        'Для расширенной части необходимы повторные блоки, отдельная оценка вклада гибридного '
        'поиска, проверки при изменяющейся нагрузке и сопоставление с VPA.')
    # Repair meaningful typography without altering technical identifiers or URLs.
    for para in (pp[74], pp[86], pp[88], *pp[113:153]):
        for run in para.runs:
            line = run.text
            if line:
                parts = re.split(r'(https?://[^\s)>,;]+)', line)
                for i in range(0, len(parts), 2):
                    a = parts[i]
                    a = re.sub(r'(проверено)(?=\d)', r'\1 ', a, flags=re.I)
                    for old, new in {
                        'Java21': 'Java 21', 'OOPSLA2017': 'OOPSLA 2017',
                        'BarrettE.,Bolz-TereickC.F.,KillickR.,MountS.,TrattL.':
                            'Barrett E., Bolz-Tereick C. F., Killick R., Mount S., Tratt L.',
                        'реальные9попыток': 'реальные 9 попыток', 'содержат24панели': 'содержат 24 панели',
                        'все34PromQL': 'все 34 PromQL', 'Collector0.163.1': 'Collector 0.163.1',
                        'budgets1s/2s': 'budgets 1 s / 2 s',
                    }.items():
                        a = a.replace(old, new)
                    parts[i] = a
                amended = ''.join(parts)
                if amended != line:
                    run.text = amended
    final_source = doc.add_paragraph('Данные пилота раздельной и совместной настройки: ')
    link(final_source, 'сводка подтверждающих окон',
         'https://github.com/Gadji0505/jvm-kubernetes-diploma/blob/main/outputs/axis-pilot/summary.json')
    final_source.add_run('.')
    doc.core_properties.title = title
    doc.core_properties.subject = 'Основная часть исследования'
    doc.core_properties.author = ''
    doc.core_properties.last_modified_by = ''
    doc.core_properties.comments = ''
    doc.save(filename)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=ROOT)
    parser.add_argument('--template', type=Path, default=OUT / 'Основная часть диплома.docx')
    parser.add_argument('--output', type=Path, default=OUT / f'{DEFAULT_NAME}.docx')
    parser.add_argument('--toc-pages', help='Comma-separated confirmed page numbers of the six main headings')
    parser.add_argument('--title', default='Интеллектуальная оптимизация JVM и ресурсов подов в Kubernetes')
    args = parser.parse_args()
    build(args.template, args.output, args.repo, args.toc_pages, args.title)
