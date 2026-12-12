FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY bot.py proof_date.py proof_archive.py novus_logging.py novus_config.py podium_image.py cinematic_podium.py diary.py bingo_registration.py onyx_strategy_demo.py bingo_skill_review.py bingo_v4.py bingo_v4_scoring.py apex_branding.py apex_branding.json ./
COPY assets/ ./assets/

RUN python -c "import apex_branding; apex_branding.parse_manifest('apex_branding.json')"

CMD ["python", "bot.py"]
