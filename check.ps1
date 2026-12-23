param([switch]$Offline, [switch]$NoOpen, [switch]$Live)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$env:PYTHONUTF8 = '1'
if ($Offline -and $Live) {
    Write-Host 'Выберите один режим (-Offline или -Live).' -ForegroundColor Red
    exit 1
}
$Python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python)) {
    Write-Host 'Python-среда проекта не найдена. Сначала запустите install.bat в этой папке.' -ForegroundColor Red
    exit 1
}
$Reports = Join-Path $PSScriptRoot 'reports'
$CheckArgs = @('-m', 'scripts.selfcheck')
if ($Offline) {
    Write-Host 'Проверка выполняется локально.'
} else {
    $CheckArgs += @('--integrations', '--dialogues')
    Write-Host '10 диалогов по 3 реплики. Тестовые фото и видео создаются автоматически.'
    if ($Live) {
        $CheckArgs += '--live'
        Write-Host 'Расширенная проверка. Всего до 60 запросов к OpenAI на тестовых данных.'
    } else {
        Write-Host 'Проверка OpenAI, веб-поиска и IMAP. Всего до 45 запросов к OpenAI на тестовых данных.'
    }
    Write-Host 'OpenAI использует квоту локального ключа. IMAP открывает папку только для чтения.'
}
Write-Host 'Проверка может занять несколько минут. Окно start.bat можно оставить открытым.'
$Current = ''
& $Python @CheckArgs | ForEach-Object {
    if ($_ -match '^Отчёт: (.+)$') { $Current = $Matches[1] }
    elseif ($_ -notmatch '^Для поддержки: ') { $_ }
}
$CheckExit = $LASTEXITCODE
$ReportDirectory = if ($Current) { Split-Path -Parent $Current } else { '' }
if ($Current -and (Split-Path -Leaf $Current) -eq 'REPORT.html' -and
    (Split-Path -Parent $ReportDirectory) -eq $Reports -and (Test-Path -LiteralPath $Current -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $ReportDirectory 'support_report.json') -PathType Leaf)) {
    $RelativeDirectory = Join-Path 'reports' (Split-Path -Leaf $ReportDirectory)
    Write-Host ('Новый отчёт: ' + (Join-Path $RelativeDirectory 'REPORT.html'))
    Write-Host ('Для разбора отправьте только ' + (Join-Path $RelativeDirectory 'support_report.json'))
    if (!$NoOpen) {
        try { Invoke-Item -LiteralPath $Current }
        catch { Write-Warning 'Откройте REPORT.html из указанной выше папки вручную.' }
    }
} else {
    Write-Host 'Новый отчёт не создан. Скопируйте только текст ошибки из этого окна, без ключей и паролей.' -ForegroundColor Red
    if ($CheckExit -eq 0) { $CheckExit = 1 }
}
exit $CheckExit
