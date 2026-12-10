"""Outgoing integrations: chat/webhook alerts and GitHub issues. Secrets are never logged or echoed."""
import json, re, urllib.error, urllib.request
from urllib.parse import urlparse

REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")


def post_json(url, payload, headers=None, timeout=20):
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("URL must start with http:// or https://")
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:  # report the host only: webhook URLs often contain secrets
        raise RuntimeError(f"HTTP {e.code} from {u.netloc}: {e.read()[:200].decode('utf-8', 'ignore')}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"could not reach {u.netloc}: {e.reason}") from None


def send_alert(url, text):
    """Slack-compatible incoming webhook (also accepted by Discord and many others)."""
    post_json(url, {"text": text, "content": text})


def create_github_issue(repo, title, body, token, api_base="https://api.github.com"):
    if not REPO_RE.match(repo or ""):
        raise ValueError("issue repo must look like owner/name")
    if not token:
        raise ValueError("GITHUB_TOKEN is not set")
    res = post_json(f"{api_base.rstrip('/')}/repos/{repo}/issues", {"title": title[:200], "body": body[:60000]},
                    {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "microrca-lab"})
    return res.get("html_url", "")
