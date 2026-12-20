import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lambdas"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))  # algos/

from support import clean_profile_cache  # noqa: E402,F401  (autouse fixture, see support.py)
