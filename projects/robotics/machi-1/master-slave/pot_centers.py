"""Generate pot-centers.json from the most recent stationary pot-test capture."""
import argparse
import json
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
CONFIG = HERE / 'pot-centers.json'
LIMITS = {'A0': (21, 1002), 'A1': (21, 1002), 'A4': (475, 659), 'A8': (480, 970), 'A12': (269, 595), 'A5': (21, 1002)}


def validate(centers):
    if not isinstance(centers, dict) or centers.keys() != LIMITS.keys():
        raise ValueError('Expected centers for ' + ', '.join(LIMITS))
    for pin, (low, high) in LIMITS.items():
        if type(centers[pin]) is not int or not low <= centers[pin] <= high:
            raise ValueError(f'{pin}: center must be an integer in {low}..{high}')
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


def save(result):
    tmp = CONFIG.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(validate(result), indent=2) + '\n')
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