import argparse
import csv
import hashlib
import logging
import os
import pathlib
import re
import sys
import tempfile
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urljoin, urlsplit

from downloader_playwright import KST, parse_broadcast_date
from ebs_common import (
    CSV_COLUMNS,
    MANUAL_LOGIN_PROMPT,
    PROGRAMS,
    create_drive_service,
)

LOGGER = logging.getLogger(__name__)
BASE_URL = 'https://5dang.ebs.co.kr'
MIN_AUDIO_SIZE = 3 * 1024 * 1024


def read_missing_list(csv_path):
    rows = []
    seen = set()
    with csv_path.open(encoding='utf-8-sig', newline='') as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(CSV_COLUMNS):
            raise ValueError(f'CSV columns must be: {", ".join(CSV_COLUMNS)}')
        for line_number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f'CSV line {line_number}: invalid column count')
            date_text, time_text, program, filename = (row[key].strip() for key in CSV_COLUMNS)
            try:
                date = datetime.strptime(date_text, '%Y-%m-%d').date()
            except ValueError as exc:
                raise ValueError(f'CSV line {line_number}: invalid date') from exc
            if date.isoformat() != date_text or program not in PROGRAMS:
                raise ValueError(f'CSV line {line_number}: invalid date or program')
            time, product_id = PROGRAMS[program]
            expected = f'{date:%Y%m%d}_{time}_{program}.m4a'
            if time_text != f'{time[:2]}:{time[2:4]}' or filename != expected:
                raise ValueError(f'CSV line {line_number}: time or filename does not match')
            if filename in seen:
                raise ValueError(f'CSV line {line_number}: duplicate filename {filename}')
            seen.add(filename)
            rows.append({'date': date, 'time': time, 'program': program,
                         'product_id': product_id, 'filename': filename})
    return rows


def validate_audio(path, expected_size=None):
    size = path.stat().st_size
    if size <= MIN_AUDIO_SIZE or (expected_size is not None and size != expected_size):
        raise ValueError(f'invalid audio size: {size} bytes')
    with path.open('rb') as file:
        if file.read(12)[4:8] != b'ftyp':
            raise ValueError('file is not an MP4 audio container')


def archive_link(html, date):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    wanted_date = date.strftime('%Y.%m.%d')
    links = []
    for row in soup.select('tbody tr'):
        if wanted_date not in row.get_text(' ', strip=True):
            continue
        link = row.select_one('a[href*="/auschool/sub/replay"][href*="lectId="]')
        if link:
            links.append(link.get('href'))
    if len(links) != 1:
        raise ValueError(f'expected one archive episode for {wanted_date}, found {len(links)}')
    url = urljoin(BASE_URL, links[0])
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != '5dang.ebs.co.kr':
        raise ValueError('unexpected archive URL')
    return url


def audio_url(html, row):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    urls = []
    for script in soup.find_all('script'):
        text = script.string or script.get_text()
        urls.extend(re.findall(r"""src:\s*['"]([^'"]+\.m4a[^'"]*)['"]""", text))
    expected_prefix = f'{row["date"]:%Y%m%d}_{row["time"]}_'
    matches = []
    for url in urls:
        parsed = urlsplit(url)
        hostname = parsed.hostname or ''
        if (parsed.scheme != 'https'
                or not (hostname == 'ebs.co.kr' or hostname.endswith('.ebs.co.kr'))
                or not pathlib.PurePosixPath(parsed.path).name.startswith(expected_prefix)
                or '180' in parse_qs(parsed.query).get('end', [])):
            continue
        matches.append(url)
    matches = list(dict.fromkeys(matches))
    if len(matches) != 1:
        raise ValueError('matching full-length audio source not found; check EBS login and subscription')
    return matches[0]


def request_html(response, description):
    if not response.ok:
        raise ValueError(f'{description} failed: HTTP {response.status}')
    return response.text()


def get_program_details(page, product_id):
    page.goto(f'{BASE_URL}/auschool/sub/replay?prodId={product_id}',
              wait_until='domcontentloaded', timeout=30000)
    result = {}
    for element_id in ('courseId', 'stepId', 'lectId'):
        element = page.locator(f'#{element_id}').first
        result[element_id] = element.input_value(timeout=30000)
        if not result[element_id]:
            raise ValueError(f'missing {element_id} for program {product_id}')
    return result


