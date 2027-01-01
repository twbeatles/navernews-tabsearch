# Codex Assistant Guide - 뉴스 스크래퍼 Pro

## 사용자 작업 선호

- Spec Kit은 사용자가 명시적으로 요청한 경우에만 사용합니다. 일반 수정·감사 후속 작업에서는 Spec Kit 스킬/워크플로 및 `.specify`/`specs` 산출물 갱신을 자동 실행하지 않습니다. 아래 Spec Kit 안내보다 이 선호를 우선합니다.

이 문서는 현재 코드베이스를 기준으로 한 작업 가이드입니다. 과거 날짜별 구현 로그는 유지하지 않습니다.

## 프로젝트 요약

- PySide6 데스크톱 앱
- **NAVER API HUB** 뉴스 검색 API + 로컬 SQLite DB
- 핵심 진입점: `news_scraper_pro.py`
- 앱 부팅: `core.bootstrap.main()`
- 메인 UI: `ui.main_window.MainApp`
- DB facade: `core.database.DatabaseManager`
- API 연동: `core.naver_api` + `core.workers_support.api_worker.ApiWorker`
- 현재 버전: `core.constants.VERSION`

## 기본 원칙

- root compatibility wrapper와 facade import를 깨지 않습니다.
- 검색 의미는 canonical query / fetch key 기준입니다.
- 사용자-visible 필터 의미를 바꿀 때는 fetch, count, badge, tray, export, archive를 같이 확인합니다.
- FTS hard prefilter는 false negative 방지를 위해 다시 켜지 않습니다.
- DB write/query 실패는 각각 `DatabaseWriteError`, `DatabaseQueryError`로 드러내는 방향을 유지합니다.
- 단일 탭 fetch, 더 불러오기, 순차 fetch는 모두 `fetch_news()`의 API 자격증명 guard를 통과해야 합니다.
- `moveToThread` worker 신호는 람다에 직접 연결하지 않고 GUI 스레드 QObject의 `@Slot`(`_ApiWorkerSignalRelay`)으로 받습니다. 순차 새로고침 체인의 `QTimer.singleShot`이 워커 스레드에 예약되면 멈춥니다.
- 탭 닫기/이름 변경은 active worker cleanup 실패 시 상태 변경을 진행하지 않습니다.
- 메모는 저장 전 10,000자로 제한하고, import/export 문서 계약과 테스트를 같이 유지합니다.
- destructive backup 경로는 backup root 아래의 단일 이름만 허용하고, `realpath`로 reparse point까지 확인합니다.
- **중복 플래그 재계산은 스코프 한정이 기본입니다.** per-article·startup 경로에서 `_recalculate_duplicate_flags_for_entire_database(...)`를 부르지 않습니다. 전체 재계산은 수동 복구·클라우드 병합·스키마 마이그레이션 전용입니다.
- soft-delete(tombstone)는 클라우드 삭제 전파용이며, 보존 기간이 지난 것만 정리 작업에서 회수합니다. 보존 기간 `0`은 "영구 보존"입니다.
- `news_fts`는 어떤 질의도 사용하지 않습니다. backfill은 기본 꺼짐이며 `NEWS_SCRAPER_ENABLE_FTS_BACKFILL=1`로만 켭니다.
- 문서는 현재 코드 상태를 우선하고, 오래된 변경 누적 로그를 다시 붙이지 않습니다.
- **네이버 API 호출 URL/헤더는 `core/naver_api.py`에만 둡니다.** `ApiWorker`와 설정 검증이 동일 헬퍼를 사용해야 합니다.
- 레거시 Developers Center (`openapi.naver.com`, `X-Naver-Client-*`) 엔드포인트로 되돌리지 않습니다.
- **UI는 읽기 흐름(탭 → 목록 → 열기/북마크)을 우선합니다.** 부가 기능은 `더보기` 메뉴·우클릭 메뉴·설정으로 보내고, 첫 화면에 버튼을 늘리지 않습니다. `btn_refresh`/`btn_add`/`btn_load`/`btn_read_all`/`lbl_status` 등 다른 모듈과 테스트가 참조하는 위젯 속성명과 `SettingsDialog.get_data()` 키는 유지합니다.
- 앱 QSS는 `ui/styles_support/app_style.py`의 팔레트 슬롯만 사용합니다. 인라인 `setStyleSheet`에 색상 리터럴을 넣지 않고 `QLabel#Hint` 같은 objectName 규칙을 씁니다. `QTextBrowser`(기사 목록)는 `opacity`·`border-radius`·`:hover`를 지원하지 않습니다.
- 탭 제목은 `_format_tab_title(...)`에서 검색어만 줄이고 안 읽음 수는 항상 남깁니다. `QTabBar`의 `ElideRight`는 안 읽음 수부터 자르므로 다시 켜지 않습니다. 앱 테마를 바꾸는 경로는 `_active_app_stylesheet()`를 거쳐 Qt 색 구성표도 함께 맞춥니다.

