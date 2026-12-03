# Task B-01: Reproducible Python Environment & Test Foundation

## 1. Historical Verification
The original B-01 smoke-test checkpoint recorded:

| Environment | Recorded Python version | Recorded pytest version | Historical result |
| :--- | :--- | :--- | :--- |
| Windows (`.venv`) | `3.12.4` | `9.2.0` | `1 passed` |
| Ubuntu / WSL2 (`.venv_wsl`) | `3.12.3` | `9.2.0` | `1 passed` |

These are historical environment observations, not assertions about the currently installed versions.

The project owner subsequently reported 46 passing tests on Windows and WSL2 at the `ef3d93a` checkpoint.

The documentation synchronization does not establish a new test count or runtime verification result.

## 2. Windows PowerShell Environment
Run from the repository root.

For an existing environment:
```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -m pytest --version
.\.venv\Scripts\python.exe -m pytest -q

```

If a new environment is required:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

```

Use the repository's current `pyproject.toml` as the authoritative dependency declaration.

## 3. Linux / WSL2 Environment

Run from the repository root using the existing Linux environment:

```bash
.venv_wsl/bin/python --version
.venv_wsl/bin/python -m pytest --version
.venv_wsl/bin/python -m pytest -q

```

If a new environment is required:

```bash
python3.12 -m venv .venv_wsl
.venv_wsl/bin/python -m pip install --upgrade pip
.venv_wsl/bin/python -m pip install -e ".[dev]"

```

The original WSL2 setup required the corresponding Python venv package.

Historical editable-install troubleshooting also identified a requirement for `setuptools` when using `--no-build-isolation`. This is retained as a troubleshooting observation, not a mandatory installation mode.

Do not reuse a Windows virtual environment as a Linux virtual environment.

## 4. CLI Import Verification

The pipeline package implements lazy loading of `audit_cli_main` following commit `eee3838`.

Verify the module entry point independently on both platforms.

Windows:

```powershell
.\.venv\Scripts\python.exe -W error::RuntimeWarning -m pistonsense.pipeline.cli --help

```

WSL2:

```bash
.venv_wsl/bin/python -W error::RuntimeWarning -m pistonsense.pipeline.cli --help

```

Successful source inspection establishes that the lazy-import mechanism exists. Successful local execution is required to establish warning-free runtime behavior.

This check does not modify or replay historical recordings.

## 5. Repository and Line-Ending Hygiene

Before staging documentation changes:

```bash
git status --short
git diff --stat
git diff --summary
git diff --check
git ls-files --eol

```

Inspect any unexpected executable-bit changes when working across Windows and WSL2.

For WSL2 filesystem diagnosis:

```bash
git config --show-origin --get core.fileMode
findmnt -T .

```

Distinguish Linux-native filesystem behavior from Windows-mounted filesystem behavior under `/mnt/c`.

Do not globally change Git configuration, recursively modify permissions, or normalize unrelated files merely to conceal working-tree differences.

Preserve LF line endings unless repository attributes specify otherwise.

## 6. Verification Record

For each subsequent verification checkpoint, record:

* Repository commit SHA.
* Platform and filesystem context.
* Python and pytest versions.
* Test command and exit code.
* Passed, failed, skipped, and warning counts.
* CLI import-warning check result.
* Relevant limitations or environment-specific failures.

Do not report test parity unless both environments have actually been exercised at the stated revision.

## 7. Research Scope

Environment reproducibility and passing software tests do not establish physical engine validation.

All PistonSense research evidence remains:

* `observational_only=True`
* `physical_engine_validated=False`

Historical acquisition artifacts must remain immutable. Audit outputs and temporary verification artifacts belong outside source session directories.
