#!/bin/sh
# Production start-up: apply migrations and collect static files, then start gunicorn.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput
exec "$@"
