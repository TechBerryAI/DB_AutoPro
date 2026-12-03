"""Remote restore downloads stop on failure and after one minute."""

from __future__ import annotations

import time

import pytest

from backend.services.ssh_client import _run_sftp_with_timeout


def test_sftp_timeout_closes_the_session_and_stops() -> None:
    class _Client:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    client = _Client()

    def work() -> None:
        while not client.closed:
            time.sleep(0.01)
        raise OSError(13, "Permission denied")

    with pytest.raises(TimeoutError, match="was stopped"):
        _run_sftp_with_timeout(client, work, 0.2, "/var/lib/mongodb")

    assert client.closed
