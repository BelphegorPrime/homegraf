"""Exercise production branch-protection reconciliation on a new scratch repository."""

import argparse
import os
import re
import sys
import tempfile
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bootstrap"))
from hgboot.branch_protection import BranchProtection
from hgboot.config import Config
from hgboot.http import Unreachable, request
from hgboot.state import State
from hgboot.steps import StepError

SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
REPOSITORY = re.compile(rf"{SEGMENT}/factory-smoke-[A-Za-z0-9_.-]+")


class Refusal(Exception):
    pass


class CheckFailure(Exception):
    pass


class _CheckAbort(Exception):
    """Signals a check failure; carries the exit code."""

    def __init__(self, code):
        self.code = code


def http(method, url, **kwargs):
    try:
        return request(method, url, timeout=15, redirect=False, **kwargs)
    except HTTPException:
        raise Unreachable("Forgejo sent an incomplete or invalid HTTP response") from None


def call(method, url, token, *expected, body=None):
    response = http(method, url, headers={"Authorization": f"token {token}"}, body=body)
    if response.status not in expected:
        raise CheckFailure(f"{method} {urlsplit(url).path}: HTTP {response.status}")
    return response


def login(api, token):
    user = call("GET", api + "/user", token, 200).json()
    name = user.get("login") if isinstance(user, dict) else None
    if not isinstance(name, str) or not re.fullmatch(SEGMENT, name):
        raise Refusal("Forgejo did not return a usable token login")
    return name


def snapshot(rules_url, token):
    rules = call("GET", rules_url, token, 200).json()
    if not isinstance(rules, list):
        raise CheckFailure("branch protection response is not a list")
    return rules


