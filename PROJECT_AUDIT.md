# Project Audit — 최근 기능(제안 1~7) 중심

감사일: 2026-12-12 (Asia/Seoul)
대상: `main` 커밋 `23ecb0a` 이후 작업 트리(미커밋 포함), 앱 버전 `32.12.1`
범위: 직전 작업에서 추가된 제안 1~7(아카이브 조건·내보내기 일치·순차결과·자동화건수·아카이브비동기·아카이브CSV·그룹새로고침)과 제안 8 기준선 측정. 제품 코드는 수정하지 않았으며, 감사 과정에서 운영 DB·사용자 데이터를 변경하지 않았다.

## 1. Executive Summary

전체 상태는 **양호(Acceptable)** 다. 새 코드 7개 제안 모두 기존 공개 계약(facade import, canonical fetch key, worker 수명 규칙, DB 오류 계약)을 깨지 않았고, `pytest` 608건 통과·1건 건너뜀(실제 API 검사), `pyright` 오류 0, `ruff` 통과, 오프스크린 smoke 정상 종료를 확인했다.

| 중요한 발견 | 판단 | 영향 |
|---|---|---|
| ISSUE-001: 미리보기 실행 중 적용 시작 가능, 취소 버튼 공유로 적용 취소 경로 상실 | Medium / Confirmed | 읽기 워커와 쓰기 트랜잭션 동시 실행, 적용 작업 취소 불가 |
| ISSUE-002: 대화상자를 닫을 때 실행 중 워커가 함께 삭제될 수 있음 | Medium / Likely | `QThread` 실행 중 삭제 시 비정상 종료 가능. 새 아카이브 내보내기(장시간)가 노출을 넓힘 |
| ISSUE-003: 아카이브 늦은 오류·취소 응답에 요청 ID guard 없음 | Low / Likely | 이미 분리된 뒤 도착한 오류가 현재 검색 화면을 덮음(일시적) |
| ISSUE-004: 미리보기 규칙 평가 구간은 취소가 반영되지 않음 | Low / Likely | 큰 범위에서 취소 버튼 반응 지연 |
| ISSUE-005: 아카이브 내보내기 저장 대화상자 기본 경로가 저장소 루트(CWD) | Low / Likely | 설치 폴더 오염·권한 실패 가능 |

**데이터 손상/유실:** 이번 감사 범위에서 데이터 손상 경로는 확인하지 않았다. 자동화 쓰기는 단일 트랜잭션(`apply_automation_actions`), 내보내기는 임시 파일 후 원자적 교체, 삭제 포함 내보내기는 `삭제` 열로 구분, 닫힌 탭은 자동 생성하지 않는다. 임의의 디스크 고장·시계 오차·외부 동기화 충돌까지 유실이 없음을 보장하는 평가는 아니다.

## 2. Project Understanding

### 목적과 실행 흐름

키워드별 NAVER API HUB 뉴스를 수집하고 읽음·북마크·메모·태그·자동화 규칙으로 관리하는 Windows 전용 PySide6 데스크톱 앱이다. 진입점은 `news_scraper_pro.py → core.bootstrap.main() → MainApp`, DB facade는 `core.database.DatabaseManager`, API 계약은 `core/naver_api.py` 단일 소유다.

이번 감사 대상 기능의 흐름 추적 결과:

