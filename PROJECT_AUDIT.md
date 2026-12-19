# PROJECT_AUDIT.md — 기능·런타임 안정성 감사 (전체 범위)

감사일: 2026-12-19 (UTC 2026-12-19 기준)
대상: `main` HEAD `dc59227`, 앱 버전 `32.12.2` (`core/constants.py:40`)
범위: 핵심 기능 정확성·입력 검증·상태/동시성·데이터 무결성·네트워크/API·중단 복구·경로/인코딩/OS 호환·보안·테스트·문서 일치·기능 공백. 제품 코드는 수정하지 않았고, 운영 DB·사용자 데이터를 변경하지 않았다.

> 이전 감사(`PROJECT_AUDIT.md` 2026-12-12판, 제안 1~7 중심·`618 passed` 기록)는 본 보고서로 대체한다. 이전판의 ISSUE-001~005 수정 완료 기록은 `update_history.md` `v32.12.2` 항목과 일치한다.

## 1. Executive Summary

전체 상태는 **양호(Acceptable)** 다. NAVER API HUB 이관(`2d48a5e`, `cf92f05`)이 완료되어 레거시 엔드포인트·헤더가 `core`·`ui`에서 제거됐고, 요청→검증→저장→표시→복구 흐름의 가드가 코드·테스트로 확인된다. 데이터 유실·파괴로 이어지는 경로는 이번 감사에서 확인하지 않았다(Critical 없음).

| 발견 | 심각도 / 우선순위 | 신뢰도 |
|---|---|---|
| ISSUE-001 DPAPI 실패 시 Windows에서 평문 저장 + 경고 없음 | Medium / 낮음(3순위) | Likely |
| ISSUE-002 API 키 검증 1회가 일일 한도 1건을 소모 (UI 무안내) | Low / 낮음 | Confirmed(동작) |
| ISSUE-003 클라우드 경로 충돌 검사가 `abspath`만 사용 (백업은 `realpath`까지 확인) | Low / 낮음 | Likely |
| ISSUE-004 백업 reparse 테스트에서 스레드 경고 (테스트 위생) | Low / 낮음 | Confirmed(관측) |

**데이터 손상 가능성:** 확인된 손상 경로는 없다. 쓰기는 단일 트랜잭션·원자적 교체, 복구는 손상본 보존 후 재생성, 백업 복원은 재시작 시 적용 + 사전 보호 백업, 클라우드 병합은 롤백 백업과 결정적 동률 규칙을 사용한다. 아래 §4의 반증 검토에 보호 장치를 각 항목별로 적었다.

## 2. Project Understanding

### 목적·구조·실행 흐름

Windows 전용 PySide6 데스크톱 뉴스 모니터다. NAVER API HUB 뉴스를 키워드 탭별로 수집하고 읽음·북마크·메모·태그·자동화 규칙으로 관리하며, 로컬 SQLite에 영구 보관한다.

```text
news_scraper_pro.py → core.bootstrap.main() → MainApp (ui/main_window.py:93)
DB facade: core.database.DatabaseManager (core/database.py:117)
API 계약 단일 소유: core/naver_api.py (URL·헤더·정렬·오류 파싱)
API 실행: core/workers_support/api_worker.py:ApiWorker (QThread + moveToThread)
설정: core/config_store.py facade → core/config_store_support/ (DPAPI 우선)
```

핵심 사용자 흐름 추적 결과:

