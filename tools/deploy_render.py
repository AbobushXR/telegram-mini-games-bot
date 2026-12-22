#!/usr/bin/env python3
"""Deploy the bot to Render (free plan) via API. No secrets are printed.

Usage:
  RENDER_API_KEY=rnd_... python3 tools/deploy_render.py [path-to-bot-token-file]
Default token file: /data/user/0/cat.narezany.margycode/files/home/.minigames_token
Creates a free web service from the public GitHub repo (branch main),
sets BOT_TOKEN env var, waits for the deploy to go live, prints the URL.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://api.render.com/v1"
REPO = "https://github.com/AbobushXR/telegram-mini-games-bot"
TOKEN_FILE = sys.argv[1] if len(sys.argv) > 1 else \
    "/data/user/0/cat.narezany.margycode/files/home/.minigames_token"


def call(method, path, key, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json",
        "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")
        raise SystemExit("Render API %s %s -> HTTP %s: %s" % (method, path, e.code, body[:400]))


def main():
    key = os.environ.get("RENDER_API_KEY", "").strip()
    if not key:
        raise SystemExit("set RENDER_API_KEY env var")
    bot_token = open(TOKEN_FILE).read().strip()
    if not bot_token:
        raise SystemExit("bot token file empty: " + TOKEN_FILE)

    _, owners = call("GET", "/owners", key)
    if isinstance(owners, dict):
        owners = owners.get("owners", [])
    owner_id = owners[0]["owner"]["id"] if owners and "owner" in owners[0] else owners[0]["id"]
    print("owner:", owner_id)

    payload = {
        "type": "web_service",
        "name": "mysupergame2026-bot",
        "ownerId": owner_id,
        "repo": REPO,
        "branch": "main",
        "autoDeployTrigger": "commit",
        "envVars": [{"key": "BOT_TOKEN", "value": bot_token}],
        "serviceDetails": {
            "runtime": "python",
            "env": "python",
            "plan": "free",
            "region": "frankfurt",
            "numInstances": 1,
            "healthCheckPath": "/",
            "envSpecificDetails": {
                "buildCommand": "pip install -r requirements.txt",
                "startCommand": "python bot.py",
            },
        },
    }
    status, created = call("POST", "/services", key, payload)
    svc = created.get("service", created)
    sid = svc["id"]
    print("created service:", sid, "url:", svc.get("serviceDetails", {}).get("url"))

    deadline = time.time() + 600
    while time.time() < deadline:
        _, deploys = call("GET", "/services/%s/deploys?limit=1" % sid, key)
        if isinstance(deploys, dict):
            deploys = deploys.get("deploys", [])
        if deploys:
            d = deploys[0]
            d = d.get("deploy", d)
            print("deploy status:", d.get("status"))
            if d.get("status") in ("live",):
                break
            if d.get("status") in ("build_failed", "update_failed", "canceled"):
                raise SystemExit("deploy failed: " + str(d.get("status")))
        time.sleep(15)
    else:
        raise SystemExit("timed out waiting for deploy (check dashboard)")

    _, svc2 = call("GET", "/services/" + sid, key)
    svc2 = svc2.get("service", svc2) if isinstance(svc2, dict) else svc2
    print("LIVE:", svc2.get("serviceDetails", {}).get("url"))
    print("service_id:", sid)


if __name__ == "__main__":
    main()
