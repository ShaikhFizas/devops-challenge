# DevOps Challenge — Step-by-Step Guide (Minikube)

This project gives you a working answer to every mandatory section of the
challenge:

| Requirement | What satisfies it |
|---|---|
| Backend service | `app/app.py` — Flask app |
| Database dependency | Redis (`k8s/redis-deployment.yaml`) |
| Kubernetes deployment | `k8s/backend-deployment.yaml` |
| CI/CD pipeline | `.github/workflows/deploy.yml` |
| Reliability improvement | Readiness + liveness probes |
| Failure simulation | Bad `REDIS_HOST` env var (Section 6 below) |

Read each step fully before running commands — the "why" matters more than
the command itself for your video.

---

## 0. Install the tools (one-time)

You need: Docker Desktop, `kubectl`, `minikube`, and a free Docker Hub account.

```bash
# macOS (Homebrew)
brew install --cask docker
brew install kubectl minikube

# Windows: install Docker Desktop from docker.com, then
choco install kubernetes-cli minikube

# Linux
sudo apt install docker.io -y
curl -LO https://storage.googleapis.com/minikube/releases/latest/minikube-linux-amd64
sudo install minikube-linux-amd64 /usr/local/bin/minikube
curl -LO "https://dl.k8s.io/release/$(curl -L -s https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
sudo install kubectl /usr/local/bin/kubectl
```

Verify:
```bash
docker --version
minikube version
kubectl version --client
```

---

## 1. Start Minikube

```bash
minikube start --driver=docker
minikube status
```

**What's happening:** Minikube spins up a single-node Kubernetes cluster
inside a Docker container (or VM) on your laptop. It's a *real* Kubernetes
control plane + kubelet — just shrunk to one node, which is exactly why
the challenge allows it and still calls it "not an abstraction."

Point your terminal's Docker CLI at Minikube's internal Docker daemon so
images you build land *inside* the cluster's image store:

```bash
eval $(minikube docker-env)      # macOS/Linux
minikube docker-env | Invoke-Expression   # Windows PowerShell
```

Run this in every new terminal tab where you build images for Minikube.

---

## 2. Build and test the app locally (sanity check before k8s)

```bash
cd app
docker build -t devops-challenge-backend:local .
docker run --rm -p 5000:5000 -e REDIS_HOST=localhost devops-challenge-backend:local
```

It'll fail to reach Redis (expected, nothing's running yet) — you're just
confirming the image builds and the container starts. Ctrl+C to stop it.

---

## 3. Deploy manually to Minikube first

Doing this manually *before* wiring up CI/CD is important: it proves your
Kubernetes manifests are correct on their own, independent of the pipeline.
If something breaks later, you'll know instantly whether it's a k8s problem
or a CI/CD problem.

```bash
# still inside the minikube docker-env shell
cd ../app
docker build -t devops-challenge-backend:latest .
cd ../k8s

kubectl apply -f configmap.yaml
kubectl apply -f redis-deployment.yaml
kubectl apply -f backend-deployment.yaml
```

