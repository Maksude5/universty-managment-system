$pgBin = "C:\Program Files\PostgreSQL\16\bin"
$pgData = "$env:LOCALAPPDATA\ums_pgdata"

if (-not (Test-Path "$pgData\PG_VERSION")) {
    Write-Error "PostgreSQL veri dizini bulunamadı: $pgData"
    exit 1
}

& "$pgBin\pg_ctl.exe" -D $pgData -l "$pgData\postgres.log" status
if ($LASTEXITCODE -ne 0) {
    & "$pgBin\pg_ctl.exe" -D $pgData -l "$pgData\postgres.log" start
}
