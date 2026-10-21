import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

const root=process.cwd();
const source=path.join(root,'docs/evidence/phase-7-direct-static');
const output=path.join(root,'outputs/01a153c8-9e66-71a2-b8f2-5b5701751e73');
const evidence=path.join(root,'docs/evidence');
const audit=JSON.parse(await fs.readFile(path.join(source,'verification.json'),'utf8'));
const proof=JSON.parse(await fs.readFile(path.join(source,'static-proof.json'),'utf8'));
const config=JSON.parse(await fs.readFile(path.join(source,'configuration.json'),'utf8'));
assert.equal(audit.status,'PASS'); assert.equal(proof.status,'PASS');
assert.equal(proof.observations,6); assert.equal(config.strategy.method,'static');
const workbook=Workbook.create();
const model=workbook.worksheets.add('Расчёт');
const data=workbook.worksheets.add('Данные');
const font='Arial';
for (const sheet of [model,data]) { sheet.showGridLines=false; sheet.tabColor=sheet===model?'#233B59':'#6E8399'; }
const baseline=proof.configuration;
const sourceRows=audit.trials.map((trial,i)=>[
  trial.trial,trial.mode,new Date(proof.trials[i].started_at*1000),
  trial.measurement.latency_p95_ms,trial.measurement.latency_p99_ms,
  baseline.xms_mib,baseline.xmx_mib,baseline.cpu_request_m,baseline.cpu_limit_m,
  baseline.memory_request_mib,baseline.memory_limit_mib,trial.objective,
  trial.traffic.warmup.succeeded,trial.traffic.measure.succeeded,
  trial.measurement.coverage_fraction,trial.measurement.oom_kills,trial.measurement.restarts,trial.keep_candidate]);
const headers=['Trial','Mode','Начало UTC','p95, ms','p99, ms','Xms, MiB','Xmx, MiB','CPU req, m','CPU lim, m','RAM req, MiB','RAM lim, MiB','J в журнале','Warmup success','Measured success','Coverage','OOM kills','Restarts','Keep'];
data.getRange('A1').values=[['Static. Исходные наблюдения']];
data.getRange('A2').values=[['Одна строка — одно новое физическое окно. Все времена UTC.']];
data.getRange('A4:R4').values=[headers];
data.getRange('A5:R10').values=sourceRows;
data.getRange('A12').values=[['Источник: docs/evidence/phase-7-direct-static/verification.json и static-proof.json. Raw hashes: export-manifest.json.']];
data.getRange('A1:R12').format.font={name:font,size:10,color:'#172536'};
data.getRange('A1').format.font={name:font,size:14,bold:true};
data.getRange('A4:R4').format={fill:'#233B59',font:{name:font,size:10,color:'#FFFFFF',bold:true},wrapText:true,rowHeight:34,horizontalAlignment:'center',verticalAlignment:'center'};
data.getRange('A5:R10').format.rowHeight=24;
data.getRange('A5:R10').format.verticalAlignment='center';
data.getRange('A:R').format.columnWidth=14;
data.getRange('A:A').format.columnWidth=8;
data.getRange('C:C').format.columnWidth=24;
data.getRange('C5:C10').setNumberFormat('yyyy-mm-dd hh:mm:ss');
data.getRange('D5:E10').setNumberFormat('0.000000');
data.getRange('F5:K10').setNumberFormat('0');
data.getRange('L5:L10').setNumberFormat('0.000000000');
data.getRange('O5:O10').setNumberFormat('0.0%');
data.getRange('A12').format.font={name:font,size:10,color:'#526276',italic:true};
data.freezePanes.freezeRows(4);
data.freezePanes.freezeColumns(1);
data.getRange('A5:A10').format.horizontalAlignment='center';

