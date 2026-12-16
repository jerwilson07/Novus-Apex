FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY bot.py novus_task_health.py novus_db_backup.py proof_date.py proof_archive.py novus_logging.py novus_config.py novus_channels.py novus_roles.py novus_emojis.py novus_artwork.py novus_brand_palette.py podium_image.py cinematic_podium.py diary.py apex_branding.py apex_branding.json ./
# Include all staged CP and Dink adapters; runtime activation remains opt-in.
COPY cp_*.py contributions_*.py contributions_*.json dink_*.py ./
COPY assets/ ./assets/

RUN python -c "import novus_task_health, novus_db_backup, apex_branding, cp_council_rank_pilot, contributions_runtime_startup, contributions_runtime, contributions_staff_staging, contributions_thread_archive, dink_pilot_runtime; apex_branding.parse_manifest('apex_branding.json')"

CMD ["python", "bot.py"]
