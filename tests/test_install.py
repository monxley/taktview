import subprocess
from pathlib import Path


def test_install_sh_syntax() -> None:
    script = Path(__file__).resolve().parents[1] / "install.sh"
    result = subprocess.run(
        ["bash", "-n", str(script)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
