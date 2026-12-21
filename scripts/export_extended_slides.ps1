[Console]::OutputEncoding=[Text.Encoding]::UTF8
$ErrorActionPreference='Stop'
$src=(Resolve-Path 'outputs/extended/Защита.pptx').Path
$dir=Join-Path 'artifacts/runtime' 'defense-extension'
$dir=(New-Item -ItemType Directory -Force -Path $dir).FullName
$app=New-Object -ComObject PowerPoint.Application
$doc=$app.Presentations.Open($src,-1,0,0)
$test=Join-Path $dir ('cells-'+[guid]::NewGuid().ToString()+'.pptx')
try {
 $doc.SaveAs([IO.Path]::ChangeExtension($src,'pdf'),32)
 $doc.Export($dir,'PNG',960,540)
 $doc.SaveCopyAs($test,24)
} finally {$doc.Close()}
foreach($phase in 1,2){
 $copy=$app.Presentations.Open($test,0,0,0)
 try {
 foreach($n in 8,9){
 $tables=@($copy.Slides.Item($n).Shapes |Where-Object {$_.HasTable -eq -1})
 if($tables.Count -ne 1){throw 'Missing editable table'}
 $table=$tables[0].Table
 foreach($k in 1,2){
 $cell=if($k -eq 1){$table.Cell(2,1)}else{$table.Cell($table.Rows.Count,$table.Columns.Count)}
 $range=$cell.Shape.TextFrame.TextRange
 if($phase -eq 1){$range.Text="test-$n-$k"}elseif($range.Text -ne "test-$n-$k"){throw 'Edit lost'}
 }
 }
 if($phase -eq 1){$copy.Save()}
 } finally {$copy.Close()}
}
'PASS editable tables and PDF export'
