# PROJECT_AUDIT.md — 기능·런타임 안정성 감사

감사일: 2026-12-26 (UTC 기준)
대상: `main` HEAD `11ca6cd`, 앱 버전 `32.12.3` (`core/constants.py:40`)
범위: 핵심 기능 정확성·입력 검증·상태/동시성·데이터 무결성·네트워크/API·중단 복구·경로/인코딩/OS 호환·보안·테스트·문서 일치·기능 공백. 제품 코드는 수정하지 않았고, 운영 DB·사용자 데이터를 변경하지 않았다.

> 이전 감사(`PROJECT_AUDIT.md` 2026-12-19판, v32.12.2 대상)의 ISSUE-001~004는 v32.12.3에서 모두 수정됐음을 코드와 테스트로 확인했다(§6). 본 보고서는 그 후속 상태를 기준으로 새로 작성했다.

## 1. Executive Summary

전체 상태는 **양호**다. 요청 → 검증 → 저장 → 표시 → 복구 흐름의 가드가 코드와 회귀 테스트로 확인되고, 데이터 유실·파괴로 이어지는 경로는 이번 감사에서 확인하지 않았다(**Critical 없음**).

| 발견 | 심각도 / 우선순위 | 신뢰도 |
|---|---|---|
| ISSUE-001 테스트 순서 의존 실패 (전역 detached 워커 누수 + 미완성 테스트 더블) | Low / 낮음 | Confirmed(재현) |
| ISSUE-002 `close()`가 풀 정리 전에 CLEAN 종료 마커 기록 | Low / 낮음 | Likely |

**데이터 손상 가능성:** 확인된 손상 경로는 없다. 쓰기는 단일 트랜잭션 + 원자적 교체, 복구는 손상본 보존 후 재생성, 백업 복원은 사전 검증 + 롤백 스냅샷 + 재시작 시 적용, 클라우드 병합은 롤백 백업과 결정적 동률 규칙을 사용한다. 각 항목의 보호 장치는 §4의 반증 검토에 적었다.

## 2. Project Understanding

### 목적·구조·실행 흐름

Windows 전용 PySide6 데스크톱 뉴스 모니터다. NAVER API HUB 뉴스를 키워드 탭별로 수집하고 읽음·북마크·메모·태그·자동화 규칙으로 관리하며, 로컬 SQLite에 영구 보관한다.

```text
news_scraper_pro.py → core.bootstrap.main() → MainApp (ui/main_window.py:93)
DB facade: core.database.DatabaseManager (core/database.py:117)
API 계약 단일 소유: core/naver_api.py (URL·헤더·정렬·오류 파싱)
API 실행: core/workers_support/api_worker.py:ApiWorker (QThread + moveToThread)
설정: core/config_store.py facade → core/config_store_support/ (Windows DPAPI 우선)
```

핵심 사용자 흐름 추적 결과:

1. **단일 탭 새로고침:** `fetch_news()` (`ui/main_window_fetch_support/worker_flow_support/start.py:62`)가 종료 중·유지보수·빈 검색어·자격증명·일일 한도·쿨다운·요청 중복 순서로 가드한 뒤 `QThread`+`ApiWorker`를 시작한다. 완료는 `_ApiWorkerSignalRelay` 경유 `@Slot`으로 GUI 스레드에서 받는다.
2. **더 불러오기:** 커서 기반 `start_idx`를 사용하고, 상한 초과 시 초기화 여부를 묻고 분기한다. 늦은 응답은 요청 ID 대조로 버린다.
3. **저장:** `upsert_news_detailed` 단일 경로 (`core/db_mutations_support/news_upsert.py:65`)가 `BEGIN IMMEDIATE`로 쓰기 예약을 잡은 뒤 읽기·쓰기를 한 트랜잭션에서 처리한다 (`news_upsert.py:114-117`).
4. **설정 검증:** 설정 대화상자가 `HttpClientConfig` 세션으로 `query="테스트"·display=1` 실요청을 보내고 (`ui/_settings_dialog_tasks.py:98-173`), 결과와 무관하게 세션을 닫는다 (`:169-173`).
5. **종료·복구:** `close()`가 종료 마커를 기록하고 (`core/database.py:290-322`), 다음 시작이 마커로 `quick_check`/`integrity_check`를 고른다 (`core/db_schema_support/connection.py:50-121`). 예약 복원은 단일 인스턴스 확인 후 DB 초기화 전에 적용된다 (`core/bootstrap.py:358-369`).

