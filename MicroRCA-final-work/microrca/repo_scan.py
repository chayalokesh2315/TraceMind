"""Static bug/risk scanner for a repository + mapping from service names to code.

Never executes repository code: it only clones (shallow) and reads files.
CLI:  python -m microrca.repo_scan <https://github.com/owner/repo | local folder> [--json out.json]
"""
import argparse, ast, json, os, re, shutil, subprocess
from dataclasses import asdict, dataclass, field

GITHUB_RE = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+?(?:\.git)?/?$")
SKIP_DIRS = {".git", "node_modules", "vendor", "venv", ".venv", "dist", "build", "__pycache__", ".tox", ".idea",
             ".mypy_cache", "target", "workspace"}
EXT = {".py": "python", ".js": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".java": "java", ".go": "go"}
SEV = {"high": 3, "medium": 2, "low": 1, "info": 0}
FAULT_TAGS = {"cpu": {"cpu", "hang"}, "network": {"network"}, "error": {"error"}, "memory": {"memory", "resource"}}
OPERATIONAL_TAGS = {"network", "error", "cpu", "memory", "resource"}


@dataclass
class Finding:
    file: str
    line: int
    rule: str
    severity: str
    message: str
    tags: list = field(default_factory=list)
    snippet: str = ""


def fetch_repo(src, dest_root="workspace/repos", allow_local=False, timeout=120):
    """Return a local folder for a GitHub URL (shallow clone) or an existing local path."""
    if os.path.isdir(src):
        if not allow_local:
            raise ValueError("local paths are disabled here; use a https://github.com/<owner>/<repo> URL")
        return os.path.abspath(src)
    if not GITHUB_RE.match(src):
        raise ValueError("only https://github.com/<owner>/<repo> URLs are accepted")
    owner, repo = re.split(r"[\\/]", src.rstrip("/\\").removesuffix(".git"))[-2:]
    owner, repo = re.sub(r"[^\w.-]", "_", owner), re.sub(r"[^\w.-]", "_", repo)  # safe folder name on every OS
    dest = os.path.join(dest_root, f"{owner}_{repo}")
    os.makedirs(dest_root, exist_ok=True)
    git_env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    # Reuse an existing clone for repeat scans. Deleting .git on Windows can fail
    # when pack/index files are read-only or briefly held by antivirus/indexers.
    if os.path.exists(dest) and not os.path.isdir(os.path.join(dest, ".git")):
        raise RuntimeError("A workspace folder with this repository name already exists but is not a valid Git clone. Rename or remove workspace/repos/" + os.path.basename(dest) + " and scan again.")
    if os.path.isdir(os.path.join(dest, ".git")):
        origin = subprocess.run(["git", "-C", dest, "remote", "get-url", "origin"],
                                capture_output=True, text=True, timeout=15, env=git_env)
        normalize_url = lambda value: value.strip().rstrip("/").removesuffix(".git").lower()
        if origin.returncode or normalize_url(origin.stdout) != normalize_url(src):
            raise RuntimeError("The repository workspace already exists but its Git origin does not match this URL. Rename or remove that workspace folder before scanning.")
        # Fetch and reset the disposable workspace in place; never remove its .git
        # directory. If the network is unavailable, keep the existing checkout usable.
        fetched = subprocess.run(["git", "-C", dest, "fetch", "--depth=200", "origin"],
                                 capture_output=True, text=True, timeout=timeout, env=git_env)
        if fetched.returncode:
            raise RuntimeError("Could not refresh the existing repository clone: " + fetched.stderr.strip()[-300:])
        reset = subprocess.run(["git", "-C", dest, "reset", "--hard", "FETCH_HEAD"],
                               capture_output=True, text=True, timeout=30, env=git_env)
        if reset.returncode:
            raise RuntimeError("The existing repository clone could not be refreshed: " + reset.stderr.strip()[-300:])
        subprocess.run(["git", "-C", dest, "clean", "-fd"], capture_output=True, text=True,
                       timeout=30, env=git_env)
        return os.path.abspath(dest)
    # depth 200: commit history is needed to correlate recent changes with an incident.
    # Clone into a temporary sibling first so a failed clone never leaves a partial
    # directory that makes the next scan fail as a duplicate.
    import uuid
    temp_dest = dest + ".tmp-" + uuid.uuid4().hex[:8]
    r = subprocess.run(["git", "clone", "--depth", "200", "--single-branch", "--", src, temp_dest], capture_output=True,
                       text=True, timeout=timeout, env=git_env)
    if r.returncode:
        shutil.rmtree(temp_dest, ignore_errors=True)
        raise RuntimeError("git clone failed: " + r.stderr.strip()[-300:])
    def valid_clone(path):
        """Return True only when path is a Git worktree for the requested remote."""
        if not os.path.isdir(os.path.join(path, ".git")):
            return False
        check = subprocess.run(
            ["git", "-C", path, "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, timeout=15, env=git_env
        )
        if check.returncode or check.stdout.strip().lower() != "true":
            return False
        origin = subprocess.run(
            ["git", "-C", path, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=15, env=git_env
        )
        normalize_url = lambda value: value.strip().rstrip("/").removesuffix(".git").lower()
        return origin.returncode == 0 and normalize_url(origin.stdout) == normalize_url(src)

    try:
        os.replace(temp_dest, dest)
    except OSError as rename_error:
        # A concurrent request may have installed the same clone while this
        # request was cloning. Reuse it only after checking its Git remote.
        if valid_clone(dest):
            shutil.rmtree(temp_dest, ignore_errors=True)
            return os.path.abspath(dest)

        # Windows/OneDrive/antivirus can deny directory renames even though Git
        # completed successfully. Fall back to copying the intact clone.
        if os.path.exists(dest):
            raise RuntimeError(
                f"Git cloned the repository, but destination '{os.path.abspath(dest)}' "
                "already exists and is not a verified clone of the requested repository. "
                f"The successful clone is preserved at '{os.path.abspath(temp_dest)}'. "
                f"Rename error: {rename_error}"
            ) from rename_error

        try:
            shutil.copytree(temp_dest, dest)
            if not valid_clone(dest):
                raise RuntimeError("The copied folder did not pass Git worktree/remote verification.")
        except Exception as copy_error:
            # Remove only the incomplete destination created by this fallback;
            # never remove the original successful clone.
            if os.path.exists(dest):
                shutil.rmtree(dest, ignore_errors=True)
            win_error = getattr(rename_error, "winerror", None)
            detail = f"{type(rename_error).__name__}: {rename_error}"
            if win_error is not None:
                detail += f" (Windows error {win_error})"
            raise RuntimeError(
                "Git cloned the repository successfully, but Windows blocked both "
                "the directory rename and the copy fallback. "
                f"Original clone preserved at '{os.path.abspath(temp_dest)}'. "
                f"Rename failure: {detail}. Copy failure: {type(copy_error).__name__}: {copy_error}. "
                "Try placing the workspace outside OneDrive and retrying."
            ) from copy_error

        # The copied destination is now verified. The temporary source can be removed.
        shutil.rmtree(temp_dest, ignore_errors=True)
    return os.path.abspath(dest)


# ---------------------------------------------------------------- Python (AST) rules
def _kw(call, name):
    return next((k for k in call.keywords if k.arg == name), None)


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _is_mutable(v):
    return isinstance(v, (ast.List, ast.Dict, ast.Set)) or (
        isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in {"list", "dict", "set"})


def _can_exit(loop):
    stack = [(n, 0) for n in loop.body]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, (ast.Return, ast.Raise)) or (isinstance(node, ast.Break) and depth == 0):
            return True
        if isinstance(node, ast.Call) and _dotted(node.func) in {"sys.exit", "exit", "quit", "os._exit"}:
            return True
        d = depth + (1 if isinstance(node, (ast.While, ast.For, ast.AsyncFor)) else 0)
        stack += [(c, d) for c in ast.iter_child_nodes(node)]
    return False


def scan_python(text, add):
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        add(e.lineno or 1, "syntax-error", "low", f"Source file cannot be parsed: {e.msg}", ["startup"])
        return
    globals_mut = set()
    for n in tree.body:
        if isinstance(n, ast.Assign):
            if len(n.targets) == 1 and isinstance(n.targets[0], ast.Tuple) and isinstance(n.value, ast.Tuple) \
                    and len(n.targets[0].elts) == len(n.value.elts):
                pairs = list(zip(n.targets[0].elts, n.value.elts))
            else:
                pairs = [(t, n.value) for t in n.targets]
            globals_mut |= {t.id for t, v in pairs if isinstance(t, ast.Name) and _is_mutable(v)}
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for d in fn.args.defaults + [x for x in fn.args.kw_defaults if x is not None]:
            if _is_mutable(d):
                add(d.lineno, "mutable-default", "medium", f"Mutable default argument in {fn.name}(): shared across calls", ["error"])
        for n in ast.walk(fn):
            name = None
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                if n.func.value.id in globals_mut and n.func.attr in {"append", "extend", "add", "insert"}:
                    name = n.func.value.id
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in globals_mut \
                            and not isinstance(t.slice, ast.Constant):  # a fixed key cannot grow the collection
                        name = t.value.id
            if name:
                add(n.lineno, "unbounded-growth", "low",
                    f"Module-level collection '{name}' grows inside {fn.name}(): check it is bounded or cleared", ["memory"])
    for n in ast.walk(tree):
        if isinstance(n, ast.ExceptHandler):
            broad = n.type is None or (isinstance(n.type, ast.Name) and n.type.id in {"Exception", "BaseException"})
            if n.type is None:
                add(n.lineno, "bare-except", "medium", "Bare 'except:' catches everything, including exit signals", ["error"])
            elif broad and all(isinstance(b, (ast.Pass, ast.Continue)) or (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant)) for b in n.body):
                add(n.lineno, "swallowed-exception", "medium", "Broad exception is silently ignored: failures become invisible", ["error"])
        elif isinstance(n, ast.Compare) and any(isinstance(o, (ast.Eq, ast.NotEq)) for o in n.ops) and any(
                isinstance(c, ast.Constant) and c.value is None for c in n.comparators):
            add(n.lineno, "none-comparison", "low", "Compare with None using equality; use 'is None' / 'is not None'", [])
        elif isinstance(n, ast.While):
            if isinstance(n.test, ast.Constant) and n.test.value is True and not _can_exit(n):
                add(n.lineno, "infinite-loop", "low", "while True without break/return/raise: confirm it is an intended worker loop", ["cpu", "hang"])
            if all(isinstance(b, ast.Pass) for b in n.body):
                add(n.lineno, "busy-wait", "medium", "Loop with an empty body burns CPU while waiting", ["cpu"])
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) and n.value.func.id == "open":
            add(n.lineno, "open-without-with", "low", "open() outside a with-block: file handle may leak", ["memory", "resource"])
        elif isinstance(n, ast.Call):
            d = _dotted(n.func)
            if d in {"eval", "exec"}:
                add(n.lineno, "eval-exec", "high", f"{d}() on dynamic input can run arbitrary code", ["security"])
            if d.startswith("subprocess.") and (k := _kw(n, "shell")) and isinstance(k.value, ast.Constant) and k.value.value is True:
                add(n.lineno, "shell-true", "high", "subprocess with shell=True: command injection risk", ["security"])
            if d == "os.system":
                add(n.lineno, "os-system", "medium", "os.system runs a shell command: prefer subprocess without shell", ["security"])
            if d in {"pickle.load", "pickle.loads"}:
                add(n.lineno, "pickle-load", "medium", "Unpickling untrusted data can run code", ["security"])
            if d == "yaml.load" and not _kw(n, "Loader"):
                add(n.lineno, "yaml-unsafe-load", "medium", "yaml.load without Loader: use yaml.safe_load", ["security"])
            if (d.startswith("requests.") and d.split(".")[-1] in {"get", "post", "put", "delete", "patch", "head", "request"}
                    or d in {"urlopen", "urllib.request.urlopen"}) and not _kw(n, "timeout") and not (d.endswith("urlopen") and len(n.args) >= 3):
                add(n.lineno, "no-timeout", "medium", f"{d}() without timeout: a slow dependency can stall this service and cascade upstream", ["network"])
            if (k := _kw(n, "verify")) and isinstance(k.value, ast.Constant) and k.value.value is False:
                add(n.lineno, "tls-verify-off", "medium", "TLS verification disabled", ["security"])
            if d.split(".")[-1] in {"execute", "executemany"} and n.args:
                a = n.args[0]
                if isinstance(a, ast.JoinedStr) or (isinstance(a, ast.BinOp) and isinstance(a.op, (ast.Mod, ast.Add))) or (
                        isinstance(a, ast.Call) and isinstance(a.func, ast.Attribute) and a.func.attr == "format"):
                    add(n.lineno, "sql-injection", "high", "SQL built by string formatting: use parameterised queries", ["security"])


