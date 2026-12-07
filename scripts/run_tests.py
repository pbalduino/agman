#!/usr/bin/env python3
"""Run inherited function tests and standalone integration tests, offline."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def main() -> int:
    scripts = Path(__file__).resolve().parent
    suite = unittest.TestSuite()
    for path in sorted(scripts.glob("test_*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
        for name, value in vars(module).items():
            if name.startswith("test_") and callable(value):
                suite.addTest(unittest.FunctionTestCase(value))

    original_directory = Path.cwd()
    original_environment = os.environ.copy()
    try:
        # Inherited tests resolve Git paths. Never use an operator's checkout/state.
        for name in list(os.environ):
            if name.startswith(("AGMAN_", "AGENT_ORCHESTRATOR_", "GIT_")):
                del os.environ[name]
        with tempfile.TemporaryDirectory(prefix="agman-tests-") as temporary:
            subprocess.run(["git", "init", "-q", temporary], check=True)
            os.chdir(temporary)
            result = unittest.TextTestRunner(verbosity=1, buffer=True).run(suite)
            return 0 if result.wasSuccessful() else 1
    finally:
        os.chdir(original_directory)
        os.environ.clear()
        os.environ.update(original_environment)


if __name__ == "__main__":
    raise SystemExit(main())
