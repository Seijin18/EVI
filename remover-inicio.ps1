# Apaga o atalho "Painel EVI.lnk" da pasta Inicializar (desfaz o instalar-inicio.ps1).
# Não fecha o painel se ele estiver rodando: para isso, use "Sair" no menu do ícone.

$ErrorActionPreference = 'Stop'
$atalho = Join-Path ([Environment]::GetFolderPath('Startup')) 'Painel EVI.lnk'
if (Test-Path $atalho) {
    Remove-Item -LiteralPath $atalho
    Write-Host "Atalho removido: $atalho"
} else {
    Write-Host "Não há atalho em $atalho"
}
