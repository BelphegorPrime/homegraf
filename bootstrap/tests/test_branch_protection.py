import shutil
import tempfile
import unittest

from hgboot.branch_protection import BranchProtection
from hgboot.state import State
from hgboot.steps import StepError

from .fakes import Server
from .helpers import config

REPO = "owner/infrastructure"
OPERATOR = "op"
AGENT = "forgehands"
TOKEN = "tok"
MISSING_RULE = "required-checks step has not created the protection on trunk yet"


class FakeProtectionForgejo:
    """The read endpoints of the branch protection step, on a real loopback server; writes are only recorded."""

    def __init__(self):
        self.operator = OPERATOR
        self.default_branch = "trunk"
        self.protections: list[dict] = []
        self.writes: list[tuple] = []
        self.requests: list[str] = []

    def __call__(self, req):
        path, _, _query = req.path.partition("?")
        self.requests.append(path)
        if req.method in ("PATCH", "POST"):
            self.writes.append((req.method, path, req.json))
            return 200, {}
        if path == "/api/v1/user":
            return 200, {"login": self.operator}
        if path == f"/api/v1/repos/{REPO}":
            repo = {"full_name": REPO}
            if self.default_branch is not None:
                repo["default_branch"] = self.default_branch
            return 200, repo
        if path == f"/api/v1/repos/{REPO}/branch_protections":
            return 200, self.protections
        return 404, {"message": f"unexpected {req.method} {path}"}


class ProtectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.fake = FakeProtectionForgejo()
        self.srv = Server(self.fake)
        self.addCleanup(self.srv.close)
        self.cfg = config(tmp=self.tmp, forgejo_url=self.srv.url)
        self.state = State(f"{self.tmp}/state.json")

    def protection(self, **over):
        args = dict(token=TOKEN, agent_login=AGENT)
        args.update(over)
        return BranchProtection(self.cfg, self.state, REPO, **args)


class IdentityTests(ProtectionTest):
    def test_shared_identity_refuses_and_writes_nothing(self):
        self.fake.operator = "Agent"
        with self.assertRaises(StepError) as ctx:
            self.protection(agent_login="agent").reconcile()
        message = str(ctx.exception)
        self.assertIn("Agent", message)
        self.assertIn("agent", message)
        self.assertIn("shared", message)
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.fake.requests, ["/api/v1/user"])
        self.assertNotIn(f"/api/v1/repos/{REPO}", self.fake.requests)
        self.assertNotIn(f"/api/v1/repos/{REPO}/branch_protections", self.fake.requests)

    def test_distinct_identity_passes_the_check(self):
        with self.assertRaises(StepError) as ctx:
            self.protection().reconcile()
        self.assertIn(MISSING_RULE, str(ctx.exception))
        self.assertNotIn("shared", str(ctx.exception))


class LookupTests(ProtectionTest):
    def test_missing_default_branch_refuses(self):
        self.fake.default_branch = None
        with self.assertRaises(StepError) as ctx:
            self.protection().reconcile()
        self.assertIn("refusing to guess", str(ctx.exception))
        self.assertEqual(self.fake.writes, [])

    def test_missing_rule_refuses(self):
        with self.assertRaises(StepError) as ctx:
            self.protection().reconcile()
        self.assertIn(MISSING_RULE, str(ctx.exception))
        self.assertEqual(self.fake.writes, [])

    def test_rule_for_another_branch_is_not_taken(self):
        self.fake.protections = [{"rule_name": "other"}]
        with self.assertRaises(StepError) as ctx:
            self.protection().reconcile()
        self.assertIn(MISSING_RULE, str(ctx.exception))
        self.assertEqual(self.fake.writes, [])

    def test_explicit_repository_only(self):
        with self.assertRaises(ValueError):
            BranchProtection(self.cfg, self.state, "nonsense", token=TOKEN, agent_login=AGENT)
        with self.assertRaises(StepError):
            self.protection().reconcile()
        for path in self.fake.requests:
            self.assertNotEqual(path, "/api/v1/user/repos")
            self.assertFalse(path.startswith("/api/v1/repos/search"), path)
            self.assertFalse(path.startswith("/api/v1/orgs"), path)

    def test_rule_is_found_by_rule_name(self):
        self.fake.protections = [{"rule_name": "trunk"}]
        with self.assertRaises(NotImplementedError):
            self.protection().reconcile()
        self.assertEqual(self.fake.writes, [])


if __name__ == "__main__":
    unittest.main()
