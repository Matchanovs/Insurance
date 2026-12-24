FROM ubuntu:24.04
# Python 3.12; Tesseract with Uzbek (Latin, Cyrillic), Russian, English; LibreOffice for the .docx preview;
# pg_dump and gpg for the backups.
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv ca-certificates \
      tesseract-ocr tesseract-ocr-uzb tesseract-ocr-uzb-cyrl tesseract-ocr-rus tesseract-ocr-eng \
      libreoffice-writer-nogui fonts-liberation fonts-dejavu-core postgresql-client-16 gpg gpg-agent \
 && rm -rf /var/lib/apt/lists/* && python3 -m venv /venv
# Only for the online demo (docker/demo.sh): the database and Redis run inside the same container.
ARG DEMO=0
RUN if [ "$DEMO" = "1" ]; then apt-get update \
 && apt-get install -y --no-install-recommends postgresql-16 redis-server && rm -rf /var/lib/apt/lists/*; fi
ENV PATH=/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMP_THREAD_LIMIT=1
WORKDIR /app
COPY requirements.txt requirements-dev.txt constraints.txt ./
ARG DEV=0
RUN if [ "$DEV" = "1" ]; then f=requirements-dev.txt; else f=requirements.txt; fi && pip install --no-cache-dir -r $f -c constraints.txt
RUN useradd --create-home app && mkdir -p /data/media /secrets && chown -R app:app /data /secrets
COPY --chown=app:app . .
RUN DEBUG=0 SECRET_KEY=build FIELD_ENCRYPTION_KEY=build POSTGRES_PASSWORD=build python manage.py collectstatic --noinput
USER app
EXPOSE 8000
ENTRYPOINT ["sh", "/app/docker/entrypoint.sh"]
CMD ["web"]
