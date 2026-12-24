"""Update the pot section of the shared JSON calibration from a stationary capture."""
import argparse
import json
import re
from functools import lru_cache
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
CONFIG = HERE / 'calibration.json'
LIMITS = {'A0': (21, 1002), 'A1': (21, 1002), 'A4': (21, 1002), 'A8': (480, 970), 'A12': (269, 595), 'A5': (181, 779)}


def validate(centers):
    if not isinstance(centers, dict) or centers.keys() != LIMITS.keys():
        raise ValueError('Expected centers for ' + ', '.join(LIMITS))
    for pin, (low, high) in LIMITS.items():
        if type(centers[pin]) is not int or not low <= centers[pin] <= high:
            raise ValueError(f'{pin}: center must be an integer in {low}..{high}; got {centers[pin]!r}')
    return centers


def capture(path):
    samples = None
    for line in path.read_text(errors='replace').splitlines():
        if line.strip() == 'ms,pin,raw,min,max,span,pp,max_step,in_center_band':
            samples = {pin: [] for pin in LIMITS}
            continue
        fields = line.strip().split(',')
        if samples is None or len(fields) != 9 or fields[1] not in LIMITS:
            continue
        if fields[-1] in ('0','1','NA') and all(v.isascii() and v.isdigit() for v in fields[:1] + fields[2:-1]):
            samples[fields[1]].append(int(fields[2]))
    return stationary_centers(samples)


def stationary_centers(samples):
    if not samples or any(len(v) < 5 for v in samples.values()):
        raise ValueError('Need at least five readings per pin after the CSV header')
    for pin, values in samples.items():
        if min(values) < 0 or max(values) > 1023 or max(values)-min(values) > 30:
            raise ValueError(f'{pin}: invalid or moving capture; hold all pots at neutral')
    return validate({pin: round(median(values)) for pin, values in samples.items()})


AXES = {'RS00': ('Shoulder pitch · startup trim', 0, -135, 135),
        'D35': ('Shoulder roll', 80, 50, 100), 'D39': ('Elbow pitch', 120, 59, 161),
        'D41': ('Elbow yaw', 26, 0, 180), 'D36': ('Elbow roll', 135, 10, 260),
        'D43': ('Wrist pitch', 90, 0, 180), 'D38': ('Left gripper', 140, 115, 180),
        'D40': ('Right gripper', 40, 0, 65)}


def load_config():
    data = json.loads(CONFIG.read_text())
    if not isinstance(data, dict) or set(data) - {'actuator_deadbands_deg', 'gui_rs00_absolute_deg'} != {'pot_center_adc', 'servo_neutral_deg'}:
        raise ValueError('Expected pot_center_adc and servo_neutral_deg sections')
    return validate(data['pot_center_adc']), validate_servos(data['servo_neutral_deg'])


def validate_servos(values):
    if not isinstance(values, dict) or values.keys() != AXES.keys():
        raise ValueError('Expected one neutral per actuator')
    for key, (_, _, low, high) in AXES.items():
        if type(values[key]) is not int or not low <= values[key] <= high:
            raise ValueError(f'{key}: expected degrees in {low}..{high}')
    return values


@lru_cache(maxsize=256)
def _ranges(key, text):
    result = []
    if text.strip():
        for field in text.split(','):
            match = re.fullmatch(r'\s*(-?\d+)\s*-\s*(-?\d+)\s*', field)
            if not match:
                raise ValueError(f'{key}: expected ranges like 0-20,40-50')
            lo, hi = map(int, match.groups())
            if not AXES[key][2] <= lo <= hi <= AXES[key][3]:
                raise ValueError(f'{key}: invalid range {field} (limits {AXES[key][2]}..{AXES[key][3]}°)')
            result.append((lo, hi))
    return tuple(result)


def validate_bands(bands):
    if not isinstance(bands, dict) or bands.keys() != AXES.keys() or not all(isinstance(s, str) for s in bands.values()):
        raise ValueError('Expected range text for every actuator')
    return {k: ','.join(f'{a}-{b}' for a,b in _ranges(k,s)) for k,s in bands.items()}


def load_bands():
    data = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    return validate_bands(data.get('actuator_deadbands_deg', dict.fromkeys(AXES, '')))


def blocked(key, angle, bands):
    return any(lo <= angle <= hi for lo,hi in _ranges(key,bands[key]))


def band_flags(bands):
    return [f'-DBLOCK_{k}(x)=(' + '||'.join(f'((x)>={a}&&(x)<={b})' for a,b in _ranges(k,s)) + ')'
            for k,s in validate_bands(bands).items() if s and k != 'RS00']


def load_gui_config():
    pots, angles = load_config()
    angles['RS00'] = json.loads(CONFIG.read_text()).get('gui_rs00_absolute_deg', 0)
    return pots, validate_servos(angles)


def save_gui(result, *, servos, bands):
    _, legacy = load_config()
    save(result, servos={**servos, 'RS00': legacy['RS00']}, bands=bands,
         gui_absolute=validate_servos(servos)['RS00'])


def save(result=None, *, servos=None, bands=None, gui_absolute=None):
    pots, old = load_config() if CONFIG.exists() else ({}, {k:v[1] for k,v in AXES.items()})
    data = dict(pot_center_adc=validate(pots if result is None else result),
                servo_neutral_deg=validate_servos(old if servos is None else servos))
    data['actuator_deadbands_deg'] = load_bands() if bands is None else validate_bands(bands)
    if gui_absolute is None and CONFIG.exists():
        gui_absolute = json.loads(CONFIG.read_text()).get('gui_rs00_absolute_deg')
    if gui_absolute is not None:
        data['gui_rs00_absolute_deg'] = gui_absolute
    tmp = CONFIG.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
    tmp.replace(CONFIG)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', nargs='?', type=Path, default=HERE.parent/'pot-test'/'flash-monitor.log')
    args = parser.parse_args()
    try:
        result = capture(args.log)
        save(result)
        print(CONFIG, result)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'{exc}\n')