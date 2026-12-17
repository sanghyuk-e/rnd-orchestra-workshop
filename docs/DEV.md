# 개발 안내

학생용 안내는 [README](../README.md) 입니다. 이 파일은 이 저장소를 고치는 사람을 위한 것입니다.

상태 · 검증 기록 · 정한 것은 이 저장소가 아니라 연구용 판(rnd-orchestra)의 `docs/handoff/` 에 모읍니다.

## 무엇인가

연구용 판(rnd-orchestra)과 **따로** 만든 실습용 앱입니다. 두 저장소는 서로 import 하지 않습니다. 가져온 조각은 복사해서 여기서 따로 고치고, 복사한 파일 머리에 원본 경로와 커밋을 적습니다(`src/workshop/procs.py`, `src/workshop/cli_find.py`, `src/workshop/agents/`).

- 웹 서버는 표준 라이브러리, `127.0.0.1` 에만 엽니다. Node 와 빌드 단계가 없습니다.
- 화면은 `src/workshop/static/` 의 정적 파일 셋입니다.
- AI 는 학생이 설치 · 로그인한 `codex` · `claude` 를 **전체 경로로** 부릅니다. PATH 에 기대지 않고, 자식 프로세스의 환경은 허용 목록으로 만듭니다(API 키는 넘어가지 않습니다).

## 구조

```
install.sh  install.ps1      uv 받기 → 이 저장소 받기 → uv sync → python -m workshop.installer
src/workshop/
  __main__.py                켜기. 이미 켜져 있으면 브라우저만 엽니다
  web.py                     서버(Host 확인 · POST 토큰) · 상태 · 끄기 · 연구 길(/api/study*) · AI 설정(/api/ai-settings)
  idle.py                    30분 규칙(시간을 인자로 받음)
  cli_find.py                codex · claude 찾기, 로그인 상태 읽기, 자식 환경
  login.py                   「로그인」 단추: CLI 의 로그인을 띄우고 주소 · 코드 칸을 중계
  installer.py               AI 고르기 · Codex 꾸러미 받기 · Claude 공식 설치 · 아이콘 · 설치 기록
  agents/                    AI 부르기: base(한 가지 길 · 기록 · 상한) · codex · claude · fake · leak(꼬리 되살리기) · schemas(네 단계의 답)
  procs.py  paths.py          procs: 프로세스 나무째 끝내기(run_tree), 스크립트에 넘기는 환경 목록
  runner.py                  분석 스크립트 실행: 저장(문법 검사) → 감사 훅 + 맥 시트벨트 → 120초 → 실패 3번이면 멈춤
  script_guard.py            감사 훅(연구용 판에서 통째로 복사, 표준 라이브러리만)
  dataguard.py               쓰기 · 읽기 규칙 하나와 맥 시트벨트 프로필
  study_api.py               분석 스크립트가 부르는 함수: load · save_metric · save_figure
  summary.py                 구조 요약: 열 이름 · 종류 · 행 수 · 빈 칸 비율(값 없음)
  results_gate.py            결과 문: 실행 뒤 AI 에게 돌려주는 것(이름 붙은 숫자 · 그림 이름 · 가린 오류 두 줄)
  check_numbers.py           숫자 대조: 정리 글의 숫자 ↔ results/metrics.json
  script_check.py            저장 전 compile() 로 문법만
  flow.py                    연구 흐름: 설계 → 코드(실행 · 고치기) → 결과 검토 → 관문(그대로 정리 / 방법을 바꿔 다시) → 정리.
                             상한 넷(AI 호출 8회 · 실패 3번 · 스크립트 120초 · 연구 20분), study.json, Desk(한 번에 한 연구, 스레드 하나)
  prompts/                   단계 프롬프트 넷(design · code · review · summary .md, 영어) 과 과제 글 만들기
  rehearsal.py               명령줄 입구: flow 를 한 바퀴 돌리고 관문은 choices 로 답함(시험 · CI 가 씀)
  static/                    index.html  app.js  style.css  icon.png — 한 장 화면: 준비 · AI 설정 · 연구(질문 · 예시 다섯 · 단계 카드 넷 · 관문) · 끄기
  assets/                    icon.icns  icon.ico
tests/                       fake_cli.py 가 codex · claude 를 대신합니다(AI 를 부르지 않음)
data/                        cohort.csv(합성 5,000명 · 73열) · codebook.md · README.md(예시 주제) · LICENSE(CC BY 4.0)
tools/make_cohort.py         합성 자료 만들기(시드 하나 고정)
tools/make_icon.py           아이콘 다시 그리기
```

