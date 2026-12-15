# Cloud Run job sap-raw-load: SAP -> BigQuery raw, then the dashboard view build. Built by deploy/loader/build.sh from a
# staged folder that holds only the files below (never .env, .sap_env, credentials or data).
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir google-cloud-bigquery==3.47.0 "PyYAML>=6.0" python-dotenv==1.0.1 \
 && useradd --create-home loader
WORKDIR /app
COPY vulcan_sap_raw_to_bigquery.py cloud_run_entry.py /app/
COPY backend /app/backend
USER loader
# HOME=/home/loader, so the loader writes its temporary extracts to /home/loader/sap_extracts/raw
ENTRYPOINT ["python", "/app/cloud_run_entry.py"]