### 저장 방식과 외부 의존성

- SQLite `news_database.db` (WAL, `busy_timeout=30000`, 풀 10 + 비상 2, `core/db_schema_support/connection.py:21-30`). 읽기 전용 스냅샷은 별도 연결 (`core/database.py:367-380`).
- JSON 설정 + Windows DPAPI 우선 암호화 (`core/config_store_support/secrets.py`). 평문 저장 시 토스트·시작 경고가 표시된다 (`ui/main_window_support/config.py:300-343`).
- 외부: NAVER API HUB, GitHub 릴리스 업데이트 채널, OS 브라우저·트레이. 업데이트는 Ed25519 서명·HTTPS 강제·크기/만료 검증 후 격리 smoke(`--smoke`)를 통과해야 교체하고, 실패 시 백업으로 롤백한다 (`core/update_manifest.py`, `core/update_installer.py:340-407`).
- CI는 `windows-latest` + Python 3.14 (`.github/workflows/quality.yml`, `release.yml`).

## 3. Audit Coverage & Limitations

확인한 모듈: `core/bootstrap.py`, `core/database.py`, `core/naver_api.py`, `core/http_client.py`, `core/http_policy.py`(`core/workers_support/`), `core/workers_support/api_worker.py`, `core/workers_support/db_worker.py`, `core/workers_support/lifecycle.py`, `core/worker_registry.py`, `core/config_store*.py` + `config_store_support/`, `core/content_filters.py`, `core/query_parser.py`, `core/backup_support/`(생성·검증·복원·fs), `core/cloud_sync_support/`(스냅샷 I/O·경로 정책·검역), `core/update_installer.py`, `core/update_manifest.py`, `core/db_schema_support/`, `core/db_queries_support/fetch.py`, `core/db_mutations_support/`(upsert·상태·삭제), `ui/_main_window_tray.py`(종료), `ui/main_window_fetch_support/`(시작·완료), `ui/main_window_support/config.py`, `ui/_settings_dialog_tasks.py`.

분석 도구: CodeGraph MCP(`codegraph_explore`)로 엔트리·호출 관계·영향 범위를 파악했고, 실제 파일 열람과 테스트 실행으로 교차 검증했다. CodeGraph 인덱스는 조사 시점에 최신이었고, 인용한 코드와 테스트 근거는 모두 직접 읽거나 실행한 것이다.

수행한 테스트(운영 데이터 미변경, 모두 임시 디렉터리 사용):

```text
tests/test_naver_api_hub.py + test_settings_validation_http_policy.py
  + test_query_parser_search_policy.py → 17 passed, 5 subtests passed
tests/test_audit_remediation_20260920.py + test_audit_cloud_backup_regressions.py
  + test_db_integrity_recovery.py + test_worker_cancellation.py → 64 passed
tests/test_encoding_smoke.py + test_version_history_guard.py + test_spec_runtime_tmpdir.py
  + test_api_quota.py + test_config_secret_storage.py → 18 passed
전체 → 623 passed, 1 skipped, 21 subtests passed (약 81초)

```text
tests/test_tab_lifecycle_worker_cleanup.py + tests/test_shutdown_cleanup.py
  → 2 failed, 5 passed (ISSUE-001 재현, §4 참조)