1. **단일 탭 새로고침:** `fetch_news()` (`ui/main_window_fetch_support/worker_flow_support/start.py:62`)가 종료 중·유지보수·빈 검색어·자격증명·일일 한도·쿨다운·요청 중복 순서로 가드한 뒤 `QThread`+`ApiWorker`를 시작한다. 완료는 `_ApiWorkerSignalRelay`(`start.py:43`) 경유 `@Slot`으로 GUI 스레드에서 받는다.
2. **더 불러오기:** `start_idx = last + 100` (`start.py:180-188`), `> 1000`이면 초기화 여부를 묻고 중단 없이 분기한다 (`start.py:189-212`). 늦은 응답은 `_is_active_worker_request`로 버린다 (`completion.py:33-42`).
3. **저장:** `upsert_news_detailed` 단일 경로 (`core/db_mutations_support/news_upsert.py:65`), `BEGIN IMMEDIATE`로 쓰기 예약 후 읽기·쓰기를 한 트랜잭션에서 처리한다 (`news_upsert.py:114-117`).
4. **설정 검증:** 설정 대화상자가 `HttpClientConfig` 세션으로 `query="테스트"·display=1` 실요청을 보내고 (`ui/_settings_dialog_tasks.py:98-173`), 결과와 무관하게 세션을 닫는다 (`:169-173`).
5. **종료·복구:** `close()`가 `SHUTDOWN_STATE_CLEAN`을 기록하고 (`core/database.py:325`), 다음 시작이 마커로 `quick_check`/`integrity_check`를 고른다 (`core/db_schema_support/connection.py:50-121`). 예약 복원은 단일 인스턴스 확인 후 DB 초기화 전에 적용된다 (`core/bootstrap.py:358-369`).

### 저장 방식과 외부 의존성

- SQLite `news_database.db` (WAL, `busy_timeout=30000`, 풀 10 + 비상 2, `core/db_schema_support/connection.py:21-30`). 읽기 전용 스냅샷은 별도 연결 (`core/database.py:367-380`).
- JSON 설정 + DPAPI 우선 암호화 (`core/config_store_support/secrets.py`). 설정 내보내기는 API 자격증명을 제외한다 (`ui/main_window_io_support/settings_dialogs.py:100-177`).
- 외부: NAVER API HUB, GitHub 릴리스 업데이트 채널, OS 브라우저·트레이. 업데이트는 Ed25519 서명·HTTPS 강제·크기/만료 검증 후 격리 smoke(`--smoke`)를 통과해야 교체하고, 실패 시 백업으로 롤백한다 (`core/update_manifest.py:54-124`, `core/update_installer.py:340-407`).

### API 연동 분석 (NAVER API HUB)

이관 상태는 완료다. `2d48a5e`에서 HUB로 전환했고 `cf92f05(v32.12.0)`에서 정렬·한도·원문링크·생성시각을 반영했다. `core`·`ui`에 `X-Naver-Client-*` 레거시 헤더가 없고, `openapi.naver.com` 언급은 주석 1건(`core/naver_api.py:3`)과 회귀 테스트 단언 1건(`tests/test_naver_api_hub.py:22`)뿐이다.

| 계약 항목 | 현재 구현 | 근거 |
|---|---|---|
| 엔드포인트 | `GET https://naverapihub.apigw.ntruss.com/search/v1/news`, `format=json` 명시 | `core/naver_api.py:13-17` |
| 인증 헤더 | `X-NCP-APIGW-API-KEY-ID` / `X-NCP-APIGW-API-KEY`, 값 trim | `core/naver_api.py:20-36` |
| 설정 필드 | `client_id`/`client_secret` 이름 유지, 값은 HUB 키 | `AGENTS.md` 계약 + `secrets.py` 저장 경로 |
| 정렬 | `date`(기본)·`sim`, 정규화 + 가져오기·내보내기·검증에 동일 적용 | `core/naver_api.py:41-53` |
| 일일 한도 | 25,000건, 날짜별 집계·80% 1회 경고·도달 시 사전 차단 | `core/api_quota.py:19-22,96-125`, `start.py:124-142` |
| 타임아웃·재시도 | 요청 `timeout` (설정 5~60초로 정규화), 5xx 지수 백오프(최대 8초)·429 `Retry-After` 반영(최대 30초 인라인) | `api_worker.py:169-178,258-264,286-346,580-605`, `http_policy.py:10` |
| 리다이렉트 | `allow_redirects=False`, 3xx는 재시도 없이 오류 종료 | `api_worker.py:258-284`, `_settings_dialog_tasks.py:116-142` |
| 오류 파싱 | Search 평면(`errorCode`/`errorMessage`) + Gateway 중첩(`error.message`/`details`) + 구형식(`errMsg`) | `core/naver_api.py:55-89` |
| 401/403 | `auth_error`로 분류, HUB 키 확인 문구 | `core/naver_api.py:118-122`, `api_worker.py:347-351` |
| 429 | 한도 안내 + `cooldown_seconds` 전달, 30초 초과분은 인라인 대기 없이 종료 | `core/naver_api.py:124-132`, `api_worker.py:286-318` |
| 원문링크 | `originallink` 별도 저장·우클릭 열기·CSV/Markdown 포함·클라우드 전파 | `http_policy.py:168-187`, `update_history.md v32.12.0` |
| 생성시각 | 응답 `lastBuildDate`를 탭별 저장·툴팁 표시 | `api_worker.py:567`, `completion.py:69-78` |

