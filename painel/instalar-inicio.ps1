# Cria o atalho "Painel EVI.lnk" na pasta Inicializar do usuário, para o painel subir sozinho
# no login. Aponta para o pythonw do .venv (sem console). Não pede administrador.
# Só rode com a aprovação do operador. Para desfazer: .\remover-inicio.ps1

$ErrorActionPreference = 'Stop'
$raiz = $PSScriptRoot
$pythonw = Join-Path $raiz '.venv\Scripts\pythonw.exe'
$entrada = Join-Path $raiz 'painel.pyw'
if (-not (Test-Path $pythonw)) {
    Write-Error "Falta o .venv. Rode: py -3.10 -m venv .venv; .\.venv\Scripts\python -m pip install -r requirements.txt"
    exit 1
}

$pasta = [Environment]::GetFolderPath('Startup')
$atalho = Join-Path $pasta 'Painel EVI.lnk'
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($atalho)
$lnk.TargetPath = $pythonw
$lnk.Arguments = "`"$entrada`""
$lnk.WorkingDirectory = $raiz
$lnk.Description = 'Painel local da EVI (bandeja)'
$lnk.Save()
Write-Host "Atalho criado: $atalho"
