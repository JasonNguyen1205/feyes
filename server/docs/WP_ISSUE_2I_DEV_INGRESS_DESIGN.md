# WP-ISSUE-2I — FEYES DEV webhook ingress design

## Status and scope

Design-only work package based on read-only inspection of `FVN-ML-001` on 2026-12-28. No live proxy, firewall, DNS, TLS, Docker, routing, or application configuration was changed. No GitHub App credentials were read or provisioned, no webhook delivery was sent, and the Gate runtime remains disabled.

## Verified target

- Host: `FVN-ML-001`.
- FEYES DEV container: `visual-aoi-server-dev`, Compose project `feyes-dev`.
- Container state: running / healthy.
- Container network mode: Docker `bridge`; observed address `172.17.0.3`.
- Host publication: `127.0.0.1:5200 -> container:5000/tcp`.
- DEV health endpoint: HTTP 200 on host loopback.
- Gate route: not registered while the runtime is disabled; GET to `/integrations/github/webhook` returned HTTP 404.
- Host interfaces observed: LAN `10.100.10.156` and Wi-Fi `10.100.27.37`; both are private-network addresses, not evidence of a public GitHub-reachable address.

## Existing proxy topology (read-only inventory)

| Proxy | Host publication | Docker network | Observed purpose / limitation |
|---|---|---|---|
| `wis-nginx-1` (`nginx:alpine`) | `80`, `443` on all interfaces | `wis_wis-network` (`172.20.0.0/16`) | Existing WIS deployment proxy; mounted config identifies WIS upstreams and local hostnames. It is not attached to FEYES DEV's `bridge` network. Treat as unrelated and do not modify for this work package. |
| `work-instruction-system-develop-dev-proxy-1` (`nginx:1.28-alpine`) | `8001`, `8443` on all interfaces | `work-instruction-system-develop_wis-dev-network` (`172.22.0.0/16`) | Existing WIS DEV proxy; catch-all server configuration and separate network. It is not attached to FEYES DEV's `bridge` network. Do not repurpose it. |

Host UFW is active with default incoming deny. Existing allow rules include 80/443 through the proxy bindings and port 5000 for a separate service. FEYES DEV port 5200 is loopback-only. The port-5000 rule is not an ingress path to DEV and must not be treated as one. Existing 80/443 listeners and WIS proxy ownership are not authorization to add a FEYES route.

No public DNS name, public IP/NAT mapping, or public TLS certificate for a FEYES webhook endpoint was established by this inspection. The existing WIS certificate/hostname is internal (`FVN-ML-001.friwo.local`) and is not evidence of a publicly trusted GitHub callback endpoint.

## Decision

**Do not expose the FEYES DEV container directly.** Keep `127.0.0.1:5200` loopback-only. Do not add a route to either existing WIS proxy as part of this work package.

Preferred future architecture: a dedicated, owner-approved HTTPS ingress gateway in an internet-reachable edge/DMZ environment, with a private authenticated tunnel or VPN path from that gateway to a dedicated FEYES DEV ingress component on `FVN-ML-001`. The gateway should forward only the exact webhook path to the FEYES DEV service. This avoids exposing the application port and avoids coupling FEYES Gate to either WIS proxy. The gateway/tunnel is a future infrastructure project and is not created here.

If an already-managed enterprise edge gateway is available, it may replace the dedicated gateway only after its public DNS/TLS, routing ownership, isolation and reachability are proven. No such gateway was identified in this inspection.

## Target network flow (future; not deployed)

```text
GitHub webhook service
    | HTTPS :443; publicly trusted certificate
    v
Owner-approved edge ingress / DMZ gateway
    | exact host + POST /integrations/github/webhook only
    | authenticated private tunnel / VPN; no broad LAN route
    v
Dedicated FEYES DEV ingress proxy
    | private Docker network; upstream visual-aoi-server-dev:5000
    v
FEYES DEV Flask webhook blueprint
```

The edge must not route to the Production `visual-aoi-server` or any MES/Production endpoint. No direct inbound port should be opened on `FVN-ML-001` for the DEV application. The tunnel should expose only the single webhook upstream and must not provide general host, Docker socket, SSH, or LAN access.

## Security and operational requirements

1. **Endpoint ownership:** owner-approved public FQDN, DNS zone, edge/DMZ owner, service owner and on-call/rollback owner.
2. **TLS:** publicly trusted certificate on the GitHub-facing endpoint; automated renewal and expiry monitoring. TLS on the private hop as required by the enterprise tunnel design.
3. **Path/method restriction:** only `POST /integrations/github/webhook`; reject other paths/methods at the edge. Apply request-body size and timeout limits consistent with the webhook receiver.
4. **Network isolation:** dedicated FEYES DEV network/upstream; no shared routing into Production or WIS networks. Do not attach the WIS production proxy to FEYES networks.
5. **Source controls:** use GitHub's published webhook source ranges as a managed allowlist where feasible, with a documented refresh mechanism. HMAC-SHA256 webhook signature validation remains mandatory and is the application authentication control; IP filtering is defense in depth, not a substitute.
6. **Secrets:** keep App private key and webhook secret in protected file-backed secret mounts; do not put values in Compose text, environment dumps, image layers, Git, logs or diagnostics. Continue using the WP-ISSUE-2G preflight.
7. **Runtime:** leave `FEYES_GITHUB_GATE_ENABLED` off until endpoint, credentials, persistent state directory and rollback have passed preflight. Enable only during a planned DEV-only window.
8. **Observability:** log delivery ID, timestamp, outcome and correlation identifiers without payload secrets; monitor TLS health, ingress status, inbox backlog, retry/dead-letter counts and worker liveness.
9. **Verification:** first validate edge-to-upstream connectivity with a synthetic non-secret health probe; then perform one controlled GitHub test delivery only after explicit activation approval. Confirm signature validation, durable inbox acceptance, reconciliation and idempotent duplicate handling.

## Rollback

1. Disable the GitHub Gate runtime in DEV and stop accepting new webhook traffic at the dedicated edge route.
2. Remove/disable only the FEYES DEV route and its dedicated private tunnel/upstream. Do not modify shared WIS proxy routes or firewall rules as part of rollback.
3. Revert the dedicated ingress deployment/configuration to its previous version; preserve diagnostic logs and inbox/state files for investigation.
4. Confirm DEV service health independently on `127.0.0.1:5200` and confirm no ingress path remains. Production services must remain unchanged.

## Open prerequisites / blockers

- Identify and approve the enterprise public HTTPS edge/DMZ gateway and its owner.
- Establish a public FQDN, public DNS and trusted certificate lifecycle.
- Select/approve a narrowly scoped private tunnel or VPN from edge to FVN-ML-001.
- Define source-range allowlist maintenance, monitoring, test window and rollback owner.
- Provision DEV-only GitHub App credentials through protected files and complete WP-ISSUE-2G preflight.
- Only after the above, create a separate implementation work package for ingress deployment and controlled delivery testing.

## Explicit non-actions

No firewall/UFW/nftables changes; no DNS or certificate changes; no proxy edits/reloads; no Docker network attachment or port publication changes; no tunnel or public endpoint creation; no GitHub App installation or credential read/provisioning; no runtime enablement, container restart/recreation or webhook POST. No Production, MES, camera, dataset, inference, Check Run write or merge-enforcement operation.
