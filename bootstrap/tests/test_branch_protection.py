import contextlib
import io
import os
import shutil
import tempfile
import unittest
from unittest import mock
from urllib.parse import unquote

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
        self.fail: dict[tuple[str, str], tuple[int, object]] = {}
        self.ignore_patch = False

    def __call__(self, req):
        path, _, _query = req.path.partition("?")
        self.requests.append(path)
        if (req.method, path) in self.fail:
            return self.fail[(req.method, path)]
        if req.method == "PATCH":
            self.writes.append((req.method, path, req.json))
            rule_name = unquote(path.rsplit("/", 1)[-1])
            if not self.ignore_patch:
                for rule in self.protections:
                    if (rule.get("rule_name") or rule.get("branch_name")) == rule_name:
                        rule.update(req.json)
            return 200, {}
        if req.method == "POST":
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
        prefix = f"/api/v1/repos/{REPO}/branch_protections/"
        if req.method == "GET" and path.startswith(prefix):
            rule_name = unquote(path[len(prefix):])
            for rule in self.protections:
                if (rule.get("rule_name") or rule.get("branch_name")) == rule_name:
                    return 200, rule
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
        self.assertEqual(self.protection().reconcile().action, "updated")


class ReconcileTests(ProtectionTest):
    def setUp(self):
        super().setUp()
        self.fake.protections = [{"rule_name": "trunk", "enable_status_check": True,
                                  "status_check_contexts": ["ci / seed (*)", "b"], "enable_push": False}]

    def test_first_run_makes_exactly_one_patch(self):
        result = self.protection().reconcile()
        desired = {"enable_push": True, "enable_push_whitelist": True, "push_whitelist_usernames": ["op"],
                   "enable_merge_whitelist": True, "merge_whitelist_usernames": ["forgehands"]}
        self.assertEqual((result.action, result.operator, result.agent, result.branch),
                         ("updated", "op", "forgehands", "trunk"))
        self.assertEqual(len(self.fake.writes), 1)
        self.assertEqual(self.fake.writes[0], ("PATCH", "/api/v1/repos/owner/infrastructure/branch_protections/trunk", desired))

    def test_status_checks_are_preserved_in_order(self):
        self.protection().reconcile()
        rule = self.fake.protections[0]
        self.assertEqual(rule["status_check_contexts"], ["ci / seed (*)", "b"])
        self.assertIs(rule["enable_status_check"], True)
        self.assertNotIn("status_check_contexts", self.fake.writes[0][2])
        self.assertNotIn("enable_status_check", self.fake.writes[0][2])

    def test_second_run_is_unchanged_and_writes_nothing(self):
        self.protection().reconcile()
        result = self.protection().reconcile()
        self.assertEqual(result.action, "unchanged")
        self.assertEqual(len(self.fake.writes), 1)

    def test_partial_rule_is_completed(self):
        self.fake.protections[0].update(enable_push=True, enable_push_whitelist=True,
                                        push_whitelist_usernames=["op"])
        self.assertEqual(self.protection().reconcile().action, "updated")
        self.assertEqual(len(self.fake.writes), 1)

    def test_agent_on_push_whitelist_is_removed(self):
        self.fake.protections[0].update(push_whitelist_usernames=["op", "forgehands"])
        self.protection().reconcile()
        self.assertEqual(len(self.fake.writes), 1)
        self.assertEqual(self.fake.writes[0][2]["push_whitelist_usernames"], ["op"])

    def test_read_back_mismatch_raises(self):
        self.fake.ignore_patch = True
        with self.assertRaisesRegex(StepError, "read-back"):
            self.protection().reconcile()

    def test_other_branch_rules_are_untouched(self):
        other = {"rule_name": "release"}
        self.fake.protections.append(other.copy())
        self.protection().reconcile()
        self.assertEqual(other, self.fake.protections[1])
        self.assertEqual(len(self.fake.writes), 1)
        self.assertTrue(self.fake.writes[0][1].endswith("/trunk"))

    def test_no_force_push_fields_are_sent(self):
        from hgboot.branch_protection import NO_FORCE_PUSH_FIELDS
        self.assertEqual(NO_FORCE_PUSH_FIELDS, {})
        self.protection().reconcile()
        self.assertEqual(set(self.fake.writes[0][2]), {"enable_push", "enable_push_whitelist",
                         "push_whitelist_usernames", "enable_merge_whitelist", "merge_whitelist_usernames"})


