"""run_files_to_drive with an invented GitHub and Drive: every way a copy can be wrong leaves the public files alone."""
import io
import json
import zipfile
from pathlib import Path

import pytest

import run_files_to_drive as rf
from drive_archive import ArchiveError, digest


def packed(rows=3, body=None):
    """A run file with two shards."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as box:
        for shard in (0, 1):
            box.writestr(f"replay-shard-{shard}.json", body if body is not None else json.dumps({"shard": shard, "rows": [{"day": i} for i in range(rows)]}))
    return out.getvalue()


class Answer:
    """What requests gives back."""

    def __init__(self, status, content=b"", body=None):
        self.status_code, self.content, self.body = status, content, body

    def json(self):
        """The decoded body."""
        return self.body


class Site:
    """GitHub: files by number, and what was asked of it."""

    def __init__(self, files, **listed):
        self.files, self.listed, self.deleted = files, listed, []

    def request(self, method, url, **_):
        """List, read or delete."""
        if url.endswith("/artifacts"):
            rows = [{"id": i, "name": f"replay-shards-of-{i}", "expired": False, "size_in_bytes": len(d), "digest": "sha256:" + digest(d)} | self.listed for i, d in self.files.items()]
            return Answer(200, body={"artifacts": [*rows, {"id": 9, "name": "nse-industries", "expired": False}, {"id": 8, "name": "replay-shards-of-8", "expired": True}]})
        number = int(url.split("/artifacts/")[1].split("/")[0])
        if method == "DELETE":
            self.deleted.append(number)
            return Answer(204)
        return Answer(200, content=self.files[number])


class Drive:
    """The folder: what was stored, and what it gives back."""

    folder_id = "root"

    def __init__(self, folder=None, folders=("F",), spoil=None, late=None, **info):
        """`spoil`: the how-manieth copy comes back one byte short. `info`: what Drive says of each file; `late`: what it says from the third question on."""
        self.folders, self.made = list(folders), []
        self.folder, self.spoil, self.info, self.late, self.asked, self.stored = folder or {"shared": False, "ownedByMe": True}, spoil, info, late or {}, 0, {}

    def check_folder(self):
        """Always writable here."""

    def request(self, method, url, **more):
        """The folder's sharing, or a file's state."""
        body = self.folder
        if url == rf.DRIVE_API and method == "GET":
            body = {"files": [{"id": f} for f in self.folders]}
        elif url == rf.DRIVE_API:
            self.made.append(more["json"])
            self.folders.append("N")
            body = {"id": "N"}
        elif not url.endswith(("/F", "/N")):
            self.asked += 1
            body = {"trashed": False, "shared": False, "ownedByMe": True, "sha256Checksum": url.rsplit("/", 1)[1]} | self.info | (self.late if self.asked > 2 else {})

        class Reply:
            """A context manager, as requests' answer is."""

            def __enter__(self):
                return Answer(200, body=body)

            def __exit__(self, *_):
                return False
        return Reply()

    def put(self, name, data, batch, kind, mime):
        """Stores the bytes under their checksum."""
        assert batch == digest(data) and kind == "data" and name.endswith(".zip")
        self.stored[batch] = data
        return batch

    def download(self, kept):
        """The bytes, spoiled if asked."""
        return self.stored[kept] if self.spoil != len(self.stored) else self.stored[kept][:-1]


def test_the_copies_get_a_folder_of_their_own():
    """Made once, in no other folder and shared with nobody; found again by the next run; two of them are a doubt."""
    site, drive = Site({1: packed()}), Drive(folders=())
    rf.run(hub(site), drive, delete=False)
    rf.run(hub(site), drive, delete=False)
    assert drive.folder_id == "N" and len(drive.made) == 1 and set(drive.made[0]) == {"name", "mimeType", "parents", "appProperties"} and drive.made[0]["parents"] == ["root"]
    with pytest.raises(ArchiveError, match="TWO_DRIVE_FOLDERS"):
        rf.run(hub(site), Drive(folders=("F", "G")), delete=True)
    assert site.deleted == []


def hub(site):
    """The client on the invented site."""
    return rf.GitHub("T", "me/repo", session=site)


