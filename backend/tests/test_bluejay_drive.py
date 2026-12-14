import pytest
from app.bluejay_drive import components


def test_windows_path():
    assert components("t", "u", r"M:\download\工作 1.md") == ["t", "u", "download", "工作 1.md"]


@pytest.mark.parametrize("path", [
    r"D:\local", "M:/../b", r"M:\dir\..\x", "M://share", "M:/hidden:stream",
    "M:/./doc", "M:/.env", "M:/a//b", "M:/a ", "M:/a.", "M:/a\x00b",
])
def test_invalid_drive(path):
    with pytest.raises(ValueError):
        components("t", "u", path)


@pytest.mark.parametrize("owner", ["", "..", "a/b", "/etc"])
def test_invalid_identity(owner):
    with pytest.raises(ValueError):
        components("t", owner, "M:/")
