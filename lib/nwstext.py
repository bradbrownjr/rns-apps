"""
Issue time of an NWS text product (stdlib only).

Every NWS text product carries an issuance line in the MND block:
`<hhmm> <AM|PM> <tz> <day> <mon> <dd> <year>` (local time) or
`<hhmm> UTC <day> <mon> <dd> <year>`. Format: NWSI 10-1701 (Oct 29, 2019)
section 4.2.5; time zone indicators: Table 2 of the same directive.

Version: 1.0
"""

import re
from datetime import datetime, timedelta, timezone

VERSION = "1.0"

# NWSI 10-1701 Table 2: indicator -> hours from UTC.
TZ_HOURS = {"UTC": 0, "AST": -4, "EST": -5, "EDT": -4, "CST": -6, "CDT": -5,
            "MST": -7, "MDT": -6, "PST": -8, "PDT": -7, "AKST": -9,
            "AKDT": -8, "HST": -10, "SST": -11, "CHST": 10}
MONTHS = {m: i + 1 for i, m in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}

LOCAL_RE = re.compile(r"^\s*(\d{3,4})\s+(AM|PM)\s+([A-Z]{3,4})\s+[A-Z]{3}\s+([A-Z]{3})\s+(\d{1,2})\s+(\d{4})\s*$",
                      re.IGNORECASE)
UTC_RE = re.compile(r"^\s*(\d{4})\s+(UTC)\s+[A-Z]{3}\s+([A-Z]{3})\s+(\d{1,2})\s+(\d{4})\s*$", re.IGNORECASE)


def parse_issued(text, scan_lines=25):
    """(epoch, line) for the first issuance line in the top of a product,
    or (None, None). epoch is None with a line only if the zone is unknown."""
    for line in text.splitlines()[:scan_lines]:
        m = LOCAL_RE.match(line)
        if m:
            hhmm, xm, tz, mon, day, year = m.groups()
            tz = tz.upper()
            hour, minute = int(hhmm) // 100, int(hhmm) % 100
            if not (1 <= hour <= 12 and minute < 60):
                continue
            hour = hour % 12 + (12 if xm.upper() == "PM" else 0)
        else:
            m = UTC_RE.match(line)
            if not m:
                continue
            hhmm, tz, mon, day, year = m.groups()
            tz = "UTC"
            hour, minute = int(hhmm) // 100, int(hhmm) % 100
            if hour > 23 or minute > 59:
                continue
        if mon.upper() not in MONTHS or tz not in TZ_HOURS:
            return None, line.strip()
        try:
            local = datetime(int(year), MONTHS[mon.upper()], int(day), hour, minute, tzinfo=timezone.utc)
        except ValueError:
            continue
        return (local - timedelta(hours=TZ_HOURS[tz])).timestamp(), line.strip()
    return None, None
