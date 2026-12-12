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

import json
import logging
from urllib.parse import quote, urlparse

from tornado.httpclient import AsyncHTTPClient, HTTPRequest
from tornado.web import HTTPError

from motioneye import config
from motioneye.handlers.base import BaseHandler

__all__ = ('WebRtcHandler',)

_GO2RTC_TIMEOUT = 12


def _validate_go2rtc_url(raw_url: str) -> str:
    url = str(raw_url or '').strip().rstrip('/')
    if not url:
        return ''

    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise HTTPError(400, 'invalid go2rtc URL (must start with http:// or https://)')

    return url


class WebRtcHandler(BaseHandler):
    @BaseHandler.auth(admin=True)
    async def get(self, camera_id=None) -> None:
        """List available streams from the configured go2rtc server."""
        raw_url = self.get_argument('url', None)
        if raw_url is None:
            raw_url = config.get_go2rtc_url()

        go2rtc_url = _validate_go2rtc_url(raw_url)
        if not go2rtc_url:
            self.finish_json({'error': 'go2rtc server URL is not configured'})
            return

        target = f'{go2rtc_url}/api/streams'
        logging.debug(f'fetching go2rtc streams from {target}')

        client = AsyncHTTPClient()
        request = HTTPRequest(
            url=target,
            method='GET',
            connect_timeout=_GO2RTC_TIMEOUT,
            request_timeout=_GO2RTC_TIMEOUT,
            allow_nonstandard_methods=False,
        )

        try:
            response = await client.fetch(request, raise_error=False)
        except Exception as e:
            logging.warning(f'go2rtc streams request failed: {e}')
            self.finish_json({'error': f'could not reach go2rtc: {e}'})
            return

        if response.error and response.code == 599:
            self.finish_json({'error': f'could not reach go2rtc: {response.error}'})
            return

        if response.code >= 400:
            self.finish_json(
                {'error': f'go2rtc returned HTTP {response.code}'}
            )
            return

        try:
            payload = json.loads(response.body.decode('utf-8')) if response.body else {}
        except Exception as e:
            logging.warning(f'invalid JSON from go2rtc /api/streams: {e}')
            self.finish_json({'error': 'invalid response from go2rtc'})
            return

        if not isinstance(payload, dict):
            self.finish_json({'error': 'unexpected streams format from go2rtc'})
            return

        streams = sorted(str(name) for name in payload.keys())
        self.finish_json({'streams': streams, 'count': len(streams)})

    @BaseHandler.auth()
    async def post(self, camera_id=None) -> None:
        """Proxy a WebRTC SDP offer to go2rtc and return the SDP answer."""
        if camera_id is None:
            raise HTTPError(400, 'camera_id is required')

        cid = int(camera_id)
        if cid not in config.get_camera_ids():
            raise HTTPError(404, 'no such camera')

        camera_config = config.get_camera(cid)
        if not camera_config:
            raise HTTPError(404, 'no such camera')

        if camera_config.get('@admin_only') and self.current_user != 'admin':
            self.set_status(403)
            self.finish_json({'error': 'admin-only camera'})
            return

        if not camera_config.get('@go2rtc_enabled'):
            raise HTTPError(400, 'go2rtc WebRTC is not enabled for this camera')

        stream_name = str(camera_config.get('@go2rtc_stream', '') or '').strip()
        if not stream_name:
            raise HTTPError(400, 'go2rtc stream name is not configured')

        go2rtc_url = _validate_go2rtc_url(config.get_go2rtc_url())
        if not go2rtc_url:
            raise HTTPError(400, 'go2rtc server URL is not configured')

        # Parse incoming SDP offer (accepts JSON {"type":"offer","sdp":"..."} or raw application/sdp)
        content_type = self.request.headers.get('Content-Type', '').lower()
        body_text = self.request.body.decode('utf-8', errors='replace') if self.request.body else ''

        if 'application/sdp' in content_type or body_text.lstrip().startswith('v='):
            offer_sdp = body_text
        else:
            try:
                data = json.loads(body_text)
            except Exception as e:
                logging.error(f'could not decode WebRTC offer JSON: {e}')
                raise HTTPError(400, 'invalid json body')
            offer_sdp = data.get('sdp') if isinstance(data, dict) else None

        if not offer_sdp or not isinstance(offer_sdp, str):
            raise HTTPError(400, 'missing SDP offer')

        target = f'{go2rtc_url}/api/webrtc?src={quote(stream_name, safe="")}'
        logging.debug(f'proxying WebRTC offer for camera {cid} to {target}')

        client = AsyncHTTPClient()
        request = HTTPRequest(
            url=target,
            method='POST',
            headers={'Content-Type': 'application/sdp'},
            body=offer_sdp.encode('utf-8'),
            connect_timeout=_GO2RTC_TIMEOUT,
            request_timeout=_GO2RTC_TIMEOUT,
        )

        try:
            response = await client.fetch(request, raise_error=False)
        except Exception as e:
            logging.warning(f'go2rtc WebRTC proxy error for camera {cid}: {e}')
            self.set_status(502)
            self.finish_json({'error': f'could not reach go2rtc: {e}'})
            return

        if response.error and response.code == 599:
            self.set_status(502)
            self.finish_json({'error': f'could not reach go2rtc: {response.error}'})
            return

        resp_text = response.body.decode('utf-8', errors='replace') if response.body else ''
        if response.code >= 400:
            logging.warning(
                f'go2rtc WebRTC error for camera {cid}: HTTP {response.code} {resp_text[:200]}'
            )
            self.set_status(502)
            self.finish_json(
                {'error': f'go2rtc rejected WebRTC offer (HTTP {response.code})'}
            )
            return

        # go2rtc returns raw SDP (201/200) for application/sdp, or JSON {"type":"answer","sdp":"..."}
        resp_ct = response.headers.get('Content-Type', '').lower()
        answer_sdp = ''
        if 'application/json' in resp_ct or resp_text.lstrip().startswith('{'):
            try:
                parsed = json.loads(resp_text)
                answer_sdp = parsed.get('sdp', '') if isinstance(parsed, dict) else ''
            except Exception:
                answer_sdp = ''
        else:
            answer_sdp = resp_text

        if not answer_sdp:
            self.set_status(502)
            self.finish_json({'error': 'empty SDP answer from go2rtc'})
            return

        self.finish_json({'type': 'answer', 'sdp': answer_sdp})