검증 중 기각한 가설(오탐 방지 기록): `api_timeout` 무제한 주입 — `load_config`는 원시값을 읽지만(`ui/main_window_support/config.py:143`), `normalization.py:380-381,427,617-618,720-721`에서 저장·가져오기·정규화 3곳 모두 5~60으로 고정한다. 더 불러오기 `start > 1000` 미처리 — `start.py:189-212`에서 초기화 질문으로 분기하고 순차 체인도 `_on_sequential_fetch_done`으로 끊지 않는다. 설정 내보내기 키 유출 — `settings_dialogs.py:112-161`의 내보내기 본문에 `client_id`·`client_secret`·`cloud_sync_dir`이 없다.

남은 API 측 반영 사항은 ISSUE-002(검증 호출의 한도 소모 안내) 1건뿐이다.

## 3. Audit Coverage & Limitations

### 확인한 모듈, 분석 도구, 수행한 테스트

- CodeGraph MCP(`codegraph_explore`)를 우선 사용했고, `.codegraph/codegraph.db` 인덱스가 살아 있어 진입점·`ApiWorker`·DB 풀·설정·백업·클라우드 호출 관계를 원문 수준으로 추적했다. 모든 CodeGraph 결과는 실제 파일 열람·테스트와 교차 검증했다.
- 흐름 추적: 탭 fetch 가드→워커→upsert→완료 stale guard, 설정 검증 요청, 종료 마커·단일 인스턴스, 백업 생성·검증·복원 예약, 클라우드 경로 정책, 링크 열기 허용 검사, 업데이트 서명·교체·롤백.
- 실행한 테스트(운영 데이터 미사용, 격리/로컬 DB만 사용):
  - `python -m pytest tests/test_naver_api_hub.py tests/test_settings_validation_http_policy.py tests/test_api_quota.py tests/test_fetch_quota_block.py -q` → **23 passed** (종료 코드는 pytest-asyncio `asyncio_default_fixture_loop_scope` stderr 경고 캡처로 1을 기록했으나 테스트 자체는 전부 통과).
  - `python -m pytest tests/test_db_queries.py tests/test_audit_remediation_20260920.py tests/test_cloud_sync.py tests/test_backup_collision_and_restore.py tests/test_encoding_smoke.py tests/test_text_io_encoding.py -q` → **87 passed, 2 subtests passed**, 경고 1건(ISSUE-004).
- `git log`에서 HUB 이관 커밋(`2d48a5e`, `cf92f05`)의 변경 파일 목록을 확인했고, `VERSION`(32.12.2)과 `update_history.md` `v32.12.2` 항목이 일치한다.

### 미확인 영역

