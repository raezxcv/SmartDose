"""Run the original gateway tests with the optional wrapper enabled."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'raspberry_pi'))
import gateway_proxy
import gateway_diagnostic


if __name__ == '__main__':
    gateway_diagnostic.install(gateway_proxy, enabled=True, sink=lambda _line: None)
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'raspberry_pi' / 'tests'), pattern='test_gateway_proxy.py')
    outcome = unittest.TextTestRunner(verbosity=1).run(suite)
    raise SystemExit(0 if outcome.wasSuccessful() else 1)
