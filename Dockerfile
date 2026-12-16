FROM python:3.12-slim

# Tesseract OCR with Uzbek (Latin + Cyrillic), Russian and English,
# and pdftoppm (poppler) for reading scanned PDFs.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-uzb tesseract-ocr-uzb-cyrl tesseract-ocr-rus tesseract-ocr-eng \
      poppler-utils \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY claimsos ./claimsos
COPY config ./config

# Runs as root on purpose: Railway mounts volumes as root, and the database
# and claim files live on the volume at /data.
EXPOSE 8000
CMD ["python", "-m", "claimsos", "run"]
