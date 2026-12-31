# CrossLens

산업을 고르면 최신 트렌드를 근거와 함께 정리하고, 직무를 고르면 그 직무의 인사이트와 실행 과제를 더해 리포트(PPT·뉴스레터·텍스트)로 만드는 주간 브리핑 Agent

- 사용해 보기: https://crosslens-report.vercel.app
- 사용 방법: https://crosslens-report.vercel.app/guide
- 문서: [결정 기록](docs/DECISIONS.md) · [리포트 디자인 기준](docs/DESIGN.md)

## 주요 기능
- 산업 트렌드: 핵심 요약 한 줄과 트렌드 최대 3개(현황, 배경, 전망). 직무와 무관하게 동일
- 직무 인사이트: 트렌드마다 선택한 직무에서 달라지는 점과 실행 과제. 연결되지 않으면 '해당 사항 없음'
- 근거 추적: 트렌드별 근거 이슈, 근거 문장, 원문 링크. AI가 쓴 문장은 코드가 숫자·날짜·주소를 다시 검사
- 리포트: PPT, 뉴스레터, 텍스트. 생성 버튼이 담당자 승인 겸용

## 실행
`start_web.bat`을 더블클릭하면 http://localhost:8503 이 열립니다. `OPENAI_API_KEY`(우선 사용) 또는 `GEMINI_API_KEY` 환경변수가 필요합니다.

## 파일
| 파일 | 하는 일 |
|---|---|
| `server.py` | 웹 서버. 화면의 요청을 받아 아래 기능을 연결 |
| `news.py` | 뉴스와이어 산업별 RSS에서 실제 보도자료 수집 |
| `agent.py` | Agent 본체. `run()`에 전체 흐름이 있음 |
| `llm.py` | AI 호출 (OpenAI 우선, 없으면 Gemini) |
| `search.py` | 국내 언론, 해외 소식, 리포트를 웹에서 찾고 거르기 |
| `checks.py` | AI의 답을 코드로 다시 검사 (근거 문장, 숫자, 금액 충돌) |
| `symbols.py` | CrossLens 로고와 아이콘 |
| `report.py`, `brand.py` | PPT·뉴스레터·텍스트 만들기, 로고에서 회사 색 찾기 |
| `web/` | 화면 |
| `docs/DESIGN.md` | 보고서 디자인 기준 |
| `docs/DECISIONS.md` | 개선안을 반영하거나 바꾼 이유 |
| `output/` | 분석 결과(`run_`), 승인 기록(`approved_`). 저장소에는 올리지 않음 |
| `data/samples/` | 함께 배포하는 분석 예시 |
| `main.py` | 서버 배포(Vercel)용 시작 파일 |
| `evaluate.py`, `tests/` | 정답표 채점, 자동 테스트 |

## 알아둘 점
- 보도자료 저작권은 각 기업과 뉴스와이어에 있습니다. 상업적으로 쓰려면 뉴스와이어의 동의가 필요합니다.
- 보도자료는 기업이 직접 쓴 글이라 홍보성이 있습니다. 언론 기사와는 다릅니다.
- `data/`의 가상 기사는 체험과 채점에만 씁니다.

## 배포
- Vercel에 FastAPI 앱으로 배포합니다. 환경변수 `OPENAI_API_KEY`, `GEMINI_API_KEY`를 Vercel 프로젝트에 등록합니다.
- OpenAI 사용 한도를 다 쓰면 Gemini로 넘어가며, 이때는 웹 검색 없이 보도자료만 분석합니다.
- 서버는 결과를 오래 기억하지 않으므로 화면이 분석 결과를 함께 보내 이어서 씁니다. 분석 이력과 승인본은 서버에 남지 않습니다.
- 서버에는 크롬이 없어 뉴스레터는 이미지 대신 HTML 파일로 내려받습니다.
