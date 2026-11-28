# utils/github.py
import base64
import os
import requests


def upload_file(repo_path: str, raw_bytes: bytes, message: str):
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        return
    repo = os.getenv("GITHUB_REPOSITORY", "MrrRaveen/tcgnify-blogger")
    branch = os.getenv("GITHUB_BRANCH", "main")
    api_url = f"https://api.github.com/repos/{repo}/contents/{repo_path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    payload = {
        "message": message,
        "content": base64.b64encode(raw_bytes).decode("ascii"),
        "branch": branch,
    }
    existing = requests.get(f"{api_url}?ref={branch}", headers=headers, timeout=20)
    if existing.status_code == 200:
        sha = (existing.json() or {}).get("sha")
        if sha:
            payload["sha"] = sha
    resp = requests.put(api_url, headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
