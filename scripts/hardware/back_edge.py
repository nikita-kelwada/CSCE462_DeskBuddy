#!/usr/bin/env python3
"""
Back cliff sensor test. Uses the shared hardware diagnostics module.
Run: python3 scripts/hardware/back_edge.py

REVERSE | back edge -> BRAKE -> FORWARD a few s -> STOP -> REVERSE again
front edge while going forward -> BRAKE -> STOP
Stops after DRIVE_SECONDS or Ctrl+C.
"""
import threading
import time

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

if __name__ == "__main__" and any(arg in sys.argv for arg in ("--help", "-h")):
    print(__doc__)
    raise SystemExit(0)

from scripts.hardware.diagnostics import CLIFF_BACK, CLIFF_FRONT, Cliff, Drive, throttled

BRAKE_TIME = 0.15      # s to hold the brake before changing direction
FORWARD_TIME = 2.0     # s to drive forward after a back edge
PAUSE_TIME = 1.0       # s to sit still before reversing again
DRIVE_SECONDS = 30


def main():
    print("BACK EDGE TEST (real motors). Hand ready to catch it on the first run!")
    print(f"  REVERSE | back edge -> BRAKE -> FORWARD {FORWARD_TIME:.1f} s -> STOP {PAUSE_TIME:.1f} s -> REVERSE")
    print("  front edge while going forward -> BRAKE -> STOP")
    input("Press Enter to start...")

    d = Drive()
    f, b = Cliff(CLIFF_FRONT), Cliff(CLIFF_BACK)
    lock = threading.Lock()
    s = {"state": "REVERSE", "t": time.time()}

    def set_state(new, why=""):
        s["state"], s["t"] = new, time.time()
        print(f"\n{why}-> {new}")

    # Instant reactions, independent of the main loop
    def on_back_edge():
        with lock:
            if s["state"] == "REVERSE":
                d.brake()
                set_state("BRAKE", f"[back edge L,R={b.raw()}] ")

    def on_front_edge():
        with lock:
            if s["state"] == "FORWARD":
                d.brake()
                set_state("STOP", f"[front edge L,R={f.raw()}] ")

    b.on_edge(on_back_edge)
    f.on_edge(on_front_edge)

    d.move(-1, -1)
    print("-> REVERSE")
    t_end = time.time() + DRIVE_SECONDS
    try:
        while time.time() < t_end:
            fe, be = f.edge, b.edge
            with lock:
                st, dt = s["state"], time.time() - s["t"]
                if fe and be:
                    if st != "LIFTED":
                        d.stop()
                        set_state("LIFTED", "[both edges seen - picked up?] ")
                elif st == "LIFTED":
                    set_state("STOP", "[put down] ")
                elif st == "REVERSE" and be:               # backup in case a callback was missed
                    d.brake()
                    set_state("BRAKE", f"[back edge L,R={b.raw()}] ")
                elif st == "BRAKE" and dt >= BRAKE_TIME:
                    d.move(1, 1)
                    set_state("FORWARD")
                elif st == "FORWARD" and fe:               # backup in case a callback was missed
                    d.brake()
                    set_state("STOP", f"[front edge L,R={f.raw()}] ")
                elif st == "FORWARD" and dt >= FORWARD_TIME:
                    d.brake()
                    set_state("STOP", "[forward done] ")
                elif st == "STOP" and dt >= PAUSE_TIME and not be:
                    d.move(-1, -1)
                    set_state("REVERSE")
                st = s["state"]
            print(f"{st:8s} front={f.raw()} back={b.raw()}   ", end="\r", flush=True)
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        d.close()
        f.close(); b.close()
        print(f"\nStopped. Pi power flags: {throttled()} (0x0 = fine)")


if __name__ == "__main__":
    main()
