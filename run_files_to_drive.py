"""Run files of the stage-2 replay from public GitHub to the owner's private Drive: copy, prove, and only then (when asked) delete the public ones.

These files (`replay-shards-of-<run>`) hold prices and anybody can download them (DATA_RIGHTS.md). Asked for by the owner on 28 December 2026: "If any copy fails its check, I delete nothing."
Failure model (written before the code):
- A copy that looks complete and is not: the bytes from GitHub must have GitHub's own checksum, the bytes read back from Drive must be the same, the zip must open and every file in it must be a JSON object with rows.
- One of several fails: nothing at all is deleted. Deleting starts after the last proof, in the same run.
- A Drive folder that others can see would only move the leak (the archive folder is open to a robot account, seen on 28 December 2026): the copies get a folder of their own, and with any sharing on it the run stops before the first copy.
- A second run: the copy already on Drive is found by its checksum and proven again, not stored twice.
- A file already deleted or expired is no longer on GitHub's list; an empty list is an error, not a success.
The log shows names, sizes and counts, never a row.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import sys
import zipfile
from collections.abc import Mapping
from typing import Any

import requests

from drive_archive import API as DRIVE_API
from drive_archive import MAX_BYTES, ArchiveError, DriveArchive, credentials, digest

GITHUB = "https://api.github.com"
NAME = re.compile(r"replay-shards-of-[0-9]{1,20}")
MAX_UNPACKED = 2 * 1024 ** 3
FOLDER, FOLDER_TYPE, USE = "Old replay run files (private)", "application/vnd.google-apps.folder", {"use": "replay-run-files"}
log = logging.getLogger("run_files_to_drive")


class GitHub:
    """The three calls needed: list the run files, read one, delete one."""

    def __init__(self, token: str, repo: str, session: Any = None) -> None:
        """A token and an owner/name, or it stops here."""
        if not token or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ArchiveError("GITHUB_NOT_CONFIGURED")
        self.base, self.session = f"{GITHUB}/repos/{repo}/actions/artifacts", session or requests.Session()
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}

    def _call(self, method: str, url: str, good: int, **more: Any) -> Any:
        """One answer with the wanted status, or an error that carries no address and no token."""
        answer = self.session.request(method, url, headers=self.headers, timeout=(10, 120), **more)
        if answer.status_code != good:
            raise ArchiveError(f"GITHUB_HTTP_{answer.status_code}")
        return answer

    def files(self) -> list[dict[str, Any]]:
        """Every run file of the wanted name that is still there."""
        found: list[dict[str, Any]] = []
        for page in range(1, 51):
            rows = self._call("GET", self.base, 200, params={"per_page": 100, "page": page}).json()["artifacts"]
            found += [r for r in rows if NAME.fullmatch(r["name"]) and not r["expired"]]
            if len(rows) < 100:
                return found
        raise ArchiveError("TOO_MANY_RUN_FILES")

    def read(self, file: Mapping[str, Any]) -> bytes:
        """The zip as GitHub made it, by GitHub's own checksum."""
        if not 0 < file["size_in_bytes"] <= MAX_BYTES:
            raise ArchiveError("RUN_FILE_TOO_LARGE")
        data = self._call("GET", f"{self.base}/{int(file['id'])}/zip", 200).content
        if f"sha256:{digest(data)}" != file.get("digest"):
            raise ArchiveError("RUN_FILE_CHECKSUM_MISMATCH")
        return data

    def delete(self, file: Mapping[str, Any]) -> None:
        """Gone for good."""
        self._call("DELETE", f"{self.base}/{int(file['id'])}", 204)


def contents(data: bytes) -> tuple[int, int]:
    """(files, rows) in the zip; ArchiveError when it does not open or a file in it is no list of rows."""
    rows = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            names = box.namelist()
            if not names or sum(i.file_size for i in box.infolist()) > MAX_UNPACKED:
                raise ArchiveError("RUN_FILE_EMPTY_OR_HUGE")
            for name in names:          # reading a member checks its own checksum too
                shard = json.loads(box.read(name))
                if not isinstance(shard, dict) or not isinstance(shard.get("rows"), list):
                    raise ArchiveError("RUN_FILE_HAS_NO_ROWS")
                rows += len(shard["rows"])
    except (zipfile.BadZipFile, ValueError, EOFError):
        raise ArchiveError("RUN_FILE_DOES_NOT_OPEN") from None
    if not rows:
        raise ArchiveError("RUN_FILE_HAS_NO_ROWS")
    return len(names), rows


