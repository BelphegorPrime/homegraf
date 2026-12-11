# homegraf

A live map of the homelab: machines, Komodo stacks, containers, domains and the platform services behind them, in several views (catalog, hosting, network, request path, dependencies, platform, status). Everything is generated from the repository your homelab is defined in and updates itself on every push; the live state comes from Komodo.

One container: Hono serves the API and the built React app, and runs `infra/graph/build.py` of your repository (a copy of it is in `seed/`) against a read-only checkout of it, mounted at `/repo`.

## Data

| Source | Gives |
| --- | --- |
| `inventory/servers.yaml`, `stacks.yaml` | machines, stacks, which stack runs where |
| `stacks/*/compose*.yaml` | containers, images, published ports, `depends_on` |
| `stacks/*/ingress.yaml`, `external/ingress.yaml` | domains and the container or appliance behind each |
| `inventory/npm-hosts.yaml` | snapshot of the NPM hosts made by hand; refresh with `python3 infra/graph/npm_snapshot.py` (read-only, uses `infra/secrets/npm.env`) |
| `inventory/network.yaml` | hand-kept layer: Proxmox and the LXCs, machines outside Komodo, annotations; its ISP, router and switch placeholders show only while the UniFi source below is off |
| UniFi controller (`infra/graph/unifi.py`) | the network layer: internet connections, gateway, switches and access points with the port each hangs on, VLANs and WLANs, and the switch port or access point of every machine the repository knows by address; read-only, every few minutes |
| Komodo API (`ListStacks`, `ListServers`) | live state, pushed to the browser over SSE |

Dependencies between stacks are inferred from environment values that name another stack's domain or `<server>:<port>`; they are drawn dashed. Add anything else as a `links:` entry in `inventory/network.yaml`.

## Public exposure

A service counts as public when the graph builder finds a reason for it: its ingress manifest has a `proxy.public` block, which also names the paths, the methods and the client networks of `allow_cidrs`, or its domain matches no `allowed_domains` pattern of the certificate issuers in `inventory/ingress.yaml`, so a publicly trusted certificate can be issued for that name (then the whole host is reachable and the methods are unknown).

The Catalog marks such a tile with a `public` badge: plain outline when only the listed paths are exposed, in the warning colour when the whole host is (hover shows the domains). Its **Public only** checkbox narrows the tiles to those services; the same checkbox in the **Request path** view drops every domain, route and target that is not public. The detail panel lists, per exposed domain, the paths (or `whole host`), the methods and the source allowlist (`any address` when the proxy lets in everything).

**New app.** The form's **Expose publicly (selected paths only)** step (below the routing options, so it needs HTTPS through NPM) sends `public` with the paths, the allowed methods and the source: any address, GitHub's webhooks or networks you list. It warns that only these paths are reachable from the internet and that the app's UI is not exposed, and it refuses `/` or `/*` before sending, since that would expose the whole host. A user with `hosts:expose` also sees **Make the whole host public (no path restriction)**; it needs a separate confirmation that the whole app, including its login page, is reachable, and it excludes the path list.

## Run

Two workflows publish the app image after their checks succeed:

| Workflow | Image on a push to `main` | Platforms |
| --- | --- | --- |
| [Primary Forgejo](../.forgejo/workflows/image.yaml) | `git.szb.marcel.codes/marcel/homegraf:main` | `linux/amd64` |
| [GitHub mirror](../.github/workflows/image.yaml) | `ghcr.io/belphegorprime/homegraf:main` | `linux/amd64`, `linux/arm64` |

Both workflows test, build and scan pull requests without publishing an image. Forgejo also smoke-tests the built app image. A successful push to `main` publishes the moving `:main` tag and a commit-specific `:sha-<commit>` tag. The maintainer release procedure is separate.

Inspect these manifests without pulling or pushing images:

```bash
docker buildx imagetools inspect git.szb.marcel.codes/marcel/homegraf:main
docker buildx imagetools inspect ghcr.io/belphegorprime/homegraf:main
```

Use existing read-only registry authentication if an inspect or pull requires it.

`compose.yaml` defaults `HOMEGRAF_IMAGE` to `ghcr.io/belphegorprime/homegraf:main`; deployment can pin a version tag or override `HOMEGRAF_IMAGE` to any registry image. No anonymous pulls are promised; pull from the registry that holds the image you want to run.

