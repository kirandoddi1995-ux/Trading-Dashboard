"""private_drive.py with an invented Drive: written, replaced, proven, never where others look."""
import json

import pytest

import private_drive as pr
from drive_archive import ArchiveError, digest


class Reply:
    """An answer that is its own context manager."""

    def __init__(self, body=None, content=b""):
        self.body, self.content = body, content

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def json(self):
        """The decoded body."""
        return self.body


class Drive:
    """Files by number: {"name", "key" or "use", "data", "parent", "doc"}."""

    def __init__(self, shared=False, spoil=False, checksum=True):
        self.files, self.folder_id, self.shared, self.spoil, self.checksum, self.sent = {}, "root", shared, spoil, checksum, []

    def check_folder(self):
        """Writable."""

    def _new(self, **what):
        """A number for a new file."""
        number = f"id{len(self.files)}"
        self.files[number] = what
        return number

    def request(self, method, url, params=None, data=None, headers=None, json=None):
        """The few calls that are made."""
        params = params or {}
        if method == "GET" and url == pr.API:
            field = "diary" if "key='diary'" in params["q"] else "use"
            value = params["q"].split("value='")[1].split("'")[0]
            return Reply({"files": [{"id": i, "sha256Checksum": digest(f.get("data", b"")) if self.checksum else None, "appProperties": {"proven": f.get("proven")}} for i, f in self.files.items() if f.get(field) == value]})
        if method == "POST" and url == pr.API:
            return Reply({"id": self._new(use=json["appProperties"]["use"], name=json["name"], parent=json["parents"][0])})
        if method == "POST":
            about, payload = data.split(b"\r\n\r\n", 2)[1:]
            about, payload = __import__("json").loads(about.split(b"\r\n--")[0]), payload.rsplit(b"\r\n--", 1)[0]
            self.sent.append(about["name"])
            return Reply({"id": self._new(diary=about["appProperties"]["diary"], name=about["name"], parent=about["parents"][0], data=payload[:-1] if self.spoil else payload, doc=about.get("mimeType"))})
        number = url.removesuffix("/export").rsplit("/", 1)[1]
        if method == "PATCH" and json:
            self.files[number] |= json["appProperties"]
            return Reply({})
        if method == "PATCH":
            self.files[number]["data"] = data
            self.sent.append("again")
            return Reply({})
        if url.endswith("/export"):
            return Reply(content=self.files[number]["data"])
        return Reply({"trashed": False, "shared": self.shared, "ownedByMe": True, "sha256Checksum": digest(self.files[number].get("data", b"")) if self.checksum else None})

    def download(self, number):
        """The bytes."""
        return self.files[number]["data"]

    def close(self):
        """Nothing is open."""


def test_a_file_is_written_once_replaced_when_it_changed_and_proven():
    """By its key; the same bytes are not sent again."""
    for checksum in (True, False):
        drive = Drive(checksum=checksum)
        place = pr.folder(drive, "Diary", "market-diary")
        assert pr.folder(drive, "Diary", "market-diary") == place and drive.files[place]["parent"] == "root"
        first = pr.store(drive, place, "a.xlsx", b"one", "2026-12-29/workbook", "x/y")
        assert pr.store(drive, place, "a.xlsx", b"one", "2026-12-29/workbook", "x/y") == first
        assert pr.store(drive, place, "a.xlsx", b"two", "2026-12-29/workbook", "x/y") == first and drive.files[first]["data"] == b"two"
        assert drive.sent == (["a.xlsx", "again"] if checksum else ["a.xlsx", "again", "again"])
    doc = pr.store(drive, place, "Diary", b"<h1>The day</h1>", "2026-12-29/document", "text/html", words=["The day"])
    assert drive.files[doc]["doc"] == pr.DOCUMENT and pr.proven(pr.find(drive, "2026-12-29/document")) and not pr.proven(None)
    with pytest.raises(ArchiveError):
        pr.store(drive, place, "Diary", b"<h1>Other</h1>", "2026-12-29/document", "text/html", words=["The day"])
    assert not pr.proven(pr.find(drive, "2026-12-29/document"))          # broke off before it was proven: the next run makes it anew


def test_every_wrong_copy_stops():
    """A short copy, a document without its words, a shared folder or file, two files with one key, an odd key, nothing to write."""
    with pytest.raises(ArchiveError, match="DIFFERS"):
        pr.store(Drive(spoil=True), "f", "a", b"one", "k", "x/y")
    with pytest.raises(ArchiveError, match="DOCUMENT"):
        pr.store(Drive(), "f", "a", b"one", "k", "text/html", words=["two"])
    with pytest.raises(ArchiveError, match="SHARED"):
        pr.folder(Drive(shared=True), "Diary", "market-diary")
    with pytest.raises(ArchiveError, match="SHARED"):
        pr.store(Drive(shared=True), "f", "a", b"one", "k", "x/y")
    two = Drive()
    two.files = {"a": {"diary": "k"}, "b": {"diary": "k"}}
    for drive, data, key, text in ((two, b"one", "k", "TWO_FILES"), (Drive(), b"one", "k' or x", "INVALID"), (Drive(), b"", "k", "EMPTY")):
        with pytest.raises(ArchiveError, match=text):
            pr.store(drive, "f", "a", data, key, "x/y")
    assert json.dumps(two.sent) == "[]"
