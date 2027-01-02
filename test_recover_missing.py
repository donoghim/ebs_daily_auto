import csv
import importlib
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

recovery = importlib.import_module('02_recover_missing')


class MissingListTests(unittest.TestCase):
    def test_reads_csv_and_rejects_mismatched_names_and_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing.csv'
            row = ['2026-12-30', '07:00', '스타트', '20261230_070000_스타트.m4a']
            with path.open('w', encoding='utf-8-sig', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(recovery.CSV_COLUMNS)
                writer.writerow(row)
            self.assertEqual(recovery.read_missing_list(path)[0]['product_id'], '132558')

            with path.open('a', encoding='utf-8', newline='') as file:
                csv.writer(file).writerow(row)
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                recovery.read_missing_list(path)

            row[-1] = '20261229_070000_스타트.m4a'
            with path.open('w', encoding='utf-8', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(recovery.CSV_COLUMNS)
                writer.writerow(row)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                recovery.read_missing_list(path)


class NotionRecoveryTests(unittest.TestCase):
    def test_reuses_local_easy_english_and_skips_invalid_and_other_programs(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            csv_path = output / 'missing.csv'
            easy = output / '20261230_072000_이지.m4a'
            other = output / '20261230_070000_스타트.m4a'
            invalid = output / '20261231_072000_이지.m4a'
            with csv_path.open('w', encoding='utf-8-sig', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(recovery.CSV_COLUMNS)
                writer.writerow(('2026-12-30', '07:20', '이지', easy.name))
                writer.writerow(('2026-12-30', '07:00', '스타트', other.name))
                writer.writerow(('2026-12-31', '07:20', '이지', invalid.name))
            for path in (easy, other):
                with path.open('wb') as file:
                    file.write(b'\0\0\0\x18ftyp')
                    file.truncate(recovery.MIN_AUDIO_SIZE + 1)
            invalid.touch()
            pipeline = Mock()
            pipeline.run.return_value = 'verified'
            with patch.dict(sys.modules, {'easy_english.pipeline': pipeline, 'playwright.sync_api': None}), \
                 patch.object(recovery, 'create_drive_service') as drive, \
                 self.assertLogs(recovery.LOGGER, level='INFO'):
                self.assertEqual(recovery.main([str(csv_path), '--output', directory, '--notion']), 1)
            drive.assert_not_called()
            pipeline.run.assert_called_once_with(day=date(2026, 12, 30), local_path=easy, program='이지',
                                                       transcriber='gemini')

    def test_local_range_publishes_only_selected_existing_files_without_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            start = output / '20260103_070000_스타트.m4a'
            for path in (start, output / '20260103_072000_이지.m4a'):
                with path.open('wb') as file:
                    file.write(bytes.fromhex('0000001866747970'))
                    file.truncate(recovery.MIN_AUDIO_SIZE + 1)
            pipeline = Mock()
            pipeline.run.return_value = 'verified'
            with (
                patch.dict(sys.modules, {'easy_english.pipeline': pipeline, 'playwright.sync_api': None}),
                patch.object(recovery, 'create_drive_service') as drive,
                self.assertLogs(recovery.LOGGER, level='INFO') as logs,
            ):
                code = recovery.main(['--output', directory, '--start', '2026-01-03', '--end', '2026-01-04',
                                      '--notion-program', '스타트', '--notion-program', '파워',
                                      '--transcriber', 'whisper'])
            self.assertEqual(code, 1)
            drive.assert_not_called()
            pipeline.run.assert_called_once_with(day=date(2026, 1, 3), local_path=start, program='스타트',
                                                       transcriber='whisper')
            self.assertIn('20260103_074000_파워.m4a', '\n'.join(logs.output))
            self.assertNotIn('20260104', '\n'.join(logs.output))


class ReplayParsingTests(unittest.TestCase):
    def setUp(self):
        self.row = {'date': date(2026, 12, 30), 'time': '070000'}

    def test_matches_exact_archive_date_and_requires_one_episode(self):
        html = '''<table><tbody><tr><td>2026.12.30</td>
                  <td><a href="/auschool/sub/replay?prodId=132558&amp;lectId=1">episode</a></td>
                  </tr></tbody></table>'''
        self.assertIn('lectId=1', recovery.archive_link(html, self.row['date']))
        with_attachment = html.replace(
            '<td><a',
            '<td><a href="/auschool/download/atchfile?lectId=1">pdf</a><a',
            1,
        )
        self.assertIn('/auschool/sub/replay', recovery.archive_link(with_attachment,
                                                                    self.row['date']))
        with self.assertRaisesRegex(ValueError, 'found 0'):
            recovery.archive_link(html, date(2026, 12, 29))
        with self.assertRaisesRegex(ValueError, 'found 2'):
            recovery.archive_link(html.replace('</tbody>', '<tr><td>2026.12.30</td>'
                                  '<td><a href="/auschool/sub/replay?lectId=2">'
                                  'x</a></td></tr></tbody>'),
                                  self.row['date'])

    def test_rejects_preview_wrong_date_and_untrusted_host(self):
        template = '<script>player({src: "%s"});</script>'
        source = 'https://wstrotu.ebs.co.kr/audio/20261230_070000_example.m4a?sig=ok'
        self.assertEqual(recovery.audio_url(template % source, self.row), source)
        for invalid in (
            source + '&end=180',
            source.replace('20261230', '20261229'),
            source.replace('wstrotu.ebs.co.kr', 'example.com'),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                recovery.audio_url(template % invalid, self.row)


class AudioValidationTests(unittest.TestCase):
    def test_checks_container_and_complete_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.m4a'
            path.write_bytes(b'\x00\x00\x00\x18ftyp' + b'\0' * recovery.MIN_AUDIO_SIZE)
            recovery.validate_audio(path, path.stat().st_size)
            with self.assertRaisesRegex(ValueError, 'size'):
                recovery.validate_audio(path, path.stat().st_size + 1)
            path.write_bytes(b'\0' * (recovery.MIN_AUDIO_SIZE + 1))
            with self.assertRaisesRegex(ValueError, 'container'):
                recovery.validate_audio(path)

    def test_downloads_correct_episode_and_cleans_partial_file_on_failure(self):
        row = {
            'date': date(2026, 12, 30),
            'time': '070000',
            'product_id': '132558',
            'filename': '20261230_070000_스타트.m4a',
        }
        details = {'courseId': 'course', 'stepId': 'step', 'lectId': 'lecture'}
        archive = '<table><tbody><tr><td>2026.12.30</td><td>' \
                  '<a href="/auschool/sub/replay?lectId=1">episode</a></td></tr></tbody></table>'
        replay = '<script>player({src: "https://wstrotu.ebs.co.kr/audio/' \
                 '20261230_070000_id.m4a?sig=ok"});</script>'
        page = Mock()
        page.request.post.return_value = Mock(ok=True, text=Mock(return_value=archive))
        page.request.get.return_value = Mock(ok=True, text=Mock(return_value=replay))
        content = b'\x00\x00\x00\x18ftyp' + b'\0' * recovery.MIN_AUDIO_SIZE
        response = Mock(status_code=200, headers={'Content-Length': str(len(content))})
        response.iter_content.return_value = [content]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / row['filename']
            with patch('requests.get', return_value=response):
                recovery.download_broadcast(page, row, details, path)
            recovery.validate_audio(path, len(content))
            self.assertEqual(page.request.post.call_args.kwargs['form']['startDate'], '20261230')

            other = Path(directory) / 'other.m4a'
            response.headers['Content-Length'] = str(len(content) + 1)
            with patch('requests.get', return_value=response), self.assertRaises(ValueError):
                recovery.download_broadcast(page, row, details, other)
            self.assertFalse(other.exists())
            self.assertFalse(list(Path(directory).glob('*.part')))


class DriveUploadTests(unittest.TestCase):
    def test_duplicate_check_skips_matching_and_rejects_conflicting_files(self):
        class Request:
            def __init__(self, value):
                self.value = value

            def execute(self):
                return self.value

        class Files:
            def __init__(self, checksum):
                self.checksum = checksum
                self.created = False

            def list(self, **kwargs):
                return Request({'files': [{'md5Checksum': self.checksum}]})

            def create(self, **kwargs):
                self.created = True
                raise AssertionError('must not create a duplicate')

        class Service:
            def __init__(self, files):
                self.files_object = files

            def files(self):
                return self.files_object

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'episode.m4a'
            path.write_bytes(b'episode')
            files = Files(recovery.file_md5(path))
            with patch('googleapiclient.http.MediaFileUpload'):
                recovery.upload_to_drive(Service(files), 'folder', path)
                self.assertFalse(files.created)
                files.checksum = 'different'
                with self.assertRaisesRegex(ValueError, 'different'):
                    recovery.upload_to_drive(Service(files), 'folder', path)
                self.assertFalse(files.created)

    def test_upload_is_verified_against_drive_metadata(self):
        class Request:
            def __init__(self, value):
                self.value = value

            def execute(self):
                return self.value

        class Files:
            def list(self, **kwargs):
                return Request({'files': []})

            def create(self, **kwargs):
                return Request({
                    'name': 'episode.m4a',
                    'size': '7',
                    'md5Checksum': checksum,
                })

        service = Mock()
        service.files.return_value = Files()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'episode.m4a'
            path.write_bytes(b'episode')
            checksum = recovery.file_md5(path)
            with patch('googleapiclient.http.MediaFileUpload'):
                recovery.upload_to_drive(service, 'folder', path)
                checksum = 'different'
                with self.assertRaisesRegex(ValueError, 'verification failed'):
                    recovery.upload_to_drive(service, 'folder', path)


if __name__ == '__main__':
    unittest.main()