1. **아카이브 검색(제안 1·5):** 입력 → `search_first()` 날짜 검증·조건 확정(`_applied_criteria`) → `load_page()`가 요청 ID를 올려 `InterruptibleReadWorker` 시작 → `BEGIN` 후 `count_archive`+`search_archive`를 같은 스냅샷에서 조회 → `@Slot` 콜백이 요청 ID 대조 후 렌더링. 페이지 이동·상태 변경 후 다시 보기는 확정 조건을 재사용한다.
2. **순차 새로고침(제안 2):** `_begin_sequential_refresh`가 결과표 초기화 → 탭별 `fetch_news(is_sequential=True)` → 성공·실패 콜백이 `_record_sequential_result`로 1회 확정 → `_finish_sequential_refresh`가 성공·실패·건너뜀 집계와 탭별 리포트를 보관. 닫힌 탭은 실행 전 건너뛴다.
3. **내보내기(제안 3·6):** 탭은 저장 형식 필터(`resolve_export_target`)로 형식 확정 후 기존 scope 워커로 전체 결과 저장. 아카이브는 확정 조건 스냅샷을 `IterativeJobWorker`가 배치로 CSV 기록(임시 파일→원자적 교체, `삭제` 열 포함).
4. **자동화(제안 4):** 미리보기·적용 모두 `IterativeJobWorker`에서 범위 재조회 후 평가. 예상 건수는 현재 상태(읽음·북마크·기존 태그)와 비교해 제외하고, 적용 결과 문구는 DB 실제 변경 건수(`apply_result`)를 사용한다. 알림 억제는 상태 변경에 집계하지 않는다.
5. **그룹 새로고침(제안 7):** `select_group_refresh_targets`가 그룹 구성과 열린 탭의 교집합을 구하고 canonical fetch key로 중복 제거 → 기존 `refresh_selected_tabs()` guard(자격증명·할당량·쿨다운·동시실행)를 그대로 통과한다.

### 저장 방식과 외부 의존성

- SQLite `news_database.db`(WAL): `news` link 기본키, `news_tags`, tombstone, 갱신 시각. 읽기 전용 연결은 `open_read_connection` 별도 생성, 쓰기는 연결 풀+트랜잭션.
- JSON 설정: 탭·그룹·규칙·alias 저장, API 키는 DPAPI 우선. 설정 내보내기에서 API 키 제외(유지 확인).
- 외부: NAVER API HUB, GitHub 업데이트 채널, OS 브라우저·트레이. 이번 범위에서 외부 호출을 새로 추가한 곳은 없다(아카이브 내보내기는 읽기+파일 쓰기만 수행).

## 3. Audit Coverage & Limitations

### 확인한 모듈과 관계

- CodeGraph MCP(`codegraph_explore`)는 이 세션의 도구 목록에 없어 **CLI(`codegraph explore`) + ripgrep(`muse.search`) + 직접 열람**으로 대체했다. `.codegraph/codegraph.db`는 존재하나 MCP가 아니므로 호출 그래프는 CLI 결과와 소스 교차 확인으로 검증했다.
- 추적한 관계: `ArchiveSearchDialog.load_page → InterruptibleReadWorker → _run_archive_query → count/search_archive`, `export_results_to_csv → _run_archive_export`, `AutomationRulesDialog.preview/apply_now → IterativeJobWorker → _scope_items/_apply_rules → apply_callback → apply_automation_actions`, `refresh_keyword_group → select_group_refresh_targets → refresh_selected_tabs → _begin/_process/_finish_sequential_refresh`, `on_fetch_done/on_fetch_error → _record_sequential_result`, `export_data → resolve_export_target → _start_export_job`.
- DB 제약·트랜잭션: `apply_automation_actions` 단일 트랜잭션 내 조건부 UPDATE(삭제 제외·기존값 제외) 확인, archive count/search의 `conn` 전달로 동일 스냅샷 사용 확인, 내보내기 임시 파일+`os.replace` 확인.
- 실행한 검증: 전체 `pytest -q`(608 passed, 1 skipped, 21 subtests), `pyright`(0 errors), `ruff check ui tests core`(통과), `news_scraper_pro.py --smoke`(정상 종료), 격리 프로브 1건(ISSUE-001 재현, 임시 DB·offscreen, 모달 패치).

### 미확인 영역과 한계

