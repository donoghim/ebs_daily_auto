# EBS Auto Download -> Google Drive

자동으로 EBS 오디오(아침 방송)를 다운로드해 Google Drive에 업로드하는 도구입니다.

주요 파일
- `downloader.py`: 메인 스크립트(다운로드 + Drive 업로드)
- `requirements.txt`: 파이썬 의존성
- `.github/workflows/download.yml`: GitHub Actions 워크플로(아래에 설명)

환경 변수 / GitHub Secrets
- `EBS_USERNAME`, `EBS_PASSWORD` : EBS 로그인 정보 (Secrets)
- `GCP_SA_KEY` : 서비스 계정 JSON 전체 내용을 그대로 저장한 값 (Secrets)
- `GDRIVE_FOLDER_ID` : 업로드 대상 Google Drive 폴더 ID (Secrets)
- `AUSCHOOL_URL` : (선택) 다운로드 대상 페이지 URL

간단 설치
```bash
python -m venv venv
venv/bin/pip install -r requirements.txt
```

로컬 실행
```bash
export EBS_USERNAME=you
export EBS_PASSWORD=pass
export GCP_SA_KEY='{"type":...}'
export GDRIVE_FOLDER_ID=folderid
python downloader.py
```

GitHub Actions
- 워크플로는 `.github/workflows/download.yml`에 정의되어 있으며, 기본적으로 매일 KST 08:10(UTC 23:10 전날)에 실행됩니다.
- 실행 시 스크립트 내부에서 KST 기준으로 요일을 검사하여 월요일~토요일에만 동작합니다.
- GitHub 리포지토리에 파일을 올린 뒤, 반드시 `Settings > Secrets and variables > Actions`에서 아래 값을 등록해야 합니다.

GitHub Secrets 등록 방법
1. GitHub 리포지토리에서 `Settings` 클릭
2. 왼쪽 메뉴에서 `Secrets and variables > Actions` 선택
3. `New repository secret` 클릭 후 다음 값을 등록
   - `GCP_SA_KEY` : 서비스 계정 JSON 파일 전체 내용
     - 작은따옴표로 감싸지 말고, JSON 원본 그대로 붙여넣습니다.
   - `GDRIVE_FOLDER_ID` : Google Drive 폴더 ID
   - `EBS_USERNAME` : EBS 로그인 아이디
   - `EBS_PASSWORD` : EBS 로그인 비밀번호
   - (선택) `AUSCHOOL_URL` : 다운로드 페이지 URL을 변경하려면 입력

GitHub에 업로드하기
1. 변경한 파일을 커밋
```bash
git add .
git commit -m "Add GitHub Actions and Drive upload setup"
git push origin main
```
2. GitHub에서 리포지토리로 이동한 뒤 `Actions` 탭에서 워크플로가 정상적으로 등록되었는지 확인합니다.
3. `Actions`에서 `EBS Auto Download` 워크플로를 선택하고 `Run workflow` 버튼을 눌러 수동 실행할 수 있습니다.

수동 실행 확인
- 워크플로가 실행되면 로그에서 `downloader_playwright.py`가 정상 실행되었는지 확인합니다.
- 실행이 완료되면 Google Drive 폴더에 `20260718_070000...`, `20260718_072000...`, `20260718_074000...` 형태의 m4a 파일이 업로드되어야 합니다.

노트
- EBS 로그인 페이지 구조가 변경되었거나 특수한 JS 기반 인증이 필요한 경우, `downloader.py`의 `get_session_login` 함수를 실제 로그인 흐름에 맞추어 조정해야 합니다.
- 서비스 계정으로 Google Drive 업로드를 사용하려면 업로드 대상 폴더를 서비스 계정 이메일로 공유해야 합니다.

### 날짜별 대상 방송 조회

저장소 폴더에서 한국 시간 기준 날짜를 지정하면 대상 방송의 예상 파일명을 표시합니다.

```bash
python downloader_playwright.py --date 2026-12-30
```

월요일부터 토요일까지는 세 방송의 예상 파일명을 출력하고, 일요일은 대상 요일이 아니라는 안내를 표시합니다. 날짜 조회는 Python 표준 라이브러리만 사용하므로 오프라인에서 실행할 수 있습니다.

