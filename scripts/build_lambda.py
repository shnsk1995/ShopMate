"""Package the tool handlers for Lambda -> build/tools/ (code + the seed theme + pyyaml for arm64/py3.12)."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common.config import cfg  # noqa: E402

out = ROOT / "build" / "tools"
shutil.rmtree(out, ignore_errors=True)
for d in ("common", "tools", "db"):
    shutil.copytree(ROOT / d, out / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
theme = cfg()["theme"]
shutil.copytree(ROOT / "data" / "themes" / theme, out / "data" / "themes" / theme)
shutil.copy(ROOT / "assistant.config.yaml", out / "assistant.config.yaml")
subprocess.run(["uv", "pip", "install", "--quiet", "--target", str(out), "--python-platform", "aarch64-manylinux2014",
                "--python-version", "3.12", "--only-binary=:all:", "pyyaml", "opentelemetry-api"], check=True, cwd=ROOT)
print(f"built {out} ({sum(f.stat().st_size for f in out.rglob('*') if f.is_file()) // 1024} KiB)")
