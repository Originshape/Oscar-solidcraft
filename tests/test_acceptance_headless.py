"""Opt-in: the acceptance harness — the master prompt's twelve natural-language CAD requests, each driven through
the REAL headless SolidCraft MCP server (``solidcraft-cli mcp --headless --allow-path <workdir>``) with a scripted
model, recording the evidence the master prompt asks for per request. Skipped unless ``SOLIDCRAFT_CLI`` names the
binary; the report lands in ``OSCAR_ACCEPTANCE_OUT`` (else the test's own folder)::

    SOLIDCRAFT_CLI="C:/Program Files/SolidCraft/solidcraft-cli.exe" \\
        OSCAR_ACCEPTANCE_OUT=out/acceptance pytest tests/test_acceptance_headless.py -v

The scripts are what a doctrine-following model would send, so a green run proves the pipeline — the tools the
session offers, the commands SolidCraft itself executes, results relayed, the doctrine block sent as ``system`` —
not the model's judgement (that is the live run, and the ``OSCAR_REAL_MODEL`` mode, of the plan's Phase 3).
"""

import os
import sys
import unittest

import pytest

from support import acceptance
from test_acp_e2e import AgentCase

CLI = os.environ.get("SOLIDCRAFT_CLI", "")
pytestmark = pytest.mark.requires_solidcraft


@unittest.skipUnless(CLI and os.access(CLI, os.X_OK), "set SOLIDCRAFT_CLI to a solidcraft-cli binary to run this")
class AcceptanceTest(AgentCase):
    def test_the_twelve_requests(self):
        agent = self.agent()
        self.sign_in(agent)
        out_dir = os.environ.get("OSCAR_ACCEPTANCE_OUT") or os.path.join(self.home, "acceptance")
        rows: list[dict] = []
        for scenario in acceptance.scenarios_for(self.home):
            with self.subTest(request=scenario.request):
                row = acceptance.run_scenario(self, agent, CLI, scenario, self.home)
                rows.append(row)
        json_path, md_path = acceptance.write_report(rows, out_dir)
        print(f"\nacceptance report: {md_path}")
        self.assertEqual([r["status"] for r in rows], ["pass"] * len(rows),
                         "every request answered with its evidence recorded")


if __name__ == "__main__":
    sys.exit(unittest.main())
