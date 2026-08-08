import os
import time
import redis
from flask import Flask, jsonify

app = Flask(__name__)

REDIS_HOST = os.environ.get("REDIS_HOST", "redis-service")
REDIS_PORT = int(os.environ.get("REDIS_PORT", 6379))

# Connect lazily so the app can still start and report status even
# if Redis isn't reachable yet (useful for readiness probe testing).
r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, socket_connect_timeout=2, socket_timeout=2)


@app.route("/")
def home():
    try:
        count = r.incr("visits")
        return jsonify({
            "message": "Hello from the DevOps challenge backend!",
            "visits": count,
            "redis_host": REDIS_HOST,
        })
    except redis.exceptions.RedisError as e:
        return jsonify({"error": "redis unavailable", "detail": str(e)}), 500


@app.route("/healthz")
def healthz():
    """Liveness probe target: is the PROCESS alive/responsive?
    Deliberately does NOT check Redis - a dead dependency shouldn't
    make Kubernetes kill and restart a perfectly healthy process."""
    return jsonify({"status": "alive"}), 200


@app.route("/readyz")
def readyz():
    """Readiness probe target: can this pod actually SERVE traffic?
    Here that means Redis must be reachable."""
    try:
        r.ping()
        return jsonify({"status": "ready"}), 200
    except redis.exceptions.RedisError as e:
        return jsonify({"status": "not ready", "detail": str(e)}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
