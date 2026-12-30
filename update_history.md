# Update History

## v32.15.1 (2026-12-30)

### 감사 지적 수정 (PROJECT_AUDIT.md 2026-12-30)

- **중복 실행 안내 수정**: 잠금 파일 안내가 실제 파일명(`news_scraper_pro.lock`)을 가리키도록 상수로 바꿨습니다. 관련 테스트를 추가했습니다.
- **DB 초기화 연결 보장**: `init_db`가 마이그레이션 실패 시에도 연결을 닫고, 런타임 풀과 같은 30초 타임아웃을 씁니다. 관련 테스트를 추가했습니다.
- **ruff CI 게이트 추가**: 기존 import 정렬 위반 3건을 수정하고 `quality.yml`에 `ruff check` 스텝을 넣었습니다. `requirements-build.txt`에 `ruff`를 고정했습니다.
- **CI 핀 일치**: `core-without-ui` 잡의 pytest·charset-normalizer 핀을 빌드 핀과 맞췄습니다. 핀 비교 테스트를 추가했습니다.

## v32.15.0 (2026-12-30)

### API 호출 절감

- **중복 검색어 합치기**: 새로고침할 때 검색어·제외어가 같은 탭은 API를 한 번만 호출하고, 합쳐진 탭은 저장된 기사에서 다시 읽어 화면을 갱신합니다. 완료 알림에 합친 탭 수를 표시합니다.
- **잔여 한도 맞춤 분량**: 순차 새로고침 시작 전에 오늘 남은 호출량을 보고 탭당 페이지 수를 자동으로 낮춥니다. 잔여가 탭 수보다 적으면 오래된 탭부터 남기고 나머지는 다음 새로고침으로 미룹니다. 잔여가 없으면 시작하지 않습니다.
- **최신 상태면 추가 페이지 생략**: 첫 페이지 기사가 이미 모두 저장돼 있으면 2페이지 이후를 받지 않습니다. 중간 페이지에서 새로울 게 없으면 그 뒤도 멈춥니다.
- 관련 테스트는 `tests/test_api_call_savings.py`에 있습니다.

## v32.14.1 (2026-12-26)

### 감사 후속 수정 (PROJECT_AUDIT.md 2026-12-26)

- **테스트 격리 수정**: 탭 수명주기 테스트가 전역 detached 워커 레지스트리를 오염시켜 종료 테스트 2건이 순서 의존으로 깨지던 문제를 고쳤습니다. 전역 레지스트리에 보관 시각·보유 상한(128)·정리 로그를 추가했습니다.
- **종료 마커 순서 수정**: DB `close()`가 풀 정리 완료 후 `CLEAN` 종료 마커를 기록하고, 정리 실패 시 보수적으로 `OPEN`을 기록해 다음 시작이 전체 무결성 검사를 실행합니다.
- **CSV 수식 이스케이프 왕복 수정**: 내보내기 때 붙는 `'` 이스케이프를 가져오기에서 벗겨, 수식 메모(`=1+1` 등)가 `'=1+1`로 바뀌던 문제를 고쳤습니다.
- **라이브 DB 직접 복사 제거**: 스냅샷 일관성을 깰 수 있는 `_copy_db_with_sidecars`를 삭제하고, 스냅샷 실패 시 파일 복사 우회가 없음을 테스트로 고정했습니다.
- **FTS 유지 비용 측정**: 합성 20,000건 기준 트리거 유지 시 삽입 약 6.5배·갱신 약 9배·크기 약 2.3배를 확인했으나 기사당 수십 µs 수준이라 유지를 결정했습니다.

## v32.14.0 (2026-12-24)

### NAVER API HUB 검색 API 제한 변경 대응

네이버 클라우드 플랫폼 공지에 따라 **2027-01-25 16:00(KST)** 부터 아래 제한이 적용됩니다. 앱은 그 시각에 자동으로 전환하며, 그 전까지는 기존 동작을 유지합니다.

| 항목 | 변경 전 | 변경 후 |
|------|---------|---------|
| 일 호출 한도 | 25,000건 | 5,000건 |
| 초당 요청 | - | 20건 |
| 한 번에 가져오는 수(`display`) | 100 | 20 |
| 조회 시작 위치(`start`) | 최대 1,000 | 최대 181 |
| 검색어당 조회 범위 | 약 1,000건 | 최대 200건 |
| 정렬 | 최신순 / 정확도순 | **정확도순만** |