설치된 모습(`~/rnd-orchestra-workshop/`): `bin/uv` · `python/` · `cache/` · `app/`(이 저장소) · `.venv/` · `tools/codex/<판>/` · `studies/` · `state/` · `logs/` · `.workshop-home`(설치 기록).

## 명령

```
uv sync                                   # 개발 환경
uv run pytest -q                          # 단위 + 화면(브라우저가 없으면 화면 시험은 건너뜀)
uv run playwright install chromium        # 화면 시험용 브라우저, 한 번
uv run python -m workshop                 # 체크아웃에서 켜기 → <체크아웃>/.dev-home 을 씁니다
uv run python -m workshop --stop
uv run python -m workshop --fake [code_broken]  # 화면을 가짜 AI 로 돌려 보기(WORKSHOP_FAKE_AI 와 같음)
bash install.sh --dry-run                 # 설치가 할 일을 말만 합니다
uv run pytest -m install -s               # 임시 HOME 에 실제로 설치(약 300 MB 받음)
uv run python -m workshop.agents          # 가짜 AI 로 한 연구: 설계 → 코드 → 보호 장치 안에서 실행 → 검토 → 정리
                                          # (--scenario code_error|code_broken|syntax|wrong_number|bad_json|leak|leak_broken|limit|cap|revise)
                                          # (--revise 는 관문에서 한 번 「방법을 바꿔 다시」)
uv run pytest tests/test_guard.py tests/test_no_rows.py -q   # 보호 시험 · 누출 시험(두 OS CI 에서도 돕니다)
uv run python tools/make_cohort.py        # data/cohort.csv 다시 만들기(--check 는 비교만)
uv run python tests/cohort_checks.py      # 예시 주제 다섯의 숫자(--seeds 5 는 다른 시드에서)
```

## AI 부르기

`agents.base.call` 하나로 부릅니다: 상한(연구 하나에 8회, 다시 부르기 포함) → 한 번 실행(5분) → 기록(`<연구>/logs/ai_calls.jsonl` 과 `logs/ai/`) → 스키마 검사와 꼬리 되살리기 → 형식이 틀린 답만 한 번 더. 사용 한도 · 로그인 · 시간 초과 · 실행 실패는 다시 부르지 않고 바로 알립니다(기다리지 않음).

