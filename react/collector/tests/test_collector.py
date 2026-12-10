import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import fcntl
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector as c


class ParserTests(unittest.TestCase):
    def test_invalid_and_empty_are_not_candidates(self):
        for body, status in [("<html>error</html>", "invalid_playlist"), ("#EXTM3U\n", "empty_playlist")]:
            with self.assertRaises(c.ProbeFailure) as error:
                c.parse_playlist(body, "https://example.test/a.m3u8")
            self.assertEqual(error.exception.status, status)

    def test_relative_segments_and_key_attributes(self):
        result = c.parse_playlist('#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:8\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://key",KEYFORMAT="com.apple.streamingkeydelivery"\n#EXTINF:6,\n../clip.ts\n', "https://example.test/ch01/list.m3u8")
        self.assertEqual(result['segments'], ['https://example.test/clip.ts'])
        self.assertEqual(result['media_sequence'], 8)
        self.assertEqual(result['keys'][0]['KEYFORMAT'], 'com.apple.streamingkeydelivery')

    def test_dns_timeout_and_access_errors(self):
        config = c.Config(start=1, end=1)
        for reason, expected in [(socket.gaierror('DNS failure'), 'dns_error'), (TimeoutError(), 'timeout')]:
            with patch.object(c, 'urlopen', side_effect=URLError(reason)):
                self.assertEqual(c.probe_channel(1, config)['status'], expected)

    def test_limits_and_file_urls_rejected(self):
        for values in [{'end': 100}, {'workers': 0}, {'decode_workers': 5}, {'playlist_id': 'x'}, {'url_template': 'file:///etc/passwd'}]:
            with self.assertRaises(ValueError):
                c.Config(**values)

    def test_known_standby_and_static_are_distinct(self):
        frame = bytes([100]) * c.SAMPLE_SIZE
        self.assertEqual(c.classify_frames(frame * 3, [frame], 6), 'standby')
        self.assertEqual(c.classify_frames(frame * 3, [], 6), 'static')
        self.assertEqual(c.classify_frames(bytes(c.SAMPLE_SIZE) * 3, [], 6), 'black')
        self.assertEqual(c.classify_frames(frame + bytes([120]) * c.SAMPLE_SIZE, [], 6), 'unclassified')

    def test_nonfinite_playlist_numbers_are_rejected(self):
        for tag in ('#EXT-X-TARGETDURATION:NaN', '#EXT-X-MEDIA-SEQUENCE:-1'):
            with self.assertRaises(c.ProbeFailure):
                c.parse_playlist(f'#EXTM3U\n{tag}\n#EXTINF:6,\nsegment.ts\n', 'https://example.test/list.m3u8')

    def test_template_file_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'standby.pgm'
            pixels = bytes([100]) * c.SAMPLE_SIZE
            path.write_bytes(b'P5\n32 18\n255\n' + pixels)
            self.assertEqual(c.load_templates(Path(directory)), [pixels])
            path.write_bytes(b'P5\n32 18\n255\n' + pixels[:-1])
            with self.assertRaises(ValueError):
                c.load_templates(Path(directory))


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        responses = {
            '/ch01/list.m3u8': (200, '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=64000,CODECS="mp4a.40.2"\naudio.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=160x90\n../media/stream.m3u8\n'),
            '/ch02/list.m3u8': (404, ''),
            '/ch03/list.m3u8': (403, ''),
            '/ch04/list.m3u8': (200, '<html>error</html>'),
            '/ch05/list.m3u8': (200, '#EXTM3U\n'),
            '/ch06/list.m3u8': (200, '#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,KEYFORMAT="com.apple.streamingkeydelivery",URI="skd://key"\n#EXTINF:6,\nclip.ts\n'),
            '/ch07/list.m3u8': (200, '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=160x90\n../fmp4/stream.m3u8\n'),
            '/ch08/list.m3u8': (200, '#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\nmissing.ts\n#EXT-X-ENDLIST\n'),
        }
        if self.path in responses:
            status, body = responses[self.path]
            self.send_response(status)
            self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
            self.end_headers()
            self.wfile.write(body.encode())
        else:
            super().do_GET()


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg is required for the integration fixture')
class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory(prefix='jpotv-fixture-')
        root = Path(cls.fixture.name)
        for name, extra in [('media', []), ('fmp4', ['-hls_segment_type', 'fmp4'])]:
            directory = root / name
            directory.mkdir()
            command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10', '-t', '8', '-c:v', 'libx264', '-threads', '1', '-g', '20', '-pix_fmt', 'yuv420p', '-f', 'hls', '-hls_time', '2', '-hls_list_size', '0'] + extra + [str(directory / 'stream.m3u8')]
            subprocess.run(command, check=True, capture_output=True, timeout=30)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=cls.fixture.name))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url_template = f'http://127.0.0.1:{cls.server.server_port}/{{channel}}/list.m3u8'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.fixture.cleanup()

    def setUp(self):
        self.output = tempfile.TemporaryDirectory(prefix='jpotv-results-')
        self.addCleanup(self.output.cleanup)
        self.config = c.Config(output=Path(self.output.name), start=1, end=8, url_template=self.url_template, timeout=2, decode_timeout=15)

    def test_real_hls_decode_and_failure_classification(self):
        document = c.scan(self.config)
        records = {record['id']: record for record in document['channels']}
        self.assertEqual(records['ch01']['status'], 'playable')
        self.assertEqual(records['ch07']['status'], 'playable')
        for channel in ('ch01', 'ch07'):
            image = self.config.output / records[channel]['thumbnail'].removeprefix('/data/')
            self.assertTrue(image.read_bytes().startswith(b'\xff\xd8'))
            self.assertEqual(records[channel]['content_status'], 'unclassified')
            self.assertTrue(records[channel]['last_success_at'])
        expected = {'ch02': 'missing', 'ch03': 'access_denied', 'ch04': 'invalid_playlist', 'ch05': 'empty_playlist', 'ch06': 'unverified', 'ch08': 'unverified'}
        for channel, status in expected.items():
            self.assertEqual(records[channel]['status'], status)
        self.assertEqual(records['ch06']['reason'], 'protected_stream')
        self.assertEqual(records['ch08']['reason'], 'decode_failed')
        self.assertEqual(json.loads((self.config.output / 'manifest.json').read_text()), document)

    def test_probe_only_does_not_decode(self):
        with patch.object(c, 'decode_channel', side_effect=AssertionError('should not decode')):
            document = c.scan(self.config, probe_only=True)
        self.assertTrue(document['probe_only'])
        self.assertEqual(document['summary']['unverified'], 4)

    def test_failure_retains_image_but_expires_and_url_change_clears_it(self):
        first = c.scan(replace(self.config, end=1))['channels'][0]
        self.assertEqual(first['status'], 'playable')
        with patch.object(c, 'fetch_playlist', side_effect=c.ProbeFailure('timeout', 'timeout')):
            second = c.scan(replace(self.config, end=1))['channels'][0]
        self.assertTrue(second['stale'])
        self.assertEqual(second['status'], 'timeout')
        self.assertEqual(second['last_success_at'], first['last_success_at'])
        self.assertTrue((self.config.output / second['thumbnail'].removeprefix('/data/')).exists())
        document = json.loads((self.config.output / 'manifest.json').read_text())
        document['channels'][0]['last_success_at'] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        (self.config.output / 'manifest.json').write_text(json.dumps(document))
        with patch.object(c, 'fetch_playlist', side_effect=c.ProbeFailure('timeout', 'timeout')):
            third = c.scan(replace(self.config, end=1))['channels'][0]
        self.assertFalse(third['stale'])
        self.assertIsNone(third['thumbnail'])
        # This fixture URL does not use playlist_id; test a genuinely changed URL.
        newer = copy.deepcopy(first)
        newer.update(url='https://different.test/list.m3u8', status='timeout', thumbnail=None, stale=False, last_success_at=None)
        directory = self.config.output / 'generations' / 'changed'
        directory.mkdir()
        c.carry_previous(newer, first, self.config, directory)
        self.assertIsNone(newer['last_success_at'])

    def test_incomplete_scan_does_not_replace_published_manifest(self):
        original = c.scan(replace(self.config, end=1), probe_only=True)
        with patch.object(c, 'probe_channel', side_effect=RuntimeError('fixture failure')):
            with self.assertRaises(RuntimeError):
                c.scan(self.config)
        self.assertEqual(json.loads((self.config.output / 'manifest.json').read_text()), original)

    def test_lock_prevents_overlapping_processes(self):
        with (self.config.output / '.collector.lock').open('w') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = subprocess.run([sys.executable, c.__file__, '--once', '--output', str(self.config.output)], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn('another collector', result.stderr)


if __name__ == '__main__':
    unittest.main()
