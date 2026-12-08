#!/usr/bin/env bash
# 데스크탑으로 옮길 압축본을 만든다. .env(토큰·키)와 개발용 폴더는 넣지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
name="commute-mate-$(date +%Y%m%d-%H%M).zip"
zip -qr "dist/$name" \
  Dockerfile docker-compose.yml .dockerignore .env.example README.md pyproject.toml uv.lock src \
  -x '*/__pycache__/*' '*.pyc'
echo "dist/$name"
unzip -l "dist/$name" | grep -E '\.env$' && { echo "오류: .env가 들어갔어요"; exit 1; } || true
