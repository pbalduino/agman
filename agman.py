#!/usr/bin/env python3
"""Run agman without installing a package or copying files into the target repo."""

from scripts.agent_orchestrator import main


if __name__ == "__main__":
    raise SystemExit(main())