- 실제 HUB 호출(라이브 E2E는 secret 없이 skip), Windows 네이티브 저장 대화상자 반환값, PyInstaller 패키지 재빌드, 수만 건 규모 장기 실행·전원 중단·장시간 오프라인은 수행하지 않았다.
- 조치 후속(§10)에서 전체 86개 테스트 파일·`pyright`·`ruff`를 실행했다. 결과는 §10 참조.
- 클라우드 병합의 재귀·충돌 시나리오(ISSUE-003의 유해 결과)는 끝까지 재현하지 않아 Likely로 분류했다.

## 4. Findings

### [ISSUE-001] DPAPI 실패 시 Windows에서 평문으로 조용히 저장되고 경고도 없음

- 위치: `core/config_store_support/secrets.py:132-154` (`encode_client_secret_for_storage`), `:166-173` (`should_warn_plain_client_secret_storage`)
- 심각도 및 우선순위: **Medium / 낮음(3순위)**
- 신뢰도: **Likely** (실패 분기는 코드로 확정, DPAPI 실패 자체는 미재현)
- 문제 및 발생 조건: Windows에서 `CryptProtectData`가 실패하면 `encode`가 `""`를 반환하고 호출자는 평문으로 저장한다(`:141-154`). 그런데 `should_warn`은 Windows에서 무조건 `False`를 반환하므로(`:167-168`), 정작 DPAPI가 기대되는 플랫폼에서 평문 저장이 사용자에게 알려지지 않는다. 통상 Windows에선 DPAPI가 성공해 발동하지 않고, 서비스 계정·프로필 미로드·무인 환경에서만 발동한다.
- 실제 영향: API 키 1건이 평문 JSON으로 남는다. 같은 사용자만 읽는 파일이라 파급은 제한적이나, 공용 PC·디스크 오프라인 열람 상황에선 DPAPI가 막아줄 노출이 그대로 열린다.
- 코드·테스트 근거: 위 2개 함수의 분기를 직접 확인. `tests/test_config_secret_storage.py`는 저장·복원 계약을 다루나 DPAPI 실패+경고 결합은 다루지 않는다.
- 반증 검토 및 보호 장치: 정상 Windows 경로에선 DPAPI가 성공해 평문이 생기지 않고, 다음 저장 때 마이그레이션된다(`resolve_client_secret_for_runtime`, `:176-201`). 설정 내보내기는 키를 제외한다(§2 API 표). 즉 평시 노출이 아니라 실패 경로의 문제다.
- 호출 관계 및 영향 범위: `MainApp.save_config` → `encode_client_secret_for_storage` → `should_warn...` 토스트 분기. DB·클라우드·다른 PC로 번지지 않는다.
- 권장 수정 방향: `encode`가 DPAPI 실패를 호출자에게 알리거나(`(payload, downgraded)` 반환), `should_warn`의 Windows 조기 반환을 "저장소가 plain이면서 암호화 페이로드가 없을 때"는 경고하도록 좁힌다. DPAPI 실패 로그(`:70`)는 유지한다.
- 회귀 테스트: `_dpapi_encrypt_text`를 실패 스텁으로 고정한 Windows 분기에서 저장 → `client_secret_storage == "plain"` + 경고 조건 `True`. DPAPI 성공 스텁에선 경고 `False` 유지.

### [ISSUE-002] API 키 "키 확인" 1회가 일일 한도 1건을 소모한다 (UI 무안내)

