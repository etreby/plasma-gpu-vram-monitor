"""Lightweight GPU metrics engine: parsers + async 1 Hz polling worker."""
from .parsers import sample_all
from .poller import MetricsPoller
