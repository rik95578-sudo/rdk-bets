FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Hugging Face Spaces run the container as a non-root user and expect the app
# on port 7860. The cache directory has to be writable because the first start
# downloads free data and writes fitted models there.
RUN useradd --create-home --uid 1000 --user-group rdk \
    && mkdir -p /app/data/cache \
    && chown -R rdk:rdk /app

USER rdk

ENV HOST=0.0.0.0 \
    PORT=7860 \
    DATA_CACHE=/app/data/cache \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    MALLOC_TRIM_THRESHOLD_=131072

EXPOSE 7860

HEALTHCHECK --start-period=180s --interval=30s --timeout=5s --retries=5 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','7860'))"

CMD ["python", "-m", "app"]