- 실제 NAVER API HUB 호출, Windows 네이티브 저장 대화상자의 반환 파일명, x64 패키지 재빌드, 물리 장치 장애·장시간 오프라인은 수행하지 않았다.
- Qt `disconnect()` 후 이미 큐에 들어간 시그널의 전달 여부는 재현하지 않고 코드 구조로만 판단했다(ISSUE-003은 Likely로 분류).
- `QThread` 실행 중 삭제 시 충돌은 타이밍 의존적이라 재현하지 않았다(ISSUE-002는 Likely로 분류).
- 이전 감사(`PROJECT_AUDIT.md` 2026-11-06판의 ISSUE-001~003, GAP-001/002)는 해결됨으로 기록되어 있어 중복 판정하지 않았다.

## 4. Findings

### ISSUE-001 미리보기 실행 중 현재 탭 전체 적용이 가능하고, 취소 버튼을 공유해 적용 취소 경로를 잃는다

- 위치: `ui/dialogs_support/automation_rules.py:314(preview guard), :441(apply_now guard), :396(cancel_running_job)`
- 심각도 및 우선순위: **Medium / 수정 우선 1순위**
- 신뢰도: **Confirmed** (아래 프로브로 재현)
- 문제 및 발생 조건: `preview()`는 `_preview_worker`와 `_apply_worker`를 모두 검사하지만, `apply_now()`는 `_apply_worker`만 검사한다. 미리보기 워커가 범위 데이터를 읽는 동안 `현재 탭 전체 적용`을 누르면 적용 워커가 그대로 시작된다. `cancel_running_job()`은 `self._preview_worker or self._apply_worker` 중 하나만 멈추고, 미리보기의 취소 콜백이 `btn_cancel`을 숨기므로 남아 있는 적용 작업은 UI에서 취소할 수 없게 된다.
- 실제 영향: 읽기(스냅샷)와 쓰기(단일 트랜잭션)가 겹쳐도 DB 손상은 일어나지 않으나(보호 장치 참조), 사용자는 장시간 적용을 중간에 멈출 수 없고, 미리보기 결과가 적용 중 상태를 덮어쓸 수 있다.
- 코드·테스트 근거: 가드 비대칭은 소스에서 직접 확인. 격리 프로브(offscreen, 임시 DB, 모달 무력화): 미리보기 워커 실행 중 `apply_now()` 호출 시 `_apply_worker`가 생성됨(True), 1회 취소 후 미리보기는 종료·적용은 계속 실행 중·취소 버튼 숨김(False)을 확인. 기존 테스트는 이 겹침을 다루지 않는다.
- 반증 검토 및 보호 장치: 적용 쓰기는 `apply_automation_actions` 단일 트랜잭션이라 중간 상태가 남지 않고, 미리보기는 `dry_run=True`라 쓰기가 없다. `closeEvent`는 두 워커를 모두 멈춘다. 즉 데이터 무결성 자체는 깨지지 않으며, 문제는 작업 제어(UI 취소 경로) 상실이다.
- 호출 관계 및 영향 범위: `AutomationRulesDialog` 내부 두 워커에만 영향. MainApp·DB·다른 탭에는 파급되지 않는다.
- 권장 수정 방향: `apply_now()` 시작 조건에 `_preview_worker` 실행 중 검사를 추가하고(preview와 대칭), `cancel_running_job()`이 실행 중인 워커를 모두 멈추되 버튼 가시성은 남은 워커 기준으로 갱신한다. 또는 미리보기·적용이 `_apply_worker` 슬롯을 공유하지 않도록 미리보기 전용 워커 변수 검사를 양쪽에 통일한다.
- 회귀 테스트: 미리보기 워커를 블로킹 provider로 실행 중 `apply_now()` 호출 → `_apply_worker`가 `None` 유지. 취소 버튼 1회 클릭 후 두 워커 모두 정지 + 버튼 숨김.

### ISSUE-002 대화상자를 닫을 때 실행 중인 워커가 함께 삭제될 수 있다

