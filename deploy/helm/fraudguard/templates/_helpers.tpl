{{/* Étiquettes communes */}}
{{- define "fg.labels" -}}
app.kubernetes.io/part-of: fraudguard
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{- define "fg.imagePython" -}}
{{ .Values.images.python.depot }}:{{ .Values.images.python.tag }}
{{- end }}

{{- define "fg.imageApp" -}}
{{ .Values.images.app.depot }}:{{ .Values.images.app.tag }}
{{- end }}

{{/* Sécurité des conteneurs de nos images (uid 10001, sans privilèges) */}}
{{- define "fg.securiteConteneur" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  allowPrivilegeEscalation: false
  capabilities: { drop: ["ALL"] }
  seccompProfile: { type: RuntimeDefault }
{{- end }}

{{/* Secret partagé : une variable d'environnement par clé */}}
{{- define "fg.secret" -}}
- name: {{ .cle }}
  valueFrom:
    secretKeyRef:
      name: {{ .racine.Values.secretName }}
      key: {{ .cle }}
{{- end }}

{{/*
  Environnement des services Python : configuration + secrets, puis adresses composées
  ($(VAR) est remplacé par Kubernetes à partir des variables déclarées AVANT).
*/}}
{{- define "fg.envPython" -}}
envFrom:
  - configMapRef:
      name: fraudguard-config
env:
{{- range list "POSTGRES_PASSWORD" "PGCRYPTO_KEY" "CARD_SALT" "REDIS_PASSWORD" "MONGO_PASSWORD" "NEO4J_PASSWORD" }}
{{ include "fg.secret" (dict "cle" . "racine" $) | indent 2 }}
{{- end }}
  - name: REDIS_URL
    value: "redis://:$(REDIS_PASSWORD)@redis:6379/0"
  - name: MONGO_URL
    value: "mongodb://fraudguard:$(MONGO_PASSWORD)@mongo:27017/?authSource=admin"
  - name: NEO4J_AUTH
    value: "neo4j/$(NEO4J_PASSWORD)"
{{- end }}

{{/* StatefulSet + Service d'un stockage (un réplica, un volume) */}}
{{- define "fg.stockage" -}}
{{- $r := .racine -}}
apiVersion: v1
kind: Service
metadata:
  name: {{ .nom }}
  labels:
    {{- include "fg.labels" $r | nindent 4 }}
    app.kubernetes.io/name: {{ .nom }}
spec:
  selector:
    app.kubernetes.io/name: {{ .nom }}
  ports:
  {{- range .ports }}
    - name: {{ .nom }}
      port: {{ .port }}
      targetPort: {{ .port }}
  {{- end }}
---
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: {{ .nom }}
  labels:
    {{- include "fg.labels" $r | nindent 4 }}
    app.kubernetes.io/name: {{ .nom }}
spec:
  serviceName: {{ .nom }}
  replicas: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: {{ .nom }}
  template:
    metadata:
      labels:
        {{- include "fg.labels" $r | nindent 8 }}
        app.kubernetes.io/name: {{ .nom }}
        fraudguard/stockage: "true"
    spec:
      enableServiceLinks: false   # sinon Kubernetes injecte KAFKA_PORT=tcp://… et les images Confluent refusent de démarrer
      {{- with .securitePod }}
      securityContext:
        {{- toYaml . | nindent 8 }}
      {{- end }}
      containers:
        - name: {{ .nom }}
          image: {{ .config.image }}
          {{- with .args }}
          args:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          ports:
          {{- range .ports }}
            - name: {{ .nom }}
              containerPort: {{ .port }}
          {{- end }}
          {{- with .env }}
          env:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          {{- with .sonde }}
          readinessProbe:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          resources:
            {{- toYaml .config.ressources | nindent 12 }}
          volumeMounts:
            {{- if .config.taille }}
            - name: donnees
              mountPath: {{ .chemin }}
            {{- end }}
            {{- with .montages }}
            {{- toYaml . | nindent 12 }}
            {{- end }}
      {{- with .volumes }}
      volumes:
        {{- toYaml . | nindent 8 }}
      {{- end }}
  {{- if .config.taille }}
  volumeClaimTemplates:
    - metadata:
        name: donnees
      spec:
        accessModes: ["ReadWriteOnce"]
        {{- with $r.Values.stockageClasse }}
        storageClassName: {{ . }}
        {{- end }}
        resources:
          requests:
            storage: {{ .config.taille }}
  {{- end }}
{{- end }}