### 누락 목록 CSV 생성

`GCP_CLIENT_ID`, `GCP_CLIENT_SECRET`, `GCP_REFRESH_TOKEN`, `GDRIVE_FOLDER_ID` 환경 변수를 설정하고 다음처럼 시작일과 종료일을 지정합니다. Google OAuth 토큰에는 `drive.readonly`, `drive.metadata.readonly` 또는 전체 `drive` 권한이 필요합니다. `drive.file` 권한만으로는 다른 앱에서 만든 파일을 모두 확인할 수 없습니다.

```powershell
python 01_create_missing_list.py --start 2026-07-01 --end 2026-07-17 --output .\missing.csv
```

지정 기간의 월~토 세 방송에 대한 예상 파일명을 Drive 폴더의 **직접 하위 파일**과 정확히 비교합니다. 같은 이름의 폴더나 바로가기는 파일로 간주하지 않습니다. 파일명만 검사하므로 파일의 재생 가능 여부와 EBS의 실제 편성·제공 여부는 확인하지 않습니다. 기존 CSV는 덮어쓰지 않습니다. 누락이 없으면 헤더만 있는 CSV가 생성됩니다.

### 누락 방송 복구

**Windows GUI:** 의존성을 설치한 뒤 `run_recovery_gui.bat`을 더블 클릭하거나 저장소에서 `python recovery_gui.py`를 실행합니다. Python에 포함된 Tkinter를 사용하며 추가 GUI 패키지는 필요하지 않습니다.

1. 시작일과 종료일(KST)을 입력하고 **조회 및 CSV 저장**을 눌러 새 CSV 이름을 지정합니다. **최근 7일**은 KST 어제까지의 7일을 입력합니다. CSV가 이미 있다면 **기존 CSV 열기**로 바로 확인할 수 있습니다.
2. 복구 대상 파일명과 건수를 확인하고 저장 폴더를 선택합니다.
3. **로컬 다운로드** 또는 **다운로드 + Drive 업로드**를 누릅니다. **복구 후 Notion 교재 등록**에서 선택한 방송은 복구한 파일로 교재도 등록합니다. 업로드는 확인을 눌러야 시작합니다. EBS 수동 로그인 창이 열리면 브라우저에서 로그인한 뒤 GUI에서 확인을 누릅니다.
4. 이미 받아 둔 파일만 사용하려면 **4. 노션 교재 등록**에서 방송을 선택하고 **선택한 방송 교재 등록**을 누릅니다. 1번의 시작일·종료일과 3번의 저장 폴더를 사용합니다. CSV 없이 실행할 수 있으며 파일이 없거나 유효하지 않은 항목은 로그에 표시합니다.

GUI도 아래와 동일한 `.env` 설정 및 Drive 권한을 사용합니다. 조회만으로는 다운로드나 업로드가 시작되지 않으며 결과와 실패 이유는 진행 로그에서 확인할 수 있습니다.

`02_recover_missing.py`는 CSV에 적힌 과거 방송을 로컬에 다운로드하고, 선택적으로 Google Drive에 업로드합니다. 기존 일일 자동화와는 별도로 실행됩니다.
반복 작업 시에는 [.github/skills/ebs-missing-recovery/SKILL.md](.github/skills/ebs-missing-recovery/SKILL.md)의 날짜 해석, 권한 확인, 덮어쓰기 방지 및 최종 검증 절차를 따릅니다.

1. `pip install -r requirements.txt`와 `python -m playwright install chromium`을 실행합니다.
2. 위 명령으로 CSV를 생성하거나 직접 준비합니다. 첫 줄은 `날짜(KST),방송 시각(KST),프로그램,예상 파일명`이어야 합니다.
3. `.env`에 `EBS_USERNAME`, `EBS_PASSWORD`가 있으면 자동 로그인합니다. 없으면 열린 브라우저에서 EBS에 로그인한 뒤 터미널에서 Enter를 누릅니다.

```powershell
python 02_recover_missing.py "C:\path\missing.csv" --output "C:\path\ebs-audio"
```