- 위치: `ui/dialogs_support/archive_search.py:501(closeEvent)`, `ui/dialogs_support/automation_rules.py:527(closeEvent)`, `core/workers_support/jobs.py:138(IterativeJobWorker.stop)`
- 심각도 및 우선순위: **Medium / 수정 우선 2순위**
- 신뢰도: **Likely** (메커니즘은 확정적, 타이밍 의존적이라 미재현)
- 문제 및 발생 조건: `closeEvent`는 `worker.stop()`(중단 요청+`quit`+`wait(100)`) 후 대화상자를 파괴한다. 워커는 대화상자의 자식이므로, 100ms 안에 끝나지 않으면 실행 중인 `QThread` 객체가 삭제된다. 아카이브 내보내기는 수만 건에서 수 초간 실행될 수 있어 이번 추가로 노출이 넓어졌다. 자동화 미리보기·적용도 같은 패턴이다.
- 실제 영향: 최악의 경우 `QThread: Destroyed while thread is still running`으로 비정상 종료. 파일은 임시 파일 단계라 기존 파일이 손상되지는 않는다.
- 코드·테스트 근거: `stop()`의 100ms 대기와 자식 소유 구조를 소스에서 확인. `test_qthread_lifetime.py`·`test_shutdown_cleanup.py`·`test_worker_cancellation.py`는 MainApp 워커와 취소 자체를 다루지만, 대화상자 종료와 실행 중 워커의 결합은 테스트하지 않는다. MainApp 종료 경로는 `_main_window_tray.py:394`에서 중단 요청을 보내 보호되므로, 문제는 대화상자 수준에 국한된다.
- 반증 검토 및 보호 장치: `delete_qthread_when_finished`는 정상 종료 후에만 삭제하므로 정상 흐름은 안전하다. 중단 요청 후 100ms 안에 끝나는 짧은 작업도 안전하다. 위험은 장시간 실행 중 사용자가 창을 닫는 경우로 한정된다.
- 호출 관계 및 영향 범위: 아카이브 페이지 조회·중단·CSV 내보내기, 자동화 미리보기·적용. DB에는 영향이 없다(쓰기 트랜잭션은 원자적, 읽기는 롤백 가능).
- 권장 수정 방향: `closeEvent`에서 실행 중 작업이 있으면 `ignore()`하고 "작업 중입니다. 취소 후 닫아주세요" 안내를 하거나, `stop()` 후 남은 스레드를 `retain` 패턴으로 분리해 종료까지 대기한 뒤 닫는다. 내보내기 버튼처럼 닫기 전 취소 유도가 가장 작다.
- 회귀 테스트: 블로킹 provider/대용량 스냅샷으로 워커 실행 중 `close()` 호출 → 비정상 종료 없이 워커 정지·리소스 해제. 타이밍 플레이크 방지를 위해 provider는 이벤트 대기로 제어한다.

### ISSUE-003 아카이브 늦은 오류·취소 응답에 요청 ID guard가 없다

- 위치: `ui/dialogs_support/archive_search.py:298(_on_archive_failed), :306(_on_archive_cancelled)` vs `:288(_on_archive_loaded)`
- 심각도 및 우선순위: **Low / 수정 우선 3순위**
- 신뢰도: **Likely**
- 문제 및 발생 조건: 늦은 *성공* 응답은 `_on_archive_loaded`의 `request_id` 대조로 버려지지만, 오류·취소 콜백은 무조건 `_set_archive_loading(False)`와 모달 경고를 수행한다. 이전 요청의 시그널 연결은 `load_page()`에서 끊지만, 이미 큐에 들어간 이벤트와 중단 경합 시 새 검색이 진행 중인 화면에 오래된 실패 표시가 뜰 수 있다. 발생에는 이전 워커의 오류와 새 요청 시작이 겹쳐야 한다.
- 실제 영향: 일시적 오표시(스피너 조기 정지·실패 문구). 다음 정상 응답이 화면을 복구하므로 상태 손상은 없다.
- 코드·테스트 근거: 세 콜백의 비대칭을 소스에서 확인. 기존 테스트는 늦은 성공 응답(`test_stale_responses_do_not_overwrite_newer_search`)만 다루고 오류·취소는 다루지 않는다.
- 반증 검토 및 보호 장치: `load_page()`는 교체 전 이전 워커의 finished/error/cancelled 연결을 끊고 `stop()`하므로 도달 확률이 낮다. `closeEvent`도 워커를 멈춘다.
- 권장 수정 방향: 오류·취소 콜백도 발신자 신원으로 걸러낸다(예: `self.sender() is self._archive_worker` 확인, 실패 시 조용히 무시). 람다 캡처 대신 `@Slot` 메서드와 발신자 대조를 유지해 worker-signal 규칙을 지킨다.
- 회귀 테스트: 요청 A 실행 중 요청 B 시작 후 A의 오류를 직접 호출 → 경고·로딩 상태 변경 없음. B 완료 후 정상 렌더링.

