"""Does every page of the app open, with the real data? Each page is run once as Streamlit would run it, in a process of its own; what it raises and what it says it could not read is written down.

`python page_check.py --app <folder with the release> --out pages.json` (needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN; run with the release's own packages).
Failure model (written before the code):
- A check that changes something: every database connection is read-only here, whatever the page asks for; a refused write is no fault. No order can be sent, and no secret of Telegram or an AI is given.
- A page that hangs holds up the night: each has LIMIT seconds of its own.
- The exchange's and the funds' own sites are not asked by a machine: their names do not resolve here. What a page then says about a connection that failed is not counted, unless a connection to any other site failed as well: then all its words count. Limit: a connection that came about and broke later is not seen as failed.
- The log is public: it gets page names and kinds of errors. The pages' own words go only into the file.
- This file lies in another branch, where modules of the same name are older or newer: its own folder is taken off the path first.
- A page that is renamed or added is found in the app's own menu, never in a list kept here.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import socket
import subprocess  # nosec B404 - runs this same file again, no shell
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

log = logging.getLogger("page_check")
LIMIT, MARK = 240, "PAGE_CHECK "
CLOSED = ("nseindia.com", "nseindia.in", "niftyindices.com", "amfiindia.com", "bseindia.com")
WRITES = ("ReadOnlySqlTransaction",)
UNREACHED = re.compile(r"\((?:gaierror|URLError|ConnectionError|NewConnectionError|MaxRetryError|NameResolutionError)\)")
FAULT = re.compile(r"could not be|cannot be (?:read|reached)|\(\w*(?:Error|Exception|Timeout|Unavailable)\w*\)")


def shut(asked: list[str], failed: list[str]) -> None:
    """Names of the CLOSED sites do not resolve any more; `asked` keeps which were tried, `failed` which connections to any other site did not come about."""
    real, reach = socket.getaddrinfo, socket.socket.connect

    def look(host: Any, *args: Any, **how: Any) -> Any:
        """The real answer, or none."""
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if any(name == site or name.endswith("." + site) for site in CLOSED):
            asked.append(name)
            raise socket.gaierror("not asked by the nightly check")
        try:
            return real(host, *args, **how)
        except OSError:
            failed.append(name)
            raise

    def connect(self: socket.socket, address: Any) -> None:
        """The real connection; IPv6 is left out, because a machine without it goes on with IPv4."""
        try:
            reach(self, address)
        except BlockingIOError:          # under way, not failed
            raise
        except OSError:
            if self.family == socket.AF_INET:
                failed.append(str(address))
            raise
    socket.getaddrinfo = look
    socket.socket.connect = connect  # type: ignore[method-assign]


def read_only() -> None:
    """Every connection made from now on can only read."""
    import psycopg
    real = psycopg.connect

    def connect(*args: Any, **how: Any) -> Any:
        """The same connection, read-only."""
        conn = real(*args, **how)
        conn.read_only = True
        return conn
    psycopg.connect = connect


def one(page: str) -> dict[str, Any]:
    """Run one page here; {"raised": [kinds], "said": [its words about what failed], "closed": how often a closed site was wanted}."""
    here = str(Path(__file__).resolve().parent)
    sys.path[:] = [str(Path.cwd()), *(p for p in sys.path if p not in ("", here))]          # the app's own modules, never those that lie beside this file
    from streamlit.testing.v1 import AppTest
    asked: list[str] = []
    failed: list[str] = []
    shut(asked, failed)
    read_only()
    app = AppTest.from_file(str(Path(page).resolve()), default_timeout=LIMIT - 30)
    app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    app.secrets["positions"] = {"owner_key": "the nightly check, nobody's positions"}
    app.run()
    raised = [str(x.proto.type).rsplit(".", 1)[-1] for x in app.exception]
    said = [str(x.value)[:300] for kind in ("error", "warning") for x in getattr(app, kind) if FAULT.search(str(x.value)) and not (asked and not failed and UNREACHED.search(str(x.value)))]
    return {"raised": [k for k in raised if k not in WRITES], "said": [w for w in said if not any(k in w for k in WRITES)], "closed": len(asked)}


def pages(app: Path) -> list[str]:
    """The files of the app's own menu."""
    found = subprocess.run([sys.executable, "-c", "import app_menu, json; print(json.dumps(sorted({p for _, g in app_menu.GROUPS for p, *_ in g})))"], cwd=app, capture_output=True, text=True, timeout=120, check=True)  # noqa: S603  # nosec B603
    return list(json.loads(found.stdout.strip().splitlines()[-1]))


def check(app: Path) -> dict[str, dict[str, Any]]:
    """{page: what `one` found, or {"raised": [why it gave no answer]}}."""
    out: dict[str, dict[str, Any]] = {}
    for page in pages(app):
        try:
            ran = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--one", page], cwd=app, capture_output=True, text=True, timeout=LIMIT, env=os.environ | {"PYTHONPATH": str(app), "QUANT_ALLOW_INSECURE_LOCAL": "1"})  # noqa: S603  # nosec B603
            answer = next((line for line in reversed(ran.stdout.splitlines()) if line.startswith(MARK)), None)
            out[page] = json.loads(answer[len(MARK):]) if answer else {"raised": ["no answer"], "said": [], "closed": 0}
        except subprocess.TimeoutExpired:
            out[page] = {"raised": [f"not ready after {LIMIT} seconds"], "said": [], "closed": 0}
        log.info("%s: %s raised, %s said", page, out[page]["raised"] or "nothing", len(out[page]["said"]))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--one", help="used by the program itself")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.one:
            print(MARK + json.dumps(one(args.one)))
        else:
            args.out.write_text(json.dumps(check(args.app.resolve())), encoding="utf-8")
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
