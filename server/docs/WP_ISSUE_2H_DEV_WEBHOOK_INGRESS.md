# WP-ISSUE-2H — DEV webhook ingress readiness

## Purpose and safety boundary

This work package records a read-only ingress assessment for the existing FEYES DEV deployment. It does not enable the GitHub Gate runtime or change the host, Docker, firewall, proxy, DNS, TLS, or application configuration. No GitHub webhook delivery was sent. No credential values were read or displayed.

## Host and target identity

Assessment host: `FVN-ML-001`.

The intended DEV service is the Compose service `visual-aoi-server-dev` in project `feyes-dev`, currently published as `127.0.0.1:5200 -> container:5000/tcp`. It is attached to Docker's default `bridge` network (`172.17.0.0/16`); observed container address was `172.17.0.3`.

Do not confuse it with the separate `visual-aoi-server` service in Compose project `server`. That service publishes host port `5000` on all interfaces and is not the DEV target for this work package. Existing UFW rules allow port 5000 from Anywhere; that rule does not establish reachability to the DEV port 5200 and must not be repurposed as evidence that DEV ingress is ready.

## Observed state (2026-12-28, host local time)

| Check | Evidence | Result |
|---|---|---|
| DEV container | `docker inspect visual-aoi-server-dev` | Running and healthy |
| Host port mapping | Docker inspect / `docker ps` | `127.0.0.1:5200->5000/tcp`; loopback-only host binding |
| Docker network | Docker inspect | `bridge`, container `172.17.0.3` |
| GitHub Gate environment | Environment key names only | No `FEYES_GITHUB_*` variables configured |
| Runtime switch | Environment key presence/value | `FEYES_GITHUB_GATE_ENABLED` unset; runtime defaults disabled |
| Application health | `GET http://127.0.0.1:5200/api/health` | HTTP 200 |
| Expected webhook route | `GET http://127.0.0.1:5200/integrations/github/webhook` | HTTP 404; blueprint is not registered in the current DEV process |
| Proxy topology | Docker network inspection | Existing Nginx/proxy containers are on separate Docker networks; no inspected attachment to the FEYES DEV bridge network |
| Host firewall | Read-only `ufw status verbose` | Incoming default deny; port 5000 has an allow rule, but DEV port 5200 is loopback-bound |

The webhook blueprint defines `POST /integrations/github/webhook`; a read-only `GET` to that exact path is used only to distinguish an unregistered route (404) from a registered POST-only route (typically 405). Do not send POST requests as part of this preflight.

## Conclusion

**DEV webhook ingress is not ready and is intentionally not exposed.** The current DEV host mapping is loopback-only, the route is not registered because the opt-in runtime is disabled, and no GitHub Gate environment configuration is present. The existing host reverse proxies were not shown to route to this DEV service. This is not a claim about internet reachability: no DNS, public TLS, upstream NAT, or external network probe was performed.

## Read-only repeatable checks

Run on `FVN-ML-001`:

```bash
docker inspect visual-aoi-server-dev \
  --format 'state={{.State.Status}} health={{.State.Health.Status}} ports={{json .NetworkSettings.Ports}}'
docker inspect visual-aoi-server-dev \
  --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | awk -F= '/^FEYES_GITHUB_/{print $1 "=<set>"; found=1} END{if(!found) print "No FEYES_GITHUB_* environment variables configured"}'
curl -sS -o /dev/null -w 'health HTTP %{http_code}\n' \
  --max-time 3 http://127.0.0.1:5200/api/health
curl -sS -o /dev/null -w 'webhook route HTTP %{http_code}\n' \
  --max-time 3 http://127.0.0.1:5200/integrations/github/webhook
ss -lnt | grep -E '127\.0\.0\.1:5200|:5200' || true
```

These checks are host-local only. They do not verify GitHub-to-host delivery, DNS, public TLS, or firewall traversal.

## Remaining prerequisites for a future DEV-only activation

1. Owner-approved DEV endpoint and ingress design (private network or an explicitly approved public endpoint).
2. A dedicated DEV reverse-proxy route, if required, with TLS and an upstream to `127.0.0.1:5200`; do not route through the unrelated port-5000 service.
3. Explicitly provisioned GitHub App credentials and webhook secret through the documented protected file path; never place secret values in command output, Git, image layers, or logs.
4. A protected persistent DEV state directory and validated Compose secret/config mounts.
5. Explicit runtime enablement only after the above are verified, followed by a planned DEV-only restart/recreate window and a signed test delivery using a controlled test repository/event.
6. Verification of GitHub delivery response, durable inbox acceptance, worker reconciliation, and rollback. Keep Production and merge enforcement out of scope.

## Non-actions

No container was restarted or recreated. No Compose file or running container was changed. No firewall/proxy/DNS/TLS rule was edited. No public tunnel or endpoint was created. No GitHub App was installed, no credential was provisioned/read, and no webhook POST was sent. No Production, MES, camera, dataset, inference, or Check Run operation was performed.