# ---------------------------------------------------------------- text rules (any language)
SECRET = re.compile(r"""(?i)(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['"]([^'"\s]{8,})['"]""")
PLACEHOLDER = re.compile(r"(?i)(xxx|<|your|example|placeholder|changeme|\{|\$\()")
TEXT_RULES = [
    (re.compile(r"AKIA[0-9A-Z]{16}"), "aws-key", "high", "Possible AWS access key committed", ["security"]),
    (re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"), "private-key", "high", "Private key committed", ["security"]),
    (re.compile(r"\b(TODO|FIXME|HACK|XXX)\b"), "todo-marker", "info", "Unresolved TODO/FIXME marker", []),
]
LANG_RULES = {
    "js": [(re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}"), "empty-catch", "medium", "Empty catch block hides errors", ["error"]),
           (re.compile(r"\beval\s*\("), "eval-exec", "high", "eval() can run arbitrary code", ["security"]),
           (re.compile(r"\.innerHTML\s*="), "inner-html", "medium", "innerHTML assignment: XSS risk", ["security"])],
    "java": [(re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}"), "empty-catch", "medium", "Empty catch block hides errors", ["error"]),
             (re.compile(r"\.printStackTrace\(\)"), "print-stack-trace", "low", "printStackTrace instead of logging", ["error"])],
    "go": [(re.compile(r"\bhttp\.(Get|Post|Head)\("), "no-timeout", "medium",
            "http.Get/Post uses the default client with no timeout", ["network"])],
}


def scan_text(lang, text, add):
    for i, line in enumerate(text.splitlines(), 1):
        for rx, rule, sev, msg, tags in TEXT_RULES + LANG_RULES.get(lang, []):
            if rx.search(line):
                add(i, rule, sev, msg, tags)
        m = SECRET.search(line)
        if m and not PLACEHOLDER.search(m.group(2)) and "environ" not in line and "getenv" not in line:
            add(i, "hardcoded-secret", "high", "Hardcoded credential-like value", ["security"])


# Actionable, rule-specific guidance shown beside every static finding. These are
# remediation patterns, not claims that the flagged line is definitely defective.
RULE_GUIDANCE = {'syntax-error': ('The file could not be parsed', 'The source contains syntax that the language parser rejects. The reported line is where parsing stopped; the actual typo may be on the preceding line.', 'Correct the syntax at or immediately before the reported line, then run the language parser, formatter or compiler in your normal CI pipeline.', 'For Python, run: python -m py_compile path/to/file.py'), 'mutable-default': ('A mutable default value is shared between function calls', 'Python evaluates default arguments once when the function is defined. A list or dictionary default can therefore retain data from an earlier call.', 'Use None as the default and create a fresh collection inside the function.', 'def add_item(item, items=None):\n    if items is None:\n        items = []\n    items.append(item)\n    return items'), 'unbounded-growth': ('A module-level collection may keep growing', 'The function mutates a collection declared at module scope. If entries are never removed or capped, a long-running process can consume increasing memory.', 'Confirm the collection has a lifecycle. Add a maximum size, expiry/cleanup policy, or move request-specific data into a local variable or bounded cache.', 'from collections import deque\nrecent_events = deque(maxlen=1000)'), 'bare-except': ('The handler catches every exception, including process-control exceptions', 'A bare except can hide programming errors and can intercept signals such as KeyboardInterrupt or SystemExit.', 'Catch only the exception types the code can handle. Log unexpected failures and re-raise them.', 'try:\n    operation()\nexcept (ValueError, OSError):\n    logger.exception("Operation failed")\n    raise'), 'swallowed-exception': ('An exception is silently discarded', 'A broad exception handler with no meaningful handling makes failures invisible and can leave the application in an inconsistent state.', 'Catch expected exception classes, record useful context, and either recover explicitly or re-raise the exception.', 'except SpecificError:\n    logger.exception("Could not process request")\n    raise'), 'none-comparison': ('None is compared with equality instead of identity', 'Python style and semantics recommend checking the singleton None with identity operators. Equality can invoke custom comparison behavior.', 'Replace value == None with value is None, and value != None with value is not None.', 'if value is None:\n    handle_missing_value()'), 'infinite-loop': ('The loop appears to have no exit path', 'A constant-true loop without a visible break, return or raise may run indefinitely. Some worker loops are intentional, so inspect the full function before changing it.', 'If it is not an intentional worker, add a termination condition. For workers, use a stop signal and a blocking wait or queue rather than spinning.', 'while not stop_event.is_set():\n    process_next_item()'), 'busy-wait': ('The loop repeatedly checks without doing useful work', 'An empty loop can consume a CPU core while waiting for another event or condition.', 'Wait on an Event, Condition, queue, or sleep with a suitable interval instead of polling continuously.', 'ready_event.wait(timeout=0.5)'), 'open-without-with': ('The file handle may not be closed on every path', 'Opening a file without a context manager relies on later cleanup. Exceptions or early returns can leave the handle open longer than intended.', 'Use a with open(...) block so the handle is closed deterministically. If the code explicitly closes it later, this finding may be a false positive.', 'with open(path, encoding="utf-8") as handle:\n    contents = handle.read()'), 'eval-exec': ('Dynamic text is evaluated as executable code', 'If input can be influenced by a user or external system, eval/exec can execute attacker-controlled code with the application privileges.', 'Avoid dynamic code execution. Parse the expected data format (for example JSON), use an allow-listed command or map input to fixed functions.', 'value = json.loads(untrusted_text)'), 'shell-true': ('A shell command is built or launched through a shell', 'When untrusted text reaches a command executed with shell=True, shell metacharacters can change the command and enable command injection.', 'Pass an argument list to subprocess.run and keep shell=False (the default). Validate each argument against an allow-list.', 'subprocess.run(["tool", "--name", validated_name], check=True, shell=False)'), 'os-system': ('The code launches a command through the system shell', 'os.system passes a command string to a shell, making quoting and untrusted input dangerous and providing limited control over timeouts and output.', 'Use subprocess.run with an argument list, explicit timeout and checked return code.', 'subprocess.run(["tool", argument], check=True, timeout=10)'), 'pickle-load': ('Pickle can execute code while loading data', 'Pickle is a Python object serialization format, not a safe format for untrusted files or network payloads.', 'Never unpickle untrusted or tamperable data. Use JSON or another data-only format; if pickle is required, restrict it to trusted, integrity-protected sources.', 'payload = json.loads(raw_text)'), 'yaml-unsafe-load': ('YAML is loaded with an unsafe loader', 'Depending on the YAML library/version and loader, yaml.load can construct Python objects rather than only data types.', 'Use yaml.safe_load for untrusted or ordinary configuration data, and validate the resulting structure against a schema.', 'config = yaml.safe_load(text)'), 'no-timeout': ('An outbound network request has no explicit timeout', 'A slow or unresponsive dependency can hold a worker/thread open indefinitely and cause request queues and upstream services to back up.', 'Set connect and read timeouts appropriate to the service latency budget. Handle timeout exceptions and consider bounded retries or circuit breaking.', 'requests.get(url, timeout=(3.05, 10))'), 'tls-verify-off': ('TLS certificate verification is disabled', 'Without certificate verification, the client cannot reliably authenticate the remote server, enabling man-in-the-middle attacks.', 'Enable certificate verification. For private certificate authorities, configure the trusted CA bundle rather than disabling verification.', 'requests.get(url, verify="/path/to/ca-bundle.pem")'), 'sql-injection': ('SQL is assembled by string formatting', 'Embedding values into SQL text can let input change the query structure and execute unintended SQL.', 'Use parameterized queries and pass values separately. Identifiers such as table names must come from a strict allow-list because placeholders usually cannot bind identifiers.', 'cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))'), 'aws-key': ('A string resembles an AWS access key', 'A committed access key can be copied from repository history even after the current line is deleted.', 'Treat a real key as compromised: revoke or rotate it, inspect access logs, remove it from repository history where feasible, and load replacement credentials from a secret manager.', 'aws_key = os.environ["AWS_ACCESS_KEY_ID"]'), 'private-key': ('A private key appears to be committed', 'Anyone with repository access may be able to use the key to impersonate a service or decrypt or sign data.', 'Treat it as compromised: revoke or replace the key or certificate, audit use, remove it from history where feasible, and store the replacement in a secret manager.', 'Load the key from a protected secret file or secret manager at runtime.'), 'todo-marker': ('The source contains an unresolved TODO/FIXME marker', 'The marker indicates unfinished work but does not, by itself, prove a defect or vulnerability.', 'Review the surrounding code, create a tracked task with acceptance criteria, and remove the marker once the work is completed or intentionally deferred.', 'No automatic code change is safe for this finding.'), 'empty-catch': ('An empty catch block discards an error', 'The program continues without recording or handling the failure, so the UI or service may appear successful when an operation failed.', 'Handle the expected error, show a useful state to the user, and log unexpected failures with context. Do not expose secrets in logs.', 'catch (error) {\n  logger.error("Request failed", { error });\n  showErrorState("Could not load data");\n}'), 'inner-html': ('HTML is inserted directly into the page', 'Assigning untrusted strings to innerHTML can interpret them as markup or script-capable content, creating a cross-site scripting risk.', 'Use textContent for plain text. If rich HTML is essential, sanitize it with a maintained allow-list sanitizer before insertion.', 'element.textContent = untrustedValue;'), 'print-stack-trace': ('A stack trace is printed directly instead of using application logging', 'Printing stack traces can bypass log levels, structured fields and centralized collection, making production incidents harder to investigate.', 'Use the application logger with exception context and an appropriate severity. Avoid returning stack traces to end users.', 'logger.error("Request failed", exception);'), 'hardcoded-secret': ('A credential-like value appears to be hardcoded', 'Secrets committed to source control can leak through clones, forks, build logs and repository history. The scanner uses a pattern, so verify that the value is a real credential.', 'If real, revoke or rotate it. Move the replacement to a secret manager or environment variable, and scan repository history for copies.', 'secret = os.environ["SERVICE_SECRET"]')}

def explain_finding(finding):
    """Attach practical, cautious remediation guidance to a scanner finding."""
    title, why, fix, example = RULE_GUIDANCE.get(
        finding.get("rule"),
        ("Potential issue detected",
         "The scanner matched a code pattern. Review the surrounding function and runtime context before deciding whether it is a defect.",
         "Inspect the code path, confirm the input and execution conditions, then apply a targeted change and add a regression test.",
         "No generic code change is safe for this finding."),
    )
    what = finding.get("message") or title
    return dict(finding, explanation={"title": title, "what": what, "why": why, "fix": fix, "example": example,
                                      "confidence_note": "Static-analysis result: verify the surrounding code. This is guidance, not an automatically confirmed bug."})


def scan_repo(path, max_files=5000, max_bytes=1_000_000):
    findings, seen, files, langs, skipped = [], set(), 0, {}, 0
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for nm in names:
            lang = EXT.get(os.path.splitext(nm)[1])
            full = os.path.join(root, nm)
            if not lang:
                continue
            if files >= max_files or os.path.getsize(full) > max_bytes:
                skipped += 1
                continue
            try:
                with open(full, encoding="utf-8", errors="ignore") as fh:
                    text = fh.read()
            except OSError:
                continue
            files += 1
            langs[lang] = langs.get(lang, 0) + 1
            rel = os.path.relpath(full, path).replace(os.sep, "/")
            lines = text.splitlines()

            def add(line, rule, sev, msg, tags, rel=rel, lines=lines):
                if 0 < line <= len(lines) and "microrca: ignore" in lines[line - 1]:
                    return  # inline suppression:  some_call()  # microrca: ignore
                if (rel, line, rule) not in seen:
                    seen.add((rel, line, rule))
                    snip = lines[line - 1].strip()[:120] if 0 < line <= len(lines) else ""
                    findings.append(Finding(rel, line, rule, sev, msg, tags, snip))
            if lang == "python":
                scan_python(text, add)
            scan_text(lang, text, add)
    findings.sort(key=lambda f: (-SEV[f.severity], f.file, f.line))
    counts = {s: sum(f.severity == s for f in findings) for s in SEV}
    return {"findings": [asdict(f) for f in findings], "files": files, "languages": langs, "skipped": skipped, "counts": counts}


# ---------------------------------------------------------------- service -> code mapping
def _norm(name):
    n = re.sub(r"[^a-z0-9]", "", name.lower())
    for suf in ("service", "svc", "server"):
        if n.endswith(suf) and len(n) > len(suf):
            return n[: -len(suf)]
    return n


def map_services(repo_path, names):
    """Map service names to a folder or file in the repo. servicemap.json at the repo root overrides guesses."""
    explicit = {}
    p = os.path.join(repo_path, "servicemap.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            explicit = json.load(fh)
    cands = []
    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        depth = os.path.relpath(root, repo_path).count(os.sep) if root != repo_path else -1
        if depth >= 4:
            dirs[:] = []
        rel_root = os.path.relpath(root, repo_path).replace(os.sep, "/")
        for d in dirs:
            cands.append((_norm(d), (rel_root + "/" if rel_root != "." else "") + d, 0))
        for f in files:
            if os.path.splitext(f)[1] in EXT:
                cands.append((_norm(os.path.splitext(f)[0]), (rel_root + "/" if rel_root != "." else "") + f, 1))
    out = {}
    for nm in names:
        if nm in explicit:
            out[nm] = explicit[nm]
            continue
        n = _norm(nm)
        exact = sorted([c for c in cands if c[0] == n], key=lambda c: (c[2], len(c[1])))
        loose = sorted([c for c in cands if n and c[0].startswith(n) and len(n) >= 4], key=lambda c: (c[2], len(c[1])))
        hit = (exact or loose or [None])[0]
        out[nm] = hit[1] if hit else None
    return out


def findings_for(findings, path, fault=None, k=6):
    """Findings under `path` ranked by severity, boosted when their tags match the fault type."""
    if not path:
        return []
    want = FAULT_TAGS.get(fault, set())
    inside = [f for f in findings if f["file"] == path or f["file"].startswith(path.rstrip("/") + "/")]
    inside.sort(key=lambda f: -(SEV[f["severity"]] + (2 if want & set(f["tags"]) else 0)))
    return [explain_finding(dict(f, relevant=bool(want & set(f["tags"])))) for f in inside[:k] if f["severity"] != "info" or want & set(f["tags"])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--json")
    a = ap.parse_args()
    path = fetch_repo(a.src, allow_local=True)
    res = scan_repo(path)
    print(f"Scanned {res['files']} files {res['languages']}; findings: {res['counts']}")
    for f in res["findings"][:20]:
        print(f"[{f['severity']:6}] {f['file']}:{f['line']}  {f['rule']}: {f['message']}")
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
