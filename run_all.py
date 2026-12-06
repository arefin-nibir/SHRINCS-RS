"""Runs the whole pipeline: benchmark -> blockchain simulation -> charts.

Run:  python run_all.py            (same as: python -m pqc_bench all)
Any extra arguments are forwarded, e.g.  python run_all.py --trials 500
"""

import sys

from pqc_bench.cli import main

if __name__ == "__main__":
    sys.exit(main(["all", *sys.argv[1:]]))
