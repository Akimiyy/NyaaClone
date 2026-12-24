from datetime import timezone
from zoneinfo import ZoneInfo

from markupsafe import Markup

TIMEZONES = {
    "Europe/Bucharest": "Romania",
    "Europe/Chisinau": "Moldova",
    "Europe/London": "United Kingdom",
    "Europe/Berlin": "Germany",
    "Europe/Paris": "France",
    "America/New_York": "USA (Eastern)",
    "America/Chicago": "USA (Central)",
    "America/Denver": "USA (Mountain)",
    "America/Los_Angeles": "USA (Pacific)",
    "America/Sao_Paulo": "Brazil (São Paulo)",
    "Asia/Tokyo": "Japan",
    "Asia/Seoul": "South Korea",
    "Asia/Shanghai": "China",
    "Asia/Kolkata": "India",
    "Australia/Sydney": "Australia (Sydney)",
    "UTC": "UTC",
}


def _offset_label(moment):
    minutes = int(moment.utcoffset().total_seconds() // 60)
    if not minutes:
        return "UTC"
    sign = "+" if minutes > 0 else "-"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours}" + (f":{rest:02d}" if rest else "")


def time_tag(value, zone_name=None, show_offset=False):
    """Render a naive UTC datetime as a <time> element in the chosen zone."""
    utc = value.replace(tzinfo=timezone.utc)
    auto = zone_name not in TIMEZONES
    local = utc if auto else utc.astimezone(ZoneInfo(zone_name))

    text = local.strftime("%Y-%m-%d %H:%M")
    if show_offset:
        text += f" {_offset_label(local)}"

    return Markup('<time datetime="{}"{}{}>{}</time>').format(
        utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        Markup(" data-auto") if auto else "",
        Markup(" data-offset") if show_offset else "",
        text,
    )