## 현재 구조

```text
core/
  bootstrap.py
  naver_api.py
  database.py
  db_schema_support/
  db_queries_support/
  db_mutations_support/
  workers_support/
  cloud_sync_support/
  backup_support/
  runtime_support/
ui/
  main_window.py
  main_window_support/
  main_window_fetch_support/
  main_window_io_support/
  news_tab.py
  news_tab_support/
  dialogs_support/
tests/
```

## 주요 작업 위치

| 작업 | 위치 |
|---|---|
| API HUB 상수/오류 파싱 | `core/naver_api.py` |
| API fetch | `core/workers_support/api_worker.py` |
| 설정 API 키 검증 | `ui/_settings_dialog_tasks.py` |
| 설정 API UI/도움말 | `ui/_settings_dialog_content.py`, `ui/_settings_dialog_docs.py` |
| DB list/count | `core/db_queries_support/fetch.py` |
| DB upsert | `core/db_mutations_support/news_upsert.py` |
| DBWorker | `core/workers_support/db_worker.py` |
| 탭 로딩 | `ui/news_tab_support/loading_support/db_loading.py` |
| 탭 렌더링 | `ui/news_tab_support/rendering.py` |
| badge/tray | `ui/main_window_support/ui_shell_support/` |
| settings import/export | `ui/main_window_io_support/` |
| cloud sync | `core/cloud_sync_support/`, `core/db_cloud_sync_support/` |
| 클라우드 병합 공통 정책 | `core/db_cloud_sync_support/policy.py` |
| 자동 백업 worker·GUI relay·상태 표시 | `ui/main_window_support/auto_backup.py` |
| 중복 플래그 재계산 | `core/_db_duplicates.py` |
| tombstone 회수/보존 | `core/db_mutations_support/maintenance_support/deletion.py` |
| 저장소 지표 | `core/_db_analytics.py` (`get_storage_metrics`) |
| packaging | `news_scraper_pro.spec` |

## NAVER API HUB 계약

- URL: `https://naverapihub.apigw.ntruss.com/search/v1/news`
- 헤더: `X-NCP-APIGW-API-KEY-ID`, `X-NCP-APIGW-API-KEY`
- config 필드: `client_id` / `client_secret` (이름 유지, 값은 API HUB 키)
- 성공 응답 item 필드: `title`, `link`, `originallink`, `description`, `pubDate` (파싱 유지)
- 오류: Search 평면(`errorCode`/`errorMessage`) + Gateway 중첩(`error.message`) → `parse_naver_api_error`
- 401/403 → `auth_error` kind
- UI/도움말 문구는 개발자센터가 아니라 API HUB 기준으로 유지
- **2027-01-25 16:00 KST 제한 변경**: 일 5,000건·초당 20건·`display` ≤20·`start` ≤181·`total` ≤200·`sort=date` 미제공. 값과 전환은 `current_search_limits()` / `effective_api_sort()` / `next_api_start()`에만 둡니다. `display`/`start`/한도를 리터럴로 적지 않습니다.
- 새로고침만 `refresh_page_count`(1~10, 잔여 연동 `effective_sequential_pages()`)만큼 이어 받습니다. 더 불러오기는 1페이지입니다. 순차 새로고침은 같은 `fetch_key` 탭을 합쳐 한 번만 호출하고(`dedupe_keywords_by_fetch_key`), 첫 페이지가 모두 저장된 기사면 추가 페이지를 생략합니다. 커서는 `ApiWorker` 결과의 `last_start`를 따르고, 뒤 페이지 실패는 `partial_error`로 알리며 앞 페이지는 저장합니다.
- 테스트는 `tests/conftest.py`가 시계를 변경 전으로 고정합니다. 변경 후 동작은 `core.naver_api.now_kst`를 patch해 검증합니다.

