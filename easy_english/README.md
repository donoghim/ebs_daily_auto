# Easy English 자동 등록

기존 EBS Auto Download가 한국 시각 08:13에 예약된다. 실제 시작은 늦어질 수 있다. 다운로드 작업이 끝나면 별도 작업에서 해당 날짜의 Drive 파일을 조회한다. 같은 날의 07:20 파일이 이미 저장되어 있다면 그것도 사용할 수 있다. 외부에서 Drive에 파일을 추가하는 동작 자체는 실행 조건이 아니다.

## 최초 설정

저장소 Settings → Secrets and variables → Actions에서 아래 Repository secrets를 설정한다. 실제 값은 커밋하거나 로그에 쓰지 않는다.

- NOTION_TOKEN — Notion 내부 Integration의 토큰. 읽기와 콘텐츠 삽입 권한을 부여하고 대상 페이지의 연결 메뉴에서 Integration을 추가한다.
- NOTION_PARENT_PAGE_ID — 영어 - YYYY 페이지의 ID 또는 여러 연도 페이지를 담는 공통 상위 페이지 ID. 연도 페이지를 지정하면 해당 연도에만 동작한다. 새해가 되기 전에 새 연도 페이지로 교체하거나, 연도별 페이지를 직접 포함하는 공통 페이지를 연결하면 누락된 연도도 자동으로 생성한다.
- GEMINI_API_KEY — Google AI Studio에서 발급한 Gemini API 키. 기본 모델은 gemini-3.5-flash-lite다.
- 기존 GCP_CLIENT_ID, GCP_CLIENT_SECRET, GCP_REFRESH_TOKEN, GDRIVE_FOLDER_ID를 재사용한다. Drive 폴더를 교체할 때는 해당 날짜의 녹음이 있는지 확인한다.

일요일에는 등록하지 않는다. 설정 누락 시 예약 실행은 경고를 표시하고 교재 생성을 건너뛴다. 원본은 실행기에서 Whisper로 처리하고 한국어와 영어 전사문을 선택한 서비스로 보낸다. 실제 녹음과 노션 URL, 토큰은 모델 입력에 포함하지 않는다. 공개 로그에는 학습 내용을 출력하지 않는다.

## 교재 생성 서비스 선택

GitHub Actions의 Variables에서 LESSON_PROVIDER와 LESSON_MODEL을 설정한다. 키와 사용자 지정 URL은 Secrets에만 등록한다. 사용하지 않는 키는 등록할 필요가 없다. 다른 서비스로 자동 재전송하지 않는다.

| LESSON_PROVIDER | 키 이름 | LESSON_MODEL |
| --- | --- | --- |
| gemini (기본) | GEMINI_API_KEY | 생략 가능 |
| openrouter | OPENROUTER_API_KEY | 구조화된 출력을 지원하는 모델 ID 필수 |
| custom | LESSON_API_KEY | 모델 ID 필수. 신뢰하는 HTTPS API의 기본 주소를 LESSON_BASE_URL로 등록 |
| openai | OPENAI_API_KEY | 생략하면 gpt-4.1-mini |

Gemini와 라우터는 OpenAI SDK의 호환 인터페이스로 해당 업체에 직접 요청한다. 사용자 지정 서비스는 Chat Completions의 JSON Schema 응답을 지원해야 한다. 업체별 데이터 처리 조건 및 요금을 확인하고, 서비스를 바꿀 때는 모델 이름도 함께 변경한다.

## 수동 복구와 검증

Actions → EBS Auto Download → Run workflow에서 기본 브랜치를 선택한다.

- lesson_date에 YYYY-MM-DD를 입력하면 기존 Drive 원본만 읽는다. 비워 두면 당일 방송 다운로드와 업로드도 실행된다.
- preview를 체크하면 노션 조회와 쓰기를 모두 생략한다. API 키가 있으면 이미 등록된 날도 교재 생성과 검증까지 수행하므로 요금이 발생한다. 키가 없으면 전사까지만 수행한다.
- preview를 끄면 기존 일별 페이지가 있는지 먼저 확인한다. 기존 페이지에는 쓰지 않는다. 월별 페이지는 Easy English - YYMM, 일별 페이지는 MMDD 형식이다.
- 원본 파일이 없거나 같은 이름의 내용이 다르면 원본을 확인한다. 전사나 생성 검증 실패 시 노션에 등록하지 않는다. 실패한 작업만 다시 실행하거나 날짜를 지정해 재실행한다.
- 생성 응답이 끊기거나 저장 검증이 실패했다면 노션에 페이지가 이미 생성됐는지 먼저 확인한다. 기존 페이지를 자동으로 삭제하거나 덮어쓰지 않는다.
- 미리보기를 포함해 기본 브랜치에서만 실행하고, 과거 날짜는 한 번에 하나씩 처리한다. 여러 실행이 겹치면 GitHub의 동시 실행 그룹에서 대기 중인 작업이 대체될 수 있다.

## 테스트

Python 3.11에서 저장소 루트 기준으로 실행한다.

```sh
python -m pip install -r requirements-easy-english.txt
python -m unittest test_easy_english
```

교재 구성과 표현은 prompts 폴더에서 조정한다. lesson.py의 검증 조건과 notion.py의 목록 개수도 함께 확인한다.
