"""AES-256-GCM at-rest encryption for recording files. Keys never go in config.yaml."""

from __future__ import annotations

import base64
import os
import struct
from collections.abc import Iterator
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"TKTVENC1"
VERSION = 1
NONCE_LEN = 12
TAG_LEN = 16
KEY_LEN = 32
DEFAULT_CHUNK = 64 * 1024
KEY_ENV = "TAKTVIEW_RECORDING_KEY"
KEY_FILENAME = "recording-key.bin"


class RecordingCryptoError(ValueError):
    """Raised when encryption or decryption fails closed."""


def parse_recording_key(raw: str) -> bytes:
    text = raw.strip()
    if not text:
        raise RecordingCryptoError("recording key is empty")
    if len(text) == 64:
        try:
            key = bytes.fromhex(text)
        except ValueError as exc:
            raise RecordingCryptoError("recording key hex is invalid") from exc
        if len(key) != KEY_LEN:
            raise RecordingCryptoError("recording key must be 32 bytes")
        return key
    try:
        key = base64.b64decode(text, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise RecordingCryptoError("recording key must be base64 or hex") from exc
    if len(key) != KEY_LEN:
        raise RecordingCryptoError("recording key must be 32 bytes")
    return key


def key_file_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / KEY_FILENAME


def load_or_create_key(data_dir: str | Path, *, create: bool) -> bytes:
    env = os.environ.get(KEY_ENV, "").strip()
    if env:
        return parse_recording_key(env)
    path = key_file_path(data_dir)
    if path.exists():
        if path.is_symlink():
            raise RecordingCryptoError("recording key file must not be a symlink")
        data = path.read_bytes()
        if len(data) != KEY_LEN:
            raise RecordingCryptoError("recording key file is invalid")
        return data
    if not create:
        raise RecordingCryptoError(
            "recording encryption is enabled but no key is available; "
            "set TAKTVIEW_RECORDING_KEY or restore data/recording-key.bin"
        )
    return _atomic_create_key(path)


def _atomic_create_key(path: Path) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(KEY_LEN)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(str(path), flags, 0o600)
    except FileExistsError:
        data = path.read_bytes()
        if len(data) != KEY_LEN:
            raise RecordingCryptoError("recording key file is invalid") from None
        return data
    try:
        os.write(fd, key)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return key


def _pack_header(filename: str, station_id: str, timestamp: str, chunk_size: int) -> bytes:
    name_b = filename.encode("utf-8")
    station_b = station_id.encode("utf-8")
    ts_b = timestamp.encode("utf-8")
    if max(len(name_b), len(station_b), len(ts_b)) > 65535:
        raise RecordingCryptoError("encryption header field is too long")
    return b"".join(
        [
            MAGIC,
            struct.pack("!BB", VERSION, 0),
            struct.pack("!H", len(name_b)),
            name_b,
            struct.pack("!H", len(station_b)),
            station_b,
            struct.pack("!H", len(ts_b)),
            ts_b,
            struct.pack("!I", chunk_size),
        ]
    )


def _read_exact(handle: object, size: int) -> bytes:
    data = handle.read(size)  # type: ignore[attr-defined]
    if not isinstance(data, bytes) or len(data) != size:
        raise RecordingCryptoError("encrypted recording is truncated")
    return data


def _unpack_header(handle: object) -> tuple[str, str, str, int, bytes]:
    magic = _read_exact(handle, len(MAGIC))
    if magic != MAGIC:
        raise RecordingCryptoError("encrypted recording magic mismatch")
    version, _flags = struct.unpack("!BB", _read_exact(handle, 2))
    if version != VERSION:
        raise RecordingCryptoError("unsupported recording encryption version")
    name_len = struct.unpack("!H", _read_exact(handle, 2))[0]
    filename = _read_exact(handle, name_len).decode("utf-8")
    station_len = struct.unpack("!H", _read_exact(handle, 2))[0]
    station_id = _read_exact(handle, station_len).decode("utf-8")
    ts_len = struct.unpack("!H", _read_exact(handle, 2))[0]
    timestamp = _read_exact(handle, ts_len).decode("utf-8")
    chunk_size = struct.unpack("!I", _read_exact(handle, 4))[0]
    if chunk_size < 1024 or chunk_size > 1024 * 1024:
        raise RecordingCryptoError("encrypted recording chunk size is invalid")
    header = _pack_header(filename, station_id, timestamp, chunk_size)
    return filename, station_id, timestamp, chunk_size, header


def _aad(header: bytes, chunk_index: int) -> bytes:
    return header + struct.pack("!I", chunk_index)


def encrypt_file(
    source: Path,
    dest: Path,
    key: bytes,
    *,
    filename: str,
    station_id: str,
    timestamp: str,
    chunk_size: int = DEFAULT_CHUNK,
) -> None:
    if len(key) != KEY_LEN:
        raise RecordingCryptoError("recording key must be 32 bytes")
    header = _pack_header(filename, station_id, timestamp, chunk_size)
    aes = AESGCM(key)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        with source.open("rb") as incoming, tmp.open("wb") as outgoing:
            outgoing.write(header)
            index = 0
            while True:
                chunk = incoming.read(chunk_size)
                if not chunk:
                    break
                nonce = os.urandom(NONCE_LEN)
                sealed = aes.encrypt(nonce, chunk, _aad(header, index))
                outgoing.write(nonce)
                outgoing.write(struct.pack("!I", len(sealed)))
                outgoing.write(sealed)
                index += 1
            outgoing.flush()
            os.fsync(outgoing.fileno())
        tmp.replace(dest)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def decrypt_iter(
    source: Path,
    key: bytes,
    *,
    expected_filename: str,
    expected_station: str,
    expected_timestamp: str,
) -> Iterator[bytes]:
    if len(key) != KEY_LEN:
        raise RecordingCryptoError("recording key must be 32 bytes")
    aes = AESGCM(key)
    with source.open("rb") as incoming:
        filename, station_id, timestamp, _chunk_size, header = _unpack_header(incoming)
        if (
            filename != expected_filename
            or station_id != expected_station
            or timestamp != expected_timestamp
        ):
            raise RecordingCryptoError("encrypted recording metadata mismatch")
        index = 0
        while True:
            nonce = incoming.read(NONCE_LEN)
            if nonce == b"":
                break
            if len(nonce) != NONCE_LEN:
                raise RecordingCryptoError("encrypted recording is truncated")
            length_raw = incoming.read(4)
            if len(length_raw) != 4:
                raise RecordingCryptoError("encrypted recording is truncated")
            sealed_len = struct.unpack("!I", length_raw)[0]
            if sealed_len < TAG_LEN or sealed_len > 2 * 1024 * 1024:
                raise RecordingCryptoError("encrypted recording chunk is invalid")
            sealed = incoming.read(sealed_len)
            if len(sealed) != sealed_len:
                raise RecordingCryptoError("encrypted recording is truncated")
            try:
                yield aes.decrypt(nonce, sealed, _aad(header, index))
            except InvalidTag as exc:
                raise RecordingCryptoError("encrypted recording failed authentication") from exc
            index += 1


def decrypt_file(
    source: Path,
    key: bytes,
    *,
    expected_filename: str,
    expected_station: str,
    expected_timestamp: str,
) -> bytes:
    return b"".join(
        decrypt_iter(
            source,
            key,
            expected_filename=expected_filename,
            expected_station=expected_station,
            expected_timestamp=expected_timestamp,
        )
    )
