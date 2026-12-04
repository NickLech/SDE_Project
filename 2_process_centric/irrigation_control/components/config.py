import os


def _url(name, default):
    return os.environ.get(name, default).rstrip("/")


PORT = int(os.environ.get("PORT", "5600"))
IDENTITY_URL = _url("IDENTITY_URL", "http://localhost:5200")
SCHEDULE_URL = _url("SCHEDULE_URL", "http://localhost:5300")
SCHEDULER_URL = _url("SCHEDULER_URL", "http://localhost:5400")
FIELD_ADAPTER_URL = _url("FIELD_ADAPTER_URL", "http://localhost:5500")
ZONES = [z.strip() for z in os.environ.get("ZONES", "zone1,zone2,zone3").split(",") if z.strip()]
HTTP_TIMEOUT_S = float(os.environ.get("HTTP_TIMEOUT_S", "5"))
RECONCILE_S = float(os.environ.get("RECONCILE_S", "10"))     # how often the field modes are checked