## 경로/데이터 정책

- 예약 자동 백업은 DB + 설정을 백그라운드에서 저장합니다. 검증 실패본은 정상 백업 quota에서 제외하며, SQLite snapshot 실패 시 live DB/WAL 파일 복사로 우회하지 않습니다.
- 클라우드 공통 병합 정책은 `core/db_cloud_sync_support/policy.py`에 둡니다. 빈 태그 상태도 전파하며, 콘텐츠는 `content_updated_at`과 결정적 동률 규칙으로 선택하고 날짜/hash는 선택한 콘텐츠에서 정규화합니다. 동일 내용 재수집은 콘텐츠 갱신 시각을 유지합니다.
- cloud sync folder는 core API에서 빈 값을 거부하고, 상대 경로는 절대 경로로 resolve한 뒤 사용합니다.
- CSV/Markdown export 기본 파일명은 `ValidationUtils.safe_filename_component(...)`로 정규화합니다.
- backup delete/restore/schedule/pending restore는 `core.backup_support.fs._safe_backup_child_dir(...)`를 통해 root containment를 확인합니다.

## 현재 성능 계약

- `upsert_news_detailed(...) -> NewsUpsertResult`는 fetch 저장과 신규 link 산출을 한 경로에서 처리합니다.
- `upsert_news(...) -> tuple[int, int]`는 legacy 공개 API로 유지됩니다.
- `count_news_states(...) -> NewsCountSummary`는 total/unread count를 단일 scope query로 계산합니다.
- 텍스트 필터 첫 페이지는 `fetch_filtered_news_first_page(...)`에서 목록과 전체·미읽음 건수를 같은 scope 스캔으로 구합니다. 페이지 쿼리는 기사 키를 먼저 정렬하고 본문·태그는 확정된 페이지에서 조회합니다.
- `ApiWorker.finished` payload shape는 유지합니다.
- `DBWorker` append는 known total을 재사용합니다.
- Qt 목록의 같은 범위 append는 기존 문서의 푸터와 신규 기사만 갱신합니다. 테마·필터·전체 목록 변경은 전체 렌더링 경로를 사용합니다.
- 탭 badge는 DB load unread count와 local unread cache를 우선 사용합니다.
- `delete_link` / `restore_deleted_link`는 `_collect_affected_query_key_hashes(..., include_deleted=True)` + `_recalculate_duplicates_for_affected(...)` 조합을 씁니다. 두 경로 모두 대상 행이 soft-delete 상태일 수 있어 `include_deleted`가 필수입니다.
- 재수집의 제목 해시 후보 조회와 `_recalculate_duplicate_flags_for_query_key_hashes`의 `CROSS JOIN`은 join **순서**를 고정합니다. 일반 `JOIN`은 `idx_title_hash` 대신 scope 전체를 스캔하는 실행 계획을 선택할 수 있습니다.
- `init_db`의 O(아카이브) 복구 패스는 `SCHEMA_REPAIR_REVISION` 변경 또는 스키마 변경 시에만 실행합니다.
- 시작 시 무결성 검사는 `SHUTDOWN_STATE_KEY` 마커를 보고 `quick_check`/`integrity_check`를 고릅니다.

## 검증

기본:

```bash
python -m pytest -q
python -m pyright
```

문서/spec 변경:

```bash
python -m pytest tests/test_encoding_smoke.py tests/test_version_history_guard.py tests/test_spec_runtime_tmpdir.py -q
```

API HUB 연동:

```bash
python -m pytest tests/test_naver_api_hub.py tests/test_settings_validation_http_policy.py -q
```

