# Run from the repository root in PowerShell 7 with desktop Word installed.
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$ErrorActionPreference='Stop'
$path=(Resolve-Path 'outputs/extended/Расширенная версия диплома.docx').Path
$word=New-Object -ComObject Word.Application
try {
 $word.Visible=$false
 $word.DisplayAlerts=0
 $word.AutomationSecurity=3
 $doc=$word.Documents.Open($path,$false,$false,$false)
 try {
 if($doc.ReadOnly){throw 'read only'}
 $doc.Repaginate()
 $doc.TablesOfContents.Item(1).Update()
 $doc.Repaginate()
 $doc.TablesOfContents.Item(1).UpdatePageNumbers()
 $doc.Save()
 $doc.ExportAsFixedFormat([IO.Path]::ChangeExtension($path,'pdf'),17)
 $doc.ComputeStatistics(2)
 } finally {$doc.Close(0)}
} finally {$word.Quit()}