def reconcile(url, repository, branch, operator_login, agent_login, operator_token, rules_url, seed):
    desired = {
        "rule_name": branch,
        "enable_push": True,
        "enable_push_whitelist": True,
        "push_whitelist_usernames": [operator_login],
        "enable_merge_whitelist": True,
        "merge_whitelist_usernames": [agent_login],
    }
    cfg = Config(operator_login, "", "", "", "", "", "", "", forgejo_url=url)
    with tempfile.TemporaryDirectory() as tmp:
        state = State(Path(tmp) / "state.json")
        protection = BranchProtection(cfg, state, repository, token=operator_token, agent_login=agent_login, http=http)
        os.environ["HGBOOT_QUIET"] = "1"
        first = None
        for action in ("updated", "unchanged"):
            if protection.reconcile().action != action:
                raise CheckFailure(f"expected reconcile action {action}")
            rules = snapshot(rules_url, operator_token)
            if len(rules) != 1 or any(rules[0].get(key) != value for key, value in desired.items()):
                raise CheckFailure("expected one exact default rule with operator push and agent merge whitelists")
            for key in ("enable_status_check", "status_check_contexts"):
                if rules[0].get(key) != seed.get(key):
                    raise CheckFailure(f"reconcile changed {key}")
            if first is not None and rules != first:
                raise CheckFailure("complete protection snapshot changed on second reconcile")
            first = rules
        # Read-only probe slot for the next slice goes here.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forgejo-url", required=True)
    parser.add_argument("--repo", required=True, metavar="OWNER/factory-smoke-NAME")
    parser.add_argument("--confirm-scratch", required=True, metavar="OWNER/factory-smoke-NAME")
    parser.add_argument("--keep", action="store_true", help="keep the scratch repository after the run")
    args = parser.parse_args()
    repository = args.repo
    if repository != args.confirm_scratch or not REPOSITORY.fullmatch(repository):
        parser.error("repo and confirmation must name the same safe OWNER/factory-smoke-NAME repository")
    operator_token, agent_token = (os.environ.get(key) for key in ("OPERATOR_TOKEN", "AGENT_TOKEN"))
    if not operator_token or not agent_token:
        parser.error("OPERATOR_TOKEN and AGENT_TOKEN are required")
    url = args.forgejo_url.rstrip("/")
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username
                 and parsed.password is None and "@" not in parsed.netloc and not parsed.query and not parsed.fragment
                 and not any(ch.isspace() for ch in url) and not any(token in url for token in (operator_token, agent_token)))
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        parser.error("Forgejo URL must be an HTTP(S) base URL without credentials, query or fragment")

    owner, name = repository.split("/")
    api = url + "/api/v1"
    repo_url = api + "/repos/" + repository
    rules_url = repo_url + "/branch_protections"
    created_id = None

    def redact(text):
        for token in (operator_token, agent_token):
            text = text.replace(token, "[redacted]")
        return text

    def run_check(check_name, check):
        try:
            value = check()
        except Refusal as exc:
            print(f"REFUSE: {exc}", file=sys.stderr)
            raise _CheckAbort(2)
        except (CheckFailure, StepError, Unreachable, ValueError, OSError) as exc:
            print(f"FAIL {check_name}: {redact(str(exc))}", file=sys.stderr)
            raise _CheckAbort(1)
        else:
            print(f"PASS {check_name}")
            return value

    result = 0
    try:
        def reconcile_body():
            nonlocal created_id
            try:
                operator_login = login(api, operator_token)
            except Refusal as exc:
                raise CheckFailure(f"operator: {exc}")
            except (CheckFailure, Unreachable, ValueError, OSError) as exc:
                raise CheckFailure(f"operator: {exc}")
            try:
                agent_login = login(api, agent_token)
            except Refusal as exc:
                raise CheckFailure(f"agent: {exc}")
            except (CheckFailure, Unreachable, ValueError, OSError) as exc:
                raise CheckFailure(f"agent: {exc}")
            if operator_login.casefold() == agent_login.casefold():
                raise CheckFailure("operator and agent must have distinct Forgejo logins")
            if owner.casefold() != operator_login.casefold():
                raise Refusal("repository owner must match the operator login")
            if call("GET", repo_url, operator_token, 200, 404).status == 200:
                raise Refusal("scratch repository already exists")
            created = call("POST", api + "/user/repos", operator_token, 201, 409,
                           body={"name": name, "private": True, "auto_init": True})
            if created.status == 409:
                raise Refusal("scratch repository creation conflicted; nothing will be deleted")
            data = created.json()
            if (not isinstance(data, dict) or type(data.get("id")) is not int or data["id"] <= 0
                    or str(data.get("full_name", "")).casefold() != repository.casefold()):
                raise CheckFailure("Forgejo did not confirm creation of the requested repository")
            created_id = data["id"]
            branch = data.get("default_branch")
            if not isinstance(branch, str) or not branch.strip():
                raise CheckFailure("Forgejo did not report the default branch")
            call("PUT", repo_url + "/collaborators/" + quote(agent_login, safe=""), operator_token, 204,
                 body={"permission": "write"})
            seed = call("POST", rules_url, operator_token, 201, body={"rule_name": branch, "enable_push": True}).json()
            reconcile(url, repository, branch, operator_login, agent_login, operator_token, rules_url, seed)

            # Follow-up live probes belong here, before scratch cleanup.
            return 0

        result = run_check("reconcile", reconcile_body)
    except _CheckAbort as exc:
        result = exc.code

    finally:
        if created_id is not None and not args.keep:
            try:
                current = call("GET", repo_url, operator_token, 200, 404)
                if current.status == 200:
                    data = current.json()
                    if not isinstance(data, dict) or data.get("id") != created_id:
                        raise CheckFailure("scratch repository identity changed; refusing deletion")
                    call("DELETE", repo_url, operator_token, 204)
            except (CheckFailure, Unreachable, ValueError, OSError) as exc:
                print(f"FAIL cleanup: {redact(str(exc))}", file=sys.stderr)
                result = 1

    return result


if __name__ == "__main__":
    sys.exit(main())
