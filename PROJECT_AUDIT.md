# PROJECT_AUDIT.md — 기능·런타임 안정성 감사

감사일: 2026-12-30 (UTC 기준)
대상: `main` HEAD `b2822fe` + 작업트리 v32.15.0 변경(미커밋: API 호출 절감 — 탭 합치기·잔여 연동 분량·추가 페이지 생략)
범위: 핵심 기능 정확성·입력 검증·상태/동시성·데이터 무결성·네트워크/API·중단 복구·경로/인코딩/OS 호환·보안·테스트·문서 일치·기능 공백. 제품 코드는 수정하지 않았고, 운영 DB·사용자 데이터를 변경하지 않았다. 테스트는 모두 임시 디렉터리에서 실행했다.

> 이전 감사(`PROJECT_AUDIT.md` 2026-12-26판, v32.12.3 대상)의 ISSUE-001(테스트 순서 의존 실패)·ISSUE-002(종료 마커 순서)는 v32.14.1(`b2822fe`)에서 수정됐고, 관련 테스트 7건이 같은 실행에서 전부 통과함을 직접 확인했다(§3). 본 보고서는 그 후속 상태를 기준으로 새로 작성했다.

## 1. Executive Summary

전체 상태는 **양호**다. 요청 → 검증 → 저장 → 표시 → 복구 흐름의 가드가 코드와 회귀 테스트로 확인되고, 데이터 유실·파괴로 이어지는 경로는 이번 감사에서 확인하지 않았다(**Critical 없음**).

| 발견 | 심각도 / 우선순위 | 신뢰도 |
|---|---|---|
| ISSUE-001 잠금 파일 안내 문구와 실제 파일명 불일치 | Low / 낮음 | Confirmed(코드 대조) |
| ISSUE-002 CI `core-without-ui` 잡의 의존성 핀 드리프트 | Low / 낮음 | Confirmed(파일 대조) |
| ISSUE-003 ruff 설정은 있으나 CI 강제 없음 + 기존 위반 방치 | Low / 낮음 | Confirmed(파일 대조·stash 확인) |
| ISSUE-004 `init_db`의 연결 close 미보장·타임아웃 미설정 | Low / 낮음 | Confirmed(코드 열람) |

**데이터 손상 가능성:** 확인된 손상 경로는 없다. 쓰기는 단일 트랜잭션 + 원자적 교체, 복구는 손상본 보존 후 재생성, 백업 복원은 사전 검증 + 롤백 스냅샷 + 재시작 시 적용, 클라우드 병합은 롤백 백업과 결정적 동률 규칙을 사용한다. 각 항목의 보호 장치는 §4의 반증 검토에 적었다.

## 2. Project Understanding

### 목적·구조·실행 흐름

Windows 전용 PySide6 데스크톱 뉴스 모니터다. NAVER API HUB 뉴스를 키워드 탭별로 수집하고 읽음·북마크·메모·태그·자동화 규칙으로 관리하며, 로컬 SQLite에 영구 보관한다.

```text
news_scraper_pro.py → core.bootstrap.main() → MainApp (ui/main_window.py:93)
DB facade: core.database.DatabaseManager (core/database.py:117)
API 계약 단일 소유: core/naver_api.py (URL·헤더·정렬·오류 파싱·한도)
API 실행: core/workers_support/api_worker.py:ApiWorker (QThread + moveToThread)
설정: core.config_store.py facade → core/config_store_support/ (Windows DPAPI 우선)
```

핵심 사용자 흐름 추적 결과:

