{{- define "kaiten-mcp.labels" -}}
app.kubernetes.io/name: kaiten-mcp-hosted
app.kubernetes.io/instance: {{ .Release.Name | quote }}
{{- end -}}
