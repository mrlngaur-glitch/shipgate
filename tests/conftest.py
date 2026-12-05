"""Suite-wide test hermeticity guards.

`analyze()` deliberately scans the operator's real client logs in production so it can
warn about unrecordable local-tools bridge activity (D27). Unit and integration tests
must never depend on the size or contents of the machine's real logs: those logs can be
hundreds of MB of gzip data and make the same test suite machine-size dependent. Tests
that exercise the scanner itself pass explicit `log_dirs`; this fixture only removes the
ambient default for every other test.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_default_client_log_scan(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("shipgate.analyze.coverage._known_client_log_dirs", list)