- **수집 방식이 달라집니다.** 최신순이 없어지고 한 번에 20건만 받으므로, 방금 올라온 기사가 새로고침 결과에 들어오지 않을 수 있습니다. 앱의 목록 정렬(최신순/오래된순)은 저장된 기사 기준이라 그대로입니다.
- **새로고침 분량 설정 추가**: `설정 → 일반 → 새로고침 분량`에서 1~10페이지(20~200건)를 고릅니다. 기본 1페이지이며 1페이지마다 API 호출 1회를 씁니다. 변경 시각 전에는 적용되지 않습니다. 결과가 끝나거나 일일 한도에 닿으면 멈추고, 뒤 페이지가 실패해도 앞에서 받은 기사는 저장합니다.
- 더 오래된 결과는 **이전 기사 가져오기**로 20건씩 받습니다.
- 일일 한도 표시·80% 경고·사전 차단, 오류 안내, 도움말이 새 한도를 따릅니다.
- 설정의 검색 정렬은 변경 시각 이후 정확도순만 표시합니다.
- 제한값과 전환 시각은 `core/naver_api.py`에 모았고, 회귀 테스트는 `tests/test_naver_api_limit_change.py`에 있습니다.

## v32.13.0 (2026-12-24)

### UI/UX 점검 및 개선

- **내보내기 수정**: 현재 탭 내보내기(`Ctrl+S`)가 항상 실패하던 문제를 고쳤습니다. 진행 중에는 더보기 메뉴의 같은 항목으로 취소할 수 있습니다.
- **탭**: 긴 검색어만 줄이고 안 읽은 기사 수는 항상 보입니다. 탭이 넘치면 스크롤합니다. `R&D`처럼 `&`가 든 검색어도 그대로 보입니다.
- **탭 이동과 복구**: 탭 목록(`Ctrl+K`), 이 탭만 새로고침(`Ctrl+Shift+R`), 닫은 탭 다시 열기를 추가했습니다.
- **읽기**: 빈 화면에 원인과 다음 행동 링크를 보여 주고, 기사 카드 어디를 우클릭해도 기사 메뉴가 열립니다.
- **가독성과 접근성**: 읽은 기사와 토스트의 대비를 4.5:1 이상으로 올리고, 키보드 포커스 표시를 추가했습니다. 긴 토스트는 줄바꿈하고 더 오래 표시합니다.
- **테마**: 제목 표시줄과 탭 스크롤 화살표도 앱 테마를 따르고, 테마를 바꾸면 날짜 필터 색도 함께 바뀝니다.
- **대화상자**: 기사 검색 창을 재배치하고, 그룹 버튼 이름과 통계 창을 정리했습니다. 확인·취소 등 표준 버튼은 한국어로 나옵니다.
- 상세 점검 내용은 `docs/ui-ux-audit-plan.md`에 있습니다. 관련 회귀 테스트를 `tests/test_ui_ux_improvements.py`에 추가했습니다.

## v32.12.3 (2026-12-19)

### 감사 후속 수정 (PROJECT_AUDIT.md 2026-12-19)

- **API 키 확인 한도 안내**: 설정의 API 키 영역과 도움말에 "키 확인 1회도 일일 한도에 포함됩니다"를 표시합니다. 도움말의 오래된 자동 백업 설명을 실제 동작(예약 자동 백업은 DB+설정 저장)에 맞게 바로잡았습니다.
- **DPAPI 실패 경고**: Windows에서 암호화에 실패해 평문으로 저장되면 경고를 표시합니다. 암호화 페이로드가 있어 다음 저장에 마이그레이션되는 경우는 조용히 유지됩니다.
- **클라우드 경로 검사 강화**: 동기화 폴더와 데이터 폴더의 겹침 검사에 `realpath`를 추가해 저널·심링크 우회를 막습니다.
- 관련 회귀 테스트를 추가했습니다 (키 확인 한도 기록, DPAPI 실패 경고, reparse 경로 충돌, 테스트 출력 디코딩).

## v32.12.2 (2026-12-12)

### 아카이브 검색·내보내기·새로고침·자동화 개선 및 감사 후속 수정

