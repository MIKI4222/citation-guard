import os
import sys
import tempfile
from pathlib import Path

import pytest
from gltest.direct import loader


@pytest.fixture(autouse=True)
def isolate_legacy_runner(monkeypatch, tmp_path):
    # Each deployment would normally get its own GenVM process and contract registry.
    load_module = loader._load_module

    def load_isolated(path):
        contracts = sys.modules.get("genlayer.gl.genvm_contracts")
        if contracts is not None:
            monkeypatch.setattr(contracts, "__known_contract__", None)
        return load_module(path)

    monkeypatch.setattr(loader, "_load_module", load_isolated)

    deferred_files = []
    if os.name == "nt":
        inject_message = loader._inject_message_to_fd0
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

        def inject_with_deferred_cleanup(vm):
            try:
                inject_message(vm)
            except PermissionError as error:
                # Windows holds the temporary file open while it is attached to stdin.
                if error.winerror != 32 or error.filename is None:
                    raise
                path = Path(error.filename)
                if path.parent != tmp_path:
                    raise
                deferred_files.append(path)

        monkeypatch.setattr(loader, "_inject_message_to_fd0", inject_with_deferred_cleanup)

    yield

    for path in deferred_files:
        path.unlink(missing_ok=True)
