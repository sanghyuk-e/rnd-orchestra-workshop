#!/usr/bin/env bash
# RnD Orchestra workshop edition -- installer for macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/sanghyuk-e/rnd-orchestra-workshop/main/install.sh | bash
#
# Everything goes into one folder, ~/rnd-orchestra-workshop, plus the icon in
# ~/Applications and on the desktop. It needs no administrator, no Node, no Python and no git, and
# it does not edit a shell profile or the PATH. Running it again updates the
# app and leaves the studies/ folder alone.
#
# Settings, all optional (environment variables):
#   WORKSHOP_AI=codex|claude|both|none   which AI program to install, without asking
#   WORKSHOP_DRY_RUN=1  (or --dry-run)   say what would happen and change nothing
#   WORKSHOP_NO_LAUNCH=1                 do not open the app when done
#   WORKSHOP_HOME=<folder>               install somewhere else
#   WORKSHOP_REF=<branch or commit>      install that version of this repository
#   WORKSHOP_SOURCE_DIR=<checkout>       install from a folder instead of downloading

set -euo pipefail

# The whole script is one function, called on the last line: a download that
# was cut off half way then runs nothing instead of half an install.
main() {
  local APP_ID="rnd-orchestra-workshop"
  local REPO="sanghyuk-e/rnd-orchestra-workshop"
  local UV_VERSION="0.13.13"
  local APP_HOME="${WORKSHOP_HOME:-$HOME/$APP_ID}"
  local REF="${WORKSHOP_REF:-main}"
  local DRY="${WORKSHOP_DRY_RUN:-}"
  local arg
  for arg in "$@"; do
    case "$arg" in
      --dry-run) DRY=1 ;;
      *) echo "알 수 없는 옵션입니다: $arg" >&2; return 2 ;;
    esac
  done

  # Only the system's own tools, by full path: the PATH of whoever runs this
  # is not something an installer should depend on.
  local CURL=/usr/bin/curl TAR=/usr/bin/tar
  local T0=$SECONDS STEP_T0=$SECONDS

  say() { printf '%s\n' "$*"; }
  step() { STEP_T0=$SECONDS; say ""; say "[$1/5] $2"; }
  timed() { say "[time] $1 $((SECONDS - STEP_T0))s"; }
  would() { say "  (미리 보기) $*"; }
  # uv's own installer ends with "WARN: The following commands are shadowed by
  # other commands in your PATH: uv uvx" when the student already has another
  # uv on their PATH. The app only ever calls its own uv by full path, so that
  # one line says nothing about this install -- and it frightens a student.
  # It alone is dropped; every other line the installer writes to stderr (any
  # other warning, an error) goes through as it was.
  drop_shadow_note() { /usr/bin/grep -v -F 'are shadowed by other commands in your PATH' >&2 || true; }

  if [ "$(/usr/bin/uname -s)" != "Darwin" ]; then
    say "이 설치 명령은 macOS 용입니다. Windows 에서는 안내서의 PowerShell 명령을 사용해 주십시오." >&2
    return 1
  fi

  say "RnD Orchestra 실습판을 설치합니다."
  say "  설치 위치: $APP_HOME"
  if [ -n "$DRY" ]; then say "  미리 보기입니다. 아무것도 바꾸지 않습니다."; fi

  # uv reads these. Everything it downloads stays inside the app folder, so
  # removing the app is removing that folder.
  export UV_PYTHON_INSTALL_DIR="$APP_HOME/python"
  export UV_CACHE_DIR="$APP_HOME/cache"
  export UV_PROJECT_ENVIRONMENT="$APP_HOME/.venv"
  export UV_PYTHON_PREFERENCE="only-managed"
  export UV_NO_PROGRESS=1
  local UV="$APP_HOME/bin/uv"
  local PY="$APP_HOME/.venv/bin/python"

  # ---- 1. stop a running copy ----------------------------------------------
  step 1 "켜져 있는 앱이 있으면 끕니다."
  if [ -x "$PY" ]; then
    if [ -n "$DRY" ]; then would "$PY -m workshop --stop"
    else WORKSHOP_HOME="$APP_HOME" "$PY" -m workshop --stop >/dev/null 2>&1 || true; fi
  fi
  timed stop

  # ---- 2. uv -----------------------------------------------------------------
  step 2 "파이썬을 받아 올 도구(uv $UV_VERSION)를 준비합니다."
  if [ -x "$UV" ] && "$UV" --version 2>/dev/null | /usr/bin/grep -q " $UV_VERSION "; then
    say "  이미 있습니다."
  elif [ -n "$DRY" ]; then
    would "uv $UV_VERSION 을 $APP_HOME/bin 에 받습니다 (셸 설정과 PATH 는 건드리지 않습니다)"
  else
    /bin/mkdir -p "$APP_HOME/bin"
    # UV_UNMANAGED_INSTALL: into this folder, no profile edit, no PATH edit,
    # no self-updater.
    local uv_errs="$APP_HOME/bin/.uv-install.err"
    if ! "$CURL" -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" \
        | /usr/bin/env UV_UNMANAGED_INSTALL="$APP_HOME/bin" /bin/sh >/dev/null 2>"$uv_errs"; then
      drop_shadow_note <"$uv_errs"; /bin/rm -f "$uv_errs"
      say "uv 를 받지 못했습니다. 인터넷 연결을 확인한 뒤 다시 실행해 주십시오." >&2; return 1
    fi
    drop_shadow_note <"$uv_errs"; /bin/rm -f "$uv_errs"
    [ -x "$UV" ] || { say "uv 를 받지 못했습니다. 인터넷 연결을 확인한 뒤 다시 실행해 주십시오." >&2; return 1; }
  fi
  timed uv

  # ---- 3. this repository ------------------------------------------------------
  step 3 "앱 파일을 받습니다."
  if [ -n "$DRY" ]; then
    if [ -n "${WORKSHOP_SOURCE_DIR:-}" ]; then would "$WORKSHOP_SOURCE_DIR 의 파일을 $APP_HOME/app 으로 복사합니다"
    else would "https://github.com/$REPO/archive/$REF.tar.gz 를 받아 $APP_HOME/app 에 풉니다"; fi
    would "$APP_HOME/studies 는 그대로 둡니다"
  else
    /bin/mkdir -p "$APP_HOME" "$APP_HOME/studies" "$APP_HOME/logs"
    local NEW="$APP_HOME/.app.new"
    /bin/rm -rf "$NEW"; /bin/mkdir -p "$NEW"
    if [ -n "${WORKSHOP_SOURCE_DIR:-}" ]; then
      # A checkout on this machine (a test): the same files a download would
      # have, without the folders a checkout grows.
      (cd "$WORKSHOP_SOURCE_DIR" && "$TAR" -cf - \
          --exclude .git --exclude .venv --exclude .dev-home --exclude __pycache__ \
          --exclude .pytest_cache --exclude test-results .) | "$TAR" -xf - -C "$NEW"
    else
      "$CURL" -fsSL "https://github.com/$REPO/archive/$REF.tar.gz" | "$TAR" -xzf - -C "$NEW" --strip-components=1
    fi
    [ -f "$NEW/pyproject.toml" ] || { say "앱 파일을 받지 못했습니다. 인터넷 연결을 확인한 뒤 다시 실행해 주십시오." >&2; return 1; }
    /bin/rm -rf "$APP_HOME/.app.old"
    if [ -d "$APP_HOME/app" ]; then /bin/mv "$APP_HOME/app" "$APP_HOME/.app.old"; fi
    /bin/mv "$NEW" "$APP_HOME/app"
    /bin/rm -rf "$APP_HOME/.app.old"
  fi
  timed archive

  # ---- 4. python and the libraries ---------------------------------------------
  step 4 "파이썬과 분석 부품을 받습니다. 몇 분 걸릴 수 있습니다."
  if [ -n "$DRY" ]; then
    would "$UV sync --project $APP_HOME/app --frozen --no-dev  (파이썬 3.12 와 부품을 $APP_HOME 안에 받습니다)"
  else
    "$UV" sync --project "$APP_HOME/app" --frozen --no-dev
    [ -x "$PY" ] || { say "파이썬 환경을 만들지 못했습니다." >&2; return 1; }
  fi
  timed sync

  # ---- 5. the AI program, the icon ---------------------------------------------
  step 5 "AI 프로그램과 아이콘을 준비합니다."
  if [ -n "$DRY" ]; then
    would "$PY -m workshop.installer  (AI 프로그램 고르기 · 설치 · ~/Applications 와 바탕화면에 아이콘 만들기)"
  else
    # This script arrived on standard input (`curl | bash`), so a question has
    # to be asked of the terminal itself.
    if [ -z "${WORKSHOP_AI:-}" ] && (exec </dev/tty) 2>/dev/null; then
      WORKSHOP_HOME="$APP_HOME" PYTHONUTF8=1 "$PY" -m workshop.installer </dev/tty
    else
      WORKSHOP_HOME="$APP_HOME" PYTHONUTF8=1 "$PY" -m workshop.installer </dev/null
    fi
  fi
  timed setup

  say ""
  say "[time] total $((SECONDS - T0))s"
  if [ -z "$DRY" ] && [ -z "${WORKSHOP_NO_LAUNCH:-}" ]; then
    say "앱을 엽니다. 브라우저에 화면이 나타납니다."
    /usr/bin/open "$HOME/Applications/$APP_ID.app" || true
  fi
}

main "$@"