- **아카이브 검색 조건 확정**: 검색 버튼을 누른 조건으로 페이지 이동과 상태 변경 후 다시 보기를 유지합니다. 잘못된 날짜·역전 범위는 쿼리 없이 입력 옆에 안내합니다.
- **아카이브 비동기 조회**: 집계와 목록을 같은 읽기 스냅샷에서 조회하고, 새 검색·페이지 전환·창 닫기에 요청 ID로 늦은 응답을 걸러냅니다.
- **아카이브 CSV 내보내기**: `검색 결과 내보내기 (CSV)` 버튼으로 현재 검색 조건의 전체 결과를 저장합니다. 삭제 포함 검색은 `삭제` 열로 구분하고 저장 전 범위를 확인합니다.
- **현재 탭 내보내기 형식 일치**: 저장 형식 목록에서 고른 CSV·Markdown·JSON 형식을 적용하고, 확장자가 비었거나 다르면 저장 전 최종 파일명을 확인합니다. 저장 대화상자의 초기 경로는 문서 폴더 우선입니다.
- **순차 새로고침 결과 집계**: 완료 문구에 성공·실패·건너뜀 건수를 표시하고, `더보기 → 최근 새로고침 결과`에서 탭별 사유를 다시 볼 수 있습니다. 실행 전 닫힌 탭은 건너뜁니다.
- **키워드 그룹 새로고침**: `더보기 → 그룹 새로고침`에서 그룹의 열린 탭만 순차 새로고침합니다. 닫힌 탭은 자동으로 만들지 않습니다.
- **자동화 건수 명확화**: 미리보기는 취소 가능한 백그라운드 작업으로 계산하고, 예상 변경은 이미 읽음·북마크·동일 태그를 제외합니다. 적용 결과는 DB 실제 변경 건수로 표시합니다.
- **대화상자 종료 안전**: 실행 중인 미리보기·적용·조회·내보내기 작업과 함께 창이 닫힐 때 중단 요청 후 남은 스레드를 분리해 정리합니다.
- 관련 회귀 테스트를 추가했습니다 (아카이브 조건·비동기·CSV, 내보내기 형식·경로, 순차 결과·건너뜀, 자동화 미리보기·적용 겹침·종료, 그룹 새로고침).

## v32.12.1 (2026-12-02)

- 기사 재수집 시 제목 해시 인덱스로 중복 후보부터 찾아 저장 시간을 줄였습니다.
- 탭 목록은 페이지에 표시할 기사를 먼저 고른 뒤 본문과 태그를 가져옵니다.
- 더 보기를 눌렀을 때 기존 기사를 다시 그리는 대신 새 기사와 하단 링크를 갱신합니다.
- API 응답의 기사 링크를 처리할 때 파싱 결과를 재사용합니다.

## v32.12.0 (2026-11-24)

### NAVER API HUB 반영 및 수집 기능 보완

- **검색 정렬 선택**: `설정 → 일반 → 검색 정렬`에서 최신순(`date`, 기본값)·정확도순(`sim`)을 고를 수 있습니다. 설정 가져오기·내보내기·키 검증에도 동일하게 적용됩니다.
- **일일 호출량 관리**: Search API 일일 한도 25,000건을 날짜별로 집계합니다. 한도 도달 시 수집을 사전 차단하고, 80% 도달 시 1회 경고합니다. `설정 → 일반 → API 키` 영역에서 `오늘 API 호출: N / 25,000건 (잔여 M건)`을 확인합니다.
- **원문 링크 보존**: 기사DB에 `originallink`를 별도 저장합니다 (기존 DB는 자동 마이그레이션). 기사 우클릭 **원문으로 열기**, 아카이브 검색 **원문 열기**, CSV·Markdown 내보내기에 원문 링크를 포함합니다. 클라우드 동기화로도 전파됩니다.
- **검색 생성 시각 표시**: 수집 응답의 `lastBuildDate`를 탭별 툴팁에 `네이버 생성 2026.11.24 09:00` 형태로 보여줍니다.
- **API 오류 안내 개선**: `format=json` 명시 전송, 오류 코드(SE01~SE06·SE99)별 한글 조치 안내, 429 초과 시 일일 한도 안내를 표시합니다.
- 관련 회귀 테스트를 추가했습니다 (쿼터, 정렬, 원문링크 저장·병합·내보내기, 생성시각, 한도 차단).

## v32.11.6 (2026-10-26)

### 탭별 새로고침이 첫 탭에서 멈추던 문제 수정

- 원인: PySide6 6.12에서 `moveToThread`로 옮긴 API 워커의 신호를 람다로 연결하면 완료 처리가 GUI 스레드가 아닌 워커 스레드에서 실행됩니다. 다음 탭으로 넘어가는 `QTimer.singleShot`이 곧 종료될 워커 스레드에 예약되어 순차 새로고침이 첫 탭에서 멈췄습니다. (PyQt6→PySide6 전환 이후부터 발생)
- API 워커 신호를 GUI 스레드의 중계 객체(`_ApiWorkerSignalRelay`)로 받아 완료 처리·워커 정리·다음 탭 예약이 항상 GUI 스레드에서 실행됩니다.
- API 워커 `run()`이 완료/오류 신호 없이 끝나던 경로(세션·헤더 생성 예외, 재시도 소진)가 오류 신호를 보냅니다.
- 탭이 닫힌 뒤 실행되던 스크롤 복원 타이머가 `Internal C++ object already deleted` 오류를 내던 문제를 탭에 연결해 막았습니다.
- 실제 `QThread`와 시그널로 순차 새로고침 전체 진행을 검증하는 회귀 테스트 4개를 추가했습니다.

## v32.11.5 (2026-10-26)

### 탭별 새로고침 멈춤 수정

