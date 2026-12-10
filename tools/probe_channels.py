"""Run the same playlist probe used by the Ubuntu collector, without decoding."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'react' / 'collector'))
from collector import main

if __name__ == '__main__':
    raise SystemExit(main(['--probe-only', '--output', '/tmp/jpotv-probe', *sys.argv[1:]]))
