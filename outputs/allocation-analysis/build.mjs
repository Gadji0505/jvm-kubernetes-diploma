import fs from 'node:fs/promises';
import crypto from 'node:crypto';
import path from 'node:path';
import assert from 'node:assert/strict';
import {Workbook, SpreadsheetFile} from '@oai/artifact-tool';

const root=process.cwd(), out=path.join(root,'outputs/allocation-analysis');
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const sourcePath=path.join(root,'docs/evidence/phase-7-allocation-summary.json');
const sourceBytes=await fs.readFile(sourcePath), data=JSON.parse(sourceBytes);
data.inputs_sha256=Object.fromEntries(Object.entries(data.inputs_sha256).map(([name,sha])=>[name.replaceAll('\\','/'),sha]));
assert.equal(data.status,'PASS');
for(const [name,sha] of Object.entries(data.inputs_sha256)) assert.equal(hash(await fs.readFile(path.join(root,name))),sha);
assert.equal(data.trials.length,3);
const wb=Workbook.create(), result=wb.worksheets.add('Результаты'), raw=wb.worksheets.add('Наблюдения');
for(const s of [result,raw]){s.showGridLines=false;s.getRange('A1:N24').format.font={name:'Arial',size:11,color:'#172B40'};}
result.getRange('A2').values=[['Калибровка аллокаций JVM']];result.getRange('A2').format.font={name:'Arial',size:16,bold:true};
result.getRange('A3').values=[['200 запросов/с. Прогрев 40 с, измерение 60 с. Одна warmed cohort.']];
result.getRange('A5:H5').values=[['Payload, МиБ','HTTP p95, мс','CPU, ядра','GC p99, мс','GC events¹','Completion','Goodput, /с','CPU / limit']];
const headers=['Payload, КиБ','Scheduled','Started','Succeeded','Failed','Dropped','Окно, с','CPU, ядра','HTTP p95, мс','HTTP p99, мс','GC p99, мс','GC events¹'];
raw.getRange('A1:L1').values=[headers];raw.getRange('N1').values=[['Источник и SHA-256']];
const inputs=data.trials.map(t=>{const m=t.metrics;assert.equal(t.accepted,true);return[t.allocation_kib,m.scheduled,m.started,m.succeeded,m.failed,m.dropped,m.ended_at-m.started_at,m.cpu_mean_cores,m.latency_p95_ms,m.latency_p99_ms,m.gc_pause_p99_ms,t.gc_events_increase];});
raw.getRange('A2:L4').values=inputs;
for(let i=0;i<3;i++){
 const r=i+6,s=i+2;
 result.getRange(`A${r}:H${r}`).formulas=[[`='Наблюдения'!A${s}/1024`,`='Наблюдения'!I${s}`,`='Наблюдения'!H${s}`,`='Наблюдения'!K${s}`,`='Наблюдения'!L${s}`,`='Наблюдения'!D${s}/'Наблюдения'!B${s}`,`='Наблюдения'!D${s}/'Наблюдения'!G${s}`,`=C${r}/$B$12`]];
 const name=`docs/evidence/phase-7-allocation-${i+1}/allocation-proof.json`;
 assert.match(data.inputs_sha256[name],/^[a-f0-9]{64}$/);
 raw.getRange(`N${s}`).values=[[`allocation-7-${i+1}; allocation-proof.json; SHA256 ${data.inputs_sha256[name]}`]];
}
result.getRange('A11').values=[['Параметр']];result.getRange('B11').values=[['Значение']];
result.getRange('A12:B13').values=[['Общий CPU limit, ядра',2],['SLO completion',.99]];
result.getRange('A15').values=[['¹ GC events: extrapolated counter increase, не целое восстановленное число событий.']];
result.getRange('A16').values=[['Разные размеры payload не независимые повторы. CI и преимущество оптимизатора не оценены.']];
result.getRange('A17').values=[['GC p99 — оценка histogram. Она не показывает частоту или суммарную стоимость GC.']];
raw.getRange('A7').values=[['Сохранённые измерительные окна; исходные HTTP и Prometheus журналы доступны в пакете evidence.']];
raw.getRange('A8').values=[['Payload / окно / counts / CPU / latency / GC соответствуют audited session records.']];
for(const [s,r] of [[result,'A5:H5'],[raw,'A1:L1'],[raw,'N1']]){s.getRange(r).format={fill:'#29455F',font:{name:'Arial',size:11,bold:true,color:'#FFFFFF'},rowHeight:34,wrapText:true,horizontalAlignment:'center',verticalAlignment:'center'};}
result.getRange('A5:H8').format.columnWidth=19;result.getRange('A6:H8').format.rowHeight=28;
result.getRange('B6:E8').setNumberFormat('0.000');result.getRange('G6:G8').setNumberFormat('0.00');result.getRange('F6:F8').setNumberFormat('0.00%');result.getRange('H6:H8').setNumberFormat('0.00%');result.getRange('B13').setNumberFormat('0.0%');
raw.getRange('A1:L4').format.columnWidth=17;raw.getRange('N1:N4').format.columnWidth=75;raw.getRange('N2:N4').format.wrapText=true;raw.getRange('A2:N4').format.rowHeight=42;raw.getRange('A2:G4').setNumberFormat('0');raw.getRange('H2:L4').setNumberFormat('0.000000');raw.freezePanes.freezeRows(1);
result.getRange('A15:H17').format.font={name:'Arial',size:11,italic:true,color:'#4D5A68'};
wb.recalculate();
for(let i=0;i<3;i++){const v=result.getRange(`A${i+6}:H${i+6}`).values[0];assert.equal(v[0],[1,4,16][i]);assert.equal(v[5],1);assert.equal(v[6],200);assert.ok(Math.abs(v[7]-inputs[i][7]/2)<1e-12);}
// Recalculation check: change a disposable source count, then restore exact actuals.
raw.getRange('D2').values=[[6000]];assert.equal(result.getRange('F6').values[0][0],.5);assert.equal(result.getRange('G6').values[0][0],100);
raw.getRange('D2').values=[[12000]];
result.getRange('B12').values=[[4]];assert.ok(Math.abs(result.getRange('H6').values[0][0]-inputs[0][7]/4)<1e-12);result.getRange('B12').values=[[2]];
wb.recalculate();assert.deepEqual(raw.getRange('A2:L4').values,inputs);
const scan=await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!|#NULL!',options:{useRegex:true,maxResults:20},summary:'formula errors'});
await fs.writeFile(path.join(out,'formula-scan.ndjson'),scan.ndjson);
for(const [sheet,range,file] of [['Результаты','A1:H18','results.png'],['Наблюдения','A1:N8','observations.png']]){const preview=await wb.render({sheetName:sheet,range,scale:1.5,format:'png'});await fs.writeFile(path.join(out,file),new Uint8Array(await preview.arrayBuffer()));}
await (await SpreadsheetFile.exportXlsx(wb)).save(path.join(out,'allocation-calibration.xlsx'));
const csvField=value=>'"'+String(value).replaceAll('"','""')+'"';
const csv=[headers.map(csvField).join(','),...inputs.map(row=>row.map(csvField).join(','))].join('\n')+'\n';await fs.writeFile(path.join(out,'allocation-calibration.csv'),csv);
const files={};for(const name of ['allocation-calibration.xlsx','allocation-calibration.csv','results.png','observations.png'])files[name]=hash(await fs.readFile(path.join(out,name)));
await fs.writeFile(path.join(out,'provenance.json'),JSON.stringify({status:'PASS',source_sha256:hash(sourceBytes),builder_sha256:hash(await fs.readFile(path.join(out,'build.mjs'))),input_hashes:data.inputs_sha256,files,recalculation:'Count/CPU limit perturbations update dependent outputs; original actuals restored',scope:'Three exploratory calibration windows; no statistical repeats/CI or native Excel recalculation claim'},null,2)+'\n');
console.log('PASS source hashes, numerical checks, formula perturbations and restored actuals; XLSX/CSV exported');
