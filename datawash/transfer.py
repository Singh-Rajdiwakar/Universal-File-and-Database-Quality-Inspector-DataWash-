"""Local, chunked uploads. A server-generated handle owns each private temporary file."""

import base64
import io
import secrets
import shutil
import tempfile
from pathlib import Path

import streamlit as st

from .files import read_text_stream
from .resources import CHUNK, require_room
from .sources import SUPPORTED, _encoding, read_source

ROOT = Path(__file__).parent
PICKER = st.components.v2.component(
    "datawash_transfer",
    js=(ROOT / "transfer.js").read_text(encoding="utf8"),
    css=(ROOT / "transfer.css").read_text(encoding="utf8"),
)


class Upload:
    def __init__(self, name, size, token):
        if (
            not isinstance(name, str)
            or Path(name).suffix[1:].lower() not in SUPPORTED
            or any(c in name for c in ("/", "\\", "\x00"))
        ):
            raise ValueError("Use one of the supported file types.")
        if not isinstance(size, int) or size <= 0:
            raise ValueError("Choose a nonempty file.")
        if size > shutil.disk_usage(tempfile.gettempdir()).free:
            raise ValueError("Free up space on the temporary drive and try again.")
        self.name, self.size, self.file_id = name, size, token
        self.offset = 0
        self.fp = tempfile.TemporaryFile(mode="w+b")  # noqa: SIM115 - owned by the upload session until reset or scan

    def append(self, offset, payload):
        if offset != self.offset or not isinstance(payload, str):
            raise ValueError("Transfer interrupted. Choose the file again.")
        if len(payload) > 4 * ((CHUNK + 2) // 3):
            raise ValueError("Unexpected chunk size. Reopen the file.")
        part = base64.b64decode(payload, validate=True)
        if len(part) != min(CHUNK, self.size - self.offset) or not part:
            raise ValueError("Transfer length mismatch. Choose the file again.")
        self.fp.seek(offset)
        if self.fp.write(part) != len(part):
            raise OSError("Incomplete temporary file.")
        self.offset += len(part)

    @property
    def ready(self):
        return self.size == self.offset and not self.fp.closed

    def getvalue(self):
        if not self.ready:
            raise ValueError("Finish the file transfer before inspecting.")
        require_room(self.size)
        self.fp.seek(0)
        return self.fp.read()

    def close(self):
        self.fp.close()


def read_upload(upload, selection, opts):
    ext = Path(upload.name).suffix.lower()
    if isinstance(upload, Upload) and ext in (".csv", ".tsv", ".txt"):
        if not upload.ready:
            raise ValueError("Wait for the upload to finish.")
        f = upload.fp
        f.seek(0)
        encoding = _encoding(f.read(4), opts["encoding"])
        f.seek(0)
        text = io.TextIOWrapper(f, encoding=encoding, newline=None if ext == ".txt" else "")
        try:
            return read_text_stream(text, ext, opts["sep"], opts.get("text_mode", "Auto"))
        finally:
            text.detach()
    return read_source(upload.getvalue(), upload.name, selection, **opts)


def discard(key):
    prev = st.session_state.pop("file_" + key, None)
    if prev is not None:
        prev.close()
    st.session_state.pop("error_" + key, None)


def clear_uploads():
    for key in ("incoming", "reference"):
        discard(key)


def receive(key, event):
    ss = st.session_state
    if event.get("clear"):
        discard(key)
        return
    token = event["id"]
    item = ss.get("file_" + key)
    if not item or item.file_id != token:
        if event["offset"] != 0:
            raise ValueError("The transfer was interrupted. Choose the file again.")
        discard(key)
        item = Upload(event["name"], event["size"], token)
        ss["file_" + key] = item
    item.append(event["offset"], event["body"])


@st.fragment
def _widget(key):
    ss = st.session_state
    item = ss.get("file_" + key)
    nonce = ss.setdefault("slot_" + key, secrets.token_hex(16))
    data = {
        "slot": nonce,
        "extensions": SUPPORTED,
        "chunk": CHUNK,
        "compact": key == "reference",
        "name": item.name if item else "",
        "id": item.file_id if item else "",
        "size": item.size if item else 0,
        "offset": item.offset if item else 0,
        "error": ss.get("error_" + key, ""),
    }
    if key == "incoming":
        data["art"] = (
            "data:image/svg+xml;base64,"
            + base64.b64encode((ROOT / "assets/folder.svg").read_bytes()).decode()
        )
    result = PICKER(data=data, key="upload_" + key, on_packet_change=lambda: None)
    if result.packet:
        try:
            receive(key, result.packet)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            discard(key)
            ss["error_" + key] = (
                str(exc)
                if isinstance(exc, ValueError)
                else "Could not write the upload. Check temporary storage and retry."
            )
        st.rerun()


def picker(key):
    _widget(key)
    item = st.session_state.get("file_" + key)
    return item if item and item.ready else None
