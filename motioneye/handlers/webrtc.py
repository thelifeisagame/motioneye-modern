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

import asyncio
import base64
import json
import logging
import ssl
from urllib.parse import quote, urlparse

from tornado.httpclient import AsyncHTTPClient, HTTPRequest
from tornado.iostream import StreamClosedError
from tornado.web import HTTPError

from motioneye import config
from motioneye.handlers.base import BaseHandler

__all__ = ('WebRtcHandler',)

_GO2RTC_TIMEOUT = 10
_STREAM_CHUNK_SIZE = 65536


def _validate_go2rtc_url(raw_url: str) -> str:
    url = config.normalize_go2rtc_url(raw_url)
    if not url:
        return ''

    parsed = urlparse(url)
    if (
        parsed.scheme not in ('http', 'https')
        or not parsed.netloc
        or not parsed.hostname
    ):
        raise HTTPError(400, 'invalid go2rtc URL (must start with http:// or https://)')

    return url


async def _read_chunked(reader: asyncio.StreamReader):
    """Yield decoded chunks from an HTTP/1.1 Transfer-Encoding: chunked body."""
    while True:
        size_line = await reader.readline()
        if not size_line:
            return
        size_str = size_line.strip().split(b';', 1)[0]
        if not size_str:
            continue
        chunk_size = int(size_str, 16)
        if chunk_size == 0:
            return
        remaining = chunk_size
        while remaining > 0:
            data = await reader.read(min(remaining, _STREAM_CHUNK_SIZE))
            if not data:
                return
            remaining -= len(data)
            yield data
        # trailing CRLF after chunk payload
        await reader.readline()


