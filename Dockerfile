FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "gunicorn>=22,<24"
COPY . .
RUN useradd --create-home appuser && mkdir -p /app/instance/uploads && chown -R appuser /app/instance
USER appuser
EXPOSE 5000
# One worker + threads: the in-memory rate limiter is per process, and SQLite is happiest with a single writer process.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "8", "--timeout", "120", "app:app"]