Edit `backend-deployment.yaml` first and change the image line to:
```yaml
image: devops-challenge-backend:latest
```
(drop the Docker Hub username — you're using the locally-built image
directly, so `imagePullPolicy: IfNotPresent` will use what's already in
Minikube's Docker daemon instead of pulling from a registry.)

Check everything came up:
```bash
kubectl get pods
kubectl get deployments
kubectl get svc
```

You should see `backend` (2/2 pods Running) and `redis` (1/1 Running).

Open the app:
```bash
minikube service backend-service --url
# then curl the URL it prints, e.g.:
curl $(minikube service backend-service --url)
curl $(minikube service backend-service --url)/readyz
curl $(minikube service backend-service --url)/healthz
```

You should see the visit counter increment on every call to `/`.

---

## 4. Set up the CI/CD pipeline (GitHub Actions)

### Why a self-hosted runner
Minikube runs *only* on your laptop — GitHub's cloud build servers have no
network path to it. So the pipeline splits into two jobs:
1. **`build-and-push`** — runs on GitHub's normal cloud runner, builds the
   Docker image, pushes it to Docker Hub. This part works from anywhere.
2. **`deploy`** — runs on a **self-hosted runner**, which is just GitHub
   Actions' agent installed *on your own laptop*. Because it's on your
   laptop, it can see Minikube and run `kubectl` against it.

This is the standard real-world pattern for "CI/CD that must reach a
private/local environment" — the same shape you'd use for an on-prem
cluster with no public ingress.

### Steps
1. Push this project to a new GitHub repo.
2. In the repo: **Settings → Secrets and variables → Actions**, add:
   - `DOCKERHUB_USERNAME`
   - `DOCKERHUB_TOKEN` (create at hub.docker.com → Account Settings →
     Security → New Access Token)
3. In the repo: **Settings → Actions → Runners → New self-hosted runner**.
   Follow the on-screen commands — it downloads a small agent, you run
   `./config.sh` with the token GitHub gives you, then `./run.sh` to start
   listening for jobs. Leave that terminal open/running.
4. Edit `k8s/backend-deployment.yaml`'s image line back to:
   ```yaml
   image: YOUR_DOCKERHUB_USERNAME/devops-challenge-backend:latest
   ```
   and re-apply it once (`kubectl apply -f k8s/backend-deployment.yaml`) so
   the running Deployment now expects that registry image going forward.
5. Push a small change to `main`. Watch the Actions tab: job 1 builds and
   pushes the image; job 2 (on your laptop) runs `kubectl set image` and
   waits for the rollout to finish.
6. Confirm the rollout picked up the new image:
   ```bash
   kubectl get pods -o jsonpath='{.items[*].spec.containers[*].image}'
   ```

This is your **CI/CD Execution** footage for the video.

---

## 5. The reliability improvement: readiness + liveness probes

This is already wired into `backend-deployment.yaml`. Here's the
explanation to give in your video:

- **What it solves:** Without probes, Kubernetes assumes a pod is healthy
  the instant its process starts. If the app is still initializing, or if
  its dependency (Redis) is temporarily down, Kubernetes will still route
  live traffic to it — causing real user-facing errors.
- **How it's split:**
  - `/healthz` (liveness) only checks "is the process responsive." If this
    fails repeatedly, Kubernetes concludes the container is stuck/deadlocked
    and **restarts it**.
  - `/readyz` (readiness) checks "can I actually serve a request right now"
    — including a real ping to Redis. If this fails, Kubernetes **stops
    sending traffic** to that pod (pulls it out of the Service's endpoint
    list) but does **not** restart it, because the process itself is fine —
    only its dependency is unavailable.
- **Why they're separate:** if you used one probe for both jobs, a Redis
  outage would cause Kubernetes to kill and restart your backend pods
  repeatedly (a "crash loop") even though restarting them does nothing to
  fix Redis — pure wasted churn, and it can mask the real problem.
- **Tradeoff:** probes add latency before a pod is considered ready
  (`initialDelaySeconds`/`periodSeconds` mean a brand-new pod is invisible
  to traffic for a few seconds even if it's actually fine), and a
  misconfigured probe (too strict timing, wrong path) can make a perfectly
  healthy app look broken — probes are extra surface area you now have to
  get right and maintain.

Demo it live: `kubectl get pods -w` in one terminal, then in another,
scale Redis to 0 (`kubectl scale deployment/redis --replicas=0`) and watch
`backend-service`'s endpoints drop while the backend pods themselves stay
`Running` (not restarted) — proof the split is working as designed. Scale
Redis back up (`--replicas=1`) to recover.

---

## 6. Intentional failure simulation (the most important section)

**Scenario: bad environment variable** — a classic, realistic misconfig.

### Trigger it
```bash
kubectl set env deployment/backend REDIS_HOST=redis-service-typo
```

### What to show on camera, in this order
1. **Symptom:** `curl` the app — `/` now returns a 500 error;
   `/readyz` returns 503.
   ```bash
   curl $(minikube service backend-service --url)/
   curl -i $(minikube service backend-service --url)/readyz
   ```
2. **First checkpoint — pod status:**
   ```bash
   kubectl get pods
   ```
   Pods are still `Running` (this is the key observation — it's *not* a
   crash, so don't waste time looking at restarts/liveness).
3. **Narrate a wrong assumption on purpose** (this is explicitly asked
   for): say something like *"my first instinct is to check if the pod
   crashed"* — check `kubectl describe pod <name>` and show that events
   are clean, no `CrashLoopBackOff`, no `OOMKilled`. That rules out a
   process-level problem.
4. **Narrow it down — logs:**
   ```bash
   kubectl logs deployment/backend
   ```
   You'll see connection errors to `redis-service-typo` — this points you
   at configuration, not code.
5. **Root cause — inspect the actual config in effect:**
   ```bash
   kubectl exec deploy/backend -- env | grep REDIS
   ```
   Confirms `REDIS_HOST=redis-service-typo`, which doesn't match the real
   Service name (`redis-service`) — a classic typo/config drift.
6. **Fix it:**
   ```bash
   kubectl set env deployment/backend REDIS_HOST=redis-service
   kubectl rollout status deployment/backend
   curl $(minikube service backend-service --url)/
   ```
7. **Bonus — mention rollback as the alternative fix:** if you didn't know
   the correct value off-hand, `kubectl rollout undo deployment/backend`
   would revert to the last-known-good ReplicaSet instead — worth saying
   out loud even though you used the direct fix here.

This debugging *sequence* (symptom → rule out crash → check logs → check
live config → root cause → fix → verify) is what's actually being graded —
narrate your reasoning at each arrow, not just the commands.

---

## 7. Recording the video (8–12 min)

Suggested timing against the required sections:

- **0:00–0:30** — one-sentence overview of the stack (Flask + Redis + k8s).
- **0:30–4:00 — Live Demo:** `kubectl get pods/svc`, curl the app, then
  trigger the GitHub Actions pipeline (push a commit) and show it build,
  push, and deploy.
- **4:00–6:30 — Architecture Walkthrough:** draw or describe: Minikube
  cluster → backend Deployment (2 replicas) → Service → Redis Deployment →
  Service; CI/CD flow (cloud build job → self-hosted deploy job) and why
  it's split that way; why you picked probes as the reliability feature.
- **6:30–9:00 — Failure Debugging Walkthrough:** follow Section 6 above
  exactly, narrating each step.
- **9:00–10:30 — Tradeoff Discussion**, see Section 8 below.

---

## 8. Tradeoffs to mention explicitly (don't skip this — it's graded)

**What you simplified:**
- Single Redis replica, no persistence (`emptyDir`-equivalent — data is
  lost on pod restart) — fine for a demo, not for production data.
- No TLS/ingress — traffic goes over plain HTTP via NodePort.
- No image vulnerability scanning or automated tests in the pipeline before
  the image is pushed.
- Secrets (Docker Hub token) live in GitHub Actions secrets, not a
  dedicated secret manager (Vault, AWS Secrets Manager).
- Self-hosted runner is a single point of failure for deploys and only
  works because your laptop is on — not viable for a team.

**What would break at scale:**
- Single-replica Redis means a Redis pod crash = full outage and lost
  counter data; no failover.
- NodePort doesn't load-balance or terminate TLS the way an Ingress
  controller + cloud LB would under real traffic.
- No HPA (autoscaling) means traffic spikes just queue up against 2 fixed
  backend replicas until they fall over.
- A single self-hosted runner serializes all deploys — two people pushing
  at once would queue, not parallelize.

**What you'd improve in real production:**
- Redis → managed service (ElastiCache/Memorystore) or a StatefulSet with
  persistent volumes and replication.
- Real Ingress + cert-manager for TLS.
- Add HPA on CPU/memory, and pod disruption budgets.
- Move CI/CD deploy target to a cloud cluster (EKS/GKE/AKS) so cloud
  runners can reach it directly — no self-hosted runner needed.
- Add a staging environment and require the pipeline to pass automated
  tests before touching the deployment.

---

## Quick command cheat-sheet

```bash
kubectl get pods                     # pod status
kubectl get svc                      # services + ports
kubectl describe pod <name>          # events, why a pod is in its state
kubectl logs deployment/backend      # app logs
kubectl exec deploy/backend -- env   # env vars actually in effect
kubectl rollout status deployment/backend
kubectl rollout undo deployment/backend
kubectl scale deployment/redis --replicas=0   # simulate dependency outage
minikube service backend-service --url        # get a curl-able URL
minikube dashboard                            # visual cluster view (nice for the video)
```
