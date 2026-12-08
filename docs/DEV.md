# 개발 안내

학생용 안내는 [README](../README.md) 입니다. 이 파일은 이 저장소를 고치는 사람을 위한 것입니다.

상태 · 검증 기록 · 정한 것은 이 저장소가 아니라 연구용 판(rnd-orchestra)의 `docs/handoff/` 에 모읍니다.

## 무엇인가

연구용 판(rnd-orchestra)과 **따로** 만든 실습용 앱입니다. 두 저장소는 서로 import 하지 않습니다. 가져온 조각은 복사해서 여기서 따로 고치고, 복사한 파일 머리에 원본 경로와 커밋을 적습니다(`src/workshop/procs.py`, `src/workshop/cli_find.py`).

- 웹 서버는 표준 라이브러리, `127.0.0.1` 에만 엽니다. Node 와 빌드 단계가 없습니다.
- 화면은 `src/workshop/static/` 의 정적 파일 셋입니다.
- AI 는 학생이 설치 · 로그인한 `codex` · `claude` 를 **전체 경로로** 부릅니다. PATH 에 기대지 않고, 자식 프로세스의 환경은 허용 목록으로 만듭니다(API 키는 넘어가지 않습니다).

## 구조

```
install.sh  install.ps1      uv 받기 → 이 저장소 받기 → uv sync → python -m workshop.installer
src/workshop/
  __main__.py                켜기. 이미 켜져 있으면 브라우저만 엽니다
  web.py                     서버(Host 확인 · POST 토큰) · 상태 · 끄기
  idle.py                    30분 규칙(시간을 인자로 받음)
  cli_find.py                codex · claude 찾기, 로그인 상태 읽기, 자식 환경
  login.py                   「로그인」 단추: CLI 의 로그인을 띄우고 주소 · 코드 칸을 중계
  installer.py               AI 고르기 · Codex 꾸러미 받기 · Claude 공식 설치 · 아이콘 · 설치 기록
  procs.py  paths.py
  static/                    index.html  app.js  style.css  icon.png
  assets/                    icon.icns  icon.ico
tests/                       fake_cli.py 가 codex · claude 를 대신합니다(AI 를 부르지 않음)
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
bash install.sh --dry-run                 # 설치가 할 일을 말만 합니다
uv run pytest -m install -s               # 임시 HOME 에 실제로 설치(약 300 MB 받음)
```

## 지킬 것

- 시험은 진짜 `codex` · `claude` 를 띄우지 않습니다. `tests/fake_cli.py` 를 씁니다.
- 시험은 `WORKSHOP_HOME` 을 임시 폴더로 둡니다(`tests/conftest.py`). 사용자 홈에 설치하는 시험은 없습니다 — 진짜 설치는 CI 러너에서 합니다(`.github/workflows/ci.yml` 의 `install`).
- `install.ps1` 은 ASCII 만 씁니다(PowerShell 5.1 이 BOM 없는 파일을 ANSI 로 읽습니다). 학생에게 보이는 한국어는 `workshop.installer` 가 찍습니다.
- 설치는 셸 설정 파일과 사용자 PATH 를 고치지 않습니다. Codex 의 공식 설치 스크립트는 둘 다 고치므로 쓰지 않고, 공식 릴리스 꾸러미를 확인값과 함께 받아 앱 폴더에 풉니다. Claude Code 는 공식 설치 스크립트를 씁니다.
- 의존성을 더할 때는 `tests/test_dependencies.py` 의 목록을 함께 고칩니다. C 코드로 파일을 직접 여는 부품(lxml · cffi · pyarrow 등)은 넣지 않습니다.
- `uv.lock` 은 학생이 받는 uv 와 같은 판으로 만듭니다: `uvx uv@0.13.13 lock`.
