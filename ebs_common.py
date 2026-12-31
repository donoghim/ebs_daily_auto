import os
import pathlib

from dotenv import load_dotenv


load_dotenv(pathlib.Path(__file__).with_name('.env'), override=False)

PROGRAMS = {
    '스타트': ('070000', '132558'),
    '이지': ('072000', '187'),
    '파워': ('074000', '191'),
}
CSV_COLUMNS = ('날짜(KST)', '방송 시각(KST)', '프로그램', '예상 파일명')
MANUAL_LOGIN_PROMPT = 'EBS 로그인 후 이 창에서 Enter를 누르세요:'
DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive'
DRIVE_READ_SCOPE = 'https://www.googleapis.com/auth/drive.readonly'
DRIVE_METADATA_SCOPE = 'https://www.googleapis.com/auth/drive.metadata'
DRIVE_METADATA_READ_SCOPE = 'https://www.googleapis.com/auth/drive.metadata.readonly'
DRIVE_FILE_SCOPE = 'https://www.googleapis.com/auth/drive.file'


def validate_drive_scopes(scopes, read_only=False):
    read_scopes = {DRIVE_SCOPE, DRIVE_READ_SCOPE, DRIVE_METADATA_SCOPE, DRIVE_METADATA_READ_SCOPE}
    if read_only:
        if not scopes.intersection(read_scopes):
            raise ValueError('Google OAuth token needs a full Drive read or metadata scope')
    elif DRIVE_SCOPE not in scopes and not {DRIVE_READ_SCOPE, DRIVE_FILE_SCOPE} <= scopes:
        raise ValueError('Google OAuth token needs drive or both drive.readonly and drive.file scopes')


def create_drive_service(read_only=False):
    import requests
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    names = ('GCP_CLIENT_ID', 'GCP_CLIENT_SECRET', 'GCP_REFRESH_TOKEN', 'GDRIVE_FOLDER_ID')
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        raise ValueError(f'missing environment variables: {", ".join(missing)}')
    credentials = Credentials(
        token=None,
        refresh_token=os.environ['GCP_REFRESH_TOKEN'],
        token_uri='https://oauth2.googleapis.com/token',
        client_id=os.environ['GCP_CLIENT_ID'],
        client_secret=os.environ['GCP_CLIENT_SECRET'],
    )
    credentials.refresh(Request())
    try:
        response = requests.get('https://oauth2.googleapis.com/tokeninfo',
                                params={'access_token': credentials.token}, timeout=30)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f'could not verify Google OAuth scopes: {type(exc).__name__}') from None
    scopes = set(response.json().get('scope', '').split())
    validate_drive_scopes(scopes, read_only)
    service = build('drive', 'v3', credentials=credentials, cache_discovery=False)
    folder_id = os.environ['GDRIVE_FOLDER_ID']
    fields = 'id,mimeType' if read_only else 'id,mimeType,capabilities(canAddChildren)'
    folder = service.files().get(fileId=folder_id, fields=fields, supportsAllDrives=True).execute()
    if folder.get('mimeType') != 'application/vnd.google-apps.folder':
        raise ValueError('Drive destination is not a folder')
    if not read_only and not folder.get('capabilities', {}).get('canAddChildren'):
        raise ValueError('Drive destination is not a writable folder')
    return service, folder_id
