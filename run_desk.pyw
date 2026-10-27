# Windowless launcher (used by "Indítás Windows-szal" and for double-click start).
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from desk.__main__ import main

main()