- 위치: `ui/_settings_dialog_tasks.py:98-131` (검증 요청+한도 기록), `:88-96` (`_record_parent_quota_call`)
- 심각도 및 우선순위: **Low / 낮음**
- 신뢰도: **Confirmed** (실행 없이 코드 경로로 확정 — 응답 수신 시 무조건 기록, 키 없이 호출 불가)
- 문제 및 발생 조건: 키 확인 버튼은 `query="테스트"·display=1` 실요청을 보내고, 성공·실패와 무관하게 `record_call()`한다. 25,000건 한도에 포함되며, 반복 클릭·다탭 자동 새로고침과 합산된다.
- 실제 영향: 클릭당 1건이라 통상은 무시 가능하나, 한도 임박일엔 예상 밖 차단(`start.py:124-142`)의 원인이 될 수 있다. 설정 화면의 한도 요약(`api_quota.py:132-137`)에도 검증분 표시가 없다.
- 코드·테스트 근거: 요청-기록 순서를 소스에서 확인. `tests/test_settings_validation_http_policy.py`는 헤더·URL·세션 종료를 검증하나 한도 기록 여부는 검증하지 않는다.
- 반증 검토 및 보호 장치: 한도 도달 시 수집 차단·80% 경고가 있어 조용한 과금이 아니라 막히는 방향으로 안전하다. 검증 요청 자체는 최소(`display=1`)다.
- 호출 관계 및 영향 범위: 설정 대화상자 1곳. 수집·DB·동기화에 파급 없음.
- 권장 수정 방향: 키 확인 버튼 옆에 "확인 1회도 일일 한도에 포함됩니다" 한 줄을 넣거나, 성공 시에만 토스트에 `(한도 N 사용)`을 표시한다. 동작 변경(검증 우회·캐시)은 권장하지 않는다 — 키 유효성은 실요청으로만 확인된다.
- 회귀 테스트: 더미 세션 200 응답으로 검증 1회 → `quota.count` +1. 429 응답 검증 → 동일하게 +1임을 documented behavior로 고정하거나, 정책 변경 시 테스트를 함께 바꾼다.

### [ISSUE-003] 클라우드 경로 충돌 검사가 `abspath`만 사용한다 (백업은 `realpath`까지 확인)

- 위치: `core/cloud_sync_support/path_policy.py:39-60` vs `core/backup_support/fs.py:46-80`
- 심각도 및 우선순위: **Low / 낮음**
- 신뢰도: **Likely** (코드 차이는 확정, 유해 결과 재현은 미수행)
- 문제 및 발생 조건: 동기화 폴더와 런타임 데이터 폴더의 포함 관계 검사가 `abspath` 비교뿐이다. 데이터 폴더 안의 저널/심링크나 동기화 폴더를 가리키는 reparse point는 검사를 통과할 수 있다. 백업 쪽은 같은 이유로 `realpath` 재확인을 추가한 바 있다(`fs.py:65-79` 주석 참조).
- 실제 영향: 동기화 폴더가 데이터 폴더와 겹치면 스냅샷이 스냅샷을 읽는 재귀·디스크 팽창·I/O 폭증이 가능하다. 다만 사용자가 직접 저널을 심어야 발동하고, 기본 OneDrive/Dropbox/NAS 지정에선 발생하지 않는다.
- 코드·테스트 근거: 두 함수의 경로 정규화 차이를 직접 확인. `tests/test_cloud_sync.py`는 병합 정책을 다루나 경로 reparse 케이스는 없다(백업 쪽에만 `test_directory_reparse_point_is_rejected` 존재).
- 반증 검토 및 보호 장치: `resolve_cloud_sync_dir`는 빈 값을 거부하고(`:54-60`), 상대경로는 절대화한다. 스냅샷 I/O는 ZIP 파일 단위라 DB 파일을 직접 덮지 않는다. 즉 발동 조건이 좁고, 터져도 DB 직접 파괴가 아니다.
- 호출 관계 및 영향 범위: 클라우드 import/export 진입점(`snapshot_io.py`, `import_flow.py`) 전체. 백업·DB 코어와 무관하다.
- 권장 수정 방향: `_is_relative_to`에 `realpath` 비교를 추가해 백업과 같은 수준으로 맞춘다. 존재하지 않는 경로에선 `realpath`가 `abspath`와 같아지므로 기존 동작이 깨지지 않는다.
- 회귀 테스트: 임시 데이터 폴더 안에 동기화 폴더를 가리키는 저널(Windows) 또는 심링크(POSIX)를 두고 `cloud_sync_path_conflicts_with_runtime` → `True`. 일반 중첩(저널 없음)은 기존 결과 유지.

