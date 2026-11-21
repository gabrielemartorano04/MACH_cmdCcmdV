"""City entry point for booking_centre."""

from pathlib import Path

_CARE_ROLE = 'booking_centre'
_CARE_MODULES = ('common', 'nlp', 'slots', 'ai', 'booking')
_CARE_ROOT = Path(__file__).resolve().parents[2] / "care"
if not _CARE_ROOT.is_dir():
    _CARE_ROOT = Path(__file__).with_name("runtime")
_runtime = _CARE_ROOT / "runtime.py"
exec(compile(_runtime.read_text(encoding="utf-8"), str(_runtime), "exec"), globals())