def test_copies_are_proven_and_nothing_is_deleted_unless_asked():
    """Two files: both on Drive with their rows counted; deleted only in the run that asks."""
    site, drive = Site({1: packed(3), 2: packed(5)}), Drive()
    done = rf.run(hub(site), drive, delete=False)
    assert [(d["name"], d["shards"], d["rows"], d["deleted"]) for d in done] == [("replay-shards-of-1", 2, 6, False), ("replay-shards-of-2", 2, 10, False)] and len(drive.stored) == 2 and site.deleted == []
    assert all(d["deleted"] for d in rf.run(hub(site), drive, delete=True)) and site.deleted == [1, 2]
    without = Site({1: packed()})
    assert rf.run(hub(without), Drive(sha256Checksum=None), delete=True)[0]["deleted"] and without.deleted == [1]          # no checksum from Drive: worked out from the bytes


@pytest.mark.parametrize("site,drive,why", [
    (Site({1: packed(), 2: packed(4)}), Drive(spoil=2), "DRIVE_COPY_DIFFERS"), (Site({1: packed(), 2: packed(4)}), Drive(trashed=True), "DRIVE_COPY_BINNED"),
    (Site({1: packed()}), Drive(shared=True), "DRIVE_COPY_BINNED"), (Site({1: packed()}), Drive(ownedByMe=False), "DRIVE_COPY_BINNED"), (Site({1: packed()}), Drive(sha256Checksum="0"), "DRIVE_COPY_DIFFERS"),
    (Site({1: packed(), 2: packed(4)}), Drive(late={"trashed": True}), "DRIVE_COPY_BINNED"),
    (Site({1: packed()}, digest="sha256:0"), Drive(), "RUN_FILE_CHECKSUM_MISMATCH"), (Site({1: packed()}, size_in_bytes=rf.MAX_BYTES + 1), Drive(), "RUN_FILE_TOO_LARGE"),
    (Site({1: packed(), 2: b"no zip"}), Drive(), "RUN_FILE_DOES_NOT_OPEN"), (Site({1: packed(body="{")}), Drive(), "RUN_FILE_DOES_NOT_OPEN"), (Site({1: packed(body="[]")}), Drive(), "RUN_FILE_HAS_NO_ROWS"),
    (Site({1: packed(0)}), Drive(), "RUN_FILE_HAS_NO_ROWS"), (Site({}), Drive(), "NO_RUN_FILES_FOUND"), (Site({1: packed()}), Drive({"shared": True, "ownedByMe": True}), "DRIVE_FOLDER_IS_SHARED"), (Site({1: packed()}), Drive({"ownedByMe": True}), "DRIVE_FOLDER_IS_SHARED")])
def test_one_doubt_and_nothing_is_deleted(site, drive, why):
    """A spoiled or binned copy, a wrong checksum, a file that does not open or is empty, a shared folder: the run stops and every public file stays."""
    with pytest.raises(ArchiveError, match=why):
        rf.run(hub(site), drive, delete=True)
    assert site.deleted == []


def test_an_error_names_the_status_and_nothing_else():
    """A refused call: the code, no address."""
    class Refuses:
        """Always 403."""

        def request(self, *_, **__):
            """No."""
            return Answer(403)
    with pytest.raises(ArchiveError, match="^GITHUB_HTTP_403$"):
        hub(Refuses()).files()
    with pytest.raises(ArchiveError):
        rf.GitHub("", "me/repo")


def test_the_job_is_by_hand_on_main_and_does_not_delete_by_itself():
    """No schedule, main only, deleting off until chosen."""
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/run-files-to-drive.yml").read_text(encoding="utf-8")
    assert "schedule:" not in text and "pull_request" not in text and "if: ${{ github.ref == 'refs/heads/main' }}" in text and "default: false" in text


def test_without_settings_it_stops(monkeypatch):
    """No token: one line, code 1."""
    for name in ("GH_TOKEN", "REPO", "DRIVE_OAUTH_TOKEN_JSON"):
        monkeypatch.delenv(name, raising=False)
    assert rf.main() == 1
