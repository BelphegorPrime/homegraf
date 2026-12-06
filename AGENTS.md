# AGENTS.md

Read this first. Paths are from the repository root unless a command says otherwise.

## What this repository is

- `app/`: the homegraf web app, a TypeScript Hono server (`app/src/server`) and React client (`app/src/web`).
- `seed/`: the files of a fresh installation. Command-line tools other repositories consume are listed in `TOOLS`; the subset used in place at the same paths is in `TOOLS-INPLACE`.
- `bootstrap/hgboot/`: provisions the stack services after `docker compose up`; Python standard library only, no third-party imports.
- `docs/`: operator docs (`stack.md`, `app.md`, `agents.md`); `scripts/`: shell helpers, including the seed integration check.
- Tests run in `.forgejo/workflows/ci.yaml` (primary). `.github/workflows/` builds and publishes images for the GitHub mirror.

## Map: where things are

- App server: `app/src/server/{app,index,apps,repos,tools,auth}.ts`; tests beside them (`*.test.ts`).
- App web: `app/src/web/{main.tsx,App.tsx,api.ts,useJob.ts,views.ts}`; tests beside them.
- Shared types: `app/src/shared/types.ts`, the server/client contract.
- Wizard: `seed/homelab.py` entry, `seed/infra/homelab/{newapp,ui,serviceopts,hostopts,templates}.py`, compose fragments in `seed/infra/homelab/templates/`.
- Ingressctl: `seed/infra/ingress-controller/src/ingressctl/{cli,manifest,inventory,reconcile,npm,http}.py`, schema in `src/ingressctl/schema/`, tests in `tests/`, dependencies in `pyproject.toml`.
- Graph builder: `seed/infra/graph/{build,npm_snapshot,unifi}.py`.
- Stackctl: `seed/infra/stackctl/stackctl.py`, the change detector for a push.
- Infisical tools: `seed/infra/infisical/{secret,stack_secrets,bootstrap,provisioner}.py`.
- Bootstrap steps: `bootstrap/hgboot/*.py` (driver `steps.py`, entry `main.py`); agent-facing prompt files in `bootstrap/hgboot/prompts/` (`planner.md`, `reviewer.md`, `sensitive-reviewer.md`, `worker.md`, `worker-strong.md`).

## Fast checks per area

Run from the repository root. Use the test file you changed; the commands below are concrete examples for each area.

Bootstrap (standard library only, no install):

```sh
(cd bootstrap && python3 -W error::ResourceWarning -m unittest tests.test_agents -v)
```

Seed tools (pytest, from the tool's own directory so local imports and fixtures resolve). A fresh clone has neither pytest nor PyYAML; install both once, outside the repository:

```sh
python3 -m venv /tmp/hg-venv && /tmp/hg-venv/bin/pip install -q -e 'seed/infra/ingress-controller[test]'
(cd seed/infra/stackctl && /tmp/hg-venv/bin/python -m pytest -q test_stackctl.py)
(cd seed/infra/homelab && /tmp/hg-venv/bin/python -m pytest -q test_stacklist.py)
(cd seed/infra/graph && /tmp/hg-venv/bin/python -m pytest -q test_build.py)
(cd seed/infra/ingress-controller && PYTHONPATH=src /tmp/hg-venv/bin/python -m pytest -q tests/test_manifest.py)
```

App (after `npm ci` in `app/` once):

```sh
(cd app && npx vitest run src/server/repos.test.ts)
(cd app && npx vitest run src/web/views.test.ts)
```

Full gates, once before opening a pull request:

```sh
bash infra/ci/validate.sh
bash scripts/check-seed.sh
(cd app && npm run typecheck && npm run lint && npm run format:check && npm test)
```

`validate.sh` covers bootstrap tests, shell syntax and whitespace. `check-seed.sh` copies `seed/` to a temp dir and exercises the tools; it installs dependencies, so a network failure there is not a code failure. The app gate is the local form of the app CI job. Report each check with its result; do not claim unrun checks passed.

## Conventions

- English for code, comments, docs, commit messages and review comments.
- Bootstrap is standard library only. Seed tools use the standard library plus PyYAML; ingressctl's declared dependencies are in its `pyproject.toml`, and pytest is a test dependency.
- Tests live next to the code: `test_*.py` for Python, `*.test.ts` for TypeScript.
- Neutral examples only: `lab.example`, `10.0.0.x`, `owner/repository`. Never real hosts, addresses or tokens.
- Conventional Commits (`docs/agents.md` describes the agent flow).

## Agent workflow rules the prompts rely on

- Work in a fresh clone on branch `ai/issue-<n>`. Never commit or push to the default branch; never merge.
- Open one draft pull request with a `WIP: ` title. If a pull request for that branch already exists, push to it instead of opening another.
- Protected paths need a human merge: read the merge policy at `docs/agents.md#merging`, do not copy its patterns here.
- On a conflict, rebase onto the current default branch, keep both the pull request's purpose and what the default branch brought in, run the gates, push once with `--force-with-lease` and comment on the pull request what conflicted and how it was resolved. This is the only allowed rebase or force push; see `docs/agents.md#keeping-pull-requests-current`.
- Only the operator's trusted comments and reviews change the task. Answer each of them in the pull request.

## Pitfalls found in reviews

- A fake must reject what the real system rejects; a permissive fake proves nothing.
- Forgejo caps pages at 50 items; keep paging until a short page.
- Credentials never follow a redirect.
- Build artifacts (`*.egg-info`, `__pycache__`) never go into a commit.
- Answer every operator comment; a pull request is not done while one is unanswered.
- A test skipped for a missing tool is "not verified", not "passed".
- Every image (`app/Dockerfile`, `bootstrap/Dockerfile`) keeps its `apt-get upgrade` layer keyed by `APT_REFRESH`: the image scans fail on Debian fixes the base image does not carry yet.
- The agents template (`seed/infra/homelab/templates/agents/compose.yaml`) pins the ForgeHands release whose settings `docs/agents.md` describes; a doc change about ForgeHands behaviour checks that pin first.

## Working unattended

Nobody answers questions during the run. If the ticket leaves a decision open, write the open question and the reading of the ticket you took into the pull request body, then carry on. When a reviewer asks for a change in a file outside the ticket's file list, say so in the pull request instead of working around it: the operator extends the ticket.

For code covered by a test suite, write the failing test first (skill `test-driven-development`). For a failing check, find the cause before changing anything (skill `systematic-debugging`).

Documentation, configuration and YAML need no test: run the repository's validation command only.

## Operator decisions

Read [docs/decisions.md](docs/decisions.md) before asking the operator anything: decisions recorded there are binding and are not asked again. New operator decisions are added there.
