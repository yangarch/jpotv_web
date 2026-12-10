#!/bin/sh
set -eu
python3 manage.py init
exec gunicorn --workers 2 --threads 4 --bind 0.0.0.0:8000 --timeout 60 'api:create_app()'