1. **단일 탭 새로고침:** `fetch_news()` (`ui/main_window_fetch_support/worker_flow_support/start.py:66`)가 종료 중·유지보수·빈 검색어·자격증명·일일 한도·쿨다운·요청 중복 순서로 가드한 뒤 `QThread`+`ApiWorker`를 시작한다. 완료는 `_ApiWorkerSignalRelay` 경유 `@Slot`으로 GUI 스레드에서 받는다.
2. **순차 새로고침(수동 전체·자동):** `_begin_sequential_refresh`가 `fetch_key` 기준 중복 탭 합치기 → 잔여 한도 맞춤 계획(부족분은 다음으로 미룸) → `_process_next_refresh` → `fetch_news(is_sequential=True)` → relay 경유 완료/실패 처리 → 300ms 간격 다음 탭으로 이어진다. 합쳐진 탭은 DB 재조회로 화면을 갱신한다.
3. **더 불러오기:** 커서 기반 `start_idx`를 사용하고, 상한 초과 시 초기화 여부를 묻고 분기한다. 늦은 응답은 요청 ID 대조로 버린다.
4. **저장:** `upsert_news_detailed` 단일 경로 (`core/db_mutations_support/news_upsert.py:65`)가 `BEGIN IMMEDIATE`로 쓰기 예약을 잡은 뒤 읽기·쓰기를 한 트랜잭션에서 처리한다 (`news_upsert.py:114-117`).
5. **설정 검증:** 설정 대화상자가 `HttpClientConfig` 세션으로 `query="테스트"·display=1` 실요청을 보내고 (`ui/_settings_dialog_tasks.py:99-173`), 결과와 무관하게 세션을 닫는다 (`:171-174`).
6. **종료·복구:** `close()`가 풀을 비운 뒤 종료 마커를 기록하고 (`core/database.py:290-360`), 다음 시작이 마커로 `quick_check`/`integrity_check`를 고른다 (`core/db_schema_support/connection.py:50-121`). 예약 복원은 단일 인스턴스 확인 후 DB 초기화 전에 적용된다 (`core/bootstrap.py:375-382`).

### 저장 방식과 외부 의존성

- SQLite `news_database.db` (WAL, `busy_timeout=30000`, 풀 10 + 비상 2, `core/db_schema_support/connection.py:21-30`). 손상 시 `.corrupt_<ts>`로 보존 후 재생성한다.
- JSON 설정 + Windows DPAPI 우선 암호화 (`core/config_store_support/secrets.py`). 평문 저장 시 경고가 표시된다.
- 외부: NAVER API HUB, GitHub 릴리스 업데이트 채널, OS 브라우저·트레이. 업데이트는 Ed25519 서명·HTTPS 강제·크기/만료 검증 후 격리 smoke(`--smoke`)를 통과해야 교체하고, 실패 시 백업으로 롤백한다.
- CI는 `windows-latest` + Python 3.14 (`.github/workflows/quality.yml`, `release.yml`).

## 3. Audit Coverage & Limitations

확인한 모듈: `core/bootstrap.py`, `core/database.py`, `core/naver_api.py`, `core/query_parser.py`, `core/config_store*.py` + `config_store_support/`, `core/workers_support/`(api_worker·db_worker·http_policy·lifecycle), `core/worker_registry.py`, `core/api_quota.py`, `core/db_schema_support/`, `core/db_queries_support/`, `core/db_mutations_support/`(upsert·상태·삭제), `core/_db_duplicates.py`, `core/backup_support/`, `core/cloud_sync_support/`, `core/db_cloud_sync_support/policy.py`, `core/update_installer.py`, `core/update_manifest.py`, `core/runtime_support/`, `ui/main_window.py`, `ui/main_window_fetch_support/`(시작·완료·refresh_flow), `ui/main_window_support/config.py`, `ui/_settings_dialog_tasks.py`, `news_scraper_pro.spec`, `requirements*.txt`, `quality.yml`·`release.yml`, `tests/` 약 90개 파일, `README.md`·`AGENTS.md`·`CLAUDE.md`·`gemini.md`.

분석 도구: CodeGraph MCP(`codegraph_explore`)로 엔트리·호출 관계·영향 범위를 파악했고(6개 영역 병렬 조사), 인용한 코드 근거는 모두 직접 파일을 열어 교차 검증했다. CodeGraph 인덱스는 조사 시점에 최신이었다.

수행한 테스트(운영 데이터 미변경, 모두 임시 디렉터리 사용):

```text
전체 스위트 → 688 passed, 2 skipped, 21 subtests passed (약 65초)
이전 감사 재현 파일 2건 → 7 passed (같은 실행, 순서 의존 해소 확인)
문서 게이트(encoding·version_history·spec_tmpdir) + 신규 절감 테스트
  + refresh_page_count → 34 passed
pyright → 0 errors, 0 warnings
ruff(변경 파일) → All checks passed
```

