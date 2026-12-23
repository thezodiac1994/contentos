FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ffmpeg tesseract-ocr fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
COPY workers ./workers
COPY apps/api ./apps/api
# Editable, so paths to db/, policies/ and gold/ resolve from /app.
RUN pip install --no-cache-dir -e ".[models]"
COPY db ./db
COPY policies ./policies
COPY packages/contracts/schemas ./packages/contracts/schemas
COPY shows ./shows
