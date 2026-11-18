"""Deterministic parser tests with real-hardware and edge-case fixtures."""
from pathlib import Path
import json

from metrics import parsers

FIX = Path(__file__).resolve().parents[1] / 'fixtures' / 'metrics'


def load(name):
    return (FIX / name).read_text()


def test_parse_real_rtx3090_csv():
    cards = parsers.parse_nvidia_smi_csv(load('nvidia_smi_rtx3090.csv'))
    assert [c['index'] for c in cards] == [0, 1]
    assert cards[0]['name'] == 'NVIDIA GeForce RTX 3090'
    assert cards[0]['pci_bus_id'] == '0000:02:00.0'
    assert cards[0]['vram_used_mb'] == 15
    assert cards[0]['vram_total_mb'] == 24576
    assert cards[0]['util_pct'] == 0
    assert cards[0]['core_temp_c'] == 48
    assert cards[0]['memory_temp_c'] is None  # N/A field


def test_parse_edge_csv_skips_malformed_rows():
    cards = parsers.parse_nvidia_smi_csv(load('nvidia_smi_edge.csv'))
    assert [c['index'] for c in cards] == [0, 1, 2, 6]
    zero = cards[1]
    assert zero['name'] == '[N/A Device]'
    assert zero['vram_total_mb'] == 0  # real zero, not dropped
    assert zero['core_temp_c'] is None
    assert cards[2]['memory_temp_c'] == 42
    assert cards[3]['name'] == 'NVIDIA GeForce RTX 3090'  # no-space CSV row


def test_parse_empty_and_missing_gpu():
    assert parsers.parse_nvidia_smi_csv('') == []
    assert parsers.parse_nvidia_smi_csv('N/A\n') == []


def test_parse_real_intel_gpu_top():
    stream = load('intel_gpu_top_arrowlake.json')
    sample = parsers.parse_intel_gpu_top(stream)
    assert round(sample['util_pct'], 2) == 18.48  # Render/3D busy
    assert round(sample['power_w'], 2) == 0.58
    assert round(sample['freq_mhz'], 1) == 70.3
    assert round(sample['rc6_pct'], 1) == 72.6


def test_parse_intel_edge_stream():
    sample = parsers.parse_intel_gpu_top(load('intel_gpu_top_edge.json'))
    assert sample['util_pct'] == 7.25   # Render/3D busy of last complete object
    assert sample['power_w'] == 0.9
    assert sample['freq_mhz'] == 300.0
    assert sample['rc6_pct'] == 88.0


def test_parse_intel_garbage_is_empty():
    assert parsers.parse_intel_gpu_top('') == {}
    assert parsers.parse_intel_gpu_top('not json at all') == {}
    assert parsers.parse_intel_gpu_top('{"engines": "trunc') == {}


def test_register_cache_fresh():
    text = load('register_cache_rtx3090.json')
    now = json.loads(text)['timestamp'] + 1
    cards = parsers.read_register_cache(text, now=now)
    assert cards['0000:02:00.0'] == {'junction': 58, 'vram': 56}
    assert cards['0000:04:00.0'] == {'junction': 56, 'vram': 54}


def test_register_cache_stale_or_malformed():
    now = json.loads(load('register_cache_rtx3090.json'))['timestamp']
    assert parsers.read_register_cache(load('register_cache_rtx3090.json'),
                                       now=now + 60) == {}       # stale
    assert parsers.read_register_cache('', now=now) == {}
    assert parsers.read_register_cache('{"cards": []}', now=now) == {}
    assert parsers.read_register_cache('nope', now=now) == {}


def test_hwmon_temps(tmp_path):
    (tmp_path / 'temp1_input').write_text('58500\n')
    (tmp_path / 'temp1_label').write_text('GPU Hotspot\n')
    (tmp_path / 'temp2_input').write_text('56000\n')
    (tmp_path / 'temp2_label').write_text('GPU VRAM\n')
    (tmp_path / 'temp3_input').write_text('47000\n')           # no label
    (tmp_path / 'temp4_input').write_text('51000\n')
    (tmp_path / 'temp4_label').write_text('GPU Core\n')
    (tmp_path / 'temp4_fault').write_text('1\n')               # faulted
    (tmp_path / 'temp5_input').write_text('999999\n')          # out of range
    (tmp_path / 'temp5_label').write_text('GPU VRAM\n')
    (tmp_path / 'temp6_input').write_text('50000\n')           # no _fault file
    (tmp_path / 'temp6_label').write_text('GPU Core\n')
    assert parsers.read_hwmon_temps(tmp_path) == {
        'core': 50.0, 'junction': 58.5, 'vram': 56.0}