class HardeningTests(ProtectionTest):
    REPO = "owner/infrastructure"
    SECRET = "tok-SECRET-123"

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("HGBOOT_QUIET", None)

    def capture(self, callable_):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            callable_()
        return out.getvalue(), err.getvalue()

    def test_protections_endpoint_error_is_a_step_error(self):
        path = f"/api/v1/repos/{self.REPO}/branch_protections"
        self.fake.fail[("GET", path)] = (500, {"message": "boom"})
        out = io.StringIO()
        with self.assertRaises(StepError) as ctx, contextlib.redirect_stdout(out):
            self.protection(token=self.SECRET).reconcile()
        self.assertIn(
            "[branch-protection] owner/infrastructure: operator op, agent forgehands",
            out.getvalue(),
        )
        self.assertIn("500", str(ctx.exception))
    def test_patch_rejected_is_a_step_error(self):
        path = f"/api/v1/repos/{self.REPO}/branch_protections/trunk"
        self.fake.protections = [{"rule_name": "trunk"}]
        self.fake.fail[("PATCH", path)] = (422, {"message": "nope"})
        out = io.StringIO()
        with self.assertRaises(StepError) as ctx, contextlib.redirect_stdout(out):
            self.protection(token=self.SECRET).reconcile()
        self.assertIn(
            "[branch-protection] owner/infrastructure: operator op, agent forgehands",
            out.getvalue(),
        )
        self.assertIn("422", str(ctx.exception))
    def test_non_list_protections_is_a_step_error(self):
        path = f"/api/v1/repos/{self.REPO}/branch_protections"
        self.fake.fail[("GET", path)] = (200, "oops")
        out = io.StringIO()
        with self.assertRaises(StepError) as ctx, contextlib.redirect_stdout(out):
            self.protection(token=self.SECRET).reconcile()
        self.assertIn(
            "[branch-protection] owner/infrastructure: operator op, agent forgehands",
            out.getvalue(),
        )
        self.assertIn("list", str(ctx.exception))
    def test_unreachable_forgejo_is_a_step_error(self):
        srv = Server(self.fake)
        url = srv.url
        srv.close()
        cfg = config(tmp=self.tmp, forgejo_url=url)
        protection = BranchProtection(cfg, self.state, REPO, token=self.SECRET, agent_login=AGENT)
        with self.assertRaises(StepError) as ctx:
            protection.reconcile()
        self.assertIn("unreachable", str(ctx.exception))
        self.assertNotIn(self.SECRET, str(ctx.exception))

    def test_error_message_redacts_the_token(self):
        self.fake.fail[("GET", "/api/v1/user")] = (500, {"message": "bad token tok-SECRET-123"})
        with self.assertRaises(StepError) as ctx:
            self.protection(token=self.SECRET).reconcile()
        self.assertIn("500", str(ctx.exception))
        self.assertNotIn(self.SECRET, str(ctx.exception))
    def test_user_forbidden_is_a_step_error(self):
        self.fake.fail[("GET", "/api/v1/user")] = (401, {"message": "unauthorized"})
        with self.assertRaises(StepError):
            self.protection(token=self.SECRET).reconcile()
        self.assertEqual(self.fake.requests, ["/api/v1/user"])
    def test_token_is_never_printed(self):
        self.fake.operator = f"owner-{self.SECRET}"
        self.fake.default_branch = f"branch-{self.SECRET}"
        self.fake.protections = [{"rule_name": self.fake.default_branch}]
        p = self.protection(token=self.SECRET)
        out1, err1 = self.capture(p.reconcile)
        out2, err2 = self.capture(p.reconcile)
        for stream in (out1, err1, out2, err2):
            self.assertNotIn(self.SECRET, stream)
        self.assertIn("updated", out1)
        self.assertIn("unchanged", out2)
        for output in (out1, out2):
            self.assertIn("operator owner-[redacted], agent forgehands", output)
            self.assertIn("branch-[redacted]", output)

    def test_reconcile_logs_the_outcome(self):
        self.fake.protections = [{"rule_name": "trunk"}]
        p = self.protection(token=self.SECRET)
        out1, _ = self.capture(p.reconcile)
        out2, _ = self.capture(p.reconcile)
        self.assertIn("[branch-protection]", out1)
        self.assertIn("trunk", out1)
        self.assertIn("updated", out1)
        self.assertIn("unchanged", out2)

    def test_shared_identity_warns_and_hides_token(self):
        self.fake.operator = f"Owner-{self.SECRET}"
        p = self.protection(token=self.SECRET, agent_login=f"owner-{self.SECRET}")
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(StepError) as ctx:
                p.reconcile()
        self.assertIn("[branch-protection] WARNING:", err.getvalue())
        self.assertIn("[redacted]", err.getvalue())
        self.assertNotIn(self.SECRET, out.getvalue())
        self.assertNotIn(self.SECRET, err.getvalue())
        self.assertNotIn(self.SECRET, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