위 2건을 분리·단독 실행하면 → 각각 전부 통과 (순서 의존성 확정)
```


미확인 영역: 실 API E2E 1건은 스킵됐다 (`tests/test_live_naver_api_e2e.py:12`, `NAVER_API_LIVE_TEST=1` 필요). Windows 실기 패키징·장시간 soak·대용량 아카이브(수십만 건) 성능은 측정하지 않았다. 로컬 `.venv`(Python 3.15, pytest 없음) 대신 시스템 Python 3.15 + 설치된 pytest로 실행했고, 패키지는 설치하지 않았다.

## 4. Findings

### [ISSUE-001] 테스트 순서 의존 실패: 전역 detached 워커 레지스트리 누수 + 미완성 테스트 더블

- 위치: `core/workers_support/lifecycle.py:8,12-49,136-174` / `ui/main_window_fetch_support/worker_flow_support/completion.py:508` / `tests/test_tab_lifecycle_worker_cleanup.py:38-56` / `tests/test_shutdown_cleanup.py:128-133,222-237`
- 심각도 및 우선순위: Low / 낮음 (제품 동작이 아니라 테스트 격리 문제. 기본 전체 실행 순서는 통과하므로 CI는 녹색이다)
- 신뢰도: Confirmed
- 상태: 수정 완료 (2026-12-26). `_FakeEvent.ignore()` 추가, 탭 수명주기 테스트에 전역 레지스트리 teardown 정리, 제품 측에 보관 시각·상한(128)·정리 로그 추가. 재현 명령이 `12 passed`로 통과함을 확인.
- 문제 및 발생 조건: `tests/test_tab_lifecycle_worker_cleanup.py`의 `_FakeThread(wait_result=False)`는 `wait()`가 `False`를 반환하고 `_running`이 계속 `True`다. 탭 닫기 정리가 타임아웃으로 끝나면 `retain_qthread_until_finished(thread, worker)` (`completion.py:508`)가 이 가짜 스레드를 프로세스 전역 `_DETACHED_WORKERS`에 영구 보관한다(가짜에는 `finished` 시그널이 없어 해제 콜백이 절대 실행되지 않는다). 이후 같은 프로세스에서 `request_background_shutdown()`을 호출하는 테스트(`test_shutdown_cleanup.py`)는 종료되지 않는 워커가 있는 것으로 보고 `False`를 반환하고, `_perform_real_close`는 `event.ignore()` 분기로 빠진다. 그런데 `_FakeEvent`에는 `accept()`만 있고 `ignore()`가 없어 `AttributeError`로 실패한다. 재현 명령 `python -m pytest tests/test_tab_lifecycle_worker_cleanup.py tests/test_shutdown_cleanup.py` → `2 failed, 5 passed`. 각 파일을 단독 실행하면 전부 통과한다.
- 실제 영향: 테스트 선택·순서에 따라 2건이 깨진다. 제품 코드 경로(실제 `QCloseEvent`에는 `ignore()`가 있음)는 이 오류를 내지 않는다.
- 코드·테스트 근거: `_DETACHED_WORKERS: Dict[int, Any] = {}` (`lifecycle.py:8`), 후보 수집에 전역 retained 포함 (`lifecycle.py:19-21`), `_FakeThread.wait`가 실패 시 `_running` 유지 (`test_tab_lifecycle_worker_cleanup.py:49-52`), `_FakeEvent`에 `accept`만 존재 (`test_shutdown_cleanup.py:128-133`).
- 반증 검토 및 보호 장치: 기본 알파벳 순서 전체 실행에서는 `test_shutdown_cleanup`이 `test_tab_lifecycle`보다 먼저 실행돼 623건이 통과한다. 제품에서는 detached 항목이 네이티브 스레드 종료 시그널로 해제되므로(`release`, `lifecycle.py:143-174`) 정상 종료된 워커는 남지 않는다. 즉 전역 레지스트리 설계 자체는 의도된 것이고, 문제는 절대 끝나지 않는 가짜 객체가 테스트 프로세스 전역에 남는 데 있다.
- 호출 관계 및 영향 범위: `close_tab` → 정리 타임아웃 → `retain_qthread_until_finished` → `_DETACHED_WORKERS` 상주 → 이후 모든 `request_background_shutdown` 호출자(종료 처리, 테스트). 제품 영향은 종료 지연 판단이 오염될 수 있는 이론적 여지뿐이다.
- 권장 수정 방향: (1) `tests/test_shutdown_cleanup.py`의 `_FakeEvent`에 `ignore()` 추가. (2) `test_tab_lifecycle_worker_cleanup.py` 또는 공통 fixture의 teardown에서 `core.workers_support.lifecycle._DETACHED_WORKERS`를 정리. (3, 선택) 제품 측에 retained 항목 노후화(타임스탬프·상한) 고려는 §7 참조.
- 회귀 테스트: 위 2개 파일 순서 실행이 `7 passed`가 되고, 전체 스위트가 계속 녹색이어야 한다.

### [ISSUE-002] `close()`가 커넥션 풀 정리 전에 CLEAN 종료 마커를 기록한다

- 위치: `core/database.py:290-322` (`_mark_shutdown_state(self.SHUTDOWN_STATE_CLEAN)` at `:292`, 풀 drain at `:313-321`) / 판독: `core/db_schema_support/connection.py:50-71,91-121`
- 심각도 및 우선순위: Low / 낮음 (창구가 짧고 최악의 결과도 검사 강도 저하에 그친다)
- 신뢰도: Likely
- 상태: 수정 완료 (2026-12-26). `close()`가 풀 drain 완료 후 `CLEAN`을 기록하고, drain 실패 시 보수적으로 `OPEN`을 기록하도록 변경. `tests/test_shutdown_marker_order.py`로 회귀 커버.
- 문제 및 발생 조건: 종료 마커가 풀의 커넥션들을 닫기 전에 기록된다. 마커 기록과 풀 drain 사이에 프로세스가 죽으면(전원 차단·강제 종료) 다음 시작이 종료를 정상으로 오인하고 `quick_check`만 실행한다. 찢긴 종료 자체가 손상을 남겼을 경우 전체 `integrity_check` 기회를 한 번 건너뛰게 된다.
- 실제 영향: 손상을 직접 만들지 않으며, 감지 시점이 늦어질 수 있는 보조 경로다.
- 코드·테스트 근거: `close()` 본문 순서 (`database.py:292-321`), `_last_shutdown_was_clean`이 `app_meta` 마커만 보는 점 (`connection.py:50-71`).
- 반증 검토 및 보호 장치: `quick_check`도 페이지 단위 손상은 잡는다. 손상이 실제로 있으면 이후 동작·다음 비정상 종료 시 전체 검사가 실행된다. 손상 확정 시에는 손상본을 별도 디렉터리에 보존하고 재생성한다 (`connection.py:141-167`).
- 호출 관계 및 영향 범위: `MainApp` 종료 처리 → `db.close()` → 다음 시작의 무결성 검사 분기. 데이터 쓰기 경로와 무관하다.
- 권장 수정 방향: 마커 기록을 풀 drain 완료 후로 이동하거나, drain 실패 시 마커를 `OPEN`으로 되돌린다. `close()`를 멱등하게(2회 호출 안전) 유지한다.
- 회귀 테스트: drain 중 예외를 주입해도 마커가 `CLEAN`이 아니고, 다음 시작 분기가 전체 검사를 선택하는지 확인한다.

## 5. Potential Functional Gaps

- 확인된 공백(Confirmed): 없음. 요청한 감사 범위의 기능(수집·필터·읽음/북마크/메모/태그·가져오기/내보내기·클라우드·백업·업데이트)은 코드와 테스트가 대응된다.
- 가능성 높은 공백(Likely): 실 API E2E는 수동 실행 전용이다 (`NAVER_API_LIVE_TEST=1`, CI 기본 스킵). API HUB 응답 형식 변경·한도 정책 변경은 자동 감지되지 않는다.
- 측정 완료(2026-12-26, 결함 아님·유지 결정): `news_fts` FTS5 인덱스와 3개 트리거가 모든 쓰기마다 유지되지만(`core/db_schema_support/tables.py:73-116`) 어떤 조회도 사용하지 않는다(문서화된 의도적 선택, `AGENTS.md`). 합성 20,000건 벤치 결과 — 삽입 0.85초 대 0.13초(약 6.5배), 갱신 1.00초 대 0.11초(약 9배), 크기 24.07MiB 대 10.45MiB(약 2.3배). 기사당 수십 µs 수준이라 현재 규모에서는 무시 가능하므로 유지를 권한다. 아카이브가 100만 건급으로 커지면 재측정한다.
- 해소(2026-12-26 2차): `_copy_db_with_sidecars`를 삭제하고 스냅샷 실패 시 파일 복사 우회가 없음을 테스트로 고정했다(`tests/test_audit_cloud_backup_regressions.py`).

## 6. Documentation Mismatches

이전(2026-12-19) 감사의 문서·코드 불일치 4건은 이번에 해소됨을 확인했다:

| 이전 지적 | 현재 상태 |
|---|---|
| DPAPI 실패 시 평문 저장 + 경고 없음 | 해소. 저장 시 토스트 (`ui/main_window_support/config.py:310-312`), 시작 시 경고 (`:339-343`) |
| API 키 검증 1회가 일일 한도 소모 (UI 무안내) | 해소. 설정 본문과 도움말에 명시 (`ui/_settings_dialog_content.py:131`, `ui/_settings_dialog_docs.py:18`) |
| 클라우드 경로 충돌 검사가 `abspath`만 사용 | 해소. `realpath`까지 이중 확인 (`core/cloud_sync_support/path_policy.py:29-47`, 백업 `core/backup_support/fs.py:70-80`) |
| 백업 reparse 테스트의 스레드 경고 | 해소. `tests/test_audit_cloud_backup_regressions.py` 포함 64건 통과, 관련 경고 미관측 |

새로운 불일치는 확인하지 않았다. `README.md`·`update_history.md`는 UTF-8이며 인코딩 스모크 테스트도 통과한다(처음 깨져 보인 것은 셸 기본 디코딩 문제였다). CI(`windows-latest`, Python 3.14)와 로컬 `.venv`(Python 3.15)의 버전 차이는 환경 정리 수준의 참고 사항이며 제품 코드 문제가 아니다.

## 7. Recommended Fix Plan

즉시 수정(작고 안전):

1. ISSUE-001 테스트 격리 수정 — 완료. `_FakeEvent.ignore()` 추가 + 전역 `_DETACHED_WORKERS` teardown 정리.
2. ISSUE-002 마커 기록 순서 조정 — 완료. drain 완료 후 `CLEAN` 기록, 실패 시 `OPEN`.

안정성 개선:

3. `_DETACHED_WORKERS` 노후화 — 완료. 보관 시각 기록·보유 상한(128, 실행 중 워커는 절대 제거하지 않음)·정리 로그 추가. 종료 판단은 여전히 실행 중 워커를 기다리므로(안전 유지) 상한 초과는 로그로만 알린다.
4. FTS 인덱스 유지 비용 측정 — 완료. §5 참조, 유지 결정.

구조 개선은 제안하지 않는다. 현재 facade·단일 소유(API 계약·병합 정책)·원자적 저장 구조가 감사 목적에 부합한다.

## 8. Test Recommendations

- 단위: ISSUE-001 회귀(위 2개 파일 순서 실행), ISSUE-002 주입 테스트(마커 순서).
- 통합: 예약 백업 → 재시작 복원, 클라우드 손상 스냅샷 검역 → 복원 거부, 업데이트 smoke 실패 → 롤백은 이미 커버됨. 유지한다.
- 동시성: 탭 닫기·이름 변경 중 fetch 완료(늦은 응답 폐기), 풀 고갈 시 비상 연결 상한은 이미 커버됨(`tests/test_db_pool_exhaustion_ui.py` 등). 전역 레지스트리를 쓰는 테스트에는 프로세스 격리나 teardown 정리를 원칙으로 한다.
- E2E/플랫폼: 실 API smoke는 수동 유지. 패키징 smoke(`--smoke`)는 릴리스마다 유지. Windows 외 OS 지원 계획이 없으므로 크로스플랫폼 테스트는 불필요하다.

## 9. Final Assessment

- 기능 정확성: 높음. 수집 가드 순서·카노니컬 조회 키·단일 저장 경로·필터/카운트 일치 계약이 코드와 회귀 테스트로 확인된다.
- 안정성: 높음. 워커-스레드 정리(`cleanup_worker` + 강제 detach + 전역 detached 보관), 종료 시 타이머 동결·DB close 연기, 단일 인스턴스 락이 갖춰져 있다. 남은 것은 테스트 격리 문제(ISSUE-001)뿐이다.
- 데이터 무결성: 높음. 트랜잭션 upsert, 원자적 설정 저장, 백업 사전 검증 + 롤백 스냅샷, 손상본 보존 후 재생성이 확인된다. 마커 순서(ISSUE-002)는 감지 시점 문제이지 손상 경로가 아니다.
- 오류 복구: 높음. API 재시도·지수 백오프·429 쿨다운, DB 풀 고갈 메시지, 업데이트 smoke 실패 롤백이 확인된다.
- 호환성: 보통. Windows 전용으로 명시·CI·패키징이 일치한다. CI Python 3.14와 로컬 `.venv` 3.15 차이는 환경 정리 문제다.
- 테스트 신뢰도: 높음(전체 623 통과). 단, 전역 상태를 쓰는 테스트 조합에 순서 의존이 1건 실재하므로(ISSUE-001) 가장 먼저 고칠 문제로 권한다.

후속 조치 완료(2026-12-26): ISSUE-001·002와 §7의 4개 항목을 모두 수행했다. 남은 결함은 없으며, FTS 비용·E2E 자동화는 측정·검토 항목으로 유지한다.

## 10. 추가 개선 기록(2026-12-26 2차, v32.14.1)

- **ISSUE-003 CSV 수식 이스케이프 왕복 손실 (Low, Confirmed)** — 위치: `ui/main_window_io_support/exports.py` (`_spreadsheet_safe_csv_cell` at `:97`, `import_bookmarks_notes_from_csv` at `:621`). 내보내기는 수식 오인 셀에 `'`를 붙이지만(`tests/test_csv_import_export_hardening.py`로 고정) 가져오기에서 벗기지 않아, 수식 메모(`=1+1`)가 `'=1+1`로 저장됐다. `_unsanitize_imported_csv_cell()`을 추가해 링크·메모 셀에만 역연산을 적용했다(원래 `'`로 시작하던 일반 텍스트는 뒤가 수식 패턴이 아니면 그대로 둔다). 회귀: 왕복 단위 테스트 + DB 왕복 테스트.
- **`_copy_db_with_sidecars` 삭제 (Low, Confirmed)** — 호출자 없는 라이브 DB/WAL 직접 복사 메서드를 삭제하고, 부재 자체를 테스트로 고정했다. 스냅샷 실패 시 파일 복사 우회 경로가 원천 제거됐다.
- 버전 `32.14.0` → `32.14.1`, `update_history.md`에 `## v32.14.1` 섹션 추가(원격의 v32.13.0·v32.14.0 작업 위에 리베이스).

