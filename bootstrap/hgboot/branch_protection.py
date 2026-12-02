"""Reconcile whitelists on the existing default-branch protection rule.
Pushes are restricted to the operator and merges to the agent. The status-check fields belong to ``factory_ci.py``
and are never sent from here.
"""
from __future__ import annotations
from dataclasses import dataclass
from urllib.parse import quote
from .factory_ci import _repository
from .http import Unreachable, request
from .steps import StepError, log, warn
STEP = "branch-protection"
# TODO(check task): Forgejo 17.0.2 swagger has no force-push or deletion field; ticket #394 verifies
NO_FORCE_PUSH_FIELDS: dict = {}
@dataclass(frozen=True)
class ProtectionResult:
    branch: str
    action: str
    operator: str
    agent: str
class BranchProtection:
    """Reconcile the protection of the default branch of one explicit repository."""

    def __init__(self, cfg, state, repository, *, token: str, agent_login: str, http=request, step: str = STEP):
        self.cfg, self.state, self.http, self.step = cfg, state, http, step
        self.repository = _repository(repository)
        if not token:
            raise StepError("branch protection needs the operator's Forgejo token")
        if not agent_login:
            raise StepError("branch protection needs the login of the agent user")
        self.token = token
        self.agent_login = agent_login
        self.api = cfg.forgejo_url.rstrip("/") + "/api/v1"

    def _headers(self) -> dict:
        return {"Authorization": f"token {self.token}"}

    def _redact(self, value: str) -> str:
        return value.replace(self.token, "[redacted]") if self.token else value

    def _fail(self, message: str) -> StepError:
        return StepError(self._redact(message))

    def _reason(self, response) -> str:
        try:
            data = response.json()
        except ValueError:
            return ""
        if not isinstance(data, dict):
            return ""
        message = data.get("message") or data.get("error") or ""
        return " ".join(self._redact(str(message)).split())[:200] if message else ""

    def _call(self, method: str, path: str, *, body=None, what: str):
        try:
            response = self.http(method, self.api + path, body=body, headers=self._headers())
        except Unreachable as exc:
            raise self._fail(f"{what}: Forgejo is unreachable ({self._redact(str(exc))})") from None
        if not response.ok:
            reason = self._reason(response)
            detail = f": {reason}" if reason else ""
            raise self._fail(f"{what}: Forgejo answered {response.status}{detail}")
        return response

    def _json(self, response, what: str):
        try:
            return response.json()
        except ValueError:
            raise self._fail(f"{what}: Forgejo did not answer with JSON") from None

    def _operator(self) -> str:
        what = "reading the owner of the operator token"
        data = self._json(self._call("GET", "/user", what=what), what)
        login = data.get("login") if isinstance(data, dict) else None
        if not isinstance(login, str) or not login:
            raise self._fail(f"{what}: Forgejo did not name the user")
        if login.lower() == self.agent_login.lower():
            message = (f"the operator token belongs to {login} and the agent user is {self.agent_login}: the "
                       "factory refuses to protect a shared identity, because a push whitelist that holds the "
                       "operator holds the agent too")
            warn(self.step, self._redact(message))
            raise self._fail(message)
        return login

    def _default_branch(self) -> str:
        what = f"{self.repository}: reading the default branch"
        data = self._json(self._call("GET", f"/repos/{self.repository}", what=what), what)
        branch = data.get("default_branch") if isinstance(data, dict) else None
        if not isinstance(branch, str) or not branch.strip():
            raise self._fail(f"{self.repository}: Forgejo names no default branch, refusing to guess")
        return branch

    def _rule(self, branch: str) -> dict | None:
        what = f"{self.repository}: reading branch protections"
        protections = self._json(self._call("GET", f"/repos/{self.repository}/branch_protections", what=what), what)
        if isinstance(protections, dict):
            protections = protections.get("branch_protections") or []
        if not isinstance(protections, list):
            raise self._fail(f"{what}: Forgejo did not answer with a list")
        for protection in protections:
            if isinstance(protection, dict) and (protection.get("rule_name") or protection.get("branch_name")) == branch:
                return protection
        return None

    def reconcile(self) -> ProtectionResult:
        operator = self._operator()
        log(self.step, self._redact(f"{self.repository}: operator {operator}, agent {self.agent_login}"))
        branch = self._default_branch()
        rule = self._rule(branch)
        if rule is None:
            raise self._fail(f"{self.repository}: the required-checks step has not created the protection on "
                             f"{branch} yet")
        desired = self._desired(operator)
        if self._differs(rule, desired):
            name = rule.get("rule_name") or rule.get("branch_name")
            path = f"/repos/{self.repository}/branch_protections/{quote(str(name), safe='')}"
            self._call("PATCH", path, body=desired, what=f"{self.repository}: updating protection on {branch}")
            read_back = self._json(self._call("GET", path, what=f"{self.repository}: reading protection on {branch}"),
                                   f"{self.repository}: reading protection on {branch}")
            differing = self._differing_keys(read_back, desired)
            if differing:
                raise self._fail(f"{self.repository}: the read-back of the protection on {branch} differs from what "
                                 f"was written: {', '.join(differing)}")
            action = "updated"
        else:
            action = "unchanged"
        log(self.step, self._redact(f"{self.repository}: protection on {branch} {action}"))
        return ProtectionResult(branch, action, operator, self.agent_login)

    def _desired(self, operator: str) -> dict:
        return {"enable_push": True, "enable_push_whitelist": True, "push_whitelist_usernames": [operator],
                "enable_merge_whitelist": True, "merge_whitelist_usernames": [self.agent_login],
                **NO_FORCE_PUSH_FIELDS}

    @staticmethod
    def _differing_keys(rule: dict, desired: dict) -> list[str]:
        return [key for key, value in desired.items() if not isinstance(rule, dict) or rule.get(key) != value]

    @classmethod
    def _differs(cls, rule: dict, desired: dict) -> bool:
        return bool(cls._differing_keys(rule, desired))