미확인 영역: 실 API E2E는 스킵됐다 (`NAVER_API_LIVE_TEST=1` 필요, 설계상 기본 제외). Windows 실기 패키징·장시간 soak·대용량 아카이브(수십만 건) 성능은 측정하지 않았다. 패키지는 설치하지 않았고, 시스템 Python 3.15 + 설치된 pytest로 실행했다.

## 4. Findings

### [ISSUE-001] 중복 실행 안내 문구의 잠금 파일명이 실제와 다르다

- 위치: `core/bootstrap.py:348` / `core/runtime_support/paths.py:14`
- 심각도 및 우선순위: Low / 낮음 (중복 실행 자체는 `QLockFile`로 막히고, 문구만 틀렸다)
- 신뢰도: Confirmed (두 파일을 직접 대조)
- 문제 및 발생 조건: 이미 실행 중일 때 뜨는 안내가 "잠금 파일(`.app_instance.lock`)을 확인해 주세요."라고 말하지만, 실제 잠금 파일명은 `news_scraper_pro.lock`이다. 사용자가 안내대로 찾아도 해당 이름의 파일은 존재하지 않는다.
- 실제 영향: 사용자가 잠금 파일을 직접 지우려 할 때 엉뚱한 이름을 찾게 된다. 기능 장애는 아니다.
- 코드·테스트 근거: `bootstrap.py:346-349` 문구 vs `paths.py:14` `INSTANCE_LOCK_FILENAME = "news_scraper_pro.lock"` 및 `paths.py:108`의 실제 경로 조립.
- 반증 검토 및 보호 장치: 단일 인스턴스 차단 자체는 `bootstrap.py:317-319`의 `QLockFile`로 동작하므로, 문구 오류가 차단을 무력화하지는 않는다. 관련 테스트는 없다.
- 호출 관계 및 영향 범위: 중복 실행 안내 경로 하나에만 영향. 다른 모듈은 `INSTANCE_LOCK_FILE` 상수를 쓰므로 정상이다.
- 권장 수정 방향: 문구를 실제 파일명으로 고친다.
- 회귀 테스트: 안내 문구에 `INSTANCE_LOCK_FILENAME` 값 자체가 포함되는지 단언한다.

### [ISSUE-002] CI `core-without-ui` 잡의 의존성 핀이 빌드 핀과 어긋나 있다

- 위치: `.github/workflows/quality.yml:55` / `requirements-build.txt:1-4`
- 심각도 및 우선순위: Low / 낮음 (테스트 전용 환경이며 앱 런타임이 아니다)
- 신뢰도: Confirmed (두 파일을 직접 대조)
- 문제 및 발생 조건: `core-without-ui` 잡이 `pytest==9.1.1`, `charset-normalizer==3.5.2`를 별도 설치하는데, 빌드 핀은 `pytest==9.2.0`, `charset-normalizer==3.5.3`이다.
- 실제 영향: UI 제외 경로의 테스트가 앱과 다른 마이너 버전 조합에서 돈다. `charset-normalizer` 차이는 인코딩 판정 경계에서 결과가 갈릴 수 있으나, 현재 스위트는 양쪽에서 녹색이다.
- 코드·테스트 근거: `quality.yml:54-58` vs `requirements-build.txt`(`-r requirements.txt` + `pytest==9.2.0`). `requirements.txt`는 `charset-normalizer==3.5.3`을 고정한다.
- 반증 검토 및 보호 장치: 의도된 최소 설치일 수 있으나 주석·문서에 근거가 없다. 주 잡(`test`)은 `requirements-build.txt`를 그대로 쓰므로 릴리스 검증 경로는 일치한다.
- 호출 관계 및 영향 범위: CI 전용. 제품 코드·패키징에는 영향이 없다.
- 권장 수정 방향: 의도된 최소 설치면 주석을 남기고, 아니면 빌드 핀과 일치시킨다.
- 회귀 테스트: CI YAML의 핀을 파싱해 `requirements-build.txt`와 비교하는 정적 테스트를 추가한다.

### [ISSUE-003] ruff 설정은 있으나 CI에서 강제하지 않아 기존 위반이 방치돼 있다

