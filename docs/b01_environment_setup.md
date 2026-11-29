# Task B-01: Reproducible Python Environment & Test Foundation

## Current Verification Status
- **Windows (`Deda`, Python 3.12.4, `.venv`, `pytest 9.2.0`):** Verified â€” `tests/unit/test_smoke.py::test_python_version_and_smoke` passed (`1 passed`).
- **Linux / WSL2 (`Ubuntu` on WSL2, Python 3.12.3, `.venv_wsl`, `pytest 9.2.0`):** Verified after installing `python3.12-venv` â€” `tests/unit/test_smoke.py::test_python_version_and_smoke` passed (`1 passed`).

## Windows PowerShell Setup
```powershell
Set-Location -Path "C:\Users\53542\Desktop\PistonSense_MALE_UAV_DT"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -e ".[dev]"
.\.venv\Scripts\pytest.exe -v
- **Editable Install Note:** Installing `pistonsense` in editable mode with `--no-build-isolation` required `setuptools` inside both `.venv` and `.venv_wsl`.
