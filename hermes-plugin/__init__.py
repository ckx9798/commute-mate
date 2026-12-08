"""Hermes 플러그인 진입점. ~/.hermes/plugins/commute-mate 가 이 폴더를 가리키는 링크다.

엔진 코드는 이 레포의 src/에 있고, Hermes 환경에 없는 의존성(holidays)은 .hermes-vendor/에 설치한다
(scripts/install-hermes-plugin.sh). Hermes 패키지를 가리지 않도록 vendor는 sys.path 맨 뒤에 붙인다.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SRC, _VENDOR = str(_ROOT / "src"), str(_ROOT / ".hermes-vendor")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
if Path(_VENDOR).is_dir() and _VENDOR not in sys.path:
    sys.path.append(_VENDOR)

from commute_mate.hermes import register  # noqa: E402,F401
