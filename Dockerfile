FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40"
COPY harness ./harness
COPY workflow ./workflow
COPY data ./data
ENV RUNS_SERVICE=1 RUNS_DB=/app/var/runs.db
RUN mkdir -p /app/var
EXPOSE 8000
CMD ["uvicorn", "harness.api:app", "--host", "0.0.0.0", "--port", "8000"]
