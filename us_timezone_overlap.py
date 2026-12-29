from __future__ import annotations
from dataclasses import dataclass
import re

@dataclass(slots=True, frozen=True)
class TimezoneOverlapReport:
    client_tz_label: str
    client_utc_offset: float | None
    is_async: bool
    strict_live_hours_required: bool
    overlap_hours_comfortable: float
    kz_window_for_client_core: str
    comfort_rating: str
    badge: str

_TZ_MAPPING = {
    'EST': ['nyc', 'new york', 'boston', 'miami', 'washington', 'eastern', 'atlanta'],
    'CST': ['austin', 'chicago', 'dallas', 'central', 'houston', 'nashville', 'st. louis'],
    'MST': ['denver', 'phoenix', 'mountain', 'salt lake', 'tucson'],
    'PST': ['san francisco', 'sf', 'los angeles', 'la', 'seattle', 'pacific', 'portland', 'san diego']
}

_ASYNC_KEYWORDS = ['async', 'flexible', 'anytime', 'remote-friendly', 'timezone agnostic']
_LIVE_KEYWORDS = ['core hours', 'overlap required', 'live meetings', 'standup', 'synchronous']

def analyze_us_timezone_overlap(
    text: str, 
    *, 
    title: str = '', 
    location: str = '', 
    contractor_utc_offset: int = 5,
    use_dst: bool = False
) -> TimezoneOverlapReport:
    combined = (text + ' ' + title + ' ' + location).lower()
    
    detected_tz = 'US_ANY'
    for tz, cities in _TZ_MAPPING.items():
        if any(c in combined for c in cities) or f" {tz.lower()} " in combined:
            detected_tz = f"{tz}/EDT" if tz == 'EST' and use_dst else tz
            break

    is_async = any(k in combined for k in _ASYNC_KEYWORDS)
    strict = any(k in combined for k in _LIVE_KEYWORDS)

    offsets = {'EST': -5, 'CST': -6, 'MST': -7, 'PST': -8}
    base_off = offsets.get(detected_tz[:3], 0) if detected_tz != 'US_ANY' else -7
    if use_dst and detected_tz != 'US_ANY': base_off += 1

    client_start_utc = (9 - base_off)
    client_end_utc = (18 - base_off)
    contr_start_utc = (9 - contractor_utc_offset)
    contr_end_utc = (22 - contractor_utc_offset)

    overlap = max(0.0, min(client_end_utc, contr_end_utc) - max(client_start_utc, contr_start_utc))

    if is_async:
        rating, badge = 'great_async', '🌏 Async Friendly'
        window = 'Flexible / Async'
    elif overlap > 3:
        rating, badge = 'good_overlap', '🤝 Good Overlap'
        window = f"{9-base_off+contractor_utc_offset:02d}:00–{18-base_off+contractor_utc_offset:02d}:00 KZ"
    elif overlap > 1:
        rating, badge = 'late_evening', '🌙 Evening Shift'
        window = f"{9-base_off+contractor_utc_offset:02d}:00–{18-base_off+contractor_utc_offset:02d}:00 KZ"
    else:
        rating, badge = 'night_shift_risk', '⚠️ Night Shift Risk'
        window = f"{9-base_off+contractor_utc_offset:02d}:00–{18-base_off+contractor_utc_offset:02d}:00 KZ"

    return TimezoneOverlapReport(
        client_tz_label=detected_tz,
        client_utc_offset=float(base_off),
        is_async=is_async,
        strict_live_hours_required=strict,
        overlap_hours_comfortable=float(overlap),
        kz_window_for_client_core=window,
        comfort_rating=rating,
        badge=badge
    )