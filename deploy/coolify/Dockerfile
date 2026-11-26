FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app
RUN pip install --no-cache-dir python-dotenv
COPY credential_store.py editorial_config.py digest_schedule.py dashboard_auth.py dashboard.py dashboard_analytics.py dashboard_editorial.py dashboard_radar_changes.py dashboard_backend.py runtime_config.py operations.py settings.py newsletter_studio.py newsletter_studio_web.py ./
COPY dashboard_assets/ dashboard_assets/
COPY deploy/coolify/start.py start.py
RUN chmod -R a+rX /app
EXPOSE 8796
CMD ["python", "-u", "start.py"]
