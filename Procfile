web: python manage.py migrate --noinput && gunicorn shereheapi.wsgi --workers ${WEB_CONCURRENCY:-3} --threads ${GUNICORN_THREADS:-4} --timeout 60
worker: python manage.py run_worker --loop --interval 30
