import argparse
import csv
import logging
import pathlib
import sys
from datetime import timedelta

from downloader_playwright import parse_broadcast_date
from ebs_common import CSV_COLUMNS, PROGRAMS, create_drive_service


LOGGER = logging.getLogger(__name__)
EXCLUDED_MIME_TYPES = {
    'application/vnd.google-apps.folder',
    'application/vnd.google-apps.shortcut',
}


def list_drive_filenames(service, folder_id):
    parent = folder_id.replace('\\', '\\\\').replace("'", "\\'")
    query = f"'{parent}' in parents and trashed = false"
    filenames = set()
    page_token = None
    while True:
        response = service.files().list(
            q=query, fields='nextPageToken,incompleteSearch,files(name,mimeType)',
            pageSize=1000, pageToken=page_token, supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        if response.get('incompleteSearch'):
            raise RuntimeError('Drive returned an incomplete file listing')
        if 'files' not in response:
            raise RuntimeError('Drive response did not contain a file listing')
        for item in response['files']:
            if not isinstance(item.get('name'), str) or not item.get('mimeType'):
                raise RuntimeError('Drive returned a file without a name or MIME type')
            if item['mimeType'] not in EXCLUDED_MIME_TYPES:
                filenames.add(item['name'])
        page_token = response.get('nextPageToken')
        if not page_token:
            return filenames


def missing_rows(start_date, end_date, existing_names):
    rows = []
    for offset in range((end_date - start_date).days + 1):
        current = start_date + timedelta(days=offset)
        if current.weekday() == 6:
            continue
        for program, (time, _) in PROGRAMS.items():
            filename = f'{current:%Y%m%d}_{time}_{program}.m4a'
            if filename not in existing_names:
                rows.append((current.isoformat(), f'{time[:2]}:{time[2:4]}', program, filename))
    return rows


def write_csv(output_path, rows):
    with output_path.open('x', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Create a missing-broadcast CSV by checking Google Drive.')
    parser.add_argument('--start', required=True, type=parse_broadcast_date, metavar='YYYY-MM-DD')
    parser.add_argument('--end', required=True, type=parse_broadcast_date, metavar='YYYY-MM-DD')
    parser.add_argument('--output', required=True, type=pathlib.Path, help='New CSV file to create')
    args = parser.parse_args(argv)
    if args.end < args.start:
        parser.error('--end must be on or after --start')
    if args.output.exists():
        raise FileExistsError(f'output already exists: {args.output}')

    service, folder_id = create_drive_service(read_only=True)
    existing = list_drive_filenames(service, folder_id)
    rows = missing_rows(args.start, args.end, existing)
    write_csv(args.output, rows)
    LOGGER.info('Created %s: %d missing broadcasts', args.output, len(rows))
    return 0


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    try:
        sys.exit(main())
    except Exception as exc:
        LOGGER.error('%s', exc)
        sys.exit(1)