def download_broadcast(page, row, details, destination):
    import requests

    date_stamp = row['date'].strftime('%Y%m%d')
    form = {
        'prodId': row['product_id'],
        **details,
        'pageNum': '1',
        'orderby': 'NEW',
        'pdfOnly': '',
        'situ': '',
        'startDate': date_stamp,
        'endDate': date_stamp,
        'date': '',
        'pageSize': '10',
        'subMenuId': '',
        'prodChrgClsNm': '',
    }
    archive = page.request.post(f'{BASE_URL}/auschool/replayAjax', form=form, timeout=30000)
    replay_url = archive_link(request_html(archive, 'archive search'), row['date'])
    replay = page.request.get(replay_url, timeout=30000)
    source = audio_url(request_html(replay, 'replay page'), row)

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix='.ebs-', suffix='.part',
                                         delete=False) as file:
            temporary_path = pathlib.Path(file.name)
            try:
                with requests.get(source, stream=True, timeout=(30, 120), allow_redirects=False) as response:
                    if response.status_code != 200:
                        raise ValueError(f'audio download failed: HTTP {response.status_code}')
                    content_length = response.headers.get('Content-Length')
                    expected_size = int(content_length) if content_length is not None else None
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            file.write(chunk)
            except requests.RequestException as exc:
                raise RuntimeError(f'audio download failed: {type(exc).__name__}') from None
        validate_audio(temporary_path, expected_size)
        # An exclusive hard link prevents overwriting a file created during the download.
        os.link(temporary_path, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def file_md5(path):
    checksum = hashlib.md5()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def upload_to_drive(service, folder_id, path):
    from googleapiclient.http import MediaFileUpload

    checksum = file_md5(path)
    name = path.name.replace('\\', '\\\\').replace("'", "\\'")
    parent = folder_id.replace('\\', '\\\\').replace("'", "\\'")
    query = f"'{parent}' in parents and name = '{name}' and trashed = false"
    matches = []
    page_token = None
    while True:
        response = service.files().list(
            q=query, fields='nextPageToken,files(id,name,size,md5Checksum)',
            pageSize=100, pageToken=page_token, supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        matches.extend(response.get('files', []))
        page_token = response.get('nextPageToken')
        if not page_token:
            break
    if matches:
        if all(item.get('md5Checksum') == checksum for item in matches):
            LOGGER.info('Drive already contains matching file: %s', path.name)
            return
        raise ValueError('Drive already contains a different or unverifiable file with this name')

    media = MediaFileUpload(str(path), mimetype='audio/mp4', resumable=True)
    created = service.files().create(
        body={'name': path.name, 'parents': [folder_id]}, media_body=media,
        fields='id,name,size,md5Checksum', supportsAllDrives=True,
    ).execute()
    if (created.get('name') != path.name or created.get('md5Checksum') != checksum
            or int(created.get('size', 0)) != path.stat().st_size):
        raise ValueError('Drive upload completed but file verification failed')
    LOGGER.info('Uploaded and verified: %s', path.name)


def local_lesson_rows(start, end, programs):
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() == 6:
            continue
        for program in programs:
            time, _ = PROGRAMS[program]
            yield {'date': day, 'program': program, 'filename': f'{day:%Y%m%d}_{time}_{program}.m4a'}


def publish_local_lessons(rows, output, *, transcriber):
    if not rows:
        LOGGER.info('No matching recordings to publish to Notion')
        return set()
    try:
        from easy_english.pipeline import run as publish_lesson
    except ImportError:
        LOGGER.error('Install the Notion lesson dependencies from requirements-easy-english.txt')
        return {row['filename'] for row in rows}

    failed = set()
    for row in rows:
        name = row['filename']
        path = output / name
        try:
            validate_audio(path)
        except (OSError, ValueError) as exc:
            LOGGER.error('%s: local recording unavailable or invalid (%s)', name, exc)
            failed.add(name)
            continue
        try:
            result = publish_lesson(day=row['date'], local_path=path, program=row['program'],
                                    transcriber=transcriber)
            LOGGER.info('%s: Notion: %s', name, result)
        except Exception as exc:
            status = getattr(exc, 'status_code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
            LOGGER.error('%s: Notion publication failed (%s%s)', name, type(exc).__name__,
                         f', HTTP {status}' if status else '')
            failed.add(name)
    return failed


def main(argv=None):
    parser = argparse.ArgumentParser(description='Recover missing EBS broadcasts or publish local lessons.')
    parser.add_argument('csv', nargs='?', type=pathlib.Path, help='CSV containing dates and expected filenames')
    parser.add_argument('--output', type=pathlib.Path, required=True, help='Local audio directory')
    parser.add_argument('--upload', action='store_true', help='Also upload verified files to Google Drive')
    parser.add_argument('--notion', action='store_true', help='Publish Easy English lessons from local recordings')
    parser.add_argument('--notion-program', action='append', choices=PROGRAMS,
                        help='Select a program for Notion publication; repeat to select more')
    parser.add_argument('--transcriber', choices=('gemini', 'whisper'), default='gemini',
                        help='Transcription method for local lessons (default: gemini)')
    parser.add_argument('--start', type=parse_broadcast_date, help='First local recording date for Notion')
    parser.add_argument('--end', type=parse_broadcast_date, help='Last local recording date for Notion')
    args = parser.parse_args(argv)
    programs = tuple(dict.fromkeys(args.notion_program or (('이지',) if args.notion else ())))
    if args.csv is None:
        if not (args.start and args.end and programs) or args.upload:
            parser.error('Local-only publishing requires --start, --end and a Notion program, without --upload')
        if not args.start <= args.end <= datetime.now(KST).date():
            parser.error('Use an ordered date range ending no later than today (KST)')
        rows = list(local_lesson_rows(args.start, args.end, programs))
        failed = publish_local_lessons(rows, args.output, transcriber=args.transcriber)
        LOGGER.info('Notion finished: %d succeeded or already registered, %d failed',
                    len(rows) - len(failed), len(failed))
        return 1 if failed else 0
    if args.start or args.end:
        parser.error('--start and --end are for local-only publishing without a CSV')
    rows = read_missing_list(args.csv)
    if not rows:
        LOGGER.info('CSV contains no missing broadcasts')
        return 0
    args.output.mkdir(parents=True, exist_ok=True)
    drive = create_drive_service() if args.upload else None

    pending = []
    failed = set()
    for row in rows:
        destination = args.output / row['filename']
        if destination.exists():
            try:
                validate_audio(destination)
                LOGGER.info('Using existing file: %s', row['filename'])
            except (OSError, ValueError) as exc:
                LOGGER.error('%s: existing file is invalid: %s', row['filename'], exc)
                failed.add(row['filename'])
        else:
            pending.append(row)

    if pending:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=False)
            try:
                page = browser.new_page()
                if os.environ.get('EBS_USERNAME') and os.environ.get('EBS_PASSWORD'):
                    from downloader_playwright import attempt_login

                    if not attempt_login(page):
                        raise RuntimeError('EBS login failed')
                else:
                    page.goto(f'{BASE_URL}/login', wait_until='domcontentloaded', timeout=30000)
                    print(MANUAL_LOGIN_PROMPT, flush=True)
                    try:
                        input()
                    except EOFError:
                        LOGGER.error('EBS manual login was not confirmed; recovery cancelled')
                        return 1
                details = {}
                for row in pending:
                    try:
                        product_id = row['product_id']
                        if product_id not in details:
                            details[product_id] = get_program_details(page, product_id)
                        download_broadcast(page, row, details[product_id], args.output / row['filename'])
                        LOGGER.info('Downloaded: %s', row['filename'])
                    except Exception as exc:
                        LOGGER.error('%s: %s', row['filename'], exc)
                        failed.add(row['filename'])
            finally:
                browser.close()

    available = [row for row in rows if row['filename'] not in failed]
    if drive:
        for row in available:
            try:
                upload_to_drive(*drive, args.output / row['filename'])
            except Exception as exc:
                LOGGER.error('%s: Drive upload failed: %s', row['filename'], exc)
                failed.add(row['filename'])
    if programs:
        lessons = [row for row in available if row['program'] in programs]
        failed.update(publish_local_lessons(lessons, args.output, transcriber=args.transcriber))
    LOGGER.info('Finished: %d succeeded, %d failed', len(rows) - len(failed), len(failed))
    return 1 if failed else 0


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        LOGGER.error('%s', exc)
        sys.exit(1)
