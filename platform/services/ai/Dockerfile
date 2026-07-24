FROM python:3.12-slim

ARG INSTALL_AI_EXTRAS=false
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
RUN addgroup --system camai && adduser --system --ingroup camai camai
WORKDIR /app
COPY requirements.txt requirements-ai.txt ./
RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$INSTALL_AI_EXTRAS" = "true" ]; then pip install --no-cache-dir -r requirements-ai.txt; fi
COPY app ./app
RUN mkdir -p /models /data/events /home/camai/.cache && chown -R camai:camai /app /models /data /home/camai
USER camai
CMD ["python", "-m", "app.main"]
