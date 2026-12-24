"""A listening address the user typed wrong is reported, not a traceback.

`serve --port -1` and `--port 99999` reached bind() as an OverflowError, and a
host that cannot be resolved reached it as socket.gaierror: both ended the
command in a Python stack instead of naming the value that was wrong.
A non-loopback host is refused earlier still (F-24: no owner token), with
its own reason; the exit code is 2 either way.
"""

import pytest

from freefall.cli import main


@pytest.mark.parametrize("port", ["-1", "99999", "65536"])
def test_a_port_outside_the_range_is_refused(port, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    rc = main(["serve", "--port", port])
    err = capsys.readouterr().err
    assert rc == 2
    assert f"port must be 0-65535, got {port}" in err
    assert "Traceback" not in err


def test_a_host_that_cannot_be_resolved_is_refused(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    rc = main(["serve", "--host", "not a host", "--port", "8765"])
    err = capsys.readouterr().err
    assert rc == 2
    # F-24 refuses a non-loopback address with no owner token before the
    # address is ever resolved, so the refusal gives that reason instead
    # of the listen failure this test first pinned (audit A2).
    assert "refusing to serve on not a host" in err
    assert "no owner token is set" in err
    assert "Traceback" not in err
