release: python manage.py migrate --noinput
web: gunicorn --timeout 60 shereheapi.wsgi
worker: python manage.py run_worker --loop --interval 30