def _fake_hwmon(root, bdf, hotspot, vram):
    dev = root / bdf
    dev.mkdir()
    hwmon = root / ('hwmon' + bdf.split(':')[1])
    hwmon.mkdir()
    (hwmon / 'device').symlink_to(dev, target_is_directory=True)
    (hwmon / 'temp1_input').write_text(str(int(hotspot * 1000)) + '\n')
    (hwmon / 'temp1_label').write_text('GPU Hotspot\n')
    (hwmon / 'temp2_input').write_text(str(int(vram * 1000)) + '\n')
    (hwmon / 'temp2_label').write_text('GPU VRAM\n')
    return hwmon


def test_sample_nvidia_with_cache(tmp_path, monkeypatch):
    hwmon_root = tmp_path / 'hwmon'
    hwmon_root.mkdir()
    _fake_hwmon(hwmon_root, '0000:02:00.0', 58, 56)  # hwmon wins over cache
    _fake_hwmon(hwmon_root, '0000:04:00.0', 59, 55)
    cache = tmp_path / 'cache.json'
    now = 1794963775.7897162
    cache.write_text(load('register_cache_rtx3090.json'))
    monkeypatch.setattr(parsers, 'NVIDIA_ARGS', ['cat',
                        str(FIX / 'nvidia_smi_rtx3090.csv')])
    cards = parsers.sample_nvidia(hwmon_root=hwmon_root,
                                  cache_path=cache, now=now)
    assert [c['vendor'] for c in cards] == ['NVIDIA', 'NVIDIA']
    assert cards[0]['hotspot_temp_c'] == 58.0   # hwmon reading preferred
    assert cards[0]['vram_temp_c'] == 56.0
    assert cards[1]['hotspot_temp_c'] == 59.0
    assert cards[1]['vram_temp_c'] == 55.0


def test_sample_nvidia_stale_cache_falls_back_to_none(tmp_path, monkeypatch):
    monkeypatch.setattr(parsers, 'NVIDIA_ARGS', ['cat',
                        str(FIX / 'nvidia_smi_rtx3090.csv')])
    cards = parsers.sample_nvidia(hwmon_root=tmp_path,  # no hwmon dirs
                                  cache_path=tmp_path / 'missing.json',
                                  now=1794963775.7897162)
    assert len(cards) == 2
    assert cards[0]['hotspot_temp_c'] is None
    assert cards[0]['vram_temp_c'] is None


def test_sample_nvidia_no_gpu(monkeypatch):
    monkeypatch.setattr(parsers, 'NVIDIA_ARGS',
                        ['echo', 'N/A'])
    assert parsers.sample_nvidia(hwmon_root='/nonexistent',
                                 cache_path='/nonexistent') == []


def test_sample_intel_with_fixtures(tmp_path, monkeypatch):
    monkeypatch.setattr(parsers, 'INTEL_ARGS', ['cat',
                        str(FIX / 'intel_gpu_top_arrowlake.json')])
    uevent = tmp_path / 'device'
    uevent.mkdir()
    (uevent / 'uevent').write_text('PCI_ID=8086:7D67\n')
    sample = parsers.sample_intel(card=tmp_path)
    assert sample['id'] == '7D67'
    assert sample['vendor'] == 'Intel'
    assert round(sample['util_pct'], 2) == 18.48


def test_sample_intel_absent():
    assert parsers.sample_intel(
        run=lambda *a, **k: (_ for _ in ()).throw(OSError('no gpu'))) == {}


def test_sample_all_merges_both(monkeypatch, tmp_path):
    monkeypatch.setattr(parsers, 'NVIDIA_ARGS', ['cat',
                        str(FIX / 'nvidia_smi_rtx3090.csv')])
    monkeypatch.setattr(parsers, 'INTEL_ARGS', ['cat',
                        str(FIX / 'intel_gpu_top_arrowlake.json')])
    sample = parsers.sample_all(hwmon_root=tmp_path,
                                cache_path=tmp_path / 'no.json',
                                drm_card=tmp_path)
    assert [s['vendor'] for s in sample] == ['NVIDIA', 'NVIDIA', 'Intel']
    assert sample[2]['util_pct'] is not None


def test_pci_id_fallback():
    assert parsers.pci_id('/nonexistent') == 'iGPU'