def own_folder(drive: DriveArchive, name: str = FOLDER, use: str = USE["use"], parent: str = "root") -> str:
    """The folder for these copies in the owner's Drive: the one an earlier run made, or a new one that nobody else can see. It is known by its use, not by its place: when the owner moves it, it is still the one."""
    wanted = f"mimeType='{FOLDER_TYPE}' and trashed=false and appProperties has {{ key='use' and value='{use}' }}"
    with drive.request("GET", DRIVE_API, params={"q": wanted, "fields": "files(id),nextPageToken", "pageSize": 10}) as answer:
        found = answer.json()
    if found.get("nextPageToken") or len(found.get("files", [])) > 1:
        raise ArchiveError("TWO_DRIVE_FOLDERS")
    if found.get("files"):
        return found["files"][0]["id"]
    with drive.request("POST", DRIVE_API, params={"fields": "id"}, json={"name": name, "mimeType": FOLDER_TYPE, "parents": [parent], "appProperties": {"use": use}}) as answer:
        return answer.json()["id"]


def private(drive: DriveArchive) -> None:
    """Stops unless the folder is the owner's alone."""
    drive.check_folder()
    with drive.request("GET", f"{DRIVE_API}/{drive.folder_id}", params={"fields": "shared,ownedByMe"}) as answer:
        folder = answer.json()
    if folder.get("shared") is not False or folder.get("ownedByMe") is not True:
        raise ArchiveError("DRIVE_FOLDER_IS_SHARED")


def safe(drive: DriveArchive, kept: str, sha: str) -> None:
    """Stops unless this very file lies on Drive now: not in the bin, the owner's alone (a file can be shared by itself), and with the right bytes."""
    with drive.request("GET", f"{DRIVE_API}/{kept}", params={"fields": "trashed,shared,ownedByMe,sha256Checksum"}) as answer:
        info = answer.json()
    if info.get("trashed") is not False or info.get("shared") is not False or info.get("ownedByMe") is not True:
        raise ArchiveError("DRIVE_COPY_BINNED_OR_SHARED")
    if (info.get("sha256Checksum") or digest(drive.download(kept))) != sha:          # Drive does not always give its checksum
        raise ArchiveError("DRIVE_COPY_DIFFERS")


def run(github: GitHub, drive: DriveArchive, *, delete: bool) -> list[dict[str, Any]]:
    """Copy and prove every file; delete them all afterwards if asked. One line per file for the log."""
    files = github.files()
    if not files:
        raise ArchiveError("NO_RUN_FILES_FOUND")
    drive.folder_id = own_folder(drive)
    private(drive)
    done, copies = [], []
    for file in files:
        data = github.read(file)
        shards, rows = contents(data)
        kept = drive.put(f"{file['name']}.zip", data, digest(data), "data", "application/zip")
        back = drive.download(kept)
        if back != data or contents(back) != (shards, rows):
            raise ArchiveError("DRIVE_COPY_DIFFERS")
        safe(drive, kept, digest(data))
        copies.append((kept, digest(data)))
        done.append({"name": file["name"], "bytes": len(data), "shards": shards, "rows": rows, "sha256": digest(data)[:12], "on_drive": True, "deleted": False})
        log.info("%s", json.dumps(done[-1]))
    if delete:
        for kept, sha in copies:          # all of them once more: the first copy is some minutes old by now
            safe(drive, kept, sha)
        for file, line in zip(files, done, strict=True):
            github.delete(file)
            line["deleted"] = True
            log.info("deleted from GitHub: %s", file["name"])
    return done


def main() -> int:
    """Needs GH_TOKEN, REPO and DRIVE_OAUTH_TOKEN_JSON; deletes only when DELETE_PUBLIC is exactly "true"."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    env, drive = os.environ, None
    try:
        github = GitHub(env.get("GH_TOKEN", ""), env.get("REPO", ""))
        drive = DriveArchive(credentials(json.loads(env.get("DRIVE_OAUTH_TOKEN_JSON") or "{}")), "root")
        done = run(github, drive, delete=env.get("DELETE_PUBLIC") == "true")
        log.info("%d files on Drive and proven, %d deleted from GitHub", len(done), sum(d["deleted"] for d in done))
    except ArchiveError as exc:
        log.error("stopped: %s", exc)
        return 1
    except Exception as exc:          # a library's text could carry an address or a token
        log.error("stopped: %s", type(exc).__name__)
        return 1
    finally:
        if drive is not None:
            drive.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
