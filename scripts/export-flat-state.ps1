param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$Carton,
    [Parameter(Mandatory=$true)][string]$WorkDirectory
)
$ErrorActionPreference = 'Stop'
$sourceFile = Get-Item -LiteralPath $Source
if ($sourceFile.Extension -ine '.ics') { throw 'Expected a CAXA .ics scene.' }
$sourceHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $sourceFile.FullName).Hash
$work = New-Item -ItemType Directory -Path $WorkDirectory
$copy = Join-Path $work.FullName 'inspection.ics'
$pending = Join-Path $work.FullName 'pending.stp'
$final = Join-Path $work.FullName 'flat.stp'
Copy-Item -LiteralPath $sourceFile.FullName -Destination $copy
(Get-Item -LiteralPath $copy).IsReadOnly = $false
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$helper = Join-Path $work.FullName 'ExportScene.exe'
& $compiler /nologo /platform:x64 /codepage:65001 "/out:$helper" (Join-Path $PSScriptRoot 'ExportScene.cs')
if ($LASTEXITCODE -ne 0) { throw 'Unable to compile the native CAXA bridge.' }
& $helper $copy $pending $Carton
if ($LASTEXITCODE -ne 0) { throw 'CAXA could not export the verified flat state.' }
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $sourceFile.FullName).Hash -ne $sourceHash) {
    throw 'The input scene changed while exporting.'
}
$export = Get-Item -LiteralPath $pending
if ($export.Length -lt 64) { throw 'CAXA returned an empty flat-state STEP.' }
Move-Item -LiteralPath $pending -Destination $final
[pscustomobject]@{
    source_sha256=$sourceHash.ToLowerInvariant()
    carton=$Carton
    flat_step=$final
    flat_step_sha256=(Get-FileHash -Algorithm SHA256 -LiteralPath $final).Hash.ToLowerInvariant()
} | ConvertTo-Json
