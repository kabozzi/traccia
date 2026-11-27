"""Il nucleo non deve dipendere da macOS né dagli adattatori."""
import ast
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "src" / "budget" / "core"
FORBIDDEN = ("budget.adapters", "budget.web", "subprocess", "objc", "AppKit", "Foundation")


def test_core_has_no_platform_imports():
    bad = []
    for f in CORE.rglob("*.py"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            bad += [f"{f.name}: {n}" for n in names if n.startswith(FORBIDDEN)]
        assert "osascript" not in f.read_text()
    assert not bad, bad
