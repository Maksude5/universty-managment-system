#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Ilk kurulumda veritabani bossa ornek verileri (CEN 555 + EEE 556) otomatik yukle
python -c "import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core_project.settings'); django.setup(); from django.core.management import call_command; from apps.accounts.models import User; call_command('seed_data') if not User.objects.exists() else print('Mevcut kullanicilar bulundu, seed_data atlandi.')"
