{{- define "jvm-platform.name" -}}{{ .Release.Name }}-target{{- end -}}
{{- define "jvm-platform.labels" -}}
app.kubernetes.io/name: jvm-target
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
research.jvm-opt/owner: diploma
{{- end -}}
{{- define "jvm-platform.validate" -}}
{{- if gt (int .Values.jvm.xmsMiB) (int .Values.jvm.xmxMiB) -}}{{ fail "Xms must not exceed Xmx" }}{{- end -}}
{{- if gt (add (int .Values.jvm.xmxMiB) (int .Values.jvm.nativeReserveMiB)) (int .Values.resources.limits.memoryMiB) -}}{{ fail "Heap plus native reserve exceeds memory limit" }}{{- end -}}
{{- if or (gt (int .Values.resources.requests.cpuMillicores) (int .Values.resources.limits.cpuMillicores)) (gt (int .Values.resources.requests.memoryMiB) (int .Values.resources.limits.memoryMiB)) -}}{{ fail "Requests must not exceed limits" }}{{- end -}}
{{- $equal := and (eq (int .Values.resources.requests.cpuMillicores) (int .Values.resources.limits.cpuMillicores)) (eq (int .Values.resources.requests.memoryMiB) (int .Values.resources.limits.memoryMiB)) -}}
{{- if and (eq .Values.qosClass "Guaranteed") (not $equal) -}}{{ fail "Guaranteed QoS requires matching CPU and memory requests and limits" }}{{- end -}}
{{- if and (eq .Values.qosClass "Burstable") $equal -}}{{ fail "Equal requests and limits would produce Guaranteed QoS, not Burstable" }}{{- end -}}
{{- end -}}
