# This file is part of motionEye.
#
# motionEye is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from time import monotonic
from typing import Any

from tornado.httputil import HTTPServerRequest

from motioneye import settings

_LOG_FILE_NAME = 'observer_access.jsonl'
_MAX_ENTRIES = 500
_MAX_UA_LEN = 300
_VISIT_COOLDOWN_SECONDS = 10.0
_lock = threading.Lock()
_last_visit: dict[tuple[str, str], float] = {}


def get_log_path() -> str:
    return os.path.join(settings.CONF_PATH, _LOG_FILE_NAME)


def summarize_user_agent(ua: str) -> str:
    """Return a concise 'Browser / OS' label from a User-Agent string."""
    if not ua:
        return 'Inconnu'

    low = ua.lower()

    if 'edg/' in low or 'edge/' in low:
        browser = 'Edge'
    elif 'opr/' in low or 'opera' in low:
        browser = 'Opera'
    elif 'firefox/' in low or 'fxios/' in low:
        browser = 'Firefox'
    elif 'chrome/' in low or 'crios/' in low:
        browser = 'Chrome'
    elif 'safari/' in low:
        browser = 'Safari'
    elif 'curl/' in low:
        browser = 'curl'
    elif 'python' in low:
        browser = 'Python'
    else:
        browser = 'Navigateur'

    if 'iphone' in low:
        os_name = 'iPhone'
    elif 'ipad' in low:
        os_name = 'iPad'
    elif 'android' in low:
        os_name = 'Android'
    elif 'windows' in low:
        os_name = 'Windows'
    elif 'mac os x' in low or 'macintosh' in low:
        os_name = 'macOS'
    elif 'linux' in low:
        os_name = 'Linux'
    else:
        os_name = ''

    return f'{browser} / {os_name}' if os_name else browser


def extract_client_ips(
    request: HTTPServerRequest, resolved_ip: str | None = None
) -> tuple[str, str]:
    """Return (primary_ip, proxy_ip) taking reverse-proxy headers into account."""
    remote_ip = str(resolved_ip or request.remote_ip or '').strip()
    headers = request.headers

    cf_ip = (headers.get('CF-Connecting-IP') or '').strip()
    real_ip = (headers.get('X-Real-IP') or '').strip()
    xff = (headers.get('X-Forwarded-For') or '').strip()
    xff_first = xff.split(',')[0].strip() if xff else ''

    forwarded = cf_ip or real_ip or xff_first
    if forwarded and forwarded != remote_ip:
        return forwarded, remote_ip

    return remote_ip or 'unknown', ''


def record_observer_login(
    request: HTTPServerRequest,
    username: str,
    status: str = 'success',
    remember: bool | None = None,
    resolved_ip: str | None = None,
) -> dict[str, Any] | None:
    """Append an observer login event to the persistent JSONL log."""
    try:
        now = datetime.now().astimezone()
        ip, proxy_ip = extract_client_ips(request, resolved_ip=resolved_ip)
        user_agent = str(request.headers.get('User-Agent') or '').strip()[:_MAX_UA_LEN]
        accept_lang = (
            str(request.headers.get('Accept-Language') or '').split(',')[0].strip()[:32]
        )

        entry: dict[str, Any] = {
            'timestamp': now.isoformat(timespec='seconds'),
            'date': now.strftime('%d/%m/%Y'),
            'time': now.strftime('%H:%M:%S'),
            'username': str(username or ''),
            'status': status,
            'ip': ip,
            'proxy_ip': proxy_ip,
            'device': summarize_user_agent(user_agent),
            'user_agent': user_agent,
            'language': accept_lang,
            'remember': remember,
        }

        path = get_log_path()
        with _lock:
            existing: list[str] = []
            if os.path.exists(path):
                try:
                    with open(path, encoding='utf-8') as f:
                        existing = [line.strip() for line in f if line.strip()]
                except OSError:
                    existing = []

            existing.append(json.dumps(entry, ensure_ascii=False))
            if len(existing) > _MAX_ENTRIES:
                existing = existing[-_MAX_ENTRIES:]

            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                f = os.fdopen(fd, 'w', encoding='utf-8')
            except Exception:
                os.close(fd)
                raise
            with f:
                f.write('\n'.join(existing) + '\n')

        return entry
    except Exception as e:
        logging.warning(f'could not record observer access log: {e}')
        return None


def read_observer_logs(limit: int = _MAX_ENTRIES) -> list[dict[str, Any]]:
    """Return observer login events sorted newest-first."""
    path = get_log_path()
    with _lock:
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding='utf-8') as f:
                lines = [line.strip() for line in f if line.strip()]
        except OSError as e:
            logging.warning(f'could not read observer access log: {e}')
            return []

    entries: list[dict[str, Any]] = []
    for line in reversed(lines):
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                entries.append(item)
        except json.JSONDecodeError:
            continue
        if len(entries) >= limit:
            break

    return entries


def reset_visit_cooldown() -> None:
    """Clear in-memory visit deduplication state (used by tests and log clear)."""
    with _lock:
        _last_visit.clear()


def record_observer_visit(
    request: HTTPServerRequest,
    username: str,
    resolved_ip: str | None = None,
    cooldown_seconds: float = _VISIT_COOLDOWN_SECONDS,
) -> dict[str, Any] | None:
    """Record a site access by an already-authenticated observer (deduped over a short window)."""
    ip, _ = extract_client_ips(request, resolved_ip=resolved_ip)
    ua = str(request.headers.get('User-Agent') or '').strip()[:_MAX_UA_LEN]
    key = (ip, ua)
    now_mono = monotonic()

    with _lock:
        prev = _last_visit.get(key)
        if prev is not None and (now_mono - prev) < cooldown_seconds:
            return None
        _last_visit[key] = now_mono
        if len(_last_visit) > _MAX_ENTRIES:
            oldest_key = min(_last_visit, key=_last_visit.__getitem__)
            _last_visit.pop(oldest_key, None)

    return record_observer_login(
        request,
        username=username,
        status='visit',
        remember=None,
        resolved_ip=resolved_ip,
    )


def clear_observer_logs() -> None:
    """Truncate the observer access log file."""
    path = get_log_path()
    with _lock:
        _last_visit.clear()
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError as e:
                logging.warning(f'could not clear observer access log: {e}')
                raise
