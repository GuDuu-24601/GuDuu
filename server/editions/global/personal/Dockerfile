# Build from the server directory; no upstream agent source is required.
FROM python:3.12-slim@sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-impress libreoffice-calc ffmpeg fonts-noto-cjk fonts-liberation && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PERSONAL_AI_DATA=/data
COPY editions/global/personal/requirements*.lock /tmp/requirements/
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements/requirements.lock \
    && pip install --no-cache-dir --no-deps --require-hashes -r /tmp/requirements/requirements-pdf.lock -r /tmp/requirements/requirements-pptx.lock
COPY packages/weekly-usage /tmp/weekly-usage
RUN pip install --no-cache-dir --no-deps /tmp/weekly-usage && rm -rf /tmp/weekly-usage
COPY editions/global/personal/*.py /app/
COPY editions/global/personal/guduu_personal /app/guduu_personal
# Copy code only. Activation files belong to the development host.
COPY editions/global/personal/channel_delivery/*.py /app/channel_delivery/
COPY editions/global/personal/channel_shadow/*.py /app/channel_shadow/
COPY contracts/guduu_contracts /app/guduu_contracts
COPY editions/global/personal/tests /app/tests
COPY editions/global/personal/skill_registry.json /app/skill_registry.json
COPY editions/global/personal/product_skills /app/product_skills
COPY editions/global/personal/launch /app/launch
COPY editions/global/personal/vendor /app/vendor
COPY editions/global/personal/pdf_assets /app/pdf_assets
RUN chmod -R a+rX /app
USER 10001:10001
EXPOSE 8095
CMD ["gunicorn", "--bind", "0.0.0.0:8095", "--workers", "2", "--threads", "8", "--timeout", "70", "--error-logfile", "-", "app:app"]
