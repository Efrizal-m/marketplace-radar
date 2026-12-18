FROM python:3.12-slim
# tesseract: OCR untuk aplikasi yang tidak mengekspos teks ke aksesibilitas (Tokopedia); ind = bahasa Indonesia
RUN apt-get update && apt-get install -y --no-install-recommends adb tesseract-ocr tesseract-ocr-ind \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY radar ./radar
COPY deploy/run_collect.sh deploy/run_job.sh ./deploy/
COPY config.example.toml ./
ENV RADAR_CONFIG=/app/config.toml PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "radar"]
CMD ["doctor"]