- 새로고침이 진행 중인 탭을 닫거나 이름을 바꾸면 남은 탭 새로고침이 멈추던 문제를 고쳤습니다.
- 일시적인 차단(유지보수·대기 시간·빈 검색어)이나 늦게 도착한 응답 때문에 체인이 멈추지 않고 다음 탭으로 넘어갑니다.
- 새로고침 중인 탭에 대한 중복 새로고침 요청은 진행 중인 작업을 보호하기 위해 건너뜁니다.
- 순차 새로고침 멈춤을 재현하는 회귀 테스트 9개를 추가했습니다.

## v32.11.4 (2026-10-23)

### 안정성 및 데이터 일관성

- 앱 종료 중 백그라운드 작업이 끝날 때까지 DB와 UI를 유지하고, 새 작업과 늦은 업데이트 알림을 차단합니다.
- 공유 기사의 제목 변경 시 관련 검색어 범위의 중복 표시를 함께 갱신하며, 설정에서 중복 표시 복구를 실행할 수 있습니다.
- 다른 드라이브에 받은 업데이트 파일을 설치 프로그램 옆으로 검증 복사한 뒤 교체해 볼륨 간 이동 실패를 막습니다.
- JSON 내보내기를 순차 기록해 메모리 사용을 제한하고, 취소·오류 시 기존 파일을 보존합니다.
- 실제 UI/DB 부팅 smoke와 회귀 검사, 종료·업데이트 안정성 CI 검사를 추가했습니다.

## v32.11.3 (2026-10-21)

### 업데이트 교체 안정성

- 실행 중이거나 막 종료 중인 exe 위를 덮어쓰던 방식을 이름 변경 교환으로 바꿨습니다. (덮어쓰기·삭제가 WinError 5로 막혀도 이름 변경은 통과)
- 첫 이동이 실패하면 설치본을 그대로 두며, 낡은 백업은 덮어씁니다. 두 이동 사이에서 중단되면 다음 실행에서 백업으로 복구합니다.
- 헬퍼·재기동·--smoke 자식 프로세스를 PyInstaller 부트로더 환경변수를 지운 깨끗한 환경으로 실행합니다.

## v32.11.2 (2026-10-14)

### Qt 바인딩 통일

- Qt 바인딩을 PySide6 6.12.0(PySide6-Fluent-Widgets 1.11.3)으로 통일했습니다. (기존 PyQt6/PyQt-Fluent-Widgets에서 이전)
- 빌드된 실행 파일 시작 시 `ImportError: DLL load failed while importing _rust`로 죽던 문제를 수정했습니다. (frozen cryptography용 abi3t python3t.dll 번들)
- PySide6 스텁 엄격화에 걸리던 타입 오류를 수정했습니다. (제품 코드 동작 변경 없음)

## v32.11.1 (2026-10-06)

### 탭 모양

- 뉴스 탭의 폭과 간격을 v32.10.x와 같은 값으로 되돌렸습니다. (v32.11.0에서 좁아졌던 부분)
- 비선택 탭에도 테두리와 은은한 배경을 주어 탭끼리 분명히 구분됩니다. 선택된 탭은 강조색 테두리와 굵은 밑줄로 표시하고, 마우스를 올린 탭은 배경이 바뀝니다.
- 탭에 마우스를 올리면 전체 검색어와 안 읽은 기사 수가 툴팁으로 표시됩니다. 제목이 잘리는 긴 검색어 탭도 구별할 수 있으며, 검색어를 바꾸면 툴팁도 함께 갱신됩니다.
- 탭 닫기 `×`를 탭 가장자리에서 떨어뜨리고 조금 키웠으며, 마우스를 올리면 빨간색으로 바뀝니다.

## v32.11.0 (2026-10-06)

### 화면 간소화

- 상단 도구막대를 `새로고침` · `기사 검색` · `더보기` · `새 탭` 네 가지로 줄였습니다. 내보내기·통계·태그·자동화 규칙·출처 별칭·백업·업데이트 확인·설정·도움말은 `더보기` 메뉴에 모았으며, 단축키는 그대로입니다.
- 기사 목록을 제목 → 요약 → 출처·시간 순의 납작한 목록으로 바꿨습니다. 카드마다 반복되던 탭 키워드 배지를 없애고, 기사 아래 바로가기는 `북마크`·`공유`만 남겼습니다. 메모·태그·읽음 전환·출처 차단/선호·삭제는 제목 우클릭 메뉴에서 그대로 쓸 수 있습니다.
- 읽은 기사는 제목과 요약이 흐리게 표시됩니다. (기존에는 목록 위젯이 지원하지 않는 스타일이라 구분되지 않았습니다.)
- 탭 제목에서 장식용 아이콘을 없앴습니다. 검색어가 무효인 탭만 표시됩니다.

### 필터와 상태 표시

