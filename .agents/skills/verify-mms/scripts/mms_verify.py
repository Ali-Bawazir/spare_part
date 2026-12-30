#!/usr/bin/env python3
"""MMS verification harness.

Launches the Django app against a disposable database and drives it with
Playwright, so a verification run never touches the repository's tracked
``db.sqlite3`` or ``media/`` directory.

Commands:

    mms_verify.py launch [--port 8765]     prepare, seed, start the server
    mms_verify.py doctor                    is this instance worth driving?
    mms_verify.py goto <path>               open a path and remember it
    mms_verify.py links [pattern]           print the hrefs on the page
    mms_verify.py text [selector]           print visible text
    mms_verify.py count <selector>          count matching elements
    mms_verify.py attr <selector> <attr>    print one attribute of the first match
    mms_verify.py click <selector>          click the first matching element
    mms_verify.py fill <selector> <value>   type into an input
    mms_verify.py select <selector> <value> choose an option in a <select>
    mms_verify.py options <selector>        list a <select>'s options
    mms_verify.py press <selector> <key>    press a key in an element
    mms_verify.py wait <selector>           wait for an element to appear
    mms_verify.py submit --set ... --click  fill a form and submit it, in one page load
    mms_verify.py messages                  print the flash messages
    mms_verify.py shot <name> [--phone]     capture a screenshot + page health
    mms_verify.py stop                      stop the server, remove the scratch state

Every browser command takes ``--user <role>`` to act as another seeded role
(operator, supervisor, technician, manager, procurement), and ``--path`` to
open a specific page instead of the one the last command left.

The signed-in user is ``manager`` / ``demo123`` by default; the password comes
from the seed, so it is never guessed. Every command prints the current URL so
a recipe can assert where it ended up.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
# Evidence lives with the app repo, in the gitignored scratch dir the repo
# already uses for screenshots and QA output.
EVIDENCE_ROOT = REPO_ROOT / ".devtools-screenshots" / "verify-mms"
POINTER = EVIDENCE_ROOT / "current.json"
DEFAULT_PORT = 8765
DEFAULT_USER = "manager"
DEFAULT_PASSWORD = "demo123"
CHROME = "chrome"


# --------------------------------------------------------------------------
# run state
# --------------------------------------------------------------------------

def load_state() -> dict:
    if not POINTER.exists():
        sys.exit("No verification instance is running. Run `mms_verify.py launch` first.")
    return json.loads(POINTER.read_text())


def require_server(state: dict) -> None:
    try:
        with urllib.request.urlopen(f"{state['base_url']}/health/", timeout=5) as r:
            body = json.loads(r.read().decode())
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"The instance at {state['base_url']} is not answering ({exc}). Re-run `launch`.")
    if body.get("status") != "ok":
        sys.exit(f"The instance at {state['base_url']} is unhealthy: {body}")


def env_for(state: dict) -> dict:
    env = dict(os.environ)
    env["DJANGO_SETTINGS_MODULE"] = "verify_settings"
    env["PYTHONPATH"] = os.pathsep.join([str(SCRIPTS_DIR), str(REPO_ROOT), env.get("PYTHONPATH", "")])
    env["MMS_VERIFY_DIR"] = state["run_dir"]
    env["DEBUG"] = "1"
    env["SECRET_KEY"] = "mms-verify-only-not-a-real-secret"
    env["ALLOWED_HOSTS"] = "127.0.0.1,localhost"
    env["MMS_USE_SQLITE"] = "1"
    # Django logs every SQL statement when DEBUG is on. Keep the harness output
    # readable: the run's own output is the signal, not the query log.
    env["DJANGO_LOG_LEVEL"] = "WARNING"
    return env


def manage(state: dict, *args: str, capture: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=str(REPO_ROOT),
        env=env_for(state),
        capture_output=capture,
        text=True,
    )
    if proc.returncode != 0:
        sys.exit(f"manage.py {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}")
    return proc


# --------------------------------------------------------------------------
# launch / stop
# --------------------------------------------------------------------------

def cmd_launch(args: argparse.Namespace) -> None:
    if POINTER.exists():
        old = json.loads(POINTER.read_text())
        if old.get("pid") and _pid_alive(old["pid"]):
            sys.exit(f"A verification instance is already running (pid {old['pid']}, {old['base_url']}). "
                     f"Run `mms_verify.py stop` first.")
        POINTER.unlink()

    run_id = args.run_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    run_dir = EVIDENCE_ROOT / run_id
    evidence = run_dir / "evidence"
    scratch = run_dir / "scratch"
    evidence.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)

    state = {
        "run_id": run_id,
        "run_dir": str(scratch),
        "evidence_dir": str(evidence),
        "port": args.port,
        "base_url": f"http://127.0.0.1:{args.port}",
        "user": args.user,
        "password": args.password,
        "pid": None,
        "log": str(run_dir / "server.log"),
    }
    POINTER.parent.mkdir(parents=True, exist_ok=True)
    POINTER.write_text(json.dumps(state, indent=2))

    print(f"Run dir: {run_dir}")
    print("Migrating the disposable database ...")
    manage(state, "migrate", "--noinput")
    print("Seeding demo data ...")
    manage(state, "seed_demo", "--full", "--password", args.password)

    log = open(state["log"], "w")
    server = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", f"127.0.0.1:{args.port}", "--noreload"],
        cwd=str(REPO_ROOT),
        env=env_for(state),
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    state["pid"] = server.pid
    POINTER.write_text(json.dumps(state, indent=2))

    deadline = time.time() + 60
    while time.time() < deadline:
        if server.poll() is not None:
            sys.exit(f"The server exited early. Log:\n{pathlib.Path(state['log']).read_text()[-4000:]}")
        try:
            with urllib.request.urlopen(f"{state['base_url']}/health/", timeout=2) as r:
                body = json.loads(r.read().decode())
            if body.get("status") == "ok":
                print(f"Ready: {state['base_url']} (health ok, db ok)")
                print(f"Evidence: {evidence}")
                return
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    sys.exit("The server did not become healthy within 60s. Log:\n"
             f"{pathlib.Path(state['log']).read_text()[-4000:]}")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_stop(args: argparse.Namespace) -> None:
    if not POINTER.exists():
        print("No verification instance is running.")
        return
    state = json.loads(POINTER.read_text())
    pid = state.get("pid")
    if pid and _pid_alive(pid):
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except OSError:
            os.kill(pid, signal.SIGTERM)
        for _ in range(40):
            if not _pid_alive(pid):
                break
            time.sleep(0.25)
        if _pid_alive(pid):
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except OSError:
                os.kill(pid, signal.SIGKILL)
        print(f"Stopped the server (pid {pid}).")
    else:
        print("The server was already stopped.")
    if not args.keep_evidence:
        scratch = pathlib.Path(state["run_dir"])
        if scratch.exists():
            shutil.rmtree(scratch)
            print(f"Removed the scratch state at {scratch}")
        print(f"Evidence kept at {state['evidence_dir']}")
    POINTER.unlink()


# --------------------------------------------------------------------------
# browser
# --------------------------------------------------------------------------

def _browser(state: dict):
    from playwright.sync_api import sync_playwright

    return sync_playwright().start()


def _new_context(pw, state: dict, viewport: dict | None = None):
    storage = pathlib.Path(state["run_dir"]) / "storage.json"
    context = pw.chromium.launch(channel=CHROME).new_context(
        viewport=viewport or {"width": 1440, "height": 900},
        locale="en-US",
        storage_state=str(storage) if storage.exists() else None,
    )
    return context


def _save_state(context) -> None:
    pass  # storage state is written by the caller that owns the context


def _sign_in(page, state: dict) -> None:
    """Sign in as the demo user this run is working as.

    The check for an existing session reads the page URL, so the page must
    already be on the site: a fresh page starts at about:blank, which is
    not the login page and would be read as 'already signed in'.

    When the role changes the saved session belongs to the previous user,
    so that one is signed out first — otherwise the login page would
    redirect away and the command would keep driving the old user's
    session.
    """
    user = state["user"]
    if state.get("signed_in_user") and state["signed_in_user"] != user:
        page.goto(f"{state['base_url']}/accounts/logout/", wait_until="networkidle")
        state["signed_in_user"] = None
    page.goto(f"{state['base_url']}/accounts/login/", wait_until="networkidle")
    if "/accounts/login/" not in page.url:
        state["signed_in_user"] = user
        return  # the session cookie still works; the login page redirected away
    page.fill("input[name=username]", user)
    page.fill("input[name=password]", state["password"])
    page.click("button[type=submit], input[type=submit]")
    page.wait_for_load_state("networkidle")
    if "/accounts/login/" in page.url:
        err = page.query_selector(".mms-form-nonfield")
        detail = err.inner_text().strip() if err else "unknown error"
        sys.exit(f"Sign-in failed for {user}: {detail}")
    state["signed_in_user"] = user
    POINTER.write_text(json.dumps(state, indent=2))


def _with_page(state: dict, fn, viewport: dict | None = None):
    """Run ``fn`` against a signed-in page and return what it produced.

    The page is closed when this returns, so the facts a caller wants to
    report (URL, title) are captured here, while the page was still open.
    """
    pw = _browser(state)
    context = _new_context(pw, state, viewport)
    page = context.new_page()
    errors: list[str] = []
    failures: list[str] = []
    facts: dict = {}
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("requestfailed", lambda r: failures.append(f"{r.url} {r.failure}"))
    try:
        _sign_in(page, state)
        result = fn(page)
        facts["url"] = page.url
        facts["title"] = page.title()
        context.storage_state(path=str(pathlib.Path(state["run_dir"]) / "storage.json"))
        return result, facts, errors, failures
    finally:
        context.close()
        pw.stop()


def _open(page, state: dict, path: str | None = None) -> None:
    """Navigate to a path.

    With no path, go back to the page the last ``goto`` recorded, so a
    recipe reads as a sequence of steps against one page.
    """
    target = path or state.get("current_path") or "/"
    if not target.startswith("http"):
        target = f"{state['base_url']}{target}"
    page.goto(target, wait_until="networkidle")


def _remember(state: dict, path: str) -> None:
    state["current_path"] = path if path.startswith("/") else "/"
    POINTER.write_text(json.dumps(state, indent=2))


def cmd_goto(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        return None

    _, facts, _, _ = _with_page(state, run)
    _remember(state, args.path)
    print(f"URL: {facts['url']}")
    print(f"Title: {facts['title']}")


def cmd_click(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        page.click(args.selector)
        page.wait_for_load_state("networkidle")
        return None

    _, facts, _, _ = _with_page(state, run)
    print(f"URL: {facts['url']}")


def cmd_dblclick(args: argparse.Namespace) -> None:
    """Two clicks in quick succession — the way a phone double tap lands.

    Reports what the server was sent, because the bug this catches is a
    second post of the same rendered form: Django's login() rotates the
    CSRF secret, so the second post carries a token that no longer matches
    the cookie and is refused with a 403 dead end.

    This command does not sign in. The page under test is the sign-in page
    itself, and a session that is already signed in cannot show the bug.
    """
    state = load_state()
    require_server(state)

    pw = _browser(state)
    context = pw.chromium.launch(channel=CHROME).new_context(
        viewport={"width": 390, "height": 844},
        locale="en-US",
    )
    page = context.new_page()
    posts: list[str] = []
    answers: list[dict] = []

    page.on(
        "request",
        lambda r: posts.append(r.url) if r.method == "POST" else None,
    )

    def on_response(response):
        if response.request.method != "POST":
            return
        try:
            text = response.text()
        except Exception:
            text = ""
        answers.append(
            {
                "status": response.status,
                "dead_end": "CSRF verification failed" in text,
            }
        )

    page.on("response", on_response)
    try:
        page.goto(f"{state['base_url']}{args.path}", wait_until="networkidle")
        for pair in args.fill or []:
            # Split on the last "=", so a selector may contain one.
            selector, _, value = pair.rpartition("=")
            page.fill(selector, value)
        box = page.locator(args.selector).bounding_box()
        if box is None:
            sys.exit(f"No element matches {args.selector}")
        x = box["x"] + box["width"] / 2
        y = box["y"] + box["height"] / 2
        page.mouse.click(x, y)
        time.sleep(args.gap)
        page.mouse.click(x, y)
        try:
            page.wait_for_load_state("networkidle")
        except Exception:
            pass
        page.wait_for_timeout(500)
        try:
            body = page.content()
        except Exception:
            body = ""
        result = {
            "posts": posts,
            "answers": answers,
            "dead_end_page": "CSRF verification failed" in body,
            "url": page.url,
        }
    finally:
        context.close()
        pw.stop()

    print(f"URL: {result['url']}")
    print(f"POSTs sent: {len(result['posts'])}")
    for url in result["posts"]:
        print(f"  -> {url}")
    for answer in result["answers"]:
        note = "   <- Django's CSRF dead end" if answer["dead_end"] else ""
        print(f"  answered {answer['status']}{note}")
    if result["dead_end_page"] or any(a["dead_end"] for a in result["answers"]):
        print("FAIL: the double tap landed on Django's CSRF dead end")
        return
    if len(result["posts"]) > 1:
        print(
            "FAIL: the double tap posted "
            f"{len(result['posts'])} times — the second post is the hazard "
            "(it carries a token the sign-in already rotated)"
        )
        return
    print("OK: the double tap posted once and reached the app")


def cmd_fill(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        page.fill(args.selector, args.value)
        return None

    _, facts, _, _ = _with_page(state, run)
    print(f"Filled {args.selector} at {facts['url']}")


def cmd_select(args: argparse.Namespace) -> None:
    """Choose an option in a <select>.

    ``fill`` does not work on a select element, and the option labels in
    this app carry live data ("Grease 5L (GREASE-5L) - In stock: 9"), so
    the option is chosen by its value.
    """
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        page.select_option(args.selector, args.value)
        return None

    _, facts, _, _ = _with_page(state, run)
    print(f"Selected {args.value} in {args.selector} at {facts['url']}")


def cmd_options(args: argparse.Namespace) -> None:
    """List the options of a <select> as value / label.

    Use this to find the value to pass to ``select`` instead of reading a
    label that changes with the data.
    """
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        return page.eval_on_selector_all(
            f"{args.selector} option",
            "els => els.map(e => [e.value, e.textContent.trim().slice(0, 80)])",
        )

    options, facts, _, _ = _with_page(state, run)
    for value, label in options:
        print(f"{value}\t{label}")


def cmd_messages(args: argparse.Namespace) -> None:
    """Print the flash messages the last action left on the page.

    A rejected form re-renders the page with no message, so a recipe that
    submits has to read the outcome. This is how.
    """
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        return page.eval_on_selector_all(
            ".mms-alert,.alert,.mms-message",
            "els => els.map(e => e.innerText.trim().slice(0, 200))",
        )

    messages, facts, _, _ = _with_page(state, run)
    for message in messages:
        print(message)
    if not messages:
        print("(no messages)")
    print(f"URL: {facts['url']}")


def cmd_submit(args: argparse.Namespace) -> None:
    """Fill a form and submit it, in one page load.

    A form is one user journey: the values the user types are on the page
    they typed them into. Running the fields as separate commands would
    reload the page between them and lose the earlier values, so this
    command opens the page once, applies the values in order, and clicks
    the submit button.

        mms_verify.py submit --path /issues/new/ \\
            --set "#id_machine=1" \\
            --set "#id_description=belt squeal" \\
            --click "#submit-btn"
    """
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        for item in args.set or []:
            selector, _, value = item.rpartition("=")
            if not selector:
                sys.exit(f"--set needs SELECTOR=VALUE, got {item!r}")
            if selector.startswith("@"):
                # @name=value checks a checkbox of that name.
                page.check(f"input[name='{selector[1:]}']")
                continue
            tag = page.eval_on_selector(selector, "e => e.tagName")
            if tag == "SELECT":
                page.select_option(selector, value)
            else:
                page.fill(selector, value)
            # Some fields reload part of the page (the issue form fetches
            # the failure modes for the chosen machine). Let that settle
            # before the next value goes in.
            page.wait_for_timeout(600)
        for selector in args.click or []:
            page.click(selector)
            page.wait_for_load_state("networkidle")
        # Read the flash messages on the page the submit landed on. They are
        # consumed when they are shown, so a later reload would lose them.
        return page.eval_on_selector_all(
            ".mms-alert,.alert,.mms-message",
            "els => els.map(e => e.innerText.trim().slice(0, 200))",
        )

    messages, facts, _, _ = _with_page(state, run)
    for message in messages:
        print(message)
    if not messages:
        print("(no messages)")
    print(f"URL: {facts['url']}")
    print(f"Title: {facts['title']}")


def cmd_press(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        page.press(args.selector, args.key)
        page.wait_for_load_state("networkidle")
        return None

    _, facts, _, _ = _with_page(state, run)
    print(f"URL: {facts['url']}")


def cmd_wait(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        page.wait_for_selector(args.selector, timeout=args.timeout)
        return None

    _, facts, _, _ = _with_page(state, run)
    print(f"Found {args.selector} at {facts['url']}")


def cmd_text(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        if args.selector:
            el = page.query_selector(args.selector)
            return el.inner_text().strip() if el else ""
        return page.inner_text("body")

    text, facts, _, _ = _with_page(state, run)
    print(text)
    print(f"URL: {facts['url']}")


def cmd_count(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        return page.locator(args.selector).count()

    count, facts, _, _ = _with_page(state, run)
    print(count)


def cmd_attr(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        el = page.query_selector(args.selector)
        return el.get_attribute(args.attr) if el else None

    value, facts, _, _ = _with_page(state, run)
    print(value if value is not None else "")
    print(f"URL: {facts['url']}")


def cmd_links(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)

    def run(page):
        _open(page, state, args.path)
        return page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => [e.innerText.trim().split('\\n')[0], e.getAttribute('href')])",
        )

    links, facts, _, _ = _with_page(state, run)
    for label, href in links:
        if args.pattern and args.pattern not in href:
            continue
        print(f"{href}\t{label}")


def cmd_shot(args: argparse.Namespace) -> None:
    state = load_state()
    require_server(state)
    evidence = pathlib.Path(state["evidence_dir"])
    evidence.mkdir(parents=True, exist_ok=True)
    viewports = [("desktop", {"width": 1440, "height": 900})]
    if args.phone:
        viewports.append(("phone", {"width": 390, "height": 844}))

    results = []
    for label, viewport in viewports:
        shot_path = evidence / f"{args.name}-{label}.png"

        def run(page):
            _open(page, state, args.path)
            page.screenshot(path=str(shot_path), full_page=True)
            return {
                "url": page.url,
                "status": page.title(),
                "horizontal_scroll": page.evaluate(
                    "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
                ),
                "overflow_offenders": page.evaluate(
                    """() => {
                        // The bug this looks for is a wide table inside a card
                        // with overflow:hidden: the data is unreachable and
                        // the page does not scroll sideways either. So only
                        // content that sticks out to the RIGHT counts.
                        // A hidden off-canvas menu sticks out to the left,
                        // and that is the design, not a defect.
                        const vw = document.documentElement.clientWidth;
                        const out = [];
                        for (const el of document.querySelectorAll('body *')) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 0 && r.right > vw + 1) {
                                out.push(el.tagName.toLowerCase() +
                                         (el.id ? '#' + el.id : '') +
                                         (el.className && typeof el.className === 'string'
                                            ? '.' + el.className.trim().split(/\\s+/).join('.') : ''));
                            }
                        }
                        return [...new Set(out)].slice(0, 10);
                    }"""
                ),
            }

        extra, facts, errors, failures = _with_page(state, run, viewport)
        results.append({
            "name": args.name,
            "viewport": label,
            "url": extra["url"],
            "status": extra["status"],
            "screenshot": str(shot_path),
            "horizontal_scroll": extra["horizontal_scroll"],
            "overflow_offenders": extra["overflow_offenders"],
            "console_errors": errors[:5],
            "failed_requests": failures[:5],
        })

    report = evidence / "report.json"
    existing = json.loads(report.read_text()) if report.exists() else []
    existing.extend(results)
    report.write_text(json.dumps(existing, indent=2))
    for r in results:
        print(f"{r['screenshot']}  url={r['url']}  console_errors={len(r['console_errors'])}  "
              f"failed_requests={len(r['failed_requests'])}  horizontal_scroll={r['horizontal_scroll']}")


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------

def cmd_doctor(args: argparse.Namespace) -> None:
    state = load_state()
    problems: list[str] = []
    notes: list[str] = []

    try:
        with urllib.request.urlopen(f"{state['base_url']}/health/", timeout=5) as r:
            body = json.loads(r.read().decode())
        if body.get("status") != "ok":
            problems.append(f"health is not ok: {body}")
        else:
            notes.append(f"health ok (db {body.get('db')})")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"health endpoint unreachable: {exc}")

    scratch = pathlib.Path(state["run_dir"])
    db_file = scratch / "db.sqlite3"
    if not db_file.exists():
        problems.append(f"the disposable database is missing at {db_file}")
    else:
        notes.append(f"disposable database present ({db_file.stat().st_size} bytes)")

    if not problems:
        try:
            probe = manage(state, "shell", "-c",
                           "from accounts.models import User;"
                           "from maintenance.models import MaintenanceIssue, Machine, WorkOrder;"
                           "from procurement.models import PurchaseRequest;"
                           "print(User.objects.count(), Machine.objects.count(),"
                           " MaintenanceIssue.objects.count(), WorkOrder.objects.count(),"
                           " PurchaseRequest.objects.count())")
            counts = probe.stdout.strip().splitlines()[-1].split()
            users, machines, issues, wos, prs = (int(c) for c in counts)
            notes.append(f"seeded: {users} users, {machines} machines, {issues} issues, {wos} work orders, {prs} purchase requests")
            for label, value in (("users", users), ("machines", machines), ("issues", issues)):
                if value == 0:
                    problems.append(f"the seed produced no {label}")
            locked = manage(state, "shell", "-c",
                            "from axes.models import AccessAttempt;"
                            "print(AccessAttempt.objects.filter(username='%s', failures_since_start__gte=3).count())"
                            % state["user"]).stdout.strip().splitlines()[-1]
            if locked != "0":
                problems.append(f"the demo account {state['user']} is locked out by django-axes "
                                f"({locked} recent failures). Run `manage.py axes_reset` and retry.")
            else:
                notes.append(f"django-axes has not locked {state['user']}")
        except SystemExit:
            raise
        except Exception as exc:  # noqa: BLE001
            problems.append(f"could not read the seeded data: {exc}")

    if not problems:
        def run(page):
            page.goto(f"{state['base_url']}/", wait_until="networkidle")
            return page.url

        url, facts, errors, failures = _with_page(state, run)
        if "/accounts/login/" in url:
            problems.append(f"the seeded sign-in did not work for {state['user']}")
        else:
            notes.append(f"signed in as {state['user']}, dashboard at {url}")
        if errors:
            notes.append(f"{len(errors)} console error(s) on the dashboard (not necessarily fatal)")

    print("DOCTOR")
    for note in notes:
        print(f"  ok   {note}")
    for problem in problems:
        print(f"  FAIL {problem}")
    if problems:
        sys.exit(1)
    print("The instance is worth driving.")


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    # Every browser command can act as another seeded role. The role is
    # remembered, so the next command continues as the same user.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--user", default=None,
                         help="act as this seeded role (operator, supervisor, technician, manager, procurement)")

    p = sub.add_parser("launch", help="prepare, seed and start the server")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--run-id", default=None)
    p.add_argument("--user", default=DEFAULT_USER)
    p.add_argument("--password", default=DEFAULT_PASSWORD)
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser("stop", help="stop the server and remove the scratch state")
    p.add_argument("--keep-evidence", action="store_true")
    p.set_defaults(func=cmd_stop)

    p = sub.add_parser("doctor", help="check the instance is worth driving")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("goto", parents=[common], help="open a path and remember it")
    p.add_argument("path")
    p.set_defaults(func=cmd_goto)

    p = sub.add_parser("click", parents=[common], help="click the first matching element")
    p.add_argument("selector")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_click)

    p = sub.add_parser("dblclick", help="click twice in quick succession, the way a phone double tap lands")
    p.add_argument("selector")
    p.add_argument("--path", default="/accounts/login/", help="the page to open (not signed in)")
    p.add_argument("--gap", type=float, default=0.15, help="seconds between the two clicks")
    p.add_argument("--fill", action="append", default=None,
                   help="fill a field before the clicks, as selector=value; repeatable")
    p.set_defaults(func=cmd_dblclick)

    p = sub.add_parser("fill", parents=[common], help="type into an input")
    p.add_argument("selector")
    p.add_argument("value")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_fill)

    p = sub.add_parser("select", parents=[common], help="choose an option in a <select> by value")
    p.add_argument("selector")
    p.add_argument("value")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_select)

    p = sub.add_parser("options", parents=[common], help="list the options of a <select>")
    p.add_argument("selector")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_options)

    p = sub.add_parser("submit", parents=[common], help="fill a form and submit it, in one page load")
    p.add_argument("--path", default=None, help="the page with the form")
    p.add_argument("--set", action="append", metavar="SELECTOR=VALUE",
                   help="a value to put in the form; repeatable; @name checks a checkbox. "
                        "The split is on the last '=', so a selector may contain one.")
    p.add_argument("--click", action="append", metavar="SELECTOR",
                   help="a button or checkbox to click, in order; repeatable")
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("messages", parents=[common], help="print the flash messages on the page")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_messages)

    p = sub.add_parser("press", parents=[common], help="press a key in an element")
    p.add_argument("selector")
    p.add_argument("key")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_press)

    p = sub.add_parser("wait", parents=[common], help="wait for an element")
    p.add_argument("selector")
    p.add_argument("--timeout", type=int, default=15000)
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_wait)

    p = sub.add_parser("text", parents=[common], help="print visible text")
    p.add_argument("selector", nargs="?")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_text)

    p = sub.add_parser("count", parents=[common], help="count matching elements")
    p.add_argument("selector")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_count)

    p = sub.add_parser("attr", parents=[common], help="print an attribute of the first match")
    p.add_argument("selector")
    p.add_argument("attr")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_attr)

    p = sub.add_parser("links", parents=[common], help="print the hrefs on the page")
    p.add_argument("pattern", nargs="?", help="only hrefs containing this")
    p.add_argument("--path", default=None, help="open this page first")
    p.set_defaults(func=cmd_links)

    p = sub.add_parser("shot", parents=[common], help="capture a screenshot and the page health")
    p.add_argument("name")
    p.add_argument("--path", default=None, help="open this page first")
    p.add_argument("--phone", action="store_true", help="also capture at 390x844")
    p.set_defaults(func=cmd_shot)

    args = parser.parse_args()
    # `launch --user` names the user the run signs in as; on every other
    # command it switches the role the run acts as.
    if getattr(args, "user", None) and args.cmd not in ("launch", "stop"):
        state = load_state()
        state["user"] = args.user
        POINTER.write_text(json.dumps(state, indent=2))
    args.func(args)


if __name__ == "__main__":
    main()
