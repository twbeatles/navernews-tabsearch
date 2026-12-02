# 성능 개선 에이전트 인수인계서

작업은 `main`에서 이어간다. 분석 기준은 `0691afd`, 분석 문서 커밋은 `6db82f9`다. [실행 계획](performance-delivery-plan.md)과 [성능 기준선](performance-rust-analysis.md)을 먼저 읽는다.

| 항목 | 시작 위치 | 다음 검증 |
| --- | --- | --- |
| 중복 후보 조회와 저장 | `core/db_mutations_support/news_upsert.py`, `core/_db_duplicates.py` | 조인 순서 및 구버전 DB에서 중복 상태 일치 |
| 검색 결과 집계와 페이지 | `core/db_queries_support/fetch.py`, `core/workers_support/db_worker.py` | 첫 페이지, 깊은 페이지, 검색 필터와 정렬 동률 |
| 기사 목록 | `ui/news_tab_support/rendering.py`, `ui/news_tab_support/loading_support/db_loading.py` | 더 보기, 스크롤, 기사 열기·북마크, 필터 갱신 |
| URL 및 날짜 | `core/workers_support/http_policy.py`, `core/workers_support/api_worker.py`, `core/text_utils.py` | Python 기준 결과와 가속 경로의 출력 일치 |
| Windows 배포 | `news_scraper_pro.spec`, `.github/workflows/release.yml`, `core/runtime_smoke.py` | onefile EXE의 조회·저장·UI 실행 결과 |

기준 수치는 기존 100건 저장 75.8ms, 텍스트 필터 첫 페이지 282ms, 깊은 페이지 804ms, 기사 250건 전체 렌더링 102ms다. 저장 SQL의 조인 순서를 바꾼 사전 실험은 4.68ms였다. 스캔 및 진단에서 실제 앱 데이터를 사용하지 않는다.

## v32.12.1 구현 결과

- 재수집 중복 후보 조회의 조인 순서를 제목 해시 인덱스 우선으로 고정했다. 기존 범위 한정 중복 재계산과 저장 트랜잭션을 그대로 사용한다.
- 기본 탭의 집계와 페이지 제한 조회는 조건에 맞을 때 링크·읽음·삭제·날짜 커버링 인덱스를 사용한다. 인덱스가 없는 연결은 기존 실행 계획으로 동작한다. 페이지의 정렬과 OFFSET에는 필요한 행 키만 전달하고, 기사 본문과 태그는 선택된 페이지에서 읽는다.
- 텍스트 필터가 적용된 첫 페이지는 같은 필터 스캔에서 전체·미읽음 건수를 구한다. 기존 공개 조회와 집계 함수의 반환 계약은 유지했다. 페이지 사이에 데이터가 바뀔 때의 동작을 보존하도록 OFFSET 방식을 유지했다.
- 탭의 더 보기는 기존 Qt 문서에서 푸터를 교체하고 새 기사 HTML을 추가한다. 전체 갱신에서는 기사 준비가 한 번만 실행된다. 테마·필터가 바뀌면 문서를 전체 갱신한다.
- API는 기사당 링크 파싱 결과를 재사용한다. Rust 도입은 보류했다. 개선 후 모의 API 재수집 100건의 응답 처리 전체가 2.9ms였고, 날짜 표시 Rust 전환의 예상 상한은 기존 분석에서 약 1.05배였다.

## 성능 재측정

조회·수집은 기준선과 동일하게 합성 기사 5만 건과 모의 API 응답을 사용했다. 수치는 프로파일러를 끈 상태에서의 중앙값이다. Qt 더 보기의 두 값은 같은 프로세스에서 전체 문서 교체와 부분 갱신을 번갈아 실행한 결과다.

