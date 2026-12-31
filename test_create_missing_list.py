import csv
import importlib
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

missing = importlib.import_module('01_create_missing_list')
recovery = importlib.import_module('02_recover_missing')
common = importlib.import_module('ebs_common')


class DriveListingTests(unittest.TestCase):
    def test_paginates_and_excludes_folders_and_shortcuts(self):
        service = Mock()
        service.files.return_value.list.return_value.execute.side_effect = [
            {
                'nextPageToken': 'next',
                'files': [
                    {'name': '20260701_070000_스타트.m4a', 'mimeType': 'audio/mp4'},
                    {'name': '20260701_072000_이지.m4a', 'mimeType': 'application/vnd.google-apps.folder'},
                ],
            },
            {
                'files': [
                    {'name': '20260701_074000_파워.m4a', 'mimeType': 'audio/mp4'},
                    {'name': 'shortcut.m4a', 'mimeType': 'application/vnd.google-apps.shortcut'},
                ],
            },
        ]
        result = missing.list_drive_filenames(service, 'folder')
        self.assertEqual(result, {'20260701_070000_스타트.m4a', '20260701_074000_파워.m4a'})
        calls = service.files.return_value.list.call_args_list
        self.assertEqual(calls[0].kwargs['pageToken'], None)
        self.assertEqual(calls[1].kwargs['pageToken'], 'next')
        self.assertIn('trashed = false', calls[0].kwargs['q'])

    def test_incomplete_listing_fails_instead_of_reporting_missing(self):
        service = Mock()
        service.files.return_value.list.return_value.execute.return_value = {
            'incompleteSearch': True, 'files': [],
        }
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            missing.list_drive_filenames(service, 'folder')

    def test_incomplete_listing_does_not_create_csv(self):
        service = Mock()
        service.files.return_value.list.return_value.execute.return_value = {
            'incompleteSearch': True, 'files': [],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'missing.csv'
            with patch.object(missing, 'create_drive_service', return_value=(service, 'folder')):
                with self.assertRaisesRegex(RuntimeError, 'incomplete'):
                    missing.main(['--start', '2026-07-01', '--end', '2026-07-17',
                                  '--output', str(output)])
            self.assertFalse(output.exists())

    def test_read_only_scope_requires_access_to_all_metadata(self):
        common.validate_drive_scopes({common.DRIVE_METADATA_READ_SCOPE}, read_only=True)
        common.validate_drive_scopes({common.DRIVE_READ_SCOPE}, read_only=True)
        with self.assertRaisesRegex(ValueError, 'read or metadata'):
            common.validate_drive_scopes({common.DRIVE_FILE_SCOPE}, read_only=True)
        with self.assertRaisesRegex(ValueError, 'drive.readonly'):
            common.validate_drive_scopes({common.DRIVE_READ_SCOPE})

    def test_read_only_access_does_not_require_folder_write_permission(self):
        service = Mock()
        service.files.return_value.get.return_value.execute.return_value = {
            'mimeType': 'application/vnd.google-apps.folder',
        }
        variables = {
            'GCP_CLIENT_ID': 'client',
            'GCP_CLIENT_SECRET': 'secret',
            'GCP_REFRESH_TOKEN': 'token',
            'GDRIVE_FOLDER_ID': 'folder',
        }
        with patch.dict('os.environ', variables), \
                patch('google.oauth2.credentials.Credentials') as credentials, \
                patch('requests.get') as token_info, \
                patch('googleapiclient.discovery.build', return_value=service):
            credentials.return_value.token = 'access'
            token_info.return_value.json.return_value = {'scope': common.DRIVE_METADATA_READ_SCOPE}
            actual_service, folder_id = common.create_drive_service(read_only=True)
        self.assertIs(actual_service, service)
        self.assertEqual(folder_id, 'folder')
        self.assertEqual(service.files.return_value.get.call_args.kwargs['fields'], 'id,mimeType')


class MissingCsvTests(unittest.TestCase):
    def test_july_range_and_existing_file_comparison(self):
        self.assertEqual(len(missing.missing_rows(date(2026, 7, 1), date(2026, 7, 17), set())), 45)
        rows = missing.missing_rows(date(2026, 7, 1), date(2026, 7, 17), {
            '20260701_070000_스타트.m4a',
            '20260717_074000_파워.m4a',
        })
        self.assertEqual(len(rows), 43)
        self.assertFalse(any(row[0] in ('2026-07-05', '2026-07-12') for row in rows))
        self.assertEqual(rows[0], ('2026-07-01', '07:20', '이지', '20260701_072000_이지.m4a'))
        self.assertEqual(rows[-1], ('2026-07-17', '07:20', '이지', '20260717_072000_이지.m4a'))

    def test_creates_recovery_compatible_csv_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'missing.csv'
            service = Mock()
            service.files.return_value.list.return_value.execute.return_value = {
                'files': [{'name': '20260701_070000_스타트.m4a', 'mimeType': 'audio/mp4'}],
            }
            with patch.object(missing, 'create_drive_service', return_value=(service, 'folder')) as auth:
                status = missing.main(['--start', '2026-07-01', '--end', '2026-07-01',
                                       '--output', str(output)])
                self.assertEqual(status, 0)
                auth.assert_called_once_with(read_only=True)
            self.assertEqual([row['filename'] for row in recovery.read_missing_list(output)], [
                '20260701_072000_이지.m4a', '20260701_074000_파워.m4a',
            ])
            original = output.read_bytes()
            with patch.object(missing, 'create_drive_service') as auth:
                with self.assertRaises(FileExistsError):
                    missing.main(['--start', '2026-07-01', '--end', '2026-07-01',
                                  '--output', str(output)])
                auth.assert_not_called()
            self.assertEqual(output.read_bytes(), original)

    def test_empty_csv_is_safe_recovery_noop(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'empty.csv'
            missing.write_csv(output, [])
            with output.open(encoding='utf-8-sig', newline='') as file:
                self.assertEqual(list(csv.reader(file)), [list(recovery.CSV_COLUMNS)])
            with patch.object(recovery, 'create_drive_service') as auth:
                result = recovery.main([str(output), '--output', str(Path(directory) / 'audio'), '--upload'])
                self.assertEqual(result, 0)
                auth.assert_not_called()
                self.assertFalse((Path(directory) / 'audio').exists())

    def test_invalid_date_range_fails_before_accessing_drive(self):
        with patch.object(missing, 'create_drive_service') as auth:
            with self.assertRaises(SystemExit):
                missing.main(['--start', '2026-07-17', '--end', '2026-07-01',
                              '--output', 'unused.csv'])
            auth.assert_not_called()


if __name__ == '__main__':
    unittest.main()
