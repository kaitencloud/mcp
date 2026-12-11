#!/usr/bin/env bash
set -euo pipefail

chart=$(cd -- "$(dirname -- "$0")/.." && pwd)
# Synthetic digest for render assertions only; not a deployable image.
digest="sha256:$(printf '%064d' 1)"
host=pilot.example.test
worker=(--set enabled=true --set-string "imageDigest=$digest" --set-string "hostname=$host")

render() {
  helm template "${release_name:-mcp-pilot}" "$chart" --namespace pilot "$@"
}

manifests() {
  render "$@" | yq -o=json '.' | jq -s 'map(objects)'
}

helm lint --strict "$chart"
helm lint --strict "$chart" "${worker[@]}"

manifests | jq -e 'length == 0' >/dev/null
printf 'Disabled renders no resources\n'

manifests "${worker[@]}" | jq -e --arg host "$host" --arg digest "$digest" '
  (.[] | select(.kind == "Deployment")) as $deployment |
  (.[] | select(.kind == "Service")) as $service |
  $deployment.spec.template.metadata.labels as $pods |
  (map(.kind) | sort) == ["Deployment", "Service"] and
  all(.[]; .metadata.namespace == "pilot" and .metadata.name == "mcp-pilot") and
  ($pods["app.kubernetes.io/name"] == "kaiten-mcp-hosted") and
  ($pods | to_entries | any(.key == "app.kubernetes.io/name" and .value == "kaiten-mcp") | not) and
  $service.spec.selector == $pods and $deployment.spec.selector.matchLabels == $pods and
  $service.spec.type == "ClusterIP" and $service.spec.ports[0].port == 8000 and
  (.[] | select(.kind == "Deployment") | .spec.template.spec |
    .automountServiceAccountToken == false and .securityContext == {
      runAsNonRoot: true, runAsUser: 1000, runAsGroup: 1000, seccompProfile: {type: "RuntimeDefault"}
    } and
    (.containers | length == 1) and (.containers[0] |
      .image == ("ghcr.io/kaitencloud/kaiten-mcp@" + $digest) and
      .args == ["http", "--hosted"] and (has("envFrom") | not) and
      (.env | map({key: .name, value: .value}) | from_entries) == {
        KAITEN_API_BASE_URL: ("https://" + $host + "/api"), KAITEN_MCP_ENABLE_AI: "false",
        MCP_ALLOWED_HOSTS: $host, MCP_ALLOWED_ORIGINS: ("https://" + $host)
      } and .securityContext == {
        allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: ["ALL"]}
      } and all(.readinessProbe, .livenessProbe;
        .timeoutSeconds == 10 and .httpGet.path == "/health" and .httpGet.port == "http" and
        .httpGet.httpHeaders == [{name: "Host", value: $host}]
      )
    )
  )' >/dev/null
printf 'Enabled renders only Deployment and ClusterIP Service\n'

manifests "${worker[@]}" --set readOnly=true | jq -e '
  (.[] | select(.kind == "Deployment") | .spec.template.spec.containers[0].args) ==
    ["http", "--hosted", "--read-only"]' >/dev/null
printf 'readOnly starts the worker with --read-only\n'

reject() {
  local expected=$1 output
  shift
  if output=$(render "$@" 2>&1) || [[ $output != *"$expected"* ]]; then
    printf 'Expected rejection of %s; got:\n%s\n' "$expected" "$output" >&2
    return 1
  fi
}

release_name=1pilot reject "release name" "${worker[@]}"
reject enabled --set-string enabled=false
reject imageDigest --set enabled=true --set-string "hostname=$host"
reject imageDigest "${worker[@]}" --set-string imageDigest=latest
reject imageDigest "${worker[@]}" --set-string "imageDigest=sha256:$(printf '%064d' 0)"
reject imageDigest "${worker[@]}" --set-string imageDigest=sha256:510fd22e751312a47da275ed6ad87ff29de2089d0f25c0ce425b8861d6d55fa2
reject hostname --set enabled=true --set-string "imageDigest=$digest"
for bad_host in 'https://pilot.example.test/api' '*.example.test' 'pilot.example.test:443' 'pilot.example.test.'; do
  reject hostname "${worker[@]}" --set-string "hostname=$bad_host"
done
reject readOnly "${worker[@]}" --set-string readOnly=yes
reject apiToken "${worker[@]}" --set-string apiToken=not-supported
printf 'Invalid values rejected\n'