- 위치: `ruff.toml` / `.github/workflows/quality.yml:17-44` / `ui/_settings_dialog_tasks.py:2`
- 심각도 및 우선순위: Low / 낮음 (스타일·정적 게이트 문제이며 런타임 영향이 없다)
- 신뢰도: Confirmed (`quality.yml` 스텝 목록 대조 + `git stash`로 내 변경과 무관함을 확인한 뒤 해당 파일 단독 ruff 실행 시 `I001` 재현)
- 문제 및 발생 조건: `ruff.toml`에 단계적 롤아웃(S1→S3) 계획이 문서화돼 있지만, CI 스텝(import smoke → pyright → pytest → smoke → PyInstaller → frozen smoke)에 ruff가 없다. 그 결과 `ui/_settings_dialog_tasks.py`의 import 정렬 위반(`I001`)이 그대로 남아 있다.
- 실제 영향: 정적 게이트 공백. 현재 위반 1건은 import 순서라 동작 영향이 없다.
- 코드·테스트 근거: `ruff.toml:1-15` 롤아웃 주석, `quality.yml` 전체 스텝에 ruff 부재, 해당 파일 ruff 단독 실행 `Found 1 error`.
- 반증 검토 및 보호 장치: pyright + pytest는 CI에서 강제되므로 타입·동작 회귀는 막힌다. 로컬에서는 `ruff check`가 동작한다.
- 호출 관계 및 영향 범위: CI 파이프라인에만 영향.
- 권장 수정 방향: CI에 `ruff check` 스텝을 추가하거나, 추가하지 않기로 했다면 `ruff.toml`에 그 결정을 기록한다.
- 회귀 테스트: CI YAML에 ruff 스텝 존재를 단언하는 정적 테스트, 또는 기존 위반 1건을 수정한다.

### [ISSUE-004] `init_db`가 실패 시 연결 close를 보장하지 않고 타임아웃을 설정하지 않는다

- 위치: `core/db_schema_support/init.py:16-189` (`conn.close()`는 `:189`)
- 심각도 및 우선순위: Low / 낮음 (시작 시 1회 호출 경로이며 CPython refcount가 회수한다)
- 신뢰도: Confirmed (함수 본문 직접 열람)
- 문제 및 발생 조건: `conn = sqlite3.connect(self.db_file)`(`:18`) 뒤 `with conn:` 블록(`:19-187`) 안에서 마이그레이션이 예외를 던지면, 블록 밖 `:189`의 `conn.close()`에 닿지 않는다. 또한 `sqlite3.connect`에 `timeout` pragma가 없어 잠금 경합 시 기본 5초로 동작한다.
- 실제 영향: 시작 단계에서만 발생하고, 연결 객체는 가비지 컬렉션 시 닫히므로 영속 누수는 아니다. 다만 Windows에서는 회수 전까지 파일 핸들이 남아 잠금 복구(`_recover_database`) 같은 후속 동작과 겹치면 진단이 어려워진다.
- 코드·테스트 근거: `:18-19`와 `:189`의 구조. 풀 경로(`connection.py:21-30`)는 `busy_timeout=30000`을 쓰지만 `init_db`의 bare 연결은 그렇지 않다. 관련 실패 주입 테스트는 없다.
- 반증 검토 및 보호 장치: `with conn:`이 롤백은 보장하므로 반쯤 쓴 마이그레이션이 남지는 않는다. 시작 시 단일 호출이라 동시 경합 가능성은 낮다. 손상 DB는 `_recover_database`가 별도 경로로 보존·재생성한다.
- 호출 관계 및 영향 범위: 앱 시작 1회 경로. 런타임 풀에는 영향이 없다.
- 권장 수정 방향: `try/finally`로 `close()`를 보장하고, 풀과 같은 `busy_timeout`을 설정한다.
- 회귀 테스트: 마이그레이션 중간 실패를 주입해 연결이 닫히고 파일 핸들이 남지 않는지 단언한다.

### 검토 후 기각·유보한 의심 항목 (문제 수 늘리기를 피하기 위해 명시)

