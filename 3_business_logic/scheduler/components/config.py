import os

PORT = int(os.environ.get("PORT", "5400"))
SCHEDULE_URL = os.environ.get("SCHEDULE_URL", "http://localhost:5300").rstrip("/")
ZONES = [z.strip() for z in os.environ.get("ZONES", "zone1,zone2,zone3").split(",") if z.strip()]
HTTP_TIMEOUT_S = float(os.environ.get("HTTP_TIMEOUT_S", "3"))
MAX_RANGE_DAYS = int(os.environ.get("MAX_RANGE_DAYS", "366"))     # longest /timeline or /occurrences period