### [ISSUE-004] 백업 reparse 테스트에서 `UnicodeDecodeError` 스레드 경고

- 위치: `tests/test_audit_remediation_20260920.py::TestBackupContainmentResolvesReparsePoints::test_directory_reparse_point_is_rejected` (경고 발생 지점은 테스트 본문이 아니라 `subprocess` 출력 수집 스레드)
- 심각도 및 우선순위: **Low / 낮음** (제품 결함 아님, 테스트 위생)
- 신뢰도: **Confirmed** (이번 세션 실행에서 관측)
- 문제 및 발생 조건: 한국어 Windows에서 `mklink` 등의 콘솔 출력(CP949 바이트 `0xbf` 포함)을 `subprocess`가 UTF-8로 디코딩하다 읽기 스레드에서 `UnicodeDecodeError`가 나고, pytest가 `PytestUnhandledThreadExceptionWarning`으로 보고한다. 테스트 자체는 통과한다.
- 실제 영향: 제품·데이터에 영향이 없다. `-W error`나 경고 엄격 모드에선 실패로 바뀔 수 있고, 로그가 지저분해진다.
- 코드·테스트 근거: 본 세션 실행 출력에서 경고·테스트명·`0xbf` 바이트를 직접 확인 (87 passed + 경고 1건).
- 반증 검토 및 보호 장치: 백업 경로 포함 검사는 통과했고, 경고는 테스트 하네스 계층이다.
- 권장 수정 방향: 해당 테스트의 프로세스 출력 캡처에 `errors="replace"` 또는 로케일 인식 디코딩을 적용한다. 제품 코드 변경 불필요.
- 회귀 테스트: 동일 케이스를 `-W error::pytest.PytestUnhandledThreadExceptionWarning`으로 실행해 경고 없이 통과.

## 5. Potential Functional Gaps

- **확인된 공백(Confirmed): 없음.** 수집→필터→읽음/북마크/메모/태그→내보내기→클라우드 동기화→백업/복원→업데이트의 주 흐름은 코드·테스트·문서가 연결되어 있다.
- **가능성 높은 공백(Likely gap): 없음.** 후보 3건을 검증하고 모두 기각했다 — `api_timeout` 무제한 주입(정규화 3곳에서 고정), `start > 1000` 미처리(초기화 분기 존재), 설정 내보내기 키 유출(본문에 키 없음). 기각 근거는 §2 API 표에 있다.
- **검증 필요 가설(Speculative, 미채점):**
  - 한도 파일(`DailyApiQuotaTracker`)은 로컬 날짜 기준이라 시간대 이동·자정 경계에서 집계가 어긋날 수 있다. 실제 피해는 1일치 한도 계산 오차에 그친다.
  - 네이버 측 `start ≤ 1000` 상한으로 깊은 과거 수집이 불가하다. 앱은 키워드 세분화·`처음부터 다시 불러오기`로 안내한다(`README.md` Q3). 외부 제약이라 앱 결함으로 채점하지 않는다.
  - 클라우드 병합이 벽시계 기준이라 PC 간 시계 오차는 인과 순서가 아니라 관측 순서를 따른다. README와 병합 정책 주석(`policy.py:1-6`)에 이미 경고되어 있다.
- 계획서에서 범위 밖으로 둔 항목(그룹 자동 스케줄러, FTS 필수 필터, 원문 일괄 수집 등)은 의도된 제외라 공백으로 채점하지 않는다.

## 6. Documentation Mismatches

