# Two modes, chosen by environment:
#   CRON_SCHEDULE unset -> run once and exit with the program's exit code
#   CRON_SCHEDULE set   -> stay running and print on that schedule
FROM python:3.13-slim

# Pillow wheels bundle libjpeg/zlib; tzdata makes TZ work without apt.
RUN pip install --no-cache-dir "Pillow>=10.1" "croniter>=6" tzdata \
 && useradd --system --no-create-home nozzler

WORKDIR /app
COPY nozzler.py scheduler.py ./

USER nozzler
ENV PYTHONUNBUFFERED=1 \
    TZ=UTC \
    CRON_SCHEDULE="" \
    RUN_ON_START=false

ENTRYPOINT ["python", "/app/scheduler.py"]