- 고급 필터가 접힌 상태에서도 조건이 걸려 있으면 `필터 ●`로 표시하고, 필터가 하나라도 있으면 `초기화` 버튼으로 한 번에 해제할 수 있습니다.
- 탭 하단 상태를 `기사 6개 · 안 읽음 4 · 10:32:00 업데이트` 형태로 줄였습니다. 하단 `맨 위로` 버튼은 제거했습니다.
- `더 불러오기` 버튼을 `이전 기사 가져오기`로 바꿔 목록 끝 `더 보기`(저장된 기사 추가 표시)와 구분했습니다. 탭 우클릭 `페이징 커서 초기화`는 `처음부터 다시 불러오기`, `이름 변경`은 `검색어 변경`으로 표기합니다.
- 북마크 탭에서 필터 때문에 결과가 없을 때도 "북마크한 기사가 없습니다"로 안내하던 문제를 수정했습니다.

### 설정과 스타일

- 설정 창을 `일반` / `알림·트레이` / `데이터` / `도움말` / `단축키` 탭으로 나눴습니다. 저장되는 설정 값은 변경 전과 같습니다.
- 그라데이션과 큰 여백을 없애 단색·1px 테두리 중심으로 정리하고, 강조색은 `새 탭` 버튼 하나로 통일했습니다. 라이트 테마의 보조 글자색 대비를 높였고, 설정·새 탭·백업·키워드 그룹 대화상자의 하드코딩 색상을 테마 색으로 바꿨습니다.
- 콤보 박스 화살표, 탭 닫기 ×, 체크 표시를 테마 색으로 그립니다. (라이트 테마에서 선택된 탭의 닫기 버튼이 보이지 않던 문제 해결)
- 새 탭 대화상자의 고정 추천 키워드와 내부 구현 설명을 제거했습니다.

### 테스트

- Windows에서 1970년 mtime 설정이 거부되어 실패하던 업데이트 정리 테스트를 상대 시각 기준으로 고쳤습니다. (제품 코드 변경 없음)

## v32.10.1 (2026-09-23)

### 프로그램 아이콘

- 업데이터로 설치한 실행 파일의 작업 표시줄·Alt-Tab 아이콘이 Qt 기본 아이콘으로 남던 문제를 수정했습니다. 시작 화면보다 먼저 앱 아이콘을 정하고, 창 클래스 아이콘을 실행 파일에 들어 있는 아이콘으로 맞춥니다.
- Windows 알림용 앱 등록의 아이콘은 exe 옆에 ico가 없으면 실행 파일 자체를 사용합니다. 업데이터는 exe만 교체합니다.
- 실행 파일을 제자리에서 교체한 뒤 탐색기에 아이콘을 다시 읽도록 알립니다.

## v32.10.0 (2026-09-22)

### 사용하지 않는 검색 범위 정리

- 닫은 탭이 남긴 검색 범위의 소속 정보를 통계 화면(`관리 → 통계 → 저장소`)에서 미리보기 후 정리할 수 있습니다.
- 열린 탭의 범위와 공유 기사는 그대로 두며, 정리 후 소속이 없어진 기사의 본문·읽음·북마크·메모·태그는 보관함에 유지됩니다.
- 삭제 기록(휴지통) 기사의 소속은 건드리지 않으며, 남은 범위의 중복 표시는 스코프 한정 재계산으로 정확히 유지됩니다.
- 수집 실행 중이거나 유지보수 중에는 정리가 거부되고 사유가 안내됩니다.

### 업데이트 안정성

- 업데이트 다운로드 후 설치 확인에 "예"를 눌러도 프로그램이 다시 열리지 않던 문제를 수정했습니다. (Windows 종료 대기 방식을 프로세스 핸들 기반으로 변경)
- "업데이트 발견" 팝업의 버튼 글자가 잘릴 수 있던 문제를 수정했습니다. (버튼 최소 너비 보장)

## v32.9.0 (2026-09-20)

### 감사 후속: 아카이브 확장성·삭제 기록 회수

- 기사 1건 삭제가 아카이브 전체의 중복 플래그를 UI 스레드에서 재계산하던 문제를 수정했습니다. 영향받는 검색 범위만 재계산하며, 12만 행 기준 0.80초에서 0.2ms로 줄었습니다.
- 삭제한 기사를 복구할 때 중복 플래그가 갱신되지 않아 같은 제목의 다른 기사에 잘못된 값이 남던 문제를 수정했습니다.
- 매 실행마다 실행되던 keyword membership backfill과 전체 중복 재계산을 스키마 변경 시 1회만 수행하도록 바꿨습니다.
- 정상 종료 여부를 기록해 평시에는 `PRAGMA quick_check`만 수행하고, 비정상 종료 이후에만 전체 `integrity_check`로 확대합니다. 12만 건 기준 시작 시간이 2.3초에서 0.4초로 줄었습니다.
- DB 준비 중 스플래시를 표시해 창이 뜨기 전 무반응 구간을 없앴습니다.
- 목록에서 삭제한 기사(삭제 기록)가 어떤 정리 작업으로도 회수되지 않던 문제를 수정했습니다. 설정에 **삭제 기록 보존** 기간(기본 90일)을 추가했고, 기간이 지난 기록은 데이터 정리에서 실제로 제거됩니다. 정리 실행 전 몇 건이 회수·유지되는지 안내합니다.
- 통계 화면에 `💾 저장소` 항목(DB 크기, 보관 기사, 삭제 기록, 검색 범위 행/수)을 추가했습니다.

