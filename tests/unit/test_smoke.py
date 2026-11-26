import sys


def test_python_version_and_smoke() -> None:
    assert sys.version_info >= (3, 12)
    assert 1 + 1 == 2