web: python manage.py migrate --noinput && gunicorn --timeout 60 shereheapi.wsgi
worker: python manage.py run_worker --loop --interval 30
