# Copyright (c) 2020 Vlsarro
# Copyright (c) 2013 Calin Crisan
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

from motioneye.handlers.base import (
    BaseHandler,
    get_session_cookie_name,
    get_session_id,
    invalidate_session,
    session_expiry_seconds,
)

__all__ = ('LogoutHandler',)


class LogoutHandler(BaseHandler):
    def post(self) -> None:
        cookie_name = get_session_cookie_name(self)
        # Clear this instance's scoped session cookie
        self.clear_cookie(cookie_name)

        # Invalidate the session id stored in the secure cookie
        session_id = get_session_id(self)
        session_id_str = None
        if session_id:
            session_id_str = (
                session_id.decode('utf-8')
                if isinstance(session_id, bytes)
                else session_id
            )
            invalidate_session(session_id_str)

        # Clear the standard "user" cookie only when it belongs to the session
        # being logged out, so logging out of one container on the same IP
        # does not disturb another container's session.
        if cookie_name != 'user':
            max_age_days = (
                max(session_expiry_seconds('admin'), session_expiry_seconds('normal'))
                / 86400
            )
            legacy_sid = self.get_signed_cookie('user', max_age_days=max_age_days)
            if legacy_sid is not None:
                legacy_sid_str = (
                    legacy_sid.decode('utf-8')
                    if isinstance(legacy_sid, bytes)
                    else legacy_sid
                )
                if session_id_str is None or legacy_sid_str == session_id_str:
                    self.clear_cookie('user')
