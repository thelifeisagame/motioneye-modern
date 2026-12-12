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

from tornado.web import HTTPError

from motioneye.handlers.base import BaseHandler
from motioneye.utils import accesslog

__all__ = ('ObserverLogHandler',)


class ObserverLogHandler(BaseHandler):
    @BaseHandler.auth(admin=True)
    def get(self) -> None:
        """Return observer login history (admin only)."""
        limit_arg = self.get_argument('limit', None)
        limit = 200
        if limit_arg is not None:
            try:
                limit = max(1, min(500, int(limit_arg)))
            except ValueError:
                raise HTTPError(400, 'invalid limit parameter')

        entries = accesslog.read_observer_logs(limit=limit)
        self.finish_json({'entries': entries, 'count': len(entries)})

    @BaseHandler.auth(admin=True)
    def post(self) -> None:
        """Clear observer login history (admin only)."""
        try:
            body = json.loads(self.request.body) if self.request.body else {}
        except Exception as e:
            logging.error(f'could not decode observer log action JSON: {e}')
            raise HTTPError(400, 'invalid json body')

        action = body.get('action') if isinstance(body, dict) else None
        if action != 'clear':
            raise HTTPError(400, 'unsupported action')

        accesslog.clear_observer_logs()
        self.finish_json({'ok': True, 'count': 0})
