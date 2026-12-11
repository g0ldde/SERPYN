"""Каждый модуль должен импортироваться первым, сам по себе: круговой импорт виден только при «неудобном» порядке."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = sorted(p.stem for p in (ROOT / "serpin_tg").glob("*.py") if p.stem != "__init__")


def test_every_module_imports_first():
    running = {m: subprocess.Popen([sys.executable, "-c", f"import serpin_tg.{m}"], cwd=ROOT, stderr=subprocess.PIPE) for m in MODULES}
    bad = {m: err.decode("utf-8", "replace").strip().splitlines()[-1] for m, p in running.items() if (err := p.communicate()[1]) and p.returncode}
    assert not bad, bad