### 안정성·호환성

- 어떤 검색 경로도 사용하지 않는 FTS5 인덱스의 백그라운드 backfill을 기본 비활성화했습니다. 스키마는 유지되며 `NEWS_SCRAPER_ENABLE_FTS_BACKFILL=1`로 다시 켤 수 있습니다.
- 설정 내보내기를 다른 모든 파일 쓰기와 동일한 원자적 쓰기로 통일했습니다.
- 비상 DB 연결 상한 검사의 경합을 제거해 동시 요청에서도 상한을 초과하지 않습니다.
- Markdown 내보내기에서 제목의 대괄호와 URL의 괄호가 링크를 깨뜨리지 않도록 이스케이프합니다.
- 백업 경로 검사에 `realpath` 확인을 추가해 백업 폴더 안의 junction이 삭제 대상을 밖으로 돌리지 못하게 했습니다.

### 문서·테스트

- PyQt6/cryptography가 없는 환경에서 테스트 수집이 전체 중단되던 문제를 수정했습니다. 해당 모듈은 이제 skip 처리되고 이유가 요약에 표시됩니다.
- 전체 재계산 API를 `_recalculate_duplicate_flags_for_entire_database`로 이름을 바꿔 per-article/startup 경로에서의 오용을 막았습니다.
- 위 수정에 대한 회귀 테스트 21건을 추가했습니다(비용 회귀 포함).
- README의 "FTS 전문 검색 인덱싱 지원" 문구를 실제 동작에 맞게 정정하고, 누락된 `LICENSE` 파일을 추가했습니다.

## v32.8.0 (2026-08-23)

### 감사 후속 안정성 강화

- 클라우드 snapshot의 구조적 손상과 일시적 DB/파일 오류를 분리해 유효한 원본이 자동 격리되는 문제를 수정하고, 격리 목록·재검증·복구·삭제 기능을 추가했습니다.
- 실행 중인 DB-writing worker의 단순 분리를 종료로 간주하지 않아 유지보수 작업과 fetch가 겹치지 않도록 했습니다.
- CSV formula를 중화하고 bookmark/note 가져오기를 기사 단위 transaction으로 묶었으며, 변경 없음·누락·실패·부분 반영 위치를 보고합니다.
- 검증된 Windows/Python 3.14 dependency contract와 QtNetwork/entrypoint CI smoke를 추가하고 runtime 파일명 문서를 실제 상수와 일치시켰습니다.

## v32.7.9 (2026-08-16)

### Update Check Feedback Fix

- Fixed the GitHub Release update button passing Qt's `clicked(bool)` value as the `interactive` argument. Manual checks now always show progress and a latest-version, update, or error message.

이 파일은 현재 릴리스에서 유지해야 할 변경 요약만 기록합니다. 과거 날짜별 누적 로그는 문서 본문에서 제거했으며, 필요하면 Git history와 이전 태그를 기준으로 확인합니다.

## v32.7.8 (2026-08-16)

### GitHub Release 자동 업데이트

- GitHub Release의 서명된 매니페스트를 검증해 업데이트를 확인하고, SHA-256·파일 크기 검증 뒤 안전하게 설치합니다.
- 설치 전 기존 종료 경로로 worker·DB·설정을 정리하며, 별도 helper가 실행 파일을 교체하고 smoke 점검 실패 시 이전 버전으로 복구합니다.
- 설치 성공/실패/복구 결과는 다음 실행에서 안내하고, 오래된 staging/helper 파일은 정리합니다.
- 태그 기반 GitHub Actions workflow와 `NEWS_SCRAPER_UPDATE_PRIVATE_KEY_B64` repository secret을 통해 Release와 매니페스트 발행을 자동화합니다.

### Validation

- `python -m pytest -q` => `404 passed`, 7 warnings, 5 subtests passed
- `python -m pyright` => `0 errors, 0 warnings, 0 informations`
- `python -m PyInstaller --noconfirm --clean news_scraper_pro.spec` => 성공

## v32.7.7 (2026-08-14)

### Resource Management & Reliability (PROJECT_AUDIT)