class WebRtcHandler(BaseHandler):
    def initialize(self) -> None:
        self._client_closed = False
        self._upstream_writer: asyncio.StreamWriter | None = None

    def on_connection_close(self) -> None:
        self._client_closed = True
        writer = self._upstream_writer
        if writer is not None:
            self._upstream_writer = None
            try:
                writer.close()
            except Exception as e:
                logging.debug('closing go2rtc writer failed: %s', e)

    def _authorize_camera_go2rtc(self, camera_id: int) -> tuple[str, str]:
        if camera_id not in config.get_camera_ids():
            raise HTTPError(404, 'no such camera')

        camera_config = config.get_camera(camera_id)
        if not camera_config:
            raise HTTPError(404, 'no such camera')

        if camera_config.get('@admin_only') and self.current_user != 'admin':
            raise HTTPError(403, 'admin-only camera')

        if not camera_config.get('@go2rtc_enabled'):
            raise HTTPError(400, 'go2rtc WebRTC is not enabled for this camera')

        stream_name = str(camera_config.get('@go2rtc_stream', '') or '').strip()
        if not stream_name:
            raise HTTPError(400, 'go2rtc stream name is not configured')

        go2rtc_url = _validate_go2rtc_url(config.get_go2rtc_url())
        if not go2rtc_url:
            raise HTTPError(400, 'go2rtc server URL is not configured')

        return go2rtc_url, stream_name

    async def get(self, camera_id=None, op=None) -> None:
        if op == 'stream' and camera_id is not None:
            await self._proxy_mp4_stream(int(camera_id))
            return

        if camera_id is None and op is None:
            await self._list_streams()
            return

        raise HTTPError(400, 'unknown operation')

    @BaseHandler.auth(admin=True)
    async def _list_streams(self) -> None:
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
            self.finish_json({'error': f'go2rtc returned HTTP {response.code}'})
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

        streams = sorted(str(name) for name in payload)
        self.finish_json({'streams': streams, 'count': len(streams)})

    @BaseHandler.auth()
    async def _proxy_mp4_stream(self, camera_id: int) -> None:
        """Proxy go2rtc fragmented MP4 stream through motionEye (no go2rtc ports exposed)."""
        go2rtc_url, stream_name = self._authorize_camera_go2rtc(camera_id)
        parsed = urlparse(go2rtc_url)
        use_ssl = parsed.scheme == 'https'
        host = parsed.hostname
        port = parsed.port or (443 if use_ssl else 80)
        base_path = parsed.path.rstrip('/')
        req_path = f'{base_path}/api/stream.mp4?src={quote(stream_name, safe="")}'

        logging.debug(
            f'proxying go2rtc MP4 stream for camera {camera_id} from {host}:{port}{req_path}'
        )

        try:
            ssl_ctx = ssl.create_default_context() if use_ssl else None
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=ssl_ctx),
                timeout=_GO2RTC_TIMEOUT,
            )
        except Exception as e:
            logging.warning(f'go2rtc MP4 connect failed for camera {camera_id}: {e}')
            raise HTTPError(502, f'could not reach go2rtc: {e}')

        self._upstream_writer = writer

        try:
            headers = [
                f'GET {req_path} HTTP/1.1',
                f'Host: {parsed.netloc}',
                'User-Agent: motionEye-Modern',
                'Connection: close',
            ]
            if parsed.username is not None:
                creds = f'{parsed.username}:{parsed.password or ""}'.encode()
                b64 = base64.b64encode(creds).decode('ascii')
                headers.append(f'Authorization: Basic {b64}')
            raw_req = ('\r\n'.join(headers) + '\r\n\r\n').encode('utf-8')
            writer.write(raw_req)
            await writer.drain()

            status_line = await asyncio.wait_for(
                reader.readline(), timeout=_GO2RTC_TIMEOUT
            )
            if not status_line:
                raise HTTPError(502, 'empty response from go2rtc')

            parts = (
                status_line.decode('latin-1', errors='replace').strip().split(' ', 2)
            )
            status_code = (
                int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 502
            )

            resp_headers: dict[str, str] = {}
            while True:
                line = await asyncio.wait_for(
                    reader.readline(), timeout=_GO2RTC_TIMEOUT
                )
                if not line or line in (b'\r\n', b'\n'):
                    break
                decoded = line.decode('latin-1', errors='replace').strip()
                if ':' in decoded:
                    k, v = decoded.split(':', 1)
                    resp_headers[k.strip().lower()] = v.strip()

            if status_code >= 400:
                raise HTTPError(502, f'go2rtc stream returned HTTP {status_code}')

            self.set_header(
                'Content-Type', resp_headers.get('content-type', 'video/mp4')
            )
            self.set_header('Cache-Control', 'no-store, no-cache, must-revalidate')
            self.set_header('X-Accel-Buffering', 'no')

            is_chunked = 'chunked' in resp_headers.get('transfer-encoding', '').lower()
            if is_chunked:
                async for chunk in _read_chunked(reader):
                    if self._client_closed:
                        break
                    self.write(chunk)
                    await self.flush()
            else:
                while not self._client_closed:
                    chunk = await reader.read(_STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    self.write(chunk)
                    await self.flush()

            if not self._client_closed and not self._finished:
                self.finish()
        except StreamClosedError:
            logging.debug(
                f'client disconnected from go2rtc MP4 stream for camera {camera_id}'
            )
        except HTTPError:
            raise
        except Exception as e:
            logging.warning(f'go2rtc MP4 stream error for camera {camera_id}: {e}')
            if not self._headers_written and not self._finished:
                raise HTTPError(502, f'go2rtc stream error: {e}')
        finally:
            self._upstream_writer = None
            try:
                writer.close()
                await writer.wait_closed()
            except Exception as e:
                logging.debug('closing go2rtc stream writer failed: %s', e)

    @BaseHandler.auth()
    async def post(self, camera_id=None, op=None) -> None:
        """Proxy a WebRTC SDP offer to go2rtc and return the SDP answer."""
        if camera_id is None or op != 'offer':
            raise HTTPError(400, 'unknown operation')

        cid = int(camera_id)
        go2rtc_url, stream_name = self._authorize_camera_go2rtc(cid)

        # Parse incoming SDP offer (accepts JSON {"type":"offer","sdp":"..."} or raw application/sdp)
        content_type = self.request.headers.get('Content-Type', '').lower()
        body_text = (
            self.request.body.decode('utf-8', errors='replace')
            if self.request.body
            else ''
        )

        offer_sdp: object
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

        resp_text = (
            response.body.decode('utf-8', errors='replace') if response.body else ''
        )
        if response.code >= 400:
            logging.warning(
                f'go2rtc WebRTC error for camera {cid}: HTTP {response.code} {resp_text[:200]}'
            )
            self.set_status(502)
            self.finish_json(
                {'error': f'go2rtc rejected WebRTC offer (HTTP {response.code})'}
            )
            return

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