model.getRange('A1:H26').format.font={name:font,size:10,color:'#172536'};
model.getRange('A1:H26').format.verticalAlignment='center';
model.getRange('A:H').format.columnWidth=18;
model.getRange('A:A').format.columnWidth=15;
model.getRange('A2').values=[['Static: целевая функция']];
model.getRange('A2').format.font={name:font,size:16,bold:true};
model.getRange('A3:H3').format.borders={bottom:{style:'thin',color:'#9CAFC2'}};
model.getRange('A4').values=[['Окон']]; model.getRange('B4').formulas=[["=COUNTA('Данные'!A5:A10)"]];
model.getRange('D4').values=[['Measured success']]; model.getRange('F4').formulas=[["=SUM('Данные'!N5:N10)"]];
model.getRange('A5').values=[['p95 min, ms']]; model.getRange('B5').formulas=[["=MIN('Данные'!D5:D10)"]];
model.getRange('D5').values=[['p95 max, ms']]; model.getRange('F5').formulas=[["=MAX('Данные'!D5:D10)"]];
model.getRange('B5').setNumberFormat('0.000000');model.getRange('F5').setNumberFormat('0.000000');
model.getRange('A7').values=[['Параметры записанной целевой функции']];
model.getRange('B8:G8').values=[['Вес CPU','CPU база, m','Вес RAM','RAM база, MiB','Вес p95','p95 база, ms']];
const policy=config.execution.objective;
model.getRange('B9:G9').values=[[policy.cpu_weight,policy.cpu_baseline_m,policy.memory_weight,policy.memory_baseline_mib,policy.latency_weight,policy.latency_baseline_ms]];
model.getRange('B8:G8').format={fill:'#E5EBF2',font:{name:font,size:10,bold:true},wrapText:true,rowHeight:32,horizontalAlignment:'center'};
model.getRange('B9:G9').format.fill='#EAF2F8';
model.getRange('A11').values=[['Изменение весов пересчитает J. Исходные наблюдения остаются на листе «Данные».']];
model.getRange('A13:H13').values=[['Trial','CPU вклад','RAM вклад','p95 вклад','J расчёт','J журнал','Разница J','Совпадение']];
model.getRange('A13:H13').format={fill:'#233B59',font:{name:font,size:10,color:'#FFFFFF',bold:true},horizontalAlignment:'center',rowHeight:28};
model.getRange('A14:H14').formulas=[["='Данные'!A5","='Данные'!H5*$B$9/$C$9","='Данные'!J5*$D$9/$E$9","='Данные'!D5*$F$9/$G$9",'=SUM(B14:D14)',"='Данные'!L5",'=E14-F14','=IF(ABS(G14)<=$B$24,"Да","Нет")']];
model.getRange('A14:H19').fillDown();
model.getRange('B14:F19').setNumberFormat('0.000000000');
model.getRange('G14:G19').setNumberFormat('0.00E+00');
model.getRange('A14:H19').format.rowHeight=26;
model.getRange('H14:H19').format.horizontalAlignment='center';
model.getRange('H14:H19').conditionalFormats.add('containsText',{text:'Нет',format:{fill:'#FBE6E6',font:{color:'#9C2A2A',bold:true}}});
model.getRange('A21').values=[['Конфигурация неизменна: Xms192/Xmx448 MiB, CPU400/1200m, RAM448/896 MiB.']];
model.getRange('A22').values=[['Разные окна одного JVM cohort. Разброс p95 не доказывает преимущество алгоритма.']];
model.getRange('A24').values=[['Допуск J']];model.getRange('B24').values=[[1e-12]];model.getRange('B24').setNumberFormat('0.0E+00');
model.getRange('A21:A22').format.font={name:font,size:10,color:'#526276',italic:true};
model.getRange('A11').format.font={name:font,size:10,color:'#526276',italic:true};
model.getRange('A1:H26').format.rowHeight=23;
model.getRange('A13:H13').format.rowHeight=28;
model.getRange('B8:G8').format.rowHeight=32;

// Verify real recalculation, then restore the recorded policy before export.
const rawBefore=JSON.stringify(data.getRange('A5:R10').values);
workbook.recalculate();
const baselineJ=model.getRange('E14').values[0][0];
model.getRange('B9').values=[[policy.cpu_weight+0.1]];workbook.recalculate();
assert.ok(Math.abs(model.getRange('E14').values[0][0]-baselineJ-0.04)<1e-12);
assert.equal(JSON.stringify(data.getRange('A5:R10').values),rawBefore);
model.getRange('B9').values=[[policy.cpu_weight]];workbook.recalculate();
assert.equal(model.getRange('B4').values[0][0],6);
assert.equal(model.getRange('F4').values[0][0],7200);
for(const row of model.getRange('E14:H19').values) { assert.ok(Math.abs(row[0]-row[1])<=1e-12); assert.equal(row[3],'Да'); }
const check=await workbook.inspect({kind:'table',range:'Расчёт!A13:H19',include:'values,formulas',tableMaxRows:7,tableMaxCols:8,maxChars:2500});
const errors=await workbook.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!',options:{useRegex:true,maxResults:30},summary:'formula error scan',maxChars:1000});
await fs.mkdir(output,{recursive:true});
for(const [sheetName,range,file] of [['Расчёт','A1:H25','static-calculation.png'],['Данные','A1:R13','static-data.png']]) {
 const preview=await workbook.render({sheetName,range,scale:1.5,format:'png'});
 await fs.writeFile(path.join(root,'artifacts/spreadsheets/static-functional',file),new Uint8Array(await preview.arrayBuffer()));
}
const file=await SpreadsheetFile.exportXlsx(workbook);
await file.save(path.join(output,'static-functional.xlsx'));
await fs.writeFile(path.join(evidence,'phase-7-static-workbook-check.json'),JSON.stringify({status:'PASS',scope:'Artifact-tool recalculation and independent comparison to verified static records; native Excel application not launched',source_session:proof.session,observations:6,formula_delta_max:Math.max(...model.getRange('G14:G19').values.map(r=>Math.abs(r[0]))),perturbation_cpu_weight_delta:0.1,expected_objective_delta:0.04,source_values_unchanged:true,inspection:check.ndjson,error_scan:errors.ndjson},null,2)+'\n');
console.log('PASS static XLSX:6recorded windows, objective formulas agree; changed weight recalculates, source remains intact; rendered2sheets');
