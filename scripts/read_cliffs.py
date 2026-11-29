"""Read only configured cliff GPIO lines. No motor, range or camera initialization."""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.config import load_config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hardware', action='store_true', help='Required to access GPIO inputs')
    parser.add_argument('--config', default='config.deskbuddy.json')
    parser.add_argument('--duration', type=float, default=60)
    args = parser.parse_args(argv)
    if not args.hardware:
        parser.error('Pass --hardware to read real cliff GPIO inputs; motor outputs are never initialized')
    if not 0 < args.duration <= 3600:
        parser.error('duration must be between 0 and 3600 seconds')
    config = load_config(args.config)
    pins = list(config.cliff_pins.values())
    if (not pins or any(type(pin) is not int or not 0 <= pin <= 27 for pin in pins)
            or len(set(pins)) != len(pins)):
        parser.error('Configure one unique BCM input per line; a shared pair is ONE named line')
    from gpiozero import DigitalInputDevice
    devices = {}
    try:
        for name, pin in config.cliff_pins.items():
            devices[name] = DigitalInputDevice(pin, pull_up=config.cliff_pull_up)
        print('Cliff GPIO check only; no motor outputs initialized. Polarity is unverified.', flush=True)
        until = time.monotonic() + args.duration
        while time.monotonic() < until:
            # One raw snapshot supplies both raw and interpreted views.
            raw = {name: int(device.pin.state) for name, device in devices.items()}
            active_raw = 0 if config.cliff_pull_up else 1
            edges = {name: (value == active_raw) == config.cliff_active_state for name, value in raw.items()}
            print(f'raw_gpio={raw} interpreted_cliff={edges}', flush=True)
            time.sleep(.2)
    except KeyboardInterrupt:
        pass
    finally:
        for device in devices.values():
            device.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
