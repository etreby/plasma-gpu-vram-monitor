"""CLI: python3 -m metrics [--interval S] [--count N]

Prints one JSON sample per tick, line buffered; safe to pipe.
"""
import argparse
import asyncio
import json
import sys

from .parsers import sample_all
from .poller import MetricsPoller


async def main(argv=None):
    parser = argparse.ArgumentParser(prog='metrics')
    parser.add_argument('--interval', type=float, default=1.0)
    parser.add_argument('--count', type=int, default=0)
    args = parser.parse_args(argv)
    poller = MetricsPoller(sample_all, interval=args.interval)
    printed = 0
    try:
        async for sample in poller.stream():
            print(json.dumps(sample, allow_nan=False), flush=True)
            printed += 1
            if args.count and printed >= args.count:
                break
    except (KeyboardInterrupt, GeneratorExit):
        pass
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
