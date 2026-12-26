#!/usr/bin/env python3
"""Run every test script (original + new) in its own process and report real exit codes.
    python run_tests.py
Needs no microphone, no API keys, no network (hardware / vendors are stubbed or faked)."""
import glob
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS_DIR = os.path.join(HERE, "tests")
SKIP = {"test_support.py", "test_fakes.py"}          # helper modules, not tests


def main():
    files = sorted(f for f in glob.glob(os.path.join(TESTS_DIR, "test_*.py")) if os.path.basename(f) not in SKIP)
    bad = []
    for f in files:
        name = os.path.basename(f)
        t0 = time.time()
        r = subprocess.run([sys.executable, f], cwd=HERE, capture_output=True, text=True, timeout=300)
        ok = r.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {name:<34} {time.time() - t0:5.1f}s  "
              f"({r.stdout.count('[ok  ]')} checks)")
        if not ok:
            bad.append(name)
            print("\n".join("      " + ln for ln in (r.stdout + r.stderr).splitlines()[-12:]))
    print("\n" + ("FAILED: " + ", ".join(bad) if bad else f"ALL {len(files)} TEST FILES PASSED"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