| 문서 위치 | 내용 | 상태 |
|---|---|---|
| `README.md:52` | Windows x64 / Python 3.14 권장 | 일치. `requirements.txt`도 3.14 고정. `news_scraper_pro.spec`의 `python3t.dll` 대응(`:99-106`)은 3.15 빌드 호환용이지 지원 선언이 아니다 |
| `README.md:355` | 백업·클라우드 병합 상세는 `PROJECT_AUDIT.md` 참조 | 유지. 본 보고서가 그 자리를 대체한다 |
| `README.md` Q2/Q9, `FAQ` | API HUB 발급·401/403·25,000건·`date` 기본 정렬 안내 | 코드(`naver_api.py`, `api_quota.py`)와 일치 확인 |
| `update_history.md` | `v32.12.2` 항목과 `VERSION` 일치 | 일치 확인 |
| `news_scraper_pro.spec:148` | `runtime_tmpdir=None` | AGENTS.md 계약과 일치 확인 |
| `.specify/feature.json` ↔ 3개 가이드 | 활성 기능 `005-ui-simplification` 표기 | 3개 가이드(`AGENTS.md`·`CLAUDE.md`·`GEMINI.md`) 모두 일치 확인 |
| 기존 `PROJECT_AUDIT.md`(2026-12-12) | v32.12.1·608 tests 기준의 좁은 범위 감사 | 본 보고서로 대체됨(§1 머리말 참조). 수정 내용은 `update_history.md` v32.12.2에 이미 반영되어 있다 |

실질적 불일치(사용자 오도 가능)는 없다.

## 7. Recommended Fix Plan

### 즉시 수정 (다음 작업분, 각 30분 이내)

1. **ISSUE-002 (난이도 Trivial):** 키 확인 버튼 옆에 한도 소모 1줄 안내 추가. 의존성 없음. 문서만 건드린다.
2. **ISSUE-004 (난이도 Trivial):** reparse 테스트의 프로세스 출력 디코딩에 `errors="replace"` 적용 후 `-W error` 실행. 제품 코드 변경 없음.
3. **ISSUE-001 (난이도 Low):** `should_warn`의 Windows 조기 반환을 "plain + 암호화 페이로드 없음" 조건으로 좁힌다. `encode` 시그니처 변경보다 범위가 작다. 선행 테스트: §4 ISSUE-001 회귀 2건.

### 안정성 개선 (그 다음)

4. **ISSUE-003 (난이도 Low):** `path_policy._is_relative_to`에 `realpath` 비교 추가. 백업 `fs.py`와 같은 패턴이라 리뷰 부담이 작다. 선행 테스트: 저널/심링크 충돌 1건 + 기존 중첩 케이스 유지.

### 구조 개선 (필요 시, 이번 감사에서 필수는 아님)

- 경로 포함 검사를 `_safe_backup_child_dir`와 공용 헬퍼로 묶는다. 단, 호출처 2곳(백업·클라우드)의 에러 문구와 테스트가 참조하는 함수명을 바꾸지 않는다.
- DPAPI 실패를 호출자에게 전달하는 방향(`encode` 반환 확장)은 공개 계약 변경이라 버전업과 함께 검토한다.

## 8. Test Recommendations

- **단위:** DPAPI 실패 스텁에서 `encode`→`should_warn` 결합 2건, 검증 1회당 `quota.count` +1 고정 1건, `realpath` 포함 검사의 기존 중첩 케이스 유지.
- **통합:** 설정 가져오기→`api_timeout` 5~60 고정 유지, 설정 내보내기 본문에 키·동기화 경로 없음 단언(이미 있으면 유지).
- **E2E:** 키 확인→한도 요약 표시까지 체인 1건(더미 세션). 라이브 HUB 호출은 기존처럼 수동 워크플로(`run_live_api`)에만 둔다.
- **동시성:** 순차 새로고침·탭 닫기·이름 변경 결합은 기존 stall 테스트 유지. 이번 이슈는 단일 스레드 경로라 추가 동시성 테스트 불필요.
- **플랫폼:** reparse 테스트 `-W error` 실행(ISSUE-004), x64 패키지 smoke는 CI 위임. ARM64 Python 3.15 실행(본 감사)은 공식 지원 밖이라 참고 기록으로만 둔다.
- 유지: `test_naver_api_hub`, `test_settings_validation_http_policy`, `test_api_quota`, `test_fetch_quota_block`, `test_cloud_sync`, `test_backup_collision_and_restore`는 HUB·한도·병합의 guard이므로 삭제·완화 금지.

