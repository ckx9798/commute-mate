#!/bin/sh
# 출근 메이트를 Hermes 플러그인으로 설치한다. 여러 번 실행해도 된다.
#  1) Hermes 환경에 없는 의존성(holidays)을 레포의 .hermes-vendor/에 Hermes와 같은 Python으로 설치
#  2) ~/.hermes/plugins/commute-mate 를 이 레포의 hermes-plugin/ 으로 링크
#  3) 플러그인 켜기
# 게이트웨이 재시작은 하지 않는다(출근 시간 07:30~09:30에는 하지 말 것).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
HERMES_HOME=${HERMES_HOME:-$HOME/.hermes}
UV=$(ls -d "$HERMES_HOME"/tools/uv-*/uv 2>/dev/null | tail -1)
PY=$(ls -d "$HERMES_HOME"/tools/python-3*/bin/python3 2>/dev/null | tail -1)
[ -x "$UV" ] || { echo "Hermes의 uv를 찾지 못했어요"; exit 1; }
[ -x "$PY" ] || { echo "Hermes의 python을 찾지 못했어요"; exit 1; }

"$UV" pip install -q --python "$PY" --target "$ROOT/.hermes-vendor" --no-deps "holidays>=0.58"
mkdir -p "$HERMES_HOME/plugins"
ln -sfn "$ROOT/hermes-plugin" "$HERMES_HOME/plugins/commute-mate"
hermes plugins enable commute-mate
echo "설치 완료. 게이트웨이를 재시작하면 켜집니다."
