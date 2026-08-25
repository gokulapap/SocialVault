# Kubernetes ingestion worker template

This directory deploys a single Redis-backed ingestion writer. It does not
deploy the MCP server: SocialVault's supported MCP transport is local stdio,
not an HTTP port.

Before applying:

1. Publish the SocialVault image and replace `ghcr.io/example/socialvault:latest`
   in `ingestion-worker.yaml`.
2. Replace `S3_BUCKET=REPLACE_ME` in `configmap.yaml`.
3. Configure workload identity/IRSA (preferred) or another standard AWS
   credential source for the pod.
4. Populate provider credentials through your secret manager. The committed
   `secrets.yaml` contains only empty values.
5. Confirm the cluster has a default StorageClass for the Redis PVC.

Validate and apply:

```bash
kubectl kustomize deploy/k8s
kubectl apply -k deploy/k8s
kubectl -n socialvault rollout status deployment/ingestion-worker
```

Submit work from a trusted environment that can reach the cluster Redis
service, or add an authenticated job-submission component:

```bash
QUEUE_BACKEND=redis \
REDIS_URL=redis://socialvault-redis.socialvault.svc.cluster.local:6379/0 \
socialvault enqueue --provider github_stars --user example
```

The worker replica count is intentionally one. `items.json`, checkpoints, and
the DLQ are mutable read-modify-write documents; scaling writers horizontally
would require replacing them with a transactional index/checkpoint store.
