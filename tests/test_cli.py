"""The terminal commands, run as a person (or SolidCraft's "sign in with a code" hint) would: ``login --device``,
``login`` with the browser, ``login --api-url``, ``status``, ``logout``; and a sign-in made here is used by the ACP
agent in another process."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from support.acp_client import AcpProcess
from test_acp_e2e import AgentCase


class CliTest(AgentCase):
    def setUp(self):
        super().setUp()
        self.env.update({"OSCAR_CREDENTIAL_STORE": "file",
                         "OSCAR_CREDENTIAL_FILE": os.path.join(self.home, "credentials.json")})
        self.marker = os.path.join(self.env["ORIGINSHAPE_HOME"], "oscar-solidcraft", "signed-in.json")

    def cli(self, *args: str, env: dict | None = None, timeout: float = 30) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "oscar_solidcraft", *args], capture_output=True, text=True,
                              env=env or self.env, timeout=timeout)

    def assert_no_secret(self, *texts: str) -> None:
        with self.fake.lock:
            secrets = list(self.fake._access) + list(self.fake._refresh) + [d.device_code
                                                                           for d in self.fake.devices.values()]
        for secret in secrets:
            for value in texts:
                self.assertNotIn(secret, value)

    def test_device_login_status_and_logout(self):
        self.fake.device_interval, self.fake.device_auto, self.fake.enforce_interval = 1, "approve", False
        login = self.cli("login", "--device")
        self.assertEqual(login.returncode, 0, login.stderr)
        code = next(iter(self.fake.devices))
        self.assertIn(code, login.stdout)
        self.assertIn(f"{self.fake.url}/device", login.stdout)
        self.assertIn("Signed in as ada@example.com (42.5 credits).", login.stdout)
        with open(self.marker, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"api_url": self.fake.url, "signed_in_at": mock.ANY})
        self.assertEqual(next(iter(self.fake.grants.values())).client_id, "oscar-solidcraft")

        status = self.cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("Signed in as: ada@example.com", status.stdout)
        self.assertIn("Credits:      42.5 credits", status.stdout)
        self.assertIn(f"Server:       {self.fake.url} (OSCAR_API_URL)", status.stdout)
        self.assertIn(f"file {os.path.join(self.home, 'credentials.json')}", status.stdout)
        self.fake.set_client(latest="0.3.0")
        self.assertIn("Update:       0.3.0 is available: uv tool upgrade oscar-solidcraft", self.cli("status").stdout)

        logout = self.cli("logout")
        self.assertEqual((logout.returncode, logout.stdout.strip()), (0, "Signed out of OriginShape."))
        self.assertFalse(os.path.exists(self.marker))
        self.assertTrue(all(g.revoked for g in self.fake.grants.values()))
        after = self.cli("status")
        self.assertEqual(after.returncode, 1)
        self.assertRegex(after.stdout, r"Signed in:\s+no \(run: oscar-solidcraft login\)")
        self.assert_no_secret(login.stdout, login.stderr, status.stdout, logout.stdout, after.stdout)

    def test_browser_login_then_the_agent_uses_it(self):
        login = self.cli("login")
        self.assertEqual(login.returncode, 0, login.stderr)
        self.assertIn("Opening your browser to sign in to OriginShape...", login.stdout)
        self.assertIn("Signed in as ada@example.com", login.stdout)
        with open(self.browser_log, encoding="utf-8") as f:
            self.assertEqual(json.loads(f.readline())["result_page"],
                             f"{self.fake.url}/device/done?app=solidcraft&result=signed-in")
        with AcpProcess(self.env) as agent:   # another process, same stored sign-in
            agent.initialize()
            created = agent.new_session()
            self.assertIn("sessionId", created.get("result", {}), created)
            self.finish(agent)
        self.assert_no_secret(login.stdout, login.stderr)

    def test_the_server_can_be_chosen_and_must_be_safe(self):
        env = {k: v for k, v in self.env.items() if k != "OSCAR_API_URL"}
        bad = self.cli("login", "--api-url", "http://evil.example.com", env=env)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("must use https://", bad.stderr)
        self.fake.device_interval, self.fake.device_auto, self.fake.enforce_interval = 1, "approve", False
        good = self.cli("login", "--device", "--api-url", self.fake.url + "/", env=env)
        self.assertEqual(good.returncode, 0, good.stderr)
        # another server than OriginShape's own: said plainly before anything is sent there
        self.assertIn(f"Warning: you are signing in to {self.fake.url.split('://')[1]}, not OriginShape", good.stderr)
        self.assertIn("Only continue if you trust it.", good.stderr)
        status = self.cli("status", env=env)
        self.assertIn(f"Server:       {self.fake.url} (saved with login --api-url)", status.stdout)

    def test_help_and_unknown_commands(self):
        helped = self.cli("--help")
        self.assertEqual(helped.returncode, 0)
        self.assertIn("login", helped.stdout)
        self.assertEqual(self.cli("frobnicate").returncode, 2)


if __name__ == "__main__":
    unittest.main()
