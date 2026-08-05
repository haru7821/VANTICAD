#!/usr/bin/env bash
# Codespaces 창을 열 때마다 돈다. 서버를 켜고, 브라우저 탭이 자동으로 뜬다.
#
# --share(0.0.0.0)로 켜는 이유: Codespaces의 포트 전달은 컨테이너 밖에서 붙는다.
# 127.0.0.1에만 묶으면 전달된 주소로 접속이 안 되는 경우가 있다.
# 이 컨테이너는 사용자 한 명의 일회용 샌드박스이고 포트는 기본 비공개다.
set -euo pipefail
cd "$(dirname "$0")/.."
exec bash scripts/run.sh --share
