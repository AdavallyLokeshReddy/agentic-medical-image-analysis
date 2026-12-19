FROM python:3.13-slim

# INSTALL_ML=1 (default) preserves the full research image.
# INSTALL_ML=0 builds the slim public-demo image used on Oracle ARM:
# governed workflow + labelled stub, without Torch/MONAI/model bundles.
ARG INSTALL_ML=1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    INIT_DB=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt requirements-demo.txt ./
RUN if [ "$INSTALL_ML" = "1" ]; then \
      pip install torch==2.8.0 --index-url https://download.pytorch.org/whl/cpu \
      && pip install -r requirements.txt; \
    elif [ "$INSTALL_ML" = "0" ]; then \
      pip install -r requirements-demo.txt; \
    else \
      echo "INSTALL_ML must be 0 or 1" >&2; exit 2; \
    fi

COPY backend ./backend
COPY scripts/make_synthetic_dicom.py ./scripts/make_synthetic_dicom.py

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app/backend/uploads \
    && chown -R app:app /app

USER app
WORKDIR /app/backend

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
