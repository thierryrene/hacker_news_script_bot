"""Read-only dashboard behind the local Coolify proxy."""
from datetime import datetime, time, timedelta
import os
from wsgiref.simple_server import make_server
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from dashboard import QuietRequestHandler, create_app
from dashboard_backend import DashboardBackend
from newsletter_studio import Studio


def scheduled_time():
    zone = ZoneInfo('America/Sao_Paulo')
    now = datetime.now(zone)
    candidate = datetime.combine(now.date(), time(8), zone)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate.isoformat()


credentials = dotenv_values('/run/hn-dashboard.env')
app = create_app(DashboardBackend(path='/state/operations.db', timer=scheduled_time, allow_settings=True, gemini_only=True,
                                  gemini_models=('gemini-3.5-flash-lite', 'gemini-2.5-flash'),
                                  radar_directory='/state/radar'),
                 username=credentials['HN_DASHBOARD_USER'],
                 password=credentials['HN_DASHBOARD_PASSWORD'], allow_actions=False, allow_settings=True,
                 newsletter=Studio('/state/newsletter/studio.db'))

with make_server('0.0.0.0', 8796, app, handler_class=QuietRequestHandler) as server:
    server.serve_forever()
