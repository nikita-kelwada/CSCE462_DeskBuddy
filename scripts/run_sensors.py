"""Check range and cliff readings without enabling motor outputs."""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.config import load_config
from deskbuddy.sensors import HardwareSensors, MockSensors, RangeWorker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hardware', action='store_true')
    parser.add_argument('--config')
    parser.add_argument('--duration', type=float, default=10)
    args = parser.parse_args()
    if not 0 < args.duration <= 3600:
        parser.error('duration must be between 0 and 3600 seconds')
    config = load_config(args.config)
    config.validate(sensors_only=args.hardware)
    source = HardwareSensors(config) if args.hardware else MockSensors()
    worker = RangeWorker(source, config)
    healthy = False
    print('Sensor check:', 'hardware' if args.hardware else 'simulation')
    try:
        worker.start()
        until = time.monotonic() + args.duration
        while time.monotonic() < until:
            reading = worker.snapshot()
            cliffs = source.read_cliffs()
            ir = source.read_ir()
            healthy = (reading.valid and reading.distance_m is not None and
                       config.min_range_m <= reading.distance_m <= config.max_range_m and
                       time.monotonic() - reading.timestamp <= config.sensor_timeout and
                       bool(cliffs) and all(type(v) is bool and not v for v in cliffs.values())
                       and all(type(v) is bool and not v for v in ir.values()))
            raw = {name: int(device.pin.state) for name, device in getattr(source, 'cliffs', {}).items()}
            print(f'range={reading.distance_m} healthy={healthy} cliffs={cliffs} raw_cliff_gpio={raw} ir={ir}', flush=True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        if worker.close():
            source.close()
    return 0 if healthy else 1


if __name__ == '__main__':
    raise SystemExit(main())
