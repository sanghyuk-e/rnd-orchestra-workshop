# RnD Orchestra 실습판

AI 가 연구를 단계별로 진행하는 모습을 직접 돌려 보는 실습용 앱입니다. 내 컴퓨터에서 작은 화면 하나로 켜고, 실제 사람의 자료가 아닌 연습용 자료만 사용합니다.

> 지금 판은 **설치 · 켜기 · AI 로그인 확인**까지입니다. 질문을 넣고 연구를 진행하는 단계는 다음 업데이트에서 열립니다.

## 준비물

- 맥(macOS 11 이상) 또는 Windows 10 · 11 컴퓨터
- 인터넷 연결 — 설치할 때 300~500 MB 를 받습니다. 수업 전에 미리 설치해 주십시오.
- AI 계정 하나
  - **ChatGPT 계정** (무료 계정도 됩니다), 또는
  - **Claude 계정** (Pro 이상 요금제)

본인의 계정으로, 본인의 컴퓨터에서 사용해 주십시오.

## 설치

설치하는 동안 사용할 AI 를 한 번 묻습니다. 번호를 입력하고 Enter 를 누르면 됩니다.

### 맥

「터미널」 앱을 열고 아래 한 줄을 붙여 넣은 뒤 Enter 를 누릅니다.

```
curl -fsSL https://raw.githubusercontent.com/sanghyuk-e/rnd-orchestra-workshop/main/install.sh | bash
```

### Windows

시작 메뉴에서 「PowerShell」 을 열고 아래 한 줄을 붙여 넣은 뒤 Enter 를 누릅니다.

```
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/sanghyuk-e/rnd-orchestra-workshop/main/install.ps1 | iex"
```

설치가 끝나면 앱이 켜지고 브라우저에 화면이 나타납니다.

## 켜기

- 맥: Finder 에서 홈 폴더 안의 「응용 프로그램」 을 열고 **rnd-orchestra-workshop** 을 엽니다. Spotlight(⌘ + 스페이스)에서 이름으로 찾아도 됩니다.
- Windows: 바탕 화면이나 시작 메뉴의 **rnd-orchestra-workshop** 을 엽니다.

브라우저에 화면이 열립니다. 이미 켜져 있을 때 다시 열면 같은 화면이 한 번 더 열립니다.

## AI 로그인

화면의 「준비」 에서 사용할 AI 의 **로그인** 을 누릅니다. 브라우저에 그 회사의 로그인 화면이 열리고, 로그인을 마치면 「준비되었습니다」 로 바뀝니다.

- 브라우저가 열리지 않으면 화면에 나타나는 「이 주소」 를 눌러 주십시오.
- Claude 로그인 중에 브라우저가 코드를 보여 주면, 그 코드를 화면의 입력 칸에 붙여 넣고 「보내기」 를 누릅니다.
- 로그인은 각 회사의 화면에서 하며, 이 앱은 비밀번호나 로그인 정보를 읽거나 저장하지 않습니다.

## 끄기

화면 오른쪽 위의 **끄기** 를 누릅니다. 브라우저 창만 닫아도 30분 뒤에 스스로 꺼집니다.

## 업데이트

설치할 때 쓴 한 줄을 다시 실행하면 새 판으로 바뀝니다. 직접 만든 연구(`studies` 폴더)는 그대로 남습니다.

## 지우기

1. 화면에서 **끄기** 를 누릅니다.
2. 앱 폴더를 지웁니다. 직접 만든 연구도 이 폴더 안에 있으므로, 남기고 싶은 것은 먼저 다른 곳으로 옮겨 주십시오.
   - 맥: 홈 폴더의 `rnd-orchestra-workshop` 폴더
   - Windows: 사용자 폴더(`C:\Users\이름`)의 `rnd-orchestra-workshop` 폴더
3. 아이콘을 지웁니다.
   - 맥: 홈 폴더 「응용 프로그램」 안의 `rnd-orchestra-workshop`
   - Windows: 바탕 화면과 시작 메뉴의 `rnd-orchestra-workshop` 바로 가기

<details>
<summary>자세히 — 이 앱이 폴더 밖에 남기는 것</summary>

앱 · 파이썬 · 분석 부품 · 이 앱이 받은 Codex 는 모두 앱 폴더 안에 있어서 위의 두 가지를 지우면 함께 없어집니다. 설치는 관리자 권한을 쓰지 않고, 셸 설정 파일이나 PATH 를 고치지 않습니다.

다음은 AI 프로그램이 스스로 두는 것이라 앱 폴더 밖에 있습니다. 그 프로그램을 다른 곳에서도 쓴다면 지우지 마십시오.

- **Claude Code** 를 이 설치로 새로 받았다면: 그 회사의 공식 설치 프로그램이 `~/.local/bin/claude` 와 `~/.local/share/claude` 에 설치합니다(Windows 는 `%USERPROFILE%\.local\`).
- **로그인 정보**: Codex 는 `~/.codex`, Claude Code 는 `~/.claude` 와 운영체제의 보안 저장소에 둡니다. 로그아웃하려면 그 프로그램에서 `codex logout` · `claude auth logout` 을 실행합니다.

터미널에서 한 번에 지우려면(맥):

```
rm -rf ~/rnd-orchestra-workshop ~/Applications/rnd-orchestra-workshop.app
```

</details>

## 문제가 생기면

- **설치가 중간에 멈췄습니다.** 같은 한 줄을 다시 실행하면 이어서 설치합니다.
- **아이콘을 눌러도 화면이 열리지 않습니다.** 10초쯤 기다린 뒤 한 번 더 열어 주십시오. 그래도 안 되면 앱 폴더의 `logs` 폴더 안 파일을 진행자에게 보여 주십시오.
- **「설치가 필요합니다」 라고 나옵니다.** 설치 한 줄을 다시 실행하고 AI 를 고르면 설치됩니다. 이미 설치해 두었다면 「자세히」 에서 프로그램의 위치를 직접 지정할 수 있습니다.
- **Windows 에서 보안 경고가 나옵니다.** 회사나 학교가 관리하는 컴퓨터는 프로그램 실행을 막아 둔 경우가 있습니다. 진행자에게 알려 주십시오.

## 실습 자료

실습에서 분석하는 자료는 `data/` 폴더에 있습니다. 컴퓨터가 만든 연습용 자료(5,000명)이며 실제 사람의 자료가 아닙니다. 예시 주제와 설명은 [data/README.md](data/README.md) 에 있습니다.

## 라이선스

- 프로그램 코드: MIT 라이선스 — [LICENSE](LICENSE)
- `data/` 폴더의 합성 자료: CC BY 4.0 — [data/LICENSE](data/LICENSE)

개발 안내는 [docs/DEV.md](docs/DEV.md) 에 있습니다.