- `ApiWorker`의 `requests.Session` 수명주기 관리를 강화하여 정상 완료/오류/취소 시 무조건 세션을 닫도록(`session.close()`) 보장했습니다.
- 네이버 뉴스 검색 API 1,000건 페이징 한계 도달 시 사용자 안내 대화상자를 통해 페이징 커서를 1페이지로 즉시 초기화할 수 있는 UX를 구현했습니다.
- 탭 컨텍스트 메뉴에 `⏮ 페이징 커서 초기화` 액션 및 `reset_tab_fetch_cursor` 메서드를 추가했습니다.
- 단일 인스턴스 잠금 충돌 시 무한 루프 대신 최대 3회 재시도 제한 및 안전 종료 안내를 적용했습니다.
- 클라우드 동기화 스냅샷 가져오기 시 30분 이상의 시간 오차를 감지하는 Clock Skew 경고 로직을 추가했습니다.

### Features & Export

- 기사 데이터 내보내기에 **JSON 형식(`*.json`)** 지원을 추가했습니다 (`export_items_to_json`, `export_scope_to_json`).
- 대용량 데이터 JSON 내보내기를 백그라운드 워커에서 원자적으로 처리합니다.

### Tests

- `tests/test_api_worker_session_lifecycle.py` (신규): `ApiWorker` 세션 수명주기 및 정상/오류/비소유 세션 정리 검증.
- `tests/test_json_export.py` (신규): 기사 목록 및 쿼리 스쿱의 JSON 파일 내보내기 검증.

### Validation

- `python -m pytest -q` => `393 passed`, 7 warnings, 5 subtests passed
- `python -m pyright` => `0 errors, 0 warnings, 0 informations`

## v32.7.6 (2026-07-16)

### NAVER API HUB 이관

- 뉴스 검색 호출을 레거시 Developers Center(`openapi.naver.com`, `X-Naver-Client-*`)에서 **NAVER API HUB**로 전환했습니다.
- 신규 엔드포인트: `https://naverapihub.apigw.ntruss.com/search/v1/news`
- 인증 헤더: `X-NCP-APIGW-API-KEY-ID` / `X-NCP-APIGW-API-KEY`
- 공통 모듈 `core/naver_api.py` 추가 (`naver_auth_headers`, `parse_naver_api_error`, `format_naver_http_error`)
- `ApiWorker`와 설정 화면 API 키 검증이 동일 URL/헤더/오류 파서를 사용합니다.
- Search API 평면 오류와 API Gateway 중첩 오류를 모두 파싱합니다. 401/403은 `auth_error`로 안내합니다.
- 설정 UI/도움말/첫 실행 안내를 API HUB 발급 기준으로 갱신했습니다.
- **기존 네이버 개발자센터 키는 더 이상 동작하지 않습니다.** NCP 콘솔에서 API HUB Application을 등록하고 새 키를 입력해야 합니다.

### Docs

- README, claude.md, gemini.md, project_structure_analysis.md를 API HUB 기준으로 전면 갱신했습니다.

### Tests

- `tests/test_naver_api_hub.py` (신규): URL/헤더/오류 파싱 계약
- `tests/test_settings_validation_http_policy.py` (보강): API HUB URL·헤더·Gateway nested error

### Validation

- `python -m pytest -q` => `388 passed`, 7 warnings, 5 subtests passed
- `python -m pyright` => `0 errors`

## v32.7.5 (2026-07-11)

### PROJECT_AUDIT Follow-up (3.1~3.5)

- `HttpClientConfig.user_agent`를 `core.constants.VERSION`에서 자동 파생하도록 변경 (3.1). 구버전 `32.7.3` 하드코딩 제거.
- cloud snapshot 병합/프리뷰(`merge_cloud_snapshot_db`, `preview_cloud_snapshot_db`)에 빈 `snapshot_id` 거부 가드 추가 (3.3, defense-in-depth). README 클라우드 동기화 절에 same-machine 스킵·빈 id 거부 정책 명시.
- `_check_integrity`의 예외 필터를 `except Exception`으로 넓혀 처리 일관성 확보 (3.4). 연결 누출은 기존 `finally` 가드로 이미 방어됨.
- `cleanup_worker()` timeout 누적 5회 도달 시 최초 1회 재시작 권장 안내(status bar + warning toast) 추가 (3.5). `_worker_cleanup_diag_shown` 플래그로 중복 방지.

### Tests

- `tests/test_http_client_user_agent_version.py` (신규): User-Agent가 VERSION과 일치 + 세션 헤더 전파.
- `tests/test_retain_qthread_until_finished.py` (신규): `_DETACHED_WORKERS` 등록·해제·즉시 release·None no-op 검증.
- `tests/test_cloud_snapshot_empty_id_quarantine.py` (신규): 빈/whitespace snapshot_id 거부 (manifest + merge/preview).
- `tests/test_integrity_check_unexpected_exception.py` (신규): RuntimeError/ValueError 등도 `unreadable` 처리.
- `tests/test_fetch_cooldown.py` (보강): cleanup timeout 임계치 도달 진단 알림 트리거, 중복 방지, 미만 미표시.