- `news_upsert.py:114-117`의 `with conn:` + 명시 `BEGIN IMMEDIATE`: sqlite3 레거시 격리 수준에서 명시 BEGIN 뒤 DML은 같은 트랜잭션에 참여하고 `with` 종료 시 커밋된다. 28건 감사 회귀 테스트가 녹색이므로 정상 패턴으로 판단하고 이슈로 올리지 않았다.
- `ApiWorker._scope_existing_links`의 MagicMock 폴백: 테스트 더블에서 `get_existing_links_for_query`가 `MagicMock`을 돌려줘도 `isinstance` 검사에서 탈락해 `None`(계속 받기)이 되므로, 테스트가 실제 동작과 달라지는 경우는 없다.
- `pyrightconfig.json` vs `.toml` 표기: 저장소 문서·설정 어디에도 `.toml` 참조가 없어 불일치로 보지 않았다.
- `news_icon.png` 부재: `core/constants.py:37`·`news_scraper_pro.spec:15` 모두 "있을 때만 포함"이라 동작 영향이 없다.

## 5. Potential Functional Gaps

### 확인된 공백 (코드로 존재하지 않음을 확인)

- **실 API 기본 커버리지 없음 (설계상):** 실제 HTTP를 치는 테스트는 `tests/test_live_naver_api_e2e.py` 1건뿐이고 기본 실행에서 스킵된다. 릴리스 전 수동 `run_live_api` 잡에만 의존하므로, API HUB 응답 변경·2027-01-25 제한 전환 직후의 회귀를 CI가 잡지 못한다.
- **수동 단일 탭 새로고침의 사전 계획 없음:** 순차 새로고침(전체·자동)은 잔여 한도 맞춤 계획을 하지만(`refresh_flow.py`), 단일 탭 수동 새로고침은 설정 분량을 그대로 요청한다. 잔여가 모자라면 페이지 단위에서 `quota` 중단으로 멈추므로 데이터 문제는 없지만, 먼저 누른 탭이 잔여를 다 쓰는 편향이 생긴다.

### 가능성 높은 공백 (코드 근거 강함, 실행 미확인)

- **Qt 타이밍·순서 민감 테스트:** `QApplication` 싱글턴 공유 14건, `setUpClass` 8건, `time.sleep` 11건, 이벤트 펌프가 여러 파일에 있다. 이전 감사의 순서 의존 2건은 해소됐으나(같은 실행 7 passed 확인), 구조적 원인이 남아 있어 새 테스트 추가 시 재발 가능성이 있다.
- **트레이·시작 최소화·시작 레지스트리 경로의 커버리지 희박:** 알림은 부수 경로로만 실행되고, 시작 프로그램 등록·최소화 시작은 전용 회귀가 얇다. OS 버전·권한에 따라 달라지는 영역이라 실기 편차가 날 수 있다.

### 검증 필요 가설 (Speculative, 추가 확인 없이는 이슈로 보지 않음)

- **대용량 아카이브 성능:** 수십만 건에서의 `init_db` O(아카이브) 복구 패스·전체 목록 렌더링 비용은 측정하지 않았다. 복구 패스는 리비전 게이트로 막혀 있으나, 첫 실행 1회의 체감은 미확인이다.
- **`logging_setup` 무커버:** 어떤 테스트도 `core/logging_setup`을 참조하지 않아 로그 초기화 실패 경로가 검증되지 않는다. 시작 장애 진단에 영향을 줄 수 있다.

## 6. Documentation Mismatches

| # | 문서 측 | 코드 측 | 판단 |
|---|---|---|---|
| 1 | `bootstrap.py:348` "잠금 파일(`.app_instance.lock`)" | `paths.py:14` `news_scraper_pro.lock` | 불일치 → ISSUE-001 |
| 2 | `ruff.toml` 단계적 롤아웃 계획 | CI에 ruff 스텝 없음 + 기존 `I001` 방치 | 공백 → ISSUE-003 |
| 3 | `quality.yml` `core-without-ui` 별도 핀 | `requirements-build.txt` 핀과 상이 | 드리프트 → ISSUE-002 |
| 4 | README "릴리스 파일명 `NewsScraperPro_Safe.exe`" | `news_scraper_pro.spec:128`·`quality.yml:42` 일치 | 일치 (문제없음) |
| 5 | README 데이터 경로 `%LOCALAPPDATA%/NaverNewsScraperPro` | `paths.py:63-68` 일치 | 일치 (문제없음) |
| 6 | README "전환 지원 v32.14.0 이상" | 현 버전 v32.15.0, `current_search_limits` 자동 전환 | 일치 (문제없음) |
| 7 | AGENTS.md 새로고침 분량 문구 | 코드와 같은 `effective_sequential_pages()`·합치기·생략 서술로 갱신됨 | 일치 (작업트리에서 이미 반영, 문제없음) |

