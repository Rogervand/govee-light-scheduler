"""Constants for Govee Light Scheduler."""

from __future__ import annotations

DOMAIN = "govee_light_scheduler"

# Config entry data (set once during setup)
CONF_API_KEY = "api_key"
CONF_SKU = "sku"
CONF_DEVICE = "device"
CONF_DEVICE_NAME = "device_name"

# Config entry options (editable from the Configure screen)
OPT_CALENDAR = "calendar_entity"
OPT_DEFAULT_SNAPSHOT = "default_snapshot"
OPT_DEFAULT_ON = "default_on_time"
OPT_DEFAULT_OFF = "default_off_time"
OPT_RULES = "rules"

# Rule fields
RULE_ID = "id"
RULE_MATCH = "match"
RULE_SNAPSHOT = "snapshot"
RULE_DAYS_BEFORE = "days_before"
RULE_DAYS_AFTER = "days_after"
RULE_PRIORITY = "priority"
RULE_ON_TIME = "on_time"
RULE_OFF_TIME = "off_time"

DEFAULT_CALENDAR = "calendar.light_control"
DEFAULT_ON_TIME = "sunset"
DEFAULT_OFF_TIME = "23:00"
DEFAULT_PRIORITY = 50
MAX_DAYS = 60

# Time of day the next night's plan is worked out and its timers are set.
DAILY_PLAN_HOUR = 12

# Pause between switching the lights on and sending the snapshot.
POWER_ON_SETTLE_SECONDS = 2