### ISSUE-004 미리보기 규칙 평가 구간은 취소가 반영되지 않는다

- 위치: `ui/dialogs_support/automation_rules.py:376(job)`, `ui/_main_window_analysis.py:167(_scope_items_for_scope)`, `:289(_apply_automation_rules_to_items)`
- 심각도 및 우선순위: **Low**
- 신뢰도: **Likely**
- 문제 및 발생 조건: 미리보기 작업의 취소 지점은 범위 읽기(`check_cancelled`·진행 보고)까지만 있고, 이후 동기 평가 루프(`evaluate_automation_rules` 전수 실행)에는 취소 검사가 없다. 범위가 매우 크면 취소 버튼을 눌러도 평가가 끝날 때까지 반응이 없다.
- 실제 영향: 통상 탭 범위(수백~수천 건)에서는 체감되지 않는다. 수만 건 범위에서 취소 지연.
- 코드·테스트 근거: 평가 루프에 `context` 전달·취소 검사가 없음을 소스에서 확인. 기존 워커 취소 테스트는 일반 반복 작업 패턴만 다룬다.
- 반증 검토 및 보호 장치: 읽기 구간 취소는 즉시 동작하고, 평가는 CPU 연산만 하므로 DB·파일을 건드리지 않는다. `closeEvent`는 워커를 멈춘다.
- 권장 수정 방향: 평가 루프에 주기적 `context.check_cancelled()`를 넣거나(예: 200행마다), `apply_callback`에 선택적 `context` 전달을 추가한다. 단, fetch 경로 콜백 시그니처(`dry_run`/`refresh` 호환 분기)와 충돌하지 않게 키워드 기본값으로 둔다.
- 회귀 테스트: 대량 범위+느린 규칙으로 미리보기 시작 후 취소 → 제한 시간 내 `cancelled` 도달.

### ISSUE-005 아카이브 내보내기 저장 대화상자의 기본 경로가 저장소 루트다

- 위치: `ui/dialogs_support/archive_search.py:445(default_name)`
- 심각도 및 우선순위: **Low**
- 신뢰도: **Likely**
- 문제 및 발생 조건: `QFileDialog.getSaveFileName`에 디렉터리 없는 기본 파일명을 넘기면 현재 작업 디렉터리(소스 실행 시 저장소 루트)가 초기 경로가 된다. 사용자가 그대로 저장하면 `archive_search_*.csv`가 저장소 루트에 생기고, 설치 폴더 실행 시 권한 실패가 경고로만 끝난다. 탭 내보내기의 기존 패턴을 그대로 확장한 것이다.
- 실제 영향: 저장소 오염·사용자 혼란. 파일 내용·DB에는 영향이 없다.
- 코드·테스트 근거: 기본값 생성 코드를 확인. 탭 내보내기(`data_io.py:91`)도 같은 형태라 기존 동작과 일치한다.
- 권장 수정 방향: 초기 디렉터리를 문서·다운로드 폴더나 마지막 사용 경로로 고정한다. 설정에 저장된 내보내기 경로가 없다면 OS 문서 폴더를 기본값으로 둔다.
- 회귀 테스트: 파일 대화상자 스텁이 받은 `default_name`이 절대 경로이며 데이터·문서 계열인지 단언.

