# pdfrows web app with OCR.
#   docker build -t pdfrows .
#   docker run -p 8000:8000 -v pdfrows-data:/data pdfrows
# Put it behind an HTTPS reverse proxy and set PDFROWS_SECURE_COOKIES=1 and PDFROWS_TRUST_PROXY=1.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE MANIFEST.in ./
COPY src ./src
RUN pip install --no-cache-dir ".[web]" && rm -rf /app/src

RUN useradd --create-home --uid 10001 pdfrows && mkdir /data && chown pdfrows /data
USER pdfrows
ENV PDFROWS_HOME=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["pdfrows", "serve", "--host", "0.0.0.0", "--port", "8000", "--threads", "8"]
