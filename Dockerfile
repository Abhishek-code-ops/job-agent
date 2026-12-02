FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml requirements.txt ./
COPY src ./src
COPY run.py ./run.py
RUN pip install --no-cache-dir .
COPY migrations ./migrations
COPY alembic.ini ./
RUN useradd --system --create-home --uid 10001 jobagent && mkdir -p /app/data && chown -R jobagent:jobagent /app
USER 10001:10001
EXPOSE 8766
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/healthz', timeout=2)"]
CMD ["sh", "-c", "python run.py init && exec python -m uvicorn job_agent.dashboard:app --host 0.0.0.0 --port 8766"]