## 5. Potential Functional Gaps

- **확인된 공백(Confirmed gap): 없음.** 이번 7개 제안이 목표로 한 흐름(조건 확정·형식 일치·결과 집계·건수 명확화·비동기 일치·CSV 저장·그룹 새로고침)은 모두 코드·테스트·문서까지 연결되어 있다.
- **가능성 높은 공백(Likely gap):**
  - `_process_next_refresh`의 실행 전 탭 소멸 건너뜀(제안 2)은 코드에만 있고 직접 테스트가 없다. 기존 stall 테스트는 콜백 경로만 다룬다.
  - `show_last_sequential_results`의 리포트 내용(탭별 문구)은 테스트하지 않는다(완료 문구·집계만 테스트).
  - 아카이브 내보내기 취소·창 닫기 중 종료 결합은 테스트하지 않는다(ISSUE-002와 연결).
- **검증 필요 가설(Speculative):** 50개 탭 이상에서 `최근 새로고침 결과` 모달이 과도하게 길어질 수 있다. 기능 결함이 아니라 표시 상한의 문제이며, 재현 전에는 수정하지 않는다.
- 계획서에서 보류·제외로 분류한 항목(전체 아카이브 저장 검색, 그룹 자동 스케줄러, FTS 필수 필터, Rust 전환, 원문 일괄 수집 등)은 의도된 범위 밖이므로 공백으로 채점하지 않았다.

## 6. Documentation Mismatches

| 문서 위치 | 내용 | 상태 |
|---|---|---|
| `README.md:175` 더보기 메뉴 소개 | "통계, 태그 관리, 자동화 규칙, 출처 별칭, 백업, 설정"만 열거. 새로 추가된 `그룹 새로고침`·`최근 새로고침 결과`와 3형식 내보내기 명칭이 빠짐 | 불일치(Low). `README.md:197` 그룹 새로고침 문단·`:218` 내보내기 문단은 정확함 |
| `gemini.md:127` Spec Kit 활성 기능 | `specs/001-news-tabsearch-user-readme`를 가리키나 `.specify/feature.json`은 `specs/005-ui-simplification` | 해소됨(2026-12-12 포인터·산출물 표기 수정) |
| `ui/_settings_dialog_docs.py:42` | 내보내기 3형식·형식 우선·최종 확인 안내 | 정확함(이번에 갱신) |
| `README.md:210` 아카이브 CSV | "조건에 맞는 전체, `삭제` 열 구분" | 정확함(이번에 갱신, 동작과 일치 확인) |

## 7. Recommended Fix Plan

### 즉시 수정 (다음 작업분)

1. **ISSUE-001 (난이도 Low):** `apply_now()`에 미리보기 실행 중 검사를 추가하고, 취소는 실행 중인 워커 전체를 멈춘 뒤 남은 워커 기준으로 버튼을 갱신한다. 의존성 없음. 선행 테스트: §4 ISSUE-001 회귀 테스트 2건.
2. **ISSUE-003 (난이도 Low):** 아카이브 오류·취소 콜백에 발신자 신원 guard를 추가한다. 의존성 없음. worker-signal 규칙(람다 금지) 유지.
3. **README 더보기 목록 (난이도 Trivial):** `README.md:175`에 새 메뉴 2종을 반영한다.

### 안정성 개선 (그 다음)

4. **ISSUE-002 (난이도 Medium):** 대화상자 `closeEvent`를 "실행 중 작업이 있으면 닫기 보류+취소 유도" 또는 "stop 후 retain 대기와 함께 닫기"로 바꾼다. 아카이브 3개 워커와 자동화 2개 워커에 동일 패턴 적용. 선행 테스트: 블로킹 provider 기반 종료 결합 테스트.
5. **ISSUE-004 (난이도 Low):** 평가 루프에 주기적 취소 검사를 넣는다. fetch 경로 콜백 시그니처와 충돌하지 않도록 키워드 인자로 둔다.
6. **ISSUE-005 (난이도 Low):** 내보내기 기본 디렉터리를 문서 폴더·마지막 경로로 고정한다. 탭 내보내기와 공통 헬퍼로 묶는다.