## 9. Final Assessment

| 축 | 평가 | 근거 |
|---|---|---|
| 기능 정확성 | 양호 | 수집·필터·상태·내보내기·동기화·백업 주 흐름이 코드·테스트·문서와 연결됨. 후보 결함 3건은 검증 후 기각(§2) |
| 안정성 | 양호 | fetch 가드·stale guard·순차 체인·종료 마커·단일 인스턴스가 확인됨. 남은 항목은 실패 경로 2건(Likely) + 안내 1건 |
| 데이터 무결성 | 양호 | 단일 트랜잭션 upsert, 스냅샷 읽기, 원자적 교체, 복원 시 보호 백업·손상본 보존. 손상 경로 없음 |
| 오류 복구 | 양호 | 401/403·429·5xx·타임아웃·리다이렉트 분류와 재시도 상한이 코드·테스트로 고정됨 |
| 호환성 | 양호 | 레거시 잔재 없음, facade·페이로드·위젯 속성명 유지, spec·문서 일치. 공식 지원은 Windows x64 / Python 3.14 |
| 테스트 신뢰도 | 조건부 양호 → 양호 | 본 감사 후 전체 623 passed·pyright 0 오류·ruff 통과로 갱신(§10) |

**가장 먼저 수정할 문제 3개:** ISSUE-002(한도 안내 1줄, Trivial·효과 즉시) → ISSUE-004(테스트 경고 제거, 제품 무변경) → ISSUE-001(DPAPI 실패 경고, Medium 중 유일). ISSUE-003은 발동 조건이 좁아 그 다음이다.

## 10. Follow-up — 조치 완료 (2026-12-19)

위 4건을 모두 수정했다. 버전 bump는 하지 않았다(릴리스 시 `VERSION`·`update_history.md` 필요).

- **ISSUE-002:** API 키 영역에 힌트 라벨을 추가했다 (`ui/_settings_dialog_content.py:128-141`). 도움말도 같은 문구를 적었다 (`ui/_settings_dialog_docs.py:18`). 도움말의 오래된 자동 백업 설명("설정만 저장")도 예약 백업이 DB+설정을 함께 저장하도록 바로잡았다 (`:46`). 회귀: `tests/test_settings_validation_http_policy.py` 검증 1회당 한도 +1 고정.
- **ISSUE-004:** `mklink` 출력 캡처에 `encoding="utf-8", errors="replace"`를 적용했다 (`tests/test_audit_remediation_20260920.py:552-559`). `-W error::pytest.PytestUnhandledThreadExceptionWarning` 실행에서 경고 없이 통과한다.
- **ISSUE-001:** `should_warn_plain_client_secret_storage`의 Windows 조기 반환을 "평문 + 암호화 페이로드 없음" 조건으로 좁혔다 (`core/config_store_support/secrets.py:166-177`). DPAPI 성공·마이그레이션 예정(암호화 페이로드 존재) 경로는 조용히 유지된다. 기존 Windows 단언 1건을 새 계약에 맞게 갱신하고, DPAPI 실패 fallback 결합 테스트를 추가했다 (`tests/test_config_secret_storage.py`).
- **ISSUE-003:** `_is_relative_to`에 `realpath` 비교를 추가했다 (`core/cloud_sync_support/path_policy.py:29-48`). 존재하지 않는 경로에선 `realpath`가 `abspath`와 같아 기존 동작이 유지된다. 회귀: 저널(Windows)/심링크(POSIX)가 데이터 폴더 안을 가리키면 충돌로 판정 (`tests/test_cloud_sync.py`).

검증: 전체 `python -m pytest -q` → **623 passed, 1 skipped**(실제 API 검사)**, 21 subtests passed**. `python -m pyright` → 0 errors. `python -m ruff check ui tests core` → 통과.