| 작업 | 기준선 | 변경 후 |
| --- | ---: | ---: |
| 기본 첫 페이지 50건 | 199ms | 91ms |
| 텍스트 필터 첫 페이지 50건 | 282ms | 163ms |
| 더 보기, OFFSET 50 | 169ms | 92ms |
| 깊은 페이지, OFFSET 10,000 | 804ms | 140ms |
| 모의 응답 기존 기사 100건 재수집 | 77.3ms | 12.3ms |
| 모의 응답 신규 기사 100건 수집 | 256ms | 131ms |
| Qt에서 450건 표시 후 50건 추가 | 257ms | 31.7ms |

텍스트 필터 벤치마크는 5만 건 중 1만 건에 일치했다. 더 보기 교차 실험은 순서를 교대해 13쌍을 실행하고 첫 쌍을 워밍업으로 뺐다. 스크롤 위치와 문서 텍스트가 모든 쌍에서 같았다. 250건 전체 렌더링은 102ms와 104ms로 비슷했다. 합성 아카이브 한 탭과 오프스크린 Qt에서 얻은 값이며 실제 탭 분포와 네트워크 지연은 별도다.

## 재현 명령과 배포 확인

```powershell
python -m pip install -r requirements-build.txt
python -m pyright
python -m pytest -q
python news_scraper_pro.py --smoke
python -m PyInstaller --noconfirm --clean --distpath dist/v32.12.1 --workpath build/v32.12.1 news_scraper_pro.spec
$process = Start-Process dist/v32.12.1/NewsScraperPro_Safe.exe -ArgumentList '--smoke' -WindowStyle Hidden -PassThru -Wait
$process.ExitCode
```

기존 품질 검사와 릴리스 워크플로가 공통으로 부르는 `--smoke`를 확장했다. 임시 DB에서 링크 처리, 신규·반복 저장, 필터와 건수 조회, 다음 페이지, Qt 기사 목록과 푸터를 검증한다. 배포용 빌드의 로컬 경로는 `dist/v32.12.1/NewsScraperPro_Safe.exe`다. 서명된 공개 배포는 기존 릴리스 워크플로가 담당한다.

Windows x64에서 CPython 3.14.10과 PyInstaller 6.22.3으로 만든 최종 EXE가 `--smoke`를 종료 코드 0으로 통과했다. onefile 내부의 버전과 저장·조회·Qt·API 전처리 모듈도 확인했다.

- 크기 51,555,877바이트
- SHA-256 `b50a6a6689c6178038153a3faee9ca864559b7fc42c75bb008ddb263464d52db`
- 전체 테스트 573개 통과, 2개 건너뜀. Windows 정션 검사는 NTFS 임시 경로에서 따로 통과했다. 인증이 필요한 실제 네이버 API 호출은 모의 응답 테스트로 대체했다. Pyright 오류 0개다.

## GitHub 공개 배포

2026년 12월 2일 GitHub Actions에서 태그 `v32.12.1`(`fc0476f`)을 Windows x64로 빌드했다. 테스트·Pyright·EXE 스모크 검사를 통과한 뒤 EXE를 최신 릴리스로 공개하고 서명된 `updates/latest.json`을 `main`에 반영했다. 매니페스트 커밋은 `7cf1ac3`이다. [릴리스](https://github.com/twbeatles/navernews-tabsearch/releases/tag/v32.12.1) · [빌드 기록](https://github.com/twbeatles/navernews-tabsearch/actions/runs/46868488564)

앱과 같은 공개 매니페스트 URL 및 공개 키로 Ed25519 서명을 확인했다. 공개 EXE를 다운로드해 크기와 SHA-256을 검증하고 `--smoke`를 종료 코드 0으로 통과했다. 아래 값은 GitHub Actions 빌드에 해당한다. [공개 EXE](https://github.com/twbeatles/navernews-tabsearch/releases/download/v32.12.1/NewsScraperPro_Safe.exe) · [업데이트 매니페스트](../updates/latest.json)

- 크기 54,359,462바이트
- SHA-256 `94c481ae1c86bebb756e73ea4c36a96cbae9d7a5dfe0f9e16ea4c489608b8b32`
