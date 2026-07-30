"""Process-local guard for BaoStock's global socket session."""
from __future__ import annotations

import threading


BAOSTOCK_LOCK = threading.RLock()