### Validation

- `python -m pytest -q` => `381 passed`, 7 warnings, 5 subtests passed
- `python -m pyright` => `0 errors, 0 warnings, 0 informations`

## v32.7.4 (2026-06-25)

### Audit Follow-up (PROJECT_AUDIT.md)

- Worker cleanup timeout 시 `force` detach로 탭 닫기/이름 변경/유지보수가 막히지 않도록 복구 경로를 추가했습니다.
- `DatabaseConnectionError`와 `db_pool_exhausted` 오류 종류로 DB 연결 풀 고갈을 사용자에게 명확히 표시합니다.
- DB 시작 시 integrity unreadable 상태에 대해 짧은 재시도(backoff)와 시작 안내 토스트를 추가했습니다.
- 비-Windows 환경에서 API secret 평문 저장 시 경고를 표시합니다.
- `request_id=None` fetch 콜백은 stale로 거부하고, 레거시 `self.workers` dict를 `WorkerRegistry` 단일 추적으로 정리했습니다.

### Validation

- `python -m pytest -q` => `360 passed`, 7 warnings, 5 subtests passed
- `python -m pyright` => `0 errors`

## v32.7.3 (2026-06-10)

### Current State

- Python 3.14, PyQt6, SQLite, requests, PyInstaller onefile 기준입니다.
- `news_scraper_pro.py`는 실행 진입점과 legacy re-export를 유지합니다.
- `core.database.DatabaseManager`, `core.workers`, `ui.main_window.MainApp`, `ui.news_tab.NewsTab` facade 경로는 호환성을 위해 유지합니다.
- 내부 구현은 `core/*_support`와 `ui/*_support` 패키지로 분리되어 있습니다.

### UI

- 메인 툴바의 `통계`, `태그`, `규칙`, `Alias` 버튼을 `관리` 드롭다운 메뉴로 통합했습니다.
- 좁은 창에서도 상단 툴바가 과도하게 길어지지 않도록 보조 관리 기능을 별도 메뉴로 분류했습니다.

### Fetch/DB Performance

- `NewsUpsertResult`와 `DatabaseManager.upsert_news_detailed(...)`를 추가했습니다.
- `DatabaseManager.upsert_news(...) -> tuple[int, int]`는 기존 반환 계약을 유지하면서 detailed path를 사용합니다.
- API fetch 저장 시 기존 scope membership prequery를 줄이고, 동일 값 재수집의 no-op UPDATE를 줄였습니다.
- duplicate flag 재계산은 신규 membership 또는 title hash 변경이 있는 hash로 제한합니다.
- `NewsCountSummary`와 `DatabaseManager.count_news_states(...)`를 추가해 full reload의 total/unread count를 단일 쿼리로 계산합니다.
- `ApiWorker.finished` payload shape는 유지합니다.
- `DBWorker` append reload는 known total을 재사용합니다.
- 탭 배지는 DB load unread count와 NewsTab unread cache를 우선 반영합니다.

### Docs/Spec/Gitignore Reconciliation

- README, assistant guide, 구조 분석 문서에서 오래된 날짜별 수정 내역을 제거하고 현재 코드베이스 기준으로 재작성했습니다.
- `news_scraper_pro.spec`의 누적 review 주석을 현재 패키징 계약 중심으로 줄였습니다.
- `.gitignore`에 `.codegraph/` 로컬 분석 산출물을 추가했습니다.
- 새 의존성, 새 bundled data, cloud snapshot wire format 변경은 없습니다.

### Validation

- `python -m pytest tests/test_worker_cancellation.py tests/test_dbworker_pagination.py tests/test_db_queries.py tests/test_news_tab_performance.py -q` => `60 passed`
- `python -m pytest tests/test_encoding_smoke.py tests/test_version_history_guard.py tests/test_spec_runtime_tmpdir.py -q` => `4 passed`
- `python -m pytest -q` => `339 passed, 7 warnings, 5 subtests passed`
- `python -m pyright` => `0 errors, 0 warnings, 0 informations`
- `python -m PyInstaller --noconfirm --clean news_scraper_pro.spec` => success (`dist/NewsScraperPro_Safe.exe`)
- Temp DB benchmark: initial detailed upsert `833.44ms`, repeated identical detailed upsert `169.46ms`, `count_news_states` `6.44ms`, first page fetch `9.99ms`, offset-1000 fetch `17.66ms`

## Earlier Versions

이전 버전의 상세 변경 로그는 저장소 이력에 보존되어 있습니다. 현재 문서는 유지보수자가 실제 코드 구조, 공개 API, 검증 계약을 빠르게 확인하는 것을 우선합니다.
