# ==========================================
# Custom CrewAI Platform - Render Dockerfile
# ==========================================
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    DATA_DIR=/app/data \
    CREWAI_TELEMETRY_OPT_OUT=true

WORKDIR /app

# Install system utilities (git, curl for repository cloning and MCP tools)
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Add Antigravity runner binary/CLI if utilizing local subprocess harness
RUN curl -fsSL https://antigravity.run/install.sh | bash || true
ENV PATH="/root/.antigravity/bin:$PATH"

# Install server dependencies
COPY requirements-server.txt /app/
RUN pip install --no-cache-dir -r requirements-server.txt

# Copy workspace code
COPY lib/ /app/lib/
COPY server/ /app/server/
COPY web/ /app/web/

# Install CrewAI workspace packages in editable/development mode
RUN pip install --no-cache-dir -e /app/lib/crewai-core -e /app/lib/crewai || true

# Prepare persistent data directory
RUN mkdir -p /app/data/skills /app/data/previews

# Expose Render default port
EXPOSE 8000

# Start server using Uvicorn on Render's dynamic PORT variable
CMD uvicorn server.main:app --host 0.0.0.0 --port ${PORT:-8000}
