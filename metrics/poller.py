"""Async 1 Hz polling worker: samples off the caller's event loop thread."""
import asyncio
import time
import traceback


class MetricsPoller:
    """Async generator of samples at a fixed interval with error backoff."""

    def __init__(self, sample_fn, interval=1.0, max_backoff=30.0):
        self.sample_fn = sample_fn
        self.interval = interval
        self.max_backoff = max_backoff
        self.errors = 0
        self.ticks = 0

    async def stream(self):
        """Yield samples forever; failures yield {'ok': False} and back off."""
        loop = asyncio.get_running_loop()
        backoff = self.interval
        while True:
            started = loop.time()
            sample = await self._tick()
            self.ticks += 1
            if not isinstance(sample, dict) or sample.get('ok', True):
                backoff = self.interval
                self.errors = 0
            else:
                self.errors += 1
                backoff = min(backoff * 2, self.max_backoff)
            yield sample
            delay = backoff - (loop.time() - started)
            await asyncio.sleep(max(0.05, delay))

    async def _tick(self):
        """Run one blocking sample in a worker thread, never the loop."""
        try:
            sample = await asyncio.to_thread(self.sample_fn)
        except Exception as exc:
            return {'ok': False, 'error': repr(exc),
                    'traceback': traceback.format_exc(limit=3),
                    'timestamp': time.time()}
        if isinstance(sample, dict):
            sample.setdefault('ok', True)
            sample.setdefault('timestamp', time.time())
        return sample
