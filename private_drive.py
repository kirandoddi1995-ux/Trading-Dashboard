"""Files of the app in the owner's own Drive that may be written again: found by a key, replaced in place, proven, and never in a folder somebody else can see.

`drive_archive.py` keeps what must never change; this is for the diary, whose day may be made anew.
Failure model (written before the code):
- The same day twice: a file is found by its key, not by its name, and replaced; two with one key stop the run.
- An upload that looks complete and is not: a file must come back with the same checksum. Google makes its own file of a document, so its text is read back and must hold the words asked for.
- A folder or a file shared with others: nothing is written into it, or the run stops (`run_files_to_drive.private`, `alone`).
"""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from typing import Any

from drive_archive import API, MAX_BYTES, ArchiveError, DriveArchive, digest
from run_files_to_drive import own_folder, private

UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
DOCUMENT = "application/vnd.google-apps.document"
KEY = re.compile(r"[\w./-]{1,90}")


def folder(drive: DriveArchive, name: str, use: str, parent: str = "root") -> str:
    """The app's folder of this use, made when it is missing; it is the owner's alone."""
    drive.folder_id = own_folder(drive, name, use, parent)
    private(drive)
    return drive.folder_id


def find(drive: DriveArchive, key: str) -> dict[str, Any] | None:
    """The file of this key, or None."""
    if not KEY.fullmatch(key):
        raise ArchiveError("INVALID_KEY")
    with drive.request("GET", API, params={"q": f"trashed=false and appProperties has {{ key='diary' and value='{key}' }}", "fields": "files(id,sha256Checksum,appProperties),nextPageToken", "pageSize": 10}) as answer:
        found = answer.json()
    files = found.get("files", [])
    if found.get("nextPageToken") or len(files) > 1:
        raise ArchiveError("TWO_FILES_WITH_ONE_KEY")
    return files[0] if files else None


def proven(there: dict[str, Any] | None) -> bool:
    """Whether the file was read back after it was written last; a run that broke off between the two leaves it unproven."""
    return bool(there and (there.get("appProperties") or {}).get("proven") == "yes")


def mark(drive: DriveArchive, file_id: str, state: str | None) -> None:
    """Remember on the file itself whether it is proven."""
    with drive.request("PATCH", f"{API}/{file_id}", params={"fields": "id"}, json={"appProperties": {"proven": state}}):
        pass


def alone(drive: DriveArchive, file_id: str) -> dict[str, Any]:
    """What Drive says of the file; stops when it lies in the bin or others can see it."""
    with drive.request("GET", f"{API}/{file_id}", params={"fields": "trashed,shared,ownedByMe,sha256Checksum"}) as answer:
        info = answer.json()
    if info.get("trashed") is not False or info.get("shared") is not False or info.get("ownedByMe") is not True:
        raise ArchiveError("DRIVE_COPY_BINNED_OR_SHARED")
    return info


def store(drive: DriveArchive, parent: str, name: str, data: bytes, key: str, mime: str, *, words: Sequence[str] = ()) -> str:
    """Write or replace one file and prove it; its number on Drive. With `words` it becomes a Google document that must hold them."""
    if not 0 < len(data) <= MAX_BYTES:
        raise ArchiveError("FILE_EMPTY_OR_TOO_LARGE")
    there, sha = find(drive, key), digest(data)
    if there and not words and there.get("sha256Checksum") == sha:
        alone(drive, there["id"])
        return there["id"]
    if there:
        file_id = there["id"]
        alone(drive, file_id)
        mark(drive, file_id, None)
        with drive.request("PATCH", f"{UPLOAD}/{file_id}", params={"uploadType": "media", "fields": "id"}, data=data, headers={"Content-Type": mime}):
            pass
    else:
        about = {"name": name, "parents": [parent], "appProperties": {"diary": key}} | ({"mimeType": DOCUMENT} if words else {})
        line = "diary_" + uuid.uuid4().hex
        body = f"--{line}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(about)}\r\n--{line}\r\nContent-Type: {mime}\r\n\r\n".encode() + data + f"\r\n--{line}--\r\n".encode()
        with drive.request("POST", UPLOAD, params={"uploadType": "multipart", "fields": "id"}, data=body, headers={"Content-Type": f"multipart/related; boundary={line}"}) as answer:
            file_id = answer.json()["id"]
    info = alone(drive, file_id)
    if words:
        with drive.request("GET", f"{API}/{file_id}/export", params={"mimeType": "text/plain"}) as answer:
            text = answer.content.decode("utf-8", "replace")
        if any(w not in text for w in words):
            raise ArchiveError("DOCUMENT_DIFFERS")
    elif (info.get("sha256Checksum") or digest(drive.download(file_id))) != sha:
        raise ArchiveError("DRIVE_COPY_DIFFERS")
    mark(drive, file_id, "yes")
    return file_id
