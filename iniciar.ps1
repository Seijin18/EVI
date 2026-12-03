# Liga o Painel EVI: ícone na área de notificação + servidor em 127.0.0.1 + janela própria.
# Sobe com o pythonw do .venv (sem janela de console). Rodar de novo não cria um segundo ícone
# nem um segundo listener: o painel usa um mutex por usuário e esta checagem antes.
#
#   .\iniciar.ps1                    # porta 8090
#   $env:PAINEL_PORTA = 8091; .\iniciar.ps1

$ErrorActionPreference = 'Stop'
$raiz = $PSScriptRoot
$pythonw = Join-Path $raiz '.venv\Scripts\pythonw.exe'
$entrada = Join-Path $raiz 'painel.pyw'
if (-not (Test-Path $pythonw)) {
    Write-Error "Falta o .venv. Rode: py -3.10 -m venv .venv; .\.venv\Scripts\python -m pip install -r requirements.txt"
    exit 1
}
$porta = if ($env:PAINEL_PORTA) { $env:PAINEL_PORTA } else { '8090' }

$ja = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains($entrada) })
if ($ja.Count -gt 0) {
    Write-Host "O Painel EVI já está rodando (pid $(($ja | ForEach-Object ProcessId) -join ', '))."
    exit 0
}

Start-Process -FilePath $pythonw -ArgumentList "`"$entrada`"" -WorkingDirectory $raiz
Write-Host "Painel EVI ligado: ícone na área de notificação e http://127.0.0.1:$porta/"
