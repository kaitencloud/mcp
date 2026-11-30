# Kaiten MCP Helm chart

This is a standalone worker chart, not a dependency or add-on of the Kaiten Core chart. It renders nothing by default. Enable one release per installation; use a release name that is free in the target namespace, starts with a lowercase letter, and contains no dots.

| Value | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Render the hosted, read-only worker with AI off and a ClusterIP Service. |
| `imageDigest` | empty | Operator-approved `sha256:…` for `ghcr.io/kaitencloud/kaiten-mcp`. Verify that the image supports `http --hosted`; Helm does not inspect the image. |
| `hostname` | empty | Installation's canonical DNS name, with no scheme, port, path, wildcard, or additional hosts. Drives `https://<hostname>/api`, the exact Host/Origin allowlist and probe Host. |

## Example: render before adoption

With `HOSTED_MCP_DIGEST` set to the approved image digest, render a private release first:

```sh
helm template mcp-pilot charts/kaiten-mcp --namespace pilot \
  --set enabled=true --set-string hostname=mcp-pilot.example.com \
  --set-string "imageDigest=${HOSTED_MCP_DIGEST:?Set an approved hosted-capable digest}"
```

Use your installation's actual hostname in place of the example. It must already serve the Kaiten API at `https://<hostname>/api`.

## External routing

The chart creates only a Deployment and a ClusterIP Service. It does not depend on or configure any routing implementation. To expose MCP, send exact `/mcp` requests to Service port 8000. Preserve the path, the caller's `Authorization` header, and the allowed Host and Origin. Do not inject a shared credential or expose `/health`. The operator configures TLS, timeouts, and request rate and size limits separately.

Before switching an existing endpoint, verify hosted authentication against the intended installation and ensure only one configuration serves the hostname and path. Chart Pods use `app.kubernetes.io/name=kaiten-mcp-hosted`, so the legacy Service selector `app.kubernetes.io/name=kaiten-mcp` cannot select them.

Run offline render checks with `bash charts/kaiten-mcp/tests/render.sh` from the repository root (requires Helm, Mike Farah yq v4, and jq).
