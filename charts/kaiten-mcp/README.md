# Kaiten MCP Helm chart

This is a standalone worker chart, not a dependency or add-on of the Kaiten Core chart. It renders nothing by default. Enable one release per installation; use a release name that is free in the target namespace, starts with a lowercase letter, and contains no dots.

| Value | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Render the hosted, read-only worker with AI off and a ClusterIP Service. |
| `imageDigest` | empty | Operator-approved `sha256:…` for `ghcr.io/kaitencloud/kaiten-mcp`. Verify that the image supports `http --hosted`; Helm does not inspect the image. The previous nonprod image is not compatible. |
| `hostname` | empty | Installation's canonical DNS name, with no scheme, port, path, wildcard, or additional hosts. Drives `https://<hostname>/api`, the exact Host/Origin allowlist and probe Host. |
| `route.enabled` | `false` | Opt in to public routing. |
| `route.gatewayName`, `route.gatewayNamespace`, `route.listenerName` | empty | Required for routing. Select the existing Gateway and its named HTTPS listener. |

## Example: render before adoption

With `HOSTED_MCP_DIGEST` set to the approved image digest, render a private release first:

```sh
helm template mcp-pilot charts/kaiten-mcp --namespace pilot \
  --set enabled=true --set-string hostname=mcp-pilot.example.com \
  --set-string "imageDigest=${HOSTED_MCP_DIGEST:?Set an approved hosted-capable digest}"
```

Use your installation's actual hostname in place of the example. For public routing, add
`--set route.enabled=true --set-string route.gatewayName=entrypoint --set-string route.gatewayNamespace=envoy-gateway-system --set-string route.listenerName=websecure` (substitute your Gateway and listener names). The installation's canonical host must already serve the public Kaiten API over HTTPS. Verify that the listener's certificate and hostname cover it, that it allows routes from the release namespace, and that the cluster has Gateway API v1 and Envoy Gateway's BackendTrafficPolicy CRD. Offline Helm renders cannot verify any of those prerequisites.

The route exposes only exact `/mcp`, not `/health`. It preserves caller headers and uses a 120 s request timeout, 50 requests/s local limit and 1 MiB request buffer. It creates no SecurityPolicy and injects no shared credential.

Before an approved cutover, verify hosted authentication against the intended installation. Check all routes attached to the listener for the same hostname and exact path, including in other namespaces and GitOps releases. Have the installation's GitOps owner retire the old raw worker resources and route without overlapping ownership or publishing two `/mcp` routes. Chart Pods use `app.kubernetes.io/name=kaiten-mcp-hosted`, so the legacy Service selector `app.kubernetes.io/name=kaiten-mcp` cannot select them. A different release name alone avoids Kubernetes name collisions, not route collisions. To withdraw public routing, set `route.enabled=false`.

Run offline render checks with `bash charts/kaiten-mcp/tests/render.sh` from the repository root (requires Helm, Mike Farah yq v4, and jq).
