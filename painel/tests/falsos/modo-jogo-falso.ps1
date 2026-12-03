# modo-jogo.ps1 FALSO, só para testes: grava os argumentos e o ambiente, não mexe em nada.
$dir = $PSScriptRoot
Add-Content -Path (Join-Path $dir 'args.txt') -Value ($args -join ' ') -Encoding UTF8
Add-Content -Path (Join-Path $dir 'env.txt') -Value ('chave=' + [string]$env:EVI_API_KEY) -Encoding UTF8
$s = Join-Path $dir 'dormir.txt'
if (Test-Path $s) { Start-Sleep -Milliseconds ([int](Get-Content $s -Raw).Trim()) }
$codigo = 0
$f = Join-Path $dir 'codigo.txt'
if (Test-Path $f) { $codigo = [int](Get-Content $f -Raw).Trim() }
exit $codigo
