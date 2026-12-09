"""Keep API tests out of the user's persisted run history."""

import os
from tempfile import TemporaryDirectory

_test_storage = TemporaryDirectory(prefix="paperpilot-test-state-")
os.environ["PAPERPILOT_STORAGE_DIR"] = _test_storage.name
