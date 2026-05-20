FROM python:3.12-slim

# System deps for psycopg
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps first so unchanged requirements stay cached
# across rebuilds when only source code changes.
COPY 3rdparty/python/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Copy code and migrations
COPY src /app/src
COPY alembic /app/alembic
COPY alembic.ini /app/alembic.ini

ENV PYTHONPATH=/app/src

# Default command is the API; compose overrides for workers.
CMD ["python", "-m", "sales.processes.sales_api"]
