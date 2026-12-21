import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
import {createHash} from 'node:crypto';
const {SLIDE_SKILL,RUNTIME_PYTHON,RUNTIME_NODE_MODULES}=process.env;
const req=createRequire(path.join(RUNTIME_NODE_MODULES,'loader.cjs'));
const {PresentationFile,FileBlob}=await import(pathToFileURL(req.resolve('@oai/artifact-tool')).href);
const tool=name=>path.join(SLIDE_SKILL,'container_tools',name);
const {makeSpeakerNotesParagraphs,finalizePresentation}=await import(pathToFileURL(tool('artifact_tool_utils.mjs')).href);
const workspaceDir=process.cwd();
const src=path.resolve('outputs/defense/Презентация-защиты.pptx');
const tmp=path.resolve('artifacts/runtime/defense-extension');
await fs.mkdir(tmp,{recursive:true});
const fontPolicy={basis:'reference',families:['Liberation Sans'],referencePath:src,
 referenceSha256:createHash('sha256').update(await fs.readFile(src)).digest('hex')};
const deck=await PresentationFile.importPptx(await FileBlob.load(src));
const slides=deck.slides.items;
const talk=(await fs.readFile('outputs/extended/Доклад.md','utf8')).split(/^## /m).slice(1);
if(talk.length!==11 || slides.length!==11) throw Error('Unexpected deck structure');
const pageRefs=['1–2','3–6','11–14','6–7, 17','7–8, 11–12','15','16, 19','16–17, 20–22','17–18, 23–24','24–27','28–32'];
function edit(n, prefix, value) {
 const shapes=slides[n-1].shapes.items.filter(x=>x.text.toString().startsWith(prefix));
 if(shapes.length!==1) throw Error('Missing or repeated '+prefix);
 const shape=shapes[0];
 shape.text.replace(shape.text.toString(),value);
}
edit(1,'ЗАЩИТА','РАСШИРЕННОЕ ИССЛЕДОВАНИЕ');
edit(1,'Байесовская','Шурпаев Гаджи-Ата Шапиевич, 2026');
edit(3,'Источник','Архитектура и алгоритмы, глава 2, с. 11–14');
edit(3,'Применение настроек','Контроллер меняет настройки в Kubernetes');
edit(7,'Сначала выбрали','В двух попытках BO доля успеха была ниже 99 %. В проверочных окнах все 540 000 запросов завершились успешно.');
edit(9,'Все 6 окон','Все 6 окон прошли проверку. В повторной серии завершены 2 из 9 поисковых кампаний.');
edit(10,'Что подтверждено','Заявки снизились, но пик памяти вырос');
edit(10,'Подтверждено','Заявки и лимит CPU');
edit(10,'BO подобрал','По сравнению с базовым режимом R снизился на 27,5 %, а лимит CPU вырос на 60 %.');
edit(10,'Граница вывода','Рабочий набор памяти');
edit(10,'Один стенд','Относительно базы пик по двум репликам вырос во всех блоках. Медиана прироста составила 28,35 %.');
edit(10,'Следующие сравнения','План проверки при переменной нагрузке');
edit(10,'Повторить','Планируем четыре пары запусков при 80, 250 и снова 80 запросах в секунду. Проверим, помогает ли сброс истории при смене нагрузки.');
edit(10,'Источник','Расширенная версия, главы 3 и 4, с. 15–24. Медианы парных изменений за три блока.');
for(const [i,slide] of slides.entries()){
 const cues=i===10?['Для вопросов о заявках и лимитах откройте с. 20. Рабочий набор памяти приведён на с. 21.']:talk[i].trim().split(/\r?\n\r?\n/).slice(1);
 slide.speakerNotes.text=makeSpeakerNotesParagraphs({cues,sources:['Расширенная версия диплома, с. '+pageRefs[i]+'.',
 'https://github.com/Gadji0505/jvm-kubernetes-diploma/tree/b1a7fa46/outputs/extended']});
}
const candidatePath=path.join(tmp,'draft.pptx');
await (await PresentationFile.exportPptx(deck)).save(candidatePath);
const finalPath=path.resolve('outputs/extended/Защита.pptx');
await finalizePresentation({workspaceDir,candidatePath,finalPath,pythonExecutable:RUNTIME_PYTHON,
 integrityValidatorPath:tool('inspect_presentation_package_integrity.py'),layoutValidatorPath:tool('inspect_presentation_layout_geometry.py'),
 sourcePresentationPath:src,requiredNativeTableOwnerSlides:[8,9],fontPolicy,verifyArtifactToolImport:true,
 layoutArgs:['--expected-slide-size-emu','12192000,6858000','--validate-bullet-geometry','--require-native-table-slide','8','--require-native-table-slide','9'],
 receiptPath:path.join(tmp,'validation.json')});
console.log('Saved',finalPath);
