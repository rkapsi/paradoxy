"""Constants for the Paradox PRT3 / BUS2SER integration."""

DOMAIN = "paradox_prt3"

CONF_AREAS = "areas"
CONF_ZONES = "zones"
CONF_USER_CODE = "user_code"
CONF_ALLOW_DISARM = "allow_disarm"
CONF_POLL_INTERVAL = "poll_interval"

DEFAULT_PORT = 4196
DEFAULT_AREAS = 1
DEFAULT_ZONES = 16
DEFAULT_POLL_INTERVAL = 60

MIN_AREAS = 1
MAX_AREAS = 8
MIN_ZONES = 1
MAX_ZONES = 192
