"""Ponto de entrada do painel (rodado pelo pythonw do .venv, sem console).

O caminho deste arquivo fica na linha de comando do processo, o que permite achar o painel com
Get-CimInstance Win32_Process filtrando por 'evi-painel'.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from painel.app import main  # noqa: E402

raise SystemExit(main())
