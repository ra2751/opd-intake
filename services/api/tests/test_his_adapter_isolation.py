"""The agent side reaches the simulated HIS only over HTTP: his_adapter must not import his_sim."""

import ast
from pathlib import Path

ADAPTER_DIR = Path(__file__).resolve().parents[1] / "app" / "his_adapter"


def test_adapter_never_imports_the_simulator() -> None:
    offenders: list[str] = []
    for path in ADAPTER_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            if any(n == "app.his_sim" or n.startswith("app.his_sim.") for n in names):
                offenders.append(f"{path.name}: {names}")
    assert offenders == []
