"""Recent Git history for the code behind a suspect service. Read-only: runs `git log`, never executes repository code."""
import os, subprocess, time


def is_git(path):
    return os.path.exists(os.path.join(path, ".git"))


def recent_commits(repo_path, rel_path, when=None, n=5, window_h=24):
    """Latest commits touching rel_path (a folder or file) at or before `when` (epoch seconds, default now).

    Each commit gets age_h (hours before `when`) and recent=True if it landed within `window_h` hours before it.
    Returns [] if the folder is not a Git repository or the path has no history.
    """
    if not rel_path or not is_git(repo_path) or "\x00" in rel_path:
        return []
    when = when or time.time()
    cmd = ["git", "-C", repo_path, "log", f"-n{n}", f"--until={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(when))}Z",
           "--pretty=format:%h%x1f%an%x1f%at%x1f%s", "--", rel_path]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4 and parts[2].isdigit():
            age_h = (when - int(parts[2])) / 3600
            out.append({"hash": parts[0], "author": parts[1], "time": time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(parts[2]))),
                        "subject": parts[3][:160], "age_h": round(age_h, 1), "recent": 0 <= age_h <= window_h})
    return out
