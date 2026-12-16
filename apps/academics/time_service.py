"""
Global network time service immune to local system clock tampering.

Fetches authoritative UTC time from global NTP servers (UDP 123) with HTTPS Date-header
fallback, then advances the timestamp using time.monotonic() so changing the local OS
date/time cannot shift the app's clock.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from email.utils import parsedate_to_datetime
import socket
import struct
import threading
import time
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone

_NTP_EPOCH_DELTA = 2208988800  # Seconds between 1900-01-01 and 1970-01-01
_NTP_HOSTS = ('time.google.com', 'time.cloudflare.com', 'pool.ntp.org')
_HTTPS_URLS = ('https://www.google.com', 'https://cloudflare.com')
_CACHE_TTL_SECONDS = 300.0  # Re-sync with global servers every 5 minutes
_FAILED_RETRY_SECONDS = 30.0

_LOCK = threading.Lock()
_CACHE = {
    'utc_dt': None,
    'monotonic_at_fetch': None,
    'provider': None,
    'last_attempt_monotonic': None,
}


def _fetch_ntp_utc(timeout: float = 1.5) -> tuple[datetime | None, str | None]:
    """Query NTPv3 servers over UDP 123 and return (aware UTC datetime, host)."""
    packet = b'\x1b' + 47 * b'\0'
    for host in _NTP_HOSTS:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(timeout)
                sock.sendto(packet, (host, 123))
                data, _ = sock.recvfrom(1024)
            if len(data) >= 48:
                transmit_seconds = struct.unpack('!I', data[40:44])[0]
                unix_ts = transmit_seconds - _NTP_EPOCH_DELTA
                if unix_ts > 1_700_000_000:
                    return datetime.fromtimestamp(unix_ts, tz=dt_timezone.utc), f'NTP ({host})'
        except OSError:
            continue
    return None, None


def _fetch_https_utc(timeout: float = 2.0) -> tuple[datetime | None, str | None]:
    """Fallback: read RFC 2822 Date header from trusted global HTTPS endpoints."""
    for url in _HTTPS_URLS:
        try:
            req = Request(url, method='HEAD', headers={'User-Agent': 'UMS-TimeSync/1.0'})
            with urlopen(req, timeout=timeout) as resp:
                date_header = resp.headers.get('Date')
            if date_header:
                dt = parsedate_to_datetime(date_header)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=dt_timezone.utc)
                return dt.astimezone(dt_timezone.utc), f'HTTPS ({url})'
        except Exception:
            continue
    return None, None


def fetch_global_utc_time() -> tuple[datetime | None, str | None]:
    """Try NTP first, then HTTPS Date header."""
    dt, provider = _fetch_ntp_utc()
    if dt is not None:
        return dt, provider
    return _fetch_https_utc()


def reset_time_cache() -> None:
    """Clear cached global time (useful in tests or forced refresh)."""
    with _LOCK:
        _CACHE['utc_dt'] = None
        _CACHE['monotonic_at_fetch'] = None
        _CACHE['provider'] = None
        _CACHE['last_attempt_monotonic'] = None


def get_global_time_info() -> dict:
    """
    Return {'now': aware_utc_datetime, 'source': 'global' | 'local', 'provider': str}.
    Uses time.monotonic() delta between syncs so local OS clock changes have zero effect.
    """
    if not getattr(settings, 'USE_GLOBAL_TIME', True):
        return {
            'now': timezone.now(),
            'source': 'local',
            'provider': 'Yerel Test Saati',
        }

    mono_now = time.monotonic()
    with _LOCK:
        cached_dt = _CACHE['utc_dt']
        cached_mono = _CACHE['monotonic_at_fetch']
        cached_provider = _CACHE['provider']
        last_attempt = _CACHE['last_attempt_monotonic']

        if cached_dt is not None and cached_mono is not None:
            elapsed = mono_now - cached_mono
            if elapsed < _CACHE_TTL_SECONDS:
                return {
                    'now': cached_dt + timedelta(seconds=elapsed),
                    'source': 'global',
                    'provider': cached_provider,
                }

        # Avoid hammering network on every request when offline
        if (
            cached_dt is None
            and last_attempt is not None
            and (mono_now - last_attempt) < _FAILED_RETRY_SECONDS
        ):
            return {
                'now': timezone.now(),
                'source': 'local',
                'provider': 'Yerel Yedek (Ağ Erişimi Yok)',
            }

        _CACHE['last_attempt_monotonic'] = mono_now

    # Perform network sync outside lock so concurrent requests don't stall
    fetched_dt, provider = fetch_global_utc_time()
    mono_after = time.monotonic()

    with _LOCK:
        if fetched_dt is not None:
            _CACHE['utc_dt'] = fetched_dt
            _CACHE['monotonic_at_fetch'] = mono_after
            _CACHE['provider'] = provider
            return {
                'now': fetched_dt,
                'source': 'global',
                'provider': provider,
            }

        # If re-sync failed but we already have a trusted monotonic anchor, keep advancing it!
        if _CACHE['utc_dt'] is not None and _CACHE['monotonic_at_fetch'] is not None:
            elapsed = mono_after - _CACHE['monotonic_at_fetch']
            return {
                'now': _CACHE['utc_dt'] + timedelta(seconds=elapsed),
                'source': 'global',
                'provider': _CACHE['provider'],
            }

    return {
        'now': timezone.now(),
        'source': 'local',
        'provider': 'Yerel Yedek (Ağ Erişimi Yok)',
    }


def get_current_time() -> datetime:
    """Return authoritative global UTC datetime (aware)."""
    return get_global_time_info()['now']
