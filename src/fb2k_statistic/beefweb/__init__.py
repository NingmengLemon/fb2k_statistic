"""beefweb HTTP and SSE access."""

from __future__ import annotations

from fb2k_statistic.beefweb.client import BeefwebClient
from fb2k_statistic.beefweb.sse import SSEEvent, iter_sse_events

__all__ = ["BeefwebClient", "SSEEvent", "iter_sse_events"]