How to start it alone, and which environment turns on what, is in the [README](../README.md#run-the-image). The all-in-one stack in [stack.md](stack.md) runs it together with Forgejo, Komodo, Infisical and the proxy.

In a homelab that Komodo deploys, homegraf is a stack like any other: the compose file names the image with a fixed version tag, and the repository checkout it reads can be Komodo's own clone on the server (`<periphery-root>/data/komodo/repos/<repo>`), which `update-all` refreshes on each push. A new version is a change of the tag.

## UniFi

With `UNIFI_URL`, `UNIFI_USER` and `UNIFI_PASSWORD` (Infisical) the server reads the local UniFi OS controller (UDM SE) through `infra/graph/unifi.py` and hands the snapshot to the graph builder, which replaces the placeholders of `inventory/network.yaml`. The account only needs to read (a local user with the read-only role). The script logs in, reads devices, networks, WLANs and clients, and logs out; of the clients it keeps counts per device and, for the machines the repository knows by address, the switch port or access point. No client names, no MAC addresses of other clients, no WLAN passwords. The answer is kept five minutes; if a read fails the last good one is used for up to an hour, then the map falls back to the placeholders. The header shows `UniFi live` or `UniFi unavailable` (hover for the reason). The state each device reports (connected, offline, updating …) is its health on the map, like a stack's: an access point or switch that drops off turns red and appears in the **Status** tab.

The controller's certificate is self-signed, so it is not verified; set `UNIFI_FINGERPRINT` (SHA-256 of the certificate) to pin it instead. Guests of a hand-kept host (the LXCs of the Proxmox host in `machine_uplinks`) stay on that host, not on the switch port they share with it.

## Develop

```bash
cd app && npm ci
REPO_DIR=../seed npm run dev:server  # (tools and data in one folder: TOOLS_DIR is unset) API on :8080; the seed is a small sample repository, or point REPO_DIR at your own checkout
npm run dev:web                      # Vite with /api proxied to :8080
npm run typecheck && npm test
```

The interface uses Tailwind CSS 4 and [shadcn/ui](https://ui.shadcn.com) (Base UI, preset `b2BWxfZkg`: `base-nova`, base colour mist, green primary, Geist Mono, Lucide icons). `components.json` holds the preset; the components live in `src/web/components/ui/` and belong to this repository, add more with `npx shadcn@latest add <name>` and pin the versions it installs in `package.json` like the others. The theme tokens and the app's own classes (graph cards, status colours, the New app layout) are in `src/web/index.css`; light and dark follow the system until the toggle in the header is used.

The tools the app runs are in `seed/infra/` and `seed/homelab.py`, listed in [`TOOLS`](../TOOLS); they are developed here (see [CONTRIBUTING.md](../CONTRIBUTING.md)). The app's tests (`npm test`) and the type check run on both forges for every pull request: Forgejo ([image.yaml](../.forgejo/workflows/image.yaml)) and GitHub ([image.yaml](../.github/workflows/image.yaml)). PRs run tests and build/scan but do not publish on either forge; publishing happens only on push to `main` or on a tag.

## Where things are developed

This repository is the home of the app: `app/` and this file are developed and changed here, and both Forgejo ([image.yaml](../.forgejo/workflows/image.yaml)) and GitHub ([image.yaml](../.github/workflows/image.yaml)) build, scan and publish the image from it. The README, the license, the all-in-one `compose.yaml`, the bootstrap, the scripts and the workflows are here too.

Pull requests run tests and build/scan on both forges but publish nothing; publishing happens only on push to `main` or on a tag. The default registry stays `ghcr.io/belphegorprime/homegraf` until a Forgejo image has been pulled and run; any switch of the default belongs to a separate ticket.

The tools in `seed/` (`homelab.py`, `infra/graph`, `infra/homelab`, `infra/infisical`, `infra/ingress-controller`, `infra/stackctl`, `infra/komodo/...`, the list is [`TOOLS`](../TOOLS)) are the initial content of a new installation's own infrastructure repository, and the app calls them (`homelab.py <command> --json`, the graph builder). They are developed here: a new template, a change to the wizard or to the graph builder comes with the change to the app that shows it. **Exposed in two ways.** The image carries the paths of `TOOLS` in `/opt/homegraf` (`TOOLS_DIR`) and puts `homelab.py` on the `PATH`, so `docker exec -it homegraf homelab.py status` runs the tools of that image's version. The Docker invocation selects the registry: `docker run --rm -it -v "$PWD":/repo ghcr.io/belphegorprime/homegraf homelab.py ...` uses the image pulled from GHCR. The seeded `./homelab.py` command (`seed/homelab.py`) runs the local checkout's tool and does not itself select an app image. In-container `homelab.py` uses the image's bundled tool. They work on the repository named by `HOMELAB_ROOT` (default `/repo`, the read-only checkout; a clone you mount is writable and can take a pull request), not on the folder they sit in; the app calls them the same way, so the app and its tools are always one version. The paths of [`TOOLS-INPLACE`](../TOOLS-INPLACE) are also taken by the author's homelab repository from a tag, with `infra/tools/update-tools.sh`, to the same paths there, because its servers, Komodo and CI use those files in place; it records the tag and a hash of the files in a lock and lets CI fail when a file differs. The skeleton around the tools (`seed/inventory`, `seed/stacks`, `seed/README.md`) is not exposed.

`scripts/check-seed.sh` refuses private addresses and home folders in the tools and runs their tests from an empty copy of `seed/`; the tools stay generic, and what is specific to one installation lives in `inventory/`.

The contract between the two: the app depends on the commands and the JSON they print (`addons`, `templates`, `removable`, `stacks`, `hosts`, `new-app --print-compose`, the job commands) and on the graph builder's output. A change on either side keeps the other working, or raises the version of the app in the same step.
