import hashlib
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from ebs_common import PROGRAMS, create_drive_service
from .gemini_transcriber import GeminiTranscriptionError, transcribe_gemini
from .lesson import LessonValidationError, generate
from .provider import provider
from .notion import Notion, render
from .transcriber import transcribe


PROGRAM_TITLES = {
    '스타트': 'Start English',
    '이지': 'Easy English',
    '파워': 'Power English',
}


def recording(day, path):
    service, folder = create_drive_service(read_only=True)
    files = service.files()
    name = f'{day:%Y%m%d}_072000_이지.m4a'
    query = f"'{folder}' in parents and name = '{name}' and trashed = false"
    result = files.list(q=query, fields='nextPageToken,files(id,size,md5Checksum)',
                        supportsAllDrives=True, includeItemsFromAllDrives=True,
                        orderBy='createdTime desc').execute(num_retries=3)
    candidates = result['files']
    if not candidates or result.get('nextPageToken') or len({f.get('md5Checksum') for f in candidates}) != 1:
        raise ValueError('Missing or conflicting recording')
    f = candidates[0]
    if not 3 * 1024**2 < int(f['size']) < 100 * 1024**2:
        raise ValueError('Invalid size')
    data = files.get_media(fileId=f['id'], supportsAllDrives=True).execute(num_retries=3)
    if (len(data) != int(f['size']) or data[4:8] != b'ftyp'
            or hashlib.md5(data).hexdigest() != f['md5Checksum']):
        raise ValueError('Drive checksum mismatch')
    path.write_bytes(data)
    return f['id']


def report(message):
    print(message, flush=True)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf8') as out:
            print(message, file=out)


def run(*, day=None, local_path=None, program='이지', transcriber='gemini'):
    today = datetime.now(timezone(timedelta(hours=9))).date()
    day = day or date.fromisoformat(os.getenv('LESSON_DATE') or str(today))
    if day > today:
        raise ValueError('Future broadcast')
    if day.weekday() == 6:
        return 'Sunday skipped'
    preview = local_path is None and os.getenv('PREVIEW') == 'true'
    program_title = PROGRAM_TITLES[program]
    time, _ = PROGRAMS[program]
    report(f'{program_title} {day} KST')
    root = os.environ.get('NOTION_PARENT_PAGE_ID')
    token = os.environ.get('NOTION_TOKEN')
    backend = provider()
    report(f'Provider: {backend.name}')
    configured = root and token and backend.key
    if not configured and not preview:
        if local_path is not None:
            report('Set NOTION_PARENT_PAGE_ID, NOTION_TOKEN and the lesson provider API key')
            raise RuntimeError('Missing credentials')
        if os.getenv('MANUAL_LESSON') == 'true':
            raise RuntimeError('Missing credentials')
        return '::warning::Notion publishing inactive. Configure Easy English secrets.'
    title = day.isoformat() if local_path is not None else day.strftime('%m%d')
    if not preview:
        report('Checking Notion for an existing page')
        notion = Notion(token)
        if local_path is not None:
            root = str(UUID(root))
            if notion.page_title(root) != 'EBS 생성':
                report('Set NOTION_PARENT_PAGE_ID to the EBS 생성 page')
                raise ValueError('Unexpected Notion parent page')
            parent = notion.find(root, program_title)
            if not parent:
                report(f'Notion child page is missing or inaccessible: {program_title}')
                raise ValueError('Missing Notion child page')
        else:
            parent = notion.month(root, day)
        if parent and notion.find(parent, title):
            return 'Existing day preserved'
    file_id = None
    if local_path is not None:
        if transcriber == 'gemini':
            report('Transcribing the local recording with Gemini')
            try:
                transcript = transcribe_gemini(local_path)
            except GeminiTranscriptionError as exc:
                report(f'Transcription failed: {exc}')
                raise
        elif transcriber == 'whisper':
            report('Transcribing the local recording with Whisper')
            transcript = transcribe(local_path)
        else:
            raise ValueError('Unknown local transcription method')
    else:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'broadcast.m4a'
            report('Checking Drive recording')
            file_id = recording(day, path)
            report('Transcribing locally')
            transcript = transcribe(path)
    if preview and not backend.key:
        return 'Preview only. Drive and transcription verified. Generation skipped without API key.'
    report('Generating and validating lesson')
    try:
        script, lesson = generate(day, transcript, backend, program_title=program_title)
    except LessonValidationError as exc:
        report(f'Lesson validation failed: {exc}')
        raise
    report('Formatting the lesson for Notion')
    blocks = render(day, file_id, script, lesson, program_title=program_title,
                    broadcast_time=f'{time[:2]}:{time[2:4]}')
    report(f'Validated {len(script.dialogues)} dialogue(s), {len(blocks)} blocks')
    if preview:
        return 'Preview only. No Notion writes.'
    report('Creating and verifying Notion page')
    if local_path is None:
        parent = notion.month(root, day, create=True)
    return notion.publish(parent, title, blocks)


if __name__ == '__main__':
    try:
        report(run())
    except Exception as exc:
        # Public Actions logs must not contain signed URLs, transcript or page IDs.
        status = getattr(exc, 'status_code', None) or getattr(getattr(exc, 'response', None), 'status_code', '')
        report(f'::error::Easy English failed at the last reported step ({type(exc).__name__} {status})')
        sys.exit(1)
