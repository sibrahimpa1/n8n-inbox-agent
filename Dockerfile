FROM python:3.12-slim
WORKDIR /app
# node runs src/core.js, the same decision code the n8n Code nodes run
RUN apt-get update && apt-get install -y --no-install-recommends nodejs && rm -rf /var/lib/apt/lists/*
COPY requirements-service.txt .
RUN pip install --no-cache-dir -r requirements-service.txt
COPY harness ./harness
COPY workflow ./workflow
COPY src ./src
COPY data ./data
RUN useradd --system --uid 10001 --no-create-home mailroom && mkdir -p /app/var && chown mailroom /app/var
USER mailroom
ENV RUNS_SERVICE=1 RUNS_DB=/app/var/runs.db PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/ready', timeout=4)"]
CMD ["uvicorn", "harness.api:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
