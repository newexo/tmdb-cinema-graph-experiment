import logging

import pytest


@pytest.fixture
def restore_root_logger():
    """Undo the service's logging setup, leaving the root logger as pytest set it."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
