import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

import downloader_playwright as daily


class DailyReplayTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.multiple(daily, EBS_USERNAME=None, EBS_PASSWORD=None, SKIP_UPLOAD=None,
                       GDRIVE_FOLDER_ID='test-folder', DEBUG_PLAYWRIGHT=None).start()
        patch.dict('os.environ', GCP_CLIENT_ID='test-id', GCP_CLIENT_SECRET='test-secret',
                   GCP_REFRESH_TOKEN='test-token').start()
        clock = patch.object(daily, 'datetime').start()
        clock.now.return_value = datetime(2026, 12, 31, 18, tzinfo=daily.KST)
        self.uploaded = {}
        self.upload = patch('downloader.upload_to_drive', side_effect=self.record_upload).start()

        playwright = patch('playwright.sync_api.sync_playwright').start()
        context = playwright.return_value.__enter__.return_value.chromium.launch.return_value.new_context.return_value
        context.cookies.return_value = []
        self.page = context.new_page.return_value
        self.programs = {'132558': '070000', '187': '072000', '191': '074000'}
        self.body = b'a' * (3 * 1024 * 1024 + 1)
        self.captures = dict.fromkeys(self.programs, self.body)
        self.timed_out = set()
        self.audio_links = []
        self.page.goto.side_effect = self.navigate
        self.page.query_selector_all.side_effect = self.select

    def record_upload(self, path, *_):
        self.uploaded[path.name] = path.read_bytes()

    def audio_url(self, program):
        return f'https://audio.example/20261231_{self.programs[program]}_aod.m4a'

    def navigate(self, url, *, wait_until, timeout):
        self.page.url = url
        if 'prodId=' not in url:
            return
        self.assertEqual(wait_until, 'domcontentloaded')
        program = url.split('prodId=')[1]
        if program in self.captures:
            response = Mock(status=200, request=Mock(url=self.audio_url(program)))
            response.body.return_value = self.captures[program]
            self.page.on.call_args.args[1](response)
        if program in self.timed_out:
            raise PlaywrightTimeoutError('Replay navigation timed out')

    def select(self, selector):
        if selector == 'a[href*="/auschool/sub/replay"]':
            return [Mock(**{'get_attribute.return_value': f'/auschool/sub/replay?prodId={pid}'})
                    for pid in self.programs]
        if selector == 'audio source, source':
            return [Mock(**{'get_attribute.return_value': link}) for link in self.audio_links]
        return []

    def test_captured_audio_is_uploaded_without_dom_links_even_after_timeout(self):
        self.timed_out = set(self.programs)
        with self.assertLogs(daily.logger, level='ERROR'):
            daily.main()
        self.assertEqual(self.uploaded, {
            '20261231_070000_스타트.m4a': self.body,
            '20261231_072000_이지.m4a': self.body,
            '20261231_074000_파워.m4a': self.body,
        })

    def test_short_capture_without_dom_links_still_fails(self):
        self.captures = {'132558': b'a' * (3 * 1024 * 1024)}
        with self.assertLogs(daily.logger, level='ERROR'), self.assertRaises(SystemExit) as exc:
            daily.main()
        self.assertEqual(exc.exception.code, 2)
        self.upload.assert_not_called()

    def test_dom_fallback_downloads_a_program_missing_from_valid_captures(self):
        self.captures = {'132558': self.body}
        self.audio_links = [self.audio_url('187')]
        self.page.request.get.return_value = Mock(status=200, **{'body.return_value': self.body})
        daily.main()
        self.assertEqual(set(self.uploaded), {'20261231_070000_스타트.m4a', '20261231_072000_이지.m4a'})
