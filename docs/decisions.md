# Decisions

Binding operator decisions. Agents read this before asking the operator; a question answered here is not asked again. Newest first.

## Branch protection: only the agent may merge, the operator merge is denied (2026-12-06, #443, policy #77)
The whitelists of #77 stay as they are: the merge whitelist holds only the agent login. The live smoke's check g expects an operator API merge to be denied (HTTP 403/405), the pull request to stay unmerged and the default-branch SHA to stay unchanged. Do not widen permissions or ask again whether the operator should be able to merge.

## PACKAGES_TOKEN needs no further identity or scope check (2026-12-06, #423, #435; decided on #422, #433, #434)
Run 589 published through the `PACKAGES_TOKEN` fallback and the operator accepted the token as it is. Do not ask again about the issuing account, username or scope, and record the credential without a verification claim.

## ForgeHands agents template pinned to 1.0.0-rc.6 (2026-12-06, #436, #437)
The seeded agents template uses `ghcr.io/belphegorprime/forgehands:1.0.0-rc.6`, not `1.0.0-rc.1`. The rc.2 to rc.6 changes only add optional settings, with no renames; the docs document rc.6.

## Disposable Forgejo is reached as docker:3999 (2026-12-06, #443, #446)
Agents reach Docker over TCP (`DOCKER_HOST=tcp://docker:2376`). A disposable Forgejo is published inside the Docker daemon without a host address and reached as `http://docker:3999`; the `dind` service has no host port mapping.

## Docker-in-Docker PR job accepted, image pinned by digest (2026-12-01, #398)
Runner exposure to the privileged DinD service from PR jobs is accepted: the repository is private and pull requests come only from the agent users and the operator, never from forks. The job must not run for fork pull requests and publishes no ports. `docker:29.9.2-dind` is pinned by digest, with the tag kept in a comment.

## Branch protection on main with an agent merge whitelist (2026-11-30, #77)
Required pull request and the existing required status checks stay; no force push and no branch deletion. The push whitelist is the operator only and the merge whitelist is the agent user. A shared identity between agent and operator is refused, and the protection is on by default with a visible opt-out step. Do not widen the push whitelist to make API merges work.

## Git global config is cleaned, not hand-edited (2026-12-02, #429)
A URL rewrite that an agent wrote into the shared Git global config broke clone. Global Git config lives in a host folder that `git-config-guard` cleans every minute: give credentials per command.

## PACKAGES_TOKEN and PACKAGES_USERNAME are user-level secrets (2026-11-23, #319)
Set as the Actions secret `PACKAGES_TOKEN` and the variable `PACKAGES_USERNAME=marcel` at user level, so every repository of `marcel` uses the same names. The token carries package read/write rights only.