### 구조 개선 (필요 시)

- 아카이브 페이지·내보내기·자동화 미리보기의 worker 수명(시작·중단·삭제)을 대화상자 공통 믹스인으로 묶는다. 현재 3곳에 흩어진 stop/disconnect/deleteLater 패턴을 하나로 만든다. 단, 테스트가 참조하는 메서드명을 바꾸지 않는다.
- 순차 새로고침 리포트 보관(현재 세션만)을 유지하되, 모달 대신 복사 가능한 작은 창으로 바꾸는 것은 사용자 요청이 있을 때만 검토한다.

## 8. Test Recommendations

- **단위:** `resolve_export_target` 충돌·대소문자·경계(이미 있음, 유지), `select_group_refresh_targets` canonical dedupe(이미 있음, 유지), `_sequential_failure_reason` kind 매핑(이미 있음, 유지).
- **통합(추가 필요):** ISSUE-001 재현 2건(겹침 금지·전체 취소), `_process_next_refresh` 실행 전 탭 소멸 건너뜀, 리포트 문구 스냅샷, 아카이브 오류·취소 guard(ISSUE-003), 내보내기 기본 경로(ISSUE-005).
- **E2E:** offscreen 펌프 기반 아카이브 검색→페이지→내보내기 chained 시나리오는 이미 부분 존재(조건·CSV). 여기에 취소·창 닫기를 추가한다.
- **동시성:** 미리보기+적용 겹침(ISSUE-001), 순차 새로고침 중 탭 닫기·이름 변경(기존 stall 테스트 유지), 대화상자 종료 중 워커(ISSUE-002, 블로킹 provider로 결정적 제어).
- **플랫폼:** Windows 네이티브 저장 대화상자 반환 파일명 1회 실기 확인(계획서가 요구한 항목, 미수행), x64 패키지 smoke는 CI에 위임.
- 유지: `tests/test_sequential_refresh_stall.py`, `test_api_worker_thread_affinity.py`, `test_fetch_quota_block.py`, `test_worker_cancellation.py`, `test_qthread_lifetime.py`는 이번 변경의 guard이므로 삭제·완화하지 않는다.

## 9. Final Assessment

| 축 | 평가 | 근거 |
|---|---|---|
| 기능 정확성 | 양호 | 7개 제안 모두 코드·테스트·문서가 연결됨. 전체 608 passed, pyright·ruff·smoke 통과 |
| 안정성 | 조건부 양호 | 정상 흐름은 견고하나, 미리보기+적용 겹침(Confirmed)과 창 닫기 중 워커(Likely)가 남음 |
| 데이터 무결성 | 양호 | 단일 트랜잭션 쓰기, 스냅샷 읽기, 원자적 교체, 삭제 구분 저장 확인. 손상 경로 없음 |
| 오류 복구 | 양호 | 요청 ID·stale guard·할당량·쿨다운·유지보수 guard가 기존 진입점과 일치. 오류·취소 guard의 비대칭 1건(Low) |
| 호환성 | 양호 | facade import· canonical key·payload shape·위젯 속성명 유지. 네이티브 대화상자 실기 1건 남음 |
| 테스트 신뢰도 | 양호 | 새 테스트 34건 포함. 종료 결합·겹침·리포트 문구의 직접 테스트 3종이 빔 |

**가장 먼저 수정할 문제 3개:** ISSUE-001(겹침·취소 상실, Confirmed) → ISSUE-002(종료 중 워커, Likely이나 파급이 큼) → ISSUE-003(오류 guard 비대칭, 작고 안전).

## 10. Follow-up — 조치 완료 (2026-12-12)