전체 음원을 이용할 수 있는 EBS 계정과 구독이 필요합니다. 파일명과 방송 날짜·시각이 일치하는지, 파일 크기와 MP4 형식을 검사합니다. 유효한 로컬 파일은 재사용하고, 유효하지 않은 기존 파일은 덮어쓰지 않습니다. 누락이 없는 CSV는 아무 작업 없이 종료합니다. 실패 항목이 있으면 종료 코드 1을 반환합니다.

Drive 업로드도 하려면 `GCP_CLIENT_ID`, `GCP_CLIENT_SECRET`, `GCP_REFRESH_TOKEN`, `GDRIVE_FOLDER_ID` 환경 변수를 설정하고 `--upload`를 추가합니다. 동일 파일의 중복 업로드를 확인하기 위해 OAuth 토큰에는 `drive` 권한 또는 `drive.readonly`와 `drive.file` 권한이 모두 필요합니다. 기존 Drive 파일과 체크섬이 일치하면 건너뛰며, 이름만 같고 내용이 다르면 덮어쓰지 않고 오류를 표시합니다. 토큰과 비밀번호는 소스 코드나 CSV에 저장하지 마세요.

Notion 교재 등록은 `python -m pip install -r requirements-easy-english.txt`로 의존성을 설치하고, 로컬 `.env`에 `NOTION_TOKEN`, `NOTION_PARENT_PAGE_ID`, [교재 생성 서비스의 API 키](easy_english/README.md#교재-생성-서비스-선택)를 설정합니다. `NOTION_PARENT_PAGE_ID`에는 `EBS 생성` 페이지의 ID를 넣고, 그 페이지에 Notion 통합을 연결합니다. 교재는 `Start English`, `Easy English`, `Power English` 중 각 방송에 해당하는 하위 페이지 바로 아래에 `YYYY-MM-DD` 제목으로 생성됩니다. 이미 등록된 날짜는 건너뜁니다.

GUI의 **전사 방식** 선택은 3번과 4번의 교재 등록에 적용됩니다. 기본값 **Gemini API**는 `GEMINI_API_KEY`로 녹음 구간을 전송해 전사합니다. **로컬 Whisper**를 선택하면 PC에서 전사합니다. CLI에서는 `--transcriber gemini` 또는 `--transcriber whisper`로 선택합니다. GitHub Actions의 정기 교재 생성은 로컬 Whisper로 전사합니다.

CLI에서는 `--notion-program 스타트`, `--notion-program 이지`, `--notion-program 파워`를 필요한 만큼 지정합니다. 기존 `--notion`은 이지 선택과 같습니다. 로컬 파일만 쓰려면 CSV 대신 `--start`와 `--end`를 지정합니다.

대체: gcloud CLI로 서비스 계정/키를 만들려면 (로컬에 gcloud 설치되어 있고 프로젝트가 선택된 경우):
```bash
gcloud iam service-accounts create ebs-downloader --display-name="EBS Downloader"
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:ebs-downloader@$PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/drive.file"
gcloud iam service-accounts keys create sa-key.json \
  --iam-account=ebs-downloader@$PROJECT_ID.iam.gserviceaccount.com
```

마지막으로 `sa-key.json` 내용을 `GCP_SA_KEY` Secrets로 업로드합니다.

테스트 실행
- 자동 수집은 다시듣기 페이지에서 전체 네트워크가 유휴 상태가 될 때까지 기다리지 않습니다. 페이지에서 `.m4a` 링크를 찾지 못해도, 브라우저가 이미 받은 음원이 당일 방송 시각과 기존 용량 기준(3 MiB 초과)을 충족하면 사용합니다.
- 로컬에서 먼저 테스트하려면 `GCP_SA_KEY` 환경변수에 JSON 텍스트를 설정하고 `GDRIVE_FOLDER_ID`를 설정한 후 스크립트를 실행하세요.
```bash
export GCP_SA_KEY='{"type":... }'
export GDRIVE_FOLDER_ID="<your-folder-id>"
export EBS_USERNAME="your-ebs-id"
export EBS_PASSWORD="your-ebs-pass"
python downloader_playwright.py
```