- codex: `codex exec --json --skip-git-repo-check --ephemeral --ignore-user-config --sandbox read-only --cd <연구> --output-schema <파일> -o <파일> -`. 모델은 `state/ai_settings.json` 에 적었을 때만 `--model` 로 넘깁니다(무료 계정이 쓸 수 있는 모델이 공개되어 있지 않음). 사건 흐름에 명령 실행 · 파일 변경이 있으면 그 답을 버립니다.
- claude: `claude -p --output-format json --json-schema <스키마> --tools "" --strict-mcp-config --disallowedTools "mcp__*" --permission-mode dontAsk --no-session-persistence --setting-sources= --system-prompt <한 줄>`. `--bare` 는 쓰지 않습니다(구독 로그인을 못 읽음). 프로그램의 도움말에 `--no-bare` 가 생기면 그것을 넘깁니다.
- 로그인 확인: `codex login status` 는 저장된 파일만 읽어 만료된 로그인도 「Logged in using ChatGPT」 로 답합니다(codex-rs rust-v0.174.0 `cli/src/login.rs`). 그래서 「준비」 는 그 답이 ChatGPT 일 때 `codex app-server` 에 `account/read {refreshToken: true}` 를 한 번 더 묻습니다(`cli_find.codex_account` — 모델 호출 없음, 받은 답에서는 계정 종류만 읽음). 묻는 것은 로그인을 새로 받는 일이라 30분에 한 번(`web.ACCOUNT_TTL_S`), 로그인 뒤 · 「다시 확인」 뒤에만, 연구가 도는 동안에는 묻지 않습니다. 실제 호출이 로그인 오류로 끝나면 그 프로그램은 화면에서 로그인이 끝날 때까지 준비되지 않은 것으로 봅니다(`App.note_login_problem`). Claude Code 의 `auth status` 가 토큰을 서버에 확인하는지는 확인하지 못해, Claude 쪽은 실제 호출의 기록만 씁니다.
- 로그인 오류로 끝난 호출(`outcome: LoginError`)은 기록되지만 연구의 AI 호출 8회에 세지 않습니다(`base.UNCOUNTED`). 기록 번호는 센 것과 무관하게 이어집니다(`calls_made`).
- 다시 로그인할 때 `codex logout` 을 먼저 돌리지 않습니다: `codex login` 이 시작하면서 남은 로그인을 스스로 지웁니다(`clear_existing_auth_before_login`, rust-v0.174.0).
- 프롬프트는 늘 stdin 으로 넘깁니다. 명령줄에는 고정된 한 줄과 스키마만 갑니다 — 스키마 설명에 `< > | & ^ % "` 를 쓰지 않습니다(`schemas.FORBIDDEN_CHARS`, 시험이 지킴).
- 연구용 판에서 복사한 곳은 각 파일 머리에 원본 경로와 커밋을 적었습니다.

## 지킬 것

- 시험은 진짜 `codex` · `claude` 를 띄우지 않습니다. `tests/fake_cli.py` 와 `agents.fake` 를 씁니다.
- `data/cohort.csv` 는 `tools/make_cohort.py` 가 만든 그대로여야 합니다(`tests/test_cohort.py`). 생성기를 고치면 파일을 다시 만들고 다섯 예시의 범위 시험이 그대로 통과하는지 봅니다.
- 시험은 `WORKSHOP_HOME` 을 임시 폴더로 둡니다(`tests/conftest.py`). 사용자 홈에 설치하는 시험은 없습니다 — 진짜 설치는 CI 러너에서 합니다(`.github/workflows/ci.yml` 의 `install`).
- `install.ps1` 은 ASCII 만 씁니다(PowerShell 5.1 이 BOM 없는 파일을 ANSI 로 읽습니다). 학생에게 보이는 한국어는 `workshop.installer` 가 찍습니다.
- 설치는 셸 설정 파일과 사용자 PATH 를 고치지 않습니다. Codex 의 공식 설치 스크립트는 둘 다 고치므로 쓰지 않고, 공식 릴리스 꾸러미를 확인값과 함께 받아 앱 폴더에 풉니다. Claude Code 는 공식 설치 스크립트를 씁니다.
- 의존성을 더할 때는 `tests/test_dependencies.py` 의 목록을 함께 고칩니다. C 코드로 파일을 직접 여는 부품(lxml · cffi · pyarrow 등)은 넣지 않습니다.
- `uv.lock` 은 학생이 받는 uv 와 같은 판으로 만듭니다: `uvx uv@0.13.13 lock`.
- `script_guard.py` 는 연구용 판의 것을 통째로 복사해 둡니다(머리말만 다름). 연구용 판에서 훅을 고치면 다시 복사하고 `tests/test_guard.py` 를 돌립니다. 부품을 더하면 그 부품이 C 코드로 파일을 여는지 확인하고, 그런 길이 있으면 `tests/test_guard.py` 의 `C_ROUTES` 에 더합니다.
- 시트벨트는 파일을 **링크를 따라간 뒤의 실제 경로**로 봅니다. 그래서 되돌려 허용하는 읽기 자리는 실제 폴더이고, 인터프리터까지 가는 길의 링크(설치판의 `.venv/bin/python` 과 uv 의 `python/cpython-3.12-…` 별칭)는 그 링크 자체의 메타데이터만 따로 허용합니다(`dataguard.interpreter_links`). 이것이 없으면 집 폴더 안에 설치된 앱에서 스크립트가 한 줄도 돌지 않습니다(`execvp() … Operation not permitted`, `tests/test_installed_layout.py`). 개발 저장소의 python 이 집 폴더 밖(Homebrew)에 있으면 이 길을 밟지 않으므로, 보호 규칙을 고칠 때는 그 시험과 CI 의 「설치한 앱에서 한 바퀴」 를 함께 봅니다.
- 설치는 끝에 분석 부품을 한 번 불러 둡니다(`installer.warm_libraries`). 새로 받은 부품의 첫 불러오기가 맥에서 27.5초였고, 그것을 학생의 첫 스크립트가 120초 안에서 치르지 않게 합니다.
- 분석 스크립트는 AI 에게 stdout 을 보내지 않습니다. AI 에게 가는 것은 `results_gate` 가 만드는 것뿐이고, 그것을 넓히는 변경은 `tests/test_no_rows.py` 에 경우를 더합니다.
- 분석 스크립트를 codex 샌드박스로 돌리지 않습니다. 두 AI · 두 OS 에서 같은 것은 감사 훅 하나입니다.
- 단계 프롬프트(`src/workshop/prompts/*.md`)에는 꺾쇠로 감싼 자리표를 쓰지 않습니다. 보기는 진짜 값으로 듭니다(`tests/test_prompts.py`). 학생이 읽는 칸은 한국어로 쓰라고 각 프롬프트가 말합니다.
- 연구 흐름의 순서 · 관문 · 상한은 `flow.py` 한 곳에 있습니다. 화면도 명령줄도 그것을 부릅니다.