감사 후속 회귀(삭제 비용·시작 비용·tombstone 회수):

```bash
python -m pytest tests/test_audit_remediation_20260920.py -q
```

감사 후속 회귀(백업 보존·DB 자동 백업·클라우드 상태/콘텐츠 병합):

```bash
python -m pytest tests/test_audit_cloud_backup_regressions.py tests/test_auto_backup_runtime.py -q
```

실제 API 검증은 `.github/workflows/quality.yml`의 수동 실행에서 `run_live_api=true`로 선택합니다. 저장소 secret `NAVER_API_HUB_CLIENT_ID`와 `NAVER_API_HUB_CLIENT_SECRET`이 필요하며 일반 push/PR 검사에서는 실제 API를 호출하지 않습니다.
문서·spec·스킬(`**.md`, `docs/`, `specs/`, `.specify/`, `.agents/`, `.grok/`)과 서명 manifest(`updates/`)만 변경한 push/PR에는 quality 검사가 실행되지 않습니다(paths-ignore, 브랜치 보호 규칙 없음 확인). 동일 ref의 이전 실행은 concurrency로 취소되며, 릴리스 워크플로에는 적용하지 않습니다.

> PySide6/cryptography가 없는 환경에서는 해당 모듈이 **skip** 되고 요약에 이유가 표시됩니다(collection 중단 아님).

패키징:

```bash
python -m PyInstaller --noconfirm --clean news_scraper_pro.spec
```

## Git/문서 체크리스트

- `.codegraph/`, build, dist, cache, runtime DB/config/log는 커밋하지 않습니다.
- 문서에는 현재 public API와 실제 module 위치만 남깁니다.
- 새 dependency가 생기면 README와 spec hiddenimports/excludes를 같이 확인합니다.
- spec은 `runtime_tmpdir=None`을 유지합니다.
- VERSION 변경 시 `update_history.md`에 `## v{VERSION}` 섹션을 추가합니다.

<!-- SPECKIT-AGENT-GUIDE:START -->

## Spec Kit / Spec-Driven Development (AI 에이전트 필독)

> 이 블록은 GitHub Spec Kit 활성화 및 기능 명세 작업 결과를 AI 에이전트가 바로 쓰도록 정리한 안내입니다.
> 수정 시 마커 주석을 유지하세요. 스크립트/후속 세션이 이 구간을 갱신합니다.

### 이 저장소 상태

- **프로젝트**: `navernews-tabsearch`
- **Spec Kit 초기화**: `.specify/ 있음`
- **에이전트 스킬**: Grok=True, Codex=True, Codex/Agy(.agents)=True
- **활성 기능 디렉터리**: `specs/005-ui-simplification` (포인터: `.specify/feature.json`)
- **기능 제목**: UI 간소화
- **산출물**: spec=`yes`, plan=`False`, research/data-model/quickstart=`False`, tasks=`True`, converge=`False`

### 에이전트가 먼저 읽을 파일

1. `specs/005-ui-simplification/spec.md` — 무엇을/왜 (사용자 스토리, FR, 성공 기준)
2. `specs/005-ui-simplification/tasks.md` — 실행 가능 작업 목록 (`[x]`=이미 있음, `[ ]`=잔여)
3. `.specify/feature.json` — 현재 활성 feature path
4. `.specify/memory/constitution.md` — 원칙(템플릿이면 advisory)

### 권장 워크플로 (스킬 / 슬래시 커맨드)

| 단계 | 커맨드 (Grok/Codex 등) | 산출 |
|------|-------------------------|------|
| 원칙 | `/speckit-constitution` | `.specify/memory/constitution.md` |
| 명세 | `/speckit-specify` | `specs/<id>/spec.md` |
| 계획 | `/speckit-plan` | `plan.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md` |
| 작업 | `/speckit-tasks` | `tasks.md` |
| 구현 | `/speckit-implement` | 코드 (tasks 순서) |
| 갭점검 | `/speckit-converge` | `tasks.md` 에 Phase Convergence **append-only** |

- Codex skills 모드: `$speckit-specify` 형태일 수 있음
- 스킬 파일: `.grok/skills/speckit-*/SKILL.md`, `.Codex/skills/speckit-*/SKILL.md`

