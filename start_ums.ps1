Set-Location $PSScriptRoot
& "$PSScriptRoot\start_postgres.ps1"
python manage.py runserver 127.0.0.1:8000