## 화면과 서버의 연구 길

- `POST /api/study/start {question}` → `flow.Desk.start` 가 스레드 하나에서 연구를 돌리고 바로 답합니다. 화면은 `GET /api/study?id=` 를 돌 때마다 1초, 아니면 3초마다 되묻습니다.
- `POST /api/study/decide {id, choice}` — 관문의 「그대로 정리」(`write_up`) · 「방법을 바꿔 다시」(`revise`). 「방법을 바꿔 다시」는 남은 AI 호출이 `flow.REVISE_CALLS`(설계 · 코드 · 검토 · 정리, 4회) 이상일 때만 화면에 나오고 서버도 그때만 받습니다(`GET /api/study` 의 `revise`). 정리 아닌 단계는 마지막 1회를 정리 몫으로 남기며(`SUMMARY_RESERVE`), 새 바퀴가 검토 전에 호출을 다 쓰면 앞 바퀴로 돌아가 그것을 정리합니다(`flow.FALL_BACK`, 앞 바퀴 결과 파일은 `rounds/round_<n>/results` 에 둡니다).
- `GET /api/study/call?id=&n=` — 「AI 에게 보낸 것 보기」. 화면이 이름 붙일 수 있는 것은 연구 id(그 연구 폴더에 `study.json` 이 있어야 함) · 호출 번호 · 그림 파일 이름(`이름.png`, PNG 머리)뿐이고, 경로를 이어 붙이지 않습니다.
- `POST /api/study/open {id}` — 연구 폴더 열기(Finder · 탐색기).
- 「끄기」 는 진행 중인 연구를 멈추고, 돌고 있는 스크립트를 `procs.end_children` 로 끝냅니다(스크립트의 시계는 기다리는 스레드의 것이라 앱이 꺼지면 함께 사라지므로).
- 가짜 AI(`--fake`, `WORKSHOP_FAKE_AI`)일 때는 화면 맨 위에 「가짜 AI 로 진행합니다」 가 늘 보입니다.
