# Async 1 Hz polling worker tests (stdlib asyncio, no pytest-asyncio).
import asyncio
import time

from metrics.poller import MetricsPoller


def run_until(count, poller):
    async def collect():
        out = []
        async for sample in poller.stream():
            out.append(sample)
            if len(out) >= count:
                break
        return out
    return asyncio.run(collect())


def test_poller_streams_and_counts():
    calls = []

    def sample():
        calls.append(1)
        return {'util_pct': 42}

    poller = MetricsPoller(sample, interval=0.1)
    samples = run_until(3, poller)
    assert len(calls) == 3
    assert all(s['ok'] and s['util_pct'] == 42 for s in samples)
    assert poller.ticks == 3 and poller.errors == 0


def test_poller_backs_off_on_errors():
    calls = []

    def failing():
        calls.append(1)
        raise RuntimeError('nvidia-smi gone')

    poller = MetricsPoller(failing, interval=0.1, max_backoff=0.4)
    samples = run_until(4, poller)
    assert all(not s['ok'] for s in samples)
    assert poller.errors == 4
    stamps = [s['timestamp'] for s in samples]
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert gaps[0] < gaps[1]  # backoff grows...
    assert abs(gaps[2] - gaps[1]) < 0.05  # ...then holds at max_backoff


def test_poller_runs_sample_off_event_loop():
    # A blocking sample_fn must not stall the loop; heartbeat keeps beating.
    def slow_sample():
        time.sleep(0.2)
        return {'ok': True}

    async def main():
        beats = []

        async def heartbeat():
            while True:
                beats.append(time.monotonic())
                await asyncio.sleep(0.05)

        hb = asyncio.ensure_future(heartbeat())
        poller = MetricsPoller(slow_sample, interval=1.0)
        async for _sample in poller.stream():
            break
        hb.cancel()
        return beats
    beats = asyncio.run(main())
    assert len(beats) >= 3  # loop stayed responsive during 0.2s sample


def test_poller_recovers_after_error():
    state = {'n': 0}

    def flaky():
        state['n'] += 1
        if state['n'] == 1:
            raise RuntimeError('transient')
        return {'util_pct': 7}

    poller = MetricsPoller(flaky, interval=0.1, max_backoff=0.2)
    samples = run_until(2, poller)
    assert samples[0]['ok'] is False
    assert samples[1]['ok'] is True and samples[1]['util_pct'] == 7
    assert poller.errors == 0  # reset after recovery


def test_poller_tolerates_list_samples():
    # sample_all returns a list of cards; must stream, not crash.
    poller = MetricsPoller(lambda: [{'util_pct': 1}], interval=0.1)
    samples = run_until(1, poller)
    assert samples[0] == [{'util_pct': 1}]
    assert poller.errors == 0