## 7. Recommended Fix Plan

### 즉시 수정 (작고 안전, 다음 커밋 범위)

1. ISSUE-001 문구 수정 + 문구 단언 테스트 1건.
2. ISSUE-004 `try/finally` + `busy_timeout` + 실패 주입 테스트 1건.
3. README Q10·설정 도움말·gap-analysis·`update_history.md` v32.15.0 기록은 작업트리에서 이미 갱신됨을 확인 — 추가 작업 없음.

### 안정성 개선 (의존 순서대로)

4. ISSUE-003: 기존 `I001` 1건 수정 → CI에 `ruff check` 추가 (순서 중요: 기존 위반부터 없앤 뒤 게이트를 건다).
5. ISSUE-002: 핀 일치 + YAML 핀 비교 정적 테스트.
6. §5 수동 단일 탭 새로고침에 잔여 사전 점검 추가 (부족하면 분량을 낮추거나 안내 후 실행).

### 구조 개선 (필요시 별도 작업으로 분리)

7. Qt 테스트 격리: 싱글턴·`setUpClass` 의존을 줄이는 방향의 점진적 정리 (당장 고장 난 것은 없으므로 리팩터 전담으로).
8. 실 API 스모크의 정기 실행: 수동 잡을 주기 스케줄로 바꾸거나, 응답 스키마 계약 테스트를 무자격증명(픽스처 응답)으로 분리.

예상 난이도: 1~2는 낮음(파일당 1곳), 4~5는 낮음(CI+YAML), 6은 보통(가드 경로 1곳 + 테스트), 7~8은 보통~높음(범위 협의 필요).

## 8. Test Recommendations

- **단위:** 잠금 문구 단언, `init_db` 실패 주입(close 보장), YAML 핀 비교, 잔여 부족 시 단일 탭 분량 축소.
- **통합:** 순차 새로고침 합치기 + 잔여 미룸 + 팬아웃의 스텁 테스트는 이미 존재(`test_api_call_savings.py` 13건) — 합쳐진 탭의 DB 재조회까지 잇는 케이스를 보강한다.
- **E2E:** 실 API 1건을 주기 실행으로 승격하거나 스키마 계약 테스트로 대체한다.
- **동시성:** 워커 정리 타임아웃·stale 응답 무시(`_is_active_worker_request`)는 커버됐으나, 탭 닫기/이름 변경과 진행 중 워커가 겹치는 타이밍 테스트를 추가한다.
- **플랫폼별:** 트레이·자동 시작·DPAPI 평문 폴백은 Windows 실기에서만 검증되므로 수동 체크리스트로 둔다.

## 9. Final Assessment

- **기능 정확성:** 높음. 수집→저장→표시→복구 흐름이 가드와 회귀 테스트로 묶여 있고, 전체 688건이 녹색이다.
- **안정성:** 높음. 워커 스레드 경계는 relay `@Slot`으로만 넘고, 순차 체인은 skipped/failed 분기로 교착을 피한다. 이전 감사의 교착·순서 의존은 해소됐다.
- **데이터 무결성:** 높음. 단일 트랜잭션 upsert, 스코프 한정 중복 재계산, tombstone 보존 규칙(0=영구보존·북마크 제외), 손상본 보존 재생성, 백업 사전 검증을 확인했다.
- **오류 복구:** 높음. 마커 기반 무결성 선택, pending restore의 단일 인스턴스·DB 초기화 전 적용, 쿨다운·부분 실패(`partial_error`) 처리를 확인했다.
- **호환성:** 보통. Windows 전용 경로는 OS 가드가 있으나 실기 검증은 CI의 frozen smoke에 의존하고, 트레이·시작 등록은 테스트가 얇다.
- **테스트 신뢰도:** 높음. 단, 타이밍·싱글턴 구조가 남아 있고 실 API는 기본 제외이므로, 녹색이 "외부 변화까지 막는다"는 뜻은 아니다.

**가장 먼저 수정할 문제 3개:** ISSUE-001(문구 1줄 + 테스트), ISSUE-004(`try/finally` + 타임아웃 + 테스트), ISSUE-003(위반 1건 수정 후 CI 게이트). 모두 작고 독립적이라 한 커밋씩 처리할 수 있다.
