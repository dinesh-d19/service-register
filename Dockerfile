# Targets: `dev` (runserver + Tailwind watcher) and `prod` (gunicorn behind nginx).

ARG PYTHON_VERSION=3.12
ARG TAILWIND_VERSION=v4.1.11

# ---------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# WeasyPrint needs Pango/HarfBuzz; DejaVu includes the ₹ glyph for printed receipts.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core curl \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 app
WORKDIR /app

# ---------------------------------------------------------------------------
FROM base AS tailwind
ARG TAILWIND_VERSION
ARG TARGETARCH
RUN case "${TARGETARCH:-amd64}" in arm64) arch=arm64 ;; *) arch=x64 ;; esac \
 && curl -fsSL -o /usr/local/bin/tailwindcss \
      "https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/tailwindcss-linux-${arch}" \
 && chmod +x /usr/local/bin/tailwindcss

# ---------------------------------------------------------------------------
FROM tailwind AS dev
COPY requirements/ requirements/
RUN pip install -r requirements/dev.txt -c requirements/constraints.txt
USER app
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]

# ---------------------------------------------------------------------------
FROM tailwind AS css-build
COPY . .
RUN tailwindcss -i assets/tailwind.css -o static/css/app.css --minify

# ---------------------------------------------------------------------------
FROM base AS prod
COPY requirements/ requirements/
RUN pip install -r requirements/base.txt -c requirements/constraints.txt
COPY --chown=app:app . .
COPY --from=css-build --chown=app:app /app/static/css/app.css static/css/app.css
RUN mkdir -p staticfiles media && chown app:app staticfiles media
USER app
ENV DJANGO_SETTINGS_MODULE=config.settings.prod
ENTRYPOINT ["docker/entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "-c", "docker/gunicorn.conf.py"]
