"""Pure GPU metrics parsers (stdlib only).

nvidia-smi CSV -> util / VRAM / core temp.
sysfs hwmon + register-reader cache -> hotspot and VRAM temps.
intel_gpu_top -J -> Intel iGPU engine utilisation.
"""
import csv
import io
import json
import re
import time
from pathlib import Path


def num(value, lo=-0.0, hi=1e12):
    """Parse a finite float within [lo, hi]; N/A, blank or out of range -> None."""
    try:
        value = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return value if lo <= value <= hi else None


PCI_RE = re.compile(r'^[0-9a-fA-F]{4,8}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$')


NVIDIA_ARGS = ('nvidia-smi',
               '--query-gpu=index,name,pci.bus_id,memory.used,memory.total,'
               'utilization.gpu,utilization.memory,temperature.gpu,'
               'temperature.memory',
               '--format=csv,noheader,nounits')


def parse_nvidia_smi_csv(text):
    """Parse nvidia-smi CSV (noheader,nounits); malformed rows skipped."""
    rows = csv.reader(io.StringIO(text or ''))
    cards = []
    for row in rows:
        cells = [c.strip() for c in row]
        if len(cells) < 9:
            continue
        try:
            index = int(cells[0])
        except ValueError:
            continue
        bdf = canonical_pci(cells[2])
        if bdf is None:
            continue
        cards.append({
            'index': index,
            'name': cells[1],
            'pci_bus_id': bdf,
            'vram_used_mb': num(cells[3], 0, 1 << 20),
            'vram_total_mb': num(cells[4], 0, 1 << 20),
            'util_pct': num(cells[5], 0, 100),
            'mem_util_pct': num(cells[6], 0, 100),
            'core_temp_c': num(cells[7], 0, 127),
            'memory_temp_c': num(cells[8], 0, 127),
        })
    return cards


def canonical_pci(value):
    value = (value or '').strip()
    if not PCI_RE.fullmatch(value):
        return None
    domain, bus, dev, func = re.split(r'[:.]', value.lower())
    dom = int(domain, 16)
    if dom > 0xFFFF:  # PCI domains are 16-bit; reject fabricated IDs
        return None
    return f'{dom:04x}:{bus}:{dev}.{func}'


def _json_objects(text):
    """Yield JSON values from a stream; stop at the first truncated object."""
    decoder = json.JSONDecoder()
    pos = 0
    while True:
        pos = text.find('{', pos)
        if pos < 0:
            return
        try:
            obj, end = decoder.raw_decode(text, pos)
        except ValueError:
            return
        yield obj
        pos = max(end, pos + 1)


def parse_intel_gpu_top(text):
    """Parse intel_gpu_top -J stream; returns the newest complete sample.

    Keys: util_pct (Render/3D or busiest engine), rc6_pct, power_w,
    freq_mhz. Incomplete or malformed input yields {}.
    """
    latest = {}
    for obj in _json_objects(text or ''):
        if isinstance(obj, dict) and 'engines' in obj:
            latest = obj
    if not latest:
        return {}
    engines = latest.get('engines') or {}
    busy = [(e.get('busy'), n) for n, e in engines.items()
            if isinstance(e, dict) and isinstance(e.get('busy'), (int, float))]
    render = engines.get('Render/3D')
    if isinstance(render, dict) and isinstance(render.get('busy'), (int, float)):
        util = render['busy']
    elif busy:
        util = max(b for b, _ in busy)
    else:
        util = None
    power = latest.get('power') or {}
    freq = latest.get('frequency') or {}
    rc6 = latest.get('rc6') or {}
    return {
        'util_pct': util,
        'rc6_pct': rc6.get('value') if isinstance(rc6.get('value'), (int, float)) else None,
        'power_w': power.get('GPU') if isinstance(power.get('GPU'), (int, float)) else None,
        'freq_mhz': freq.get('actual') if isinstance(freq.get('actual'), (int, float)) else None,
    }


def read_register_cache(text, now=None, max_age=15):
    """Validate the sensor-reader cache: {bdf: {junction, vram}}."""
    try:
        data = json.loads(text or '{}')
        age = (time.time() if now is None else now) - data['timestamp']
        cards = data['cards']
    except (ValueError, KeyError, TypeError):
        return {}
    if not isinstance(cards, dict) or not 0 <= age <= max_age:
        return {}
    return {bdf: {'junction': thermal(p.get('junction')),
                  'vram': thermal(p.get('vram'))}
            for bdf, p in cards.items() if isinstance(p, dict)}


