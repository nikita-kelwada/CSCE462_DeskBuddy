"""Bounded simulation wheel check through the complete controller safety path."""
import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.config import load_config
from deskbuddy.main import Application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config')
    args = parser.parse_args()
    app = Application(load_config(args.config), headless=True, mute=True)
    app.follow = False
    try:
        app.start()
        until = time.monotonic() + app.config.safe_settle + 0.3
        while time.monotonic() < until:
            app.tick(time.monotonic())
            time.sleep(0.02)
        if not app.safety.reset():
            raise RuntimeError(f'Safety reset refused: {app.safety.reason}')
        for action in ('up', 'left', 'right', 'down'):
            app.handle(action, time.monotonic())
            until = time.monotonic() + 0.4
            peak = 0
            while time.monotonic() < until:
                app.tick(time.monotonic())
                peak = max(peak, abs(app.motors.output.left), abs(app.motors.output.right))
                time.sleep(0.02)
            print(f'{action}: peak={peak:.3f}, final={app.motors.output}')
        app.handle('space', time.monotonic())
        print('Emergency stop:', app.motors.output, 'inhibited=', app.motors.inhibited)
    finally:
        app.close()


if __name__ == '__main__':
    main()
