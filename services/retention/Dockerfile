FROM python:3.11-slim

WORKDIR /app
COPY main.py .

ENV PYTHONUNBUFFERED=1
# Run periodic disk-space checks and archive cleanup.
ENTRYPOINT ["python", "-u", "main.py"]