### 작업 규칙 (에이전트)

1. **새 기능/큰 변경 전** 활성 `spec.md`·`tasks.md` 를 읽고, 없으면 specify→plan→tasks 순으로 만든다.
2. **구현은 tasks.md 체크리스트**를 따른다. 완료 시 `- [ ]` → `- [x]`.
3. **`/speckit-converge` 는 tasks.md 를 rewrite 하지 않는다** — 잔여 갭만 하단 Phase 로 append.
4. brownfield 프로젝트는 상당 기능이 이미 있을 수 있다. 중복 구현 전에 코드·`[x]` 태스크를 확인한다.
5. 웹/데스크톱 패리티 등 **out-of-scope Assumptions** 는 새 feature 로 분리하는 것을 선호한다.
6. 기본 integration 은 **grok** 이며, 동일 레포에 Codex / codex / agy 스킬도 multi-install 되어 있을 수 있다.

### 빠른 경로 예시

```text
# 현재 기능 파악
read specs/005-ui-simplification/spec.md
read specs/005-ui-simplification/tasks.md
# 잔여 구현
/speckit-implement   # 또는 tasks.md 의 [ ] 항목만 수행
# 구현 후 갭 재점검
/speckit-converge
```

### 관련 링크

- Spec Kit: https://github.com/github/spec-kit
- 로컬 CLI: `specify` (uv tool, 버전은 `specify version`)

<!-- SPECKIT-AGENT-GUIDE:END -->

---

## 공통 작업 규칙

이 저장소의 개발 작업에서는 다음 규칙을 따른다.

1. 적용되는 AGENTS.md 및 README.md, CLAUDE.md, GEMINI.md, 관련 설계·빌드 문서와 설정을 읽고 프로젝트 목적과 현재 상태를 파악한다. 문서가 실제 코드와 충돌하면 코드·설정의 근거를 확인하고 불일치를 기록한다.
2. CodeGraph MCP가 사용 가능하고 인덱스가 최신이면 구조/호출 관계/영향 범위 분석에 우선 사용한다. 실제 소스·테스트로 교차 검증하고, 미설치·미지원·오래된 인덱스이면 일반 검색과 직접 열람으로 대체한다.
3. 기존 사용자 변경사항과 정상 동작하는 기능을 보존한다. 변경 전 git status와 diff를 확인하고, 큰 변경은 사용자 변경을 덮어쓰지 않는 복구 지점과 단계별 계획을 마련한다.
4. 실제 코드 근거를 바탕으로 판단하며, 확인된 사실과 추정을 구분한다. 범위 밖의 기능 변경, 불필요한 리팩토링, 무분별한 의존성 추가는 피하고 작업 목적에 맞는 최소 충분한 변경을 한다.
5. 구현 요청이라면 계획에서 멈추지 말고 가능한 범위의 구현과 회귀 테스트, 정적 검사, 필요 시 빌드까지 진행한다. 분석 전용 요청이라면 제품 코드를 변경하지 않는다.
6. 테스트 결과를 통과시키기 위해 검증을 삭제하거나 오류를 숨기지 않는다. 실패 원인을 분석하고, 기존 실패와 변경으로 새로 발생한 실패를 구분한다. 실행하지 못한 검증은 이유와 함께 남긴다.
7. 기존 API, 사용자 데이터, 환경 설정 및 플랫폼 호환성을 보존한다. 비밀정보·개인정보를 로그·문서·커밋에 노출하지 말고, 외부 서비스와 운영 데이터에 부작용을 일으키는 테스트는 피한다.
8. 커밋·푸시·릴리즈·외부 배포는 명시된 범위에서만 수행한다. 기록 재작성, 강제 푸시, 원격 브랜치·태그·릴리즈 삭제, 사용자 데이터 삭제는 대상과 영향을 제시하고 승인받은 뒤 진행한다.
9. 작업 완료 후 실제 변경사항, 검증 명령과 결과, 제한사항, 남은 문제를 간결하게 보고한다. 필요한 문서와 인수인계 정보도 현재 상태에 맞게 업데이트한다.
