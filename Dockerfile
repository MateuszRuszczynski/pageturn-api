FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

RUN useradd --create-home --uid 1000 app

COPY --chown=app:app . .

RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput && \
    chown -R app:app /app/staticfiles

USER app

EXPOSE 8000

CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn library_service.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 2 --access-logfile -"]