위 5개 ISSUE와 README 누락을 모두 수정했다. 제품 코드만 변경하고 테스트·문서를 함께 갱신했으며, 버전 bump는 하지 않았다(릴리스 시 `VERSION`·`update_history.md` 필요).

- **ISSUE-001:** `apply_now()` 시작 조건에 `_preview_worker` 실행 중 검사를 추가해 미리보기·적용 겹침을 금지했다. `cancel_running_job()`은 실행 중인 두 워커를 모두 멈추고, 6곳의 종료 콜백은 `_update_cancel_visibility()`로 남은 워커 기준 버튼을 갱신한다. 회귀: `tests/test_automation_dialog_jobs.py` 겹침 금지 2건·취소/가시성 2건.
- **ISSUE-002:** 두 대화상자의 `closeEvent`를 `stop → 최대 1초 대기 → 잔류 시 부모 분리+retain` 순서의 `_stop_dialog_workers()`로 바꿨다(기존 `db_loading.py`의 retain 패턴과 동일). 회귀: 실행 중 종료·분리·정착 2건(아카이브 내보내기·자동화 미리보기).
- **ISSUE-003:** 아카이브 오류·취소 콜백에 발신자 신원 guard(`_is_current_archive_worker_signal`)를 추가했다. 직접 호출(sender 없음)은 테스트 경로로 그대로 처리한다. 회귀: 늦은 오류·취소 무시 1건·직접 호출 처리 1건.
- **ISSUE-004:** `_apply_automation_rules_to_items()`에 `context` 키워드를 추가하고 평가 루프 200행마다 취소 검사를 넣었다. 다이얼로그는 미리보기·적용 job의 context를 전달하고, 구식 콜백과는 키워드 협상(fallback)으로 호환한다. 내부 `TypeError`는 그대로 올려 마스킹하지 않는다. 회귀: 허용 횟수 초과 시 `JobCancelledError` 1건·정상 완료 1건.
- **ISSUE-005:** `default_export_dir()`(문서 폴더 우선·홈·CWD 순 fallback)을 `ui/main_window_io_support/exports.py`에 두고 탭·아카이브 내보내기 기본 경로에 적용했다. 기본 파일명 계약 변경에 맞춰 `test_audit_followthrough.py`의 sanitize 테스트를 절대 경로 기준으로 갱신했다. 회귀: 디렉터리 존재·절대 경로 1건.
- **README:** `README.md:175` 더보기 목록에 현재 탭 내보내기·최근 새로고침 결과·그룹 새로고침을 반영했다.
- **추가(릴리즈 전):** `gemini.md`의 Spec Kit 활성 기능 포인터를 `specs/005-ui-simplification`으로 바로잡았다(산출물 표기 포함). 순차 새로고침 실행 전 탭 소멸 건너뜀 분기에 직접 테스트(`test_process_next_refresh_skips_missing_tab`)를 추가했다.

검증: 전체 `pytest` 618 passed·1 skipped(실제 API 검사)·21 subtests passed, `pyright` 오류 0, `ruff check ui tests core` 통과, `news_scraper_pro.py --smoke` 정상 종료, `test_encoding_smoke` 통과.

검증 과정에서 추가로 확인한 사항(테스트 위생, 제품 결함 아님):

- 큐에 들어간 시그널은 `disconnect()` 후에도 전달된다. 종료 테스트는 모달 경합을 피하기 위해 대화상자 슬롯 연결을 끊고 스레드 종료를 기다린 뒤 posted 이벤트를 비우는 순서로 고정했다.
- `worker.start()` 직후 닫으면 진입 검사가 먼저 취소되어 스레드가 즉시 끝나 detach 경로를 타지 않는다. 종료 테스트는 작업 진입(`entered` 이벤트) 확인 후 닫도록 고정했다.
- pytest-qt의 teardown 펌프에서 남은 queued 슬롯이 실행될 수 있으므로, 모달을 띄우는 슬롯이 있는 테스트는 스레드 종료+이벤트 비우기까지 mock 범위 안에서 마쳐야 한다.
