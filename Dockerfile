# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
ARG PYTHON_IMAGE=python:3.11-slim-bookworm
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY LICENSE NOTICE /app/
COPY dashboard /app/dashboard
COPY web /app/web
USER 1000:1000
ENTRYPOINT ["python", "-m"]