def thermal(value):
    value = num(value)
    return value if value is not None and 0 < value < 127 else None


HWMON_LABELS = {'gpu core': 'core', 'gpu hotspot': 'junction',
                'gpu vram': 'vram', 'gpu memory': 'vram'}


def read_hwmon_temps(hwmon_dir):
    """Read labelled GPU temps from one hwmon dir; unlabeled/failed skip."""
    readings = {'core': None, 'junction': None, 'vram': None}
    path = Path(hwmon_dir)
    for channel in sorted(path.glob('temp*_input')):
        stem = channel.name.removesuffix('_input')
        fault = path / (stem + '_fault')
        if fault.exists() and fault.read_text().strip() == '1':
            continue
        label = (path / (stem + '_label'))
        text = label.read_text().strip().lower() if label.exists() else ''
        if text not in HWMON_LABELS:
            continue
        raw = num(channel.read_text(), 1000, 127000)
        if raw is not None:
            readings[HWMON_LABELS[text]] = thermal(raw / 1000)
    return readings


def default_run(args, timeout=8):
    """Run a local command and return stdout; raise on failure."""
    import subprocess
    return subprocess.run(args, capture_output=True, text=True,
                          timeout=timeout, check=True).stdout


def sample_nvidia(run=default_run, hwmon_root='/sys/class/hwmon',
                  cache_path='/run/gpu-vram-monitor/temperatures.json',
                  now=None):
    """One nvidia-smi snapshot with hwmon/cache hotspot and VRAM temps."""
    cards = parse_nvidia_smi_csv(run(NVIDIA_ARGS))
    if not cards:
        return []
    try:
        cache = read_register_cache(Path(cache_path).read_text(), now=now)
    except OSError:
        cache = {}
    hwmon = gpu_hwmon_by_bdf(hwmon_root)
    for card in cards:
        bdf = card['pci_bus_id']
        temps = read_hwmon_temps(hwmon[bdf]) if bdf in hwmon else {}
        card['hotspot_temp_c'] = temps.get('junction') \
            if temps.get('junction') is not None else cache.get(bdf, {}).get('junction')
        card['vram_temp_c'] = temps.get('vram') \
            if temps.get('vram') is not None else cache.get(bdf, {}).get('vram')
        card['vendor'] = 'NVIDIA'
    return cards


def gpu_hwmon_by_bdf(hwmon_root):
    """Map PCI BDF -> hwmon dir for GPU-labelled thermal channels."""
    out = {}
    for hwmon in sorted(Path(hwmon_root).glob('hwmon*')):
        device = hwmon / 'device'
        if not device.exists():
            continue
        bdf = canonical_pci(device.resolve().name)
        if bdf and not out.get(bdf):
            out[bdf] = hwmon
    return out


INTEL_ARGS = ('intel_gpu_top', '-J', '-s', '1')


def sample_intel(run=default_run, card='/sys/class/drm/card0'):
    """Intel iGPU sample; needs perf access to intel_gpu_top."""
    try:
        sample = parse_intel_gpu_top(run(INTEL_ARGS, timeout=3))
    except Exception:
        sample = {}
    if not sample:
        return {}
    ident = pci_id(card)
    return {'id': ident, 'vendor': 'Intel', 'name': 'Intel iGPU ' + ident,
            'util_pct': sample['util_pct'],
            'rc6_pct': sample['rc6_pct'], 'power_w': sample['power_w'],
            'freq_mhz': sample['freq_mhz'],
            'vram_used_mb': None, 'vram_total_mb': None,
            'core_temp_c': None, 'hotspot_temp_c': None,
            'vram_temp_c': None,
        }


def pci_id(card_path):
    """PCI ID like 7D67 from a drm card's device uevent, else 'iGPU'."""
    try:
        for line in (Path(card_path) / 'device' / 'uevent').read_text().splitlines():
            if line.startswith('PCI_ID='):
                return line.split('=', 1)[1].split(':')[1]
        return 'iGPU'
    except OSError:
        return 'iGPU'


def sample_all(run=default_run, hwmon_root='/sys/class/hwmon',
               cache_path='/run/gpu-vram-monitor/temperatures.json',
               drm_card='/sys/class/drm/card0'):
    """Merged sample: NVIDIA cards plus Intel iGPU when present."""
    try:
        cards = sample_nvidia(run=run, hwmon_root=hwmon_root,
                              cache_path=cache_path)
    except Exception:  # missing GPU/driver must not kill the iGPU sample
        cards = []
    intel = sample_intel(run=run, card=drm_card)
    return cards + ([intel] if intel else [])
