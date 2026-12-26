"""AES-256-GCM STREAM encryption for recording files. Keys never go in config.yaml."""

from __future__ import annotations

import base64
import os
import struct
from collections.abc import Iterator
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC_V1 = b"TKTVENC1"
MAGIC = b"TKTVENC2"
VERSION = 2
NONCE_LEN = 12
TAG_LEN = 16
KEY_LEN = 32
SALT_LEN = 32
DEFAULT_CHUNK = 64 * 1024
KEY_ENV = "TAKTVIEW_RECORDING_KEY"
KEY_FILENAME = "recording-key.bin"
KEY_ID_DEFAULT = 1
HKDF_INFO = b"taktview-recording-dek-v2"
FLAG_FINAL = 0x01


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
        if path.is_symlink():
            raise RecordingCryptoError("recording key file must not be a symlink") from None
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


def derive_file_key(master_key: bytes, salt: bytes, key_id: int = KEY_ID_DEFAULT) -> bytes:
    if len(master_key) != KEY_LEN:
        raise RecordingCryptoError("recording key must be 32 bytes")
    if len(salt) != SALT_LEN:
        raise RecordingCryptoError("file salt must be 32 bytes")
    info = HKDF_INFO + struct.pack("!I", int(key_id))
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=salt, info=info).derive(master_key)


def _counter_nonce(index: int) -> bytes:
    if index < 0 or index >= (1 << 96):
        raise RecordingCryptoError("chunk counter overflow")
    return index.to_bytes(NONCE_LEN, "big")


def _pack_header(
    filename: str,
    station_id: str,
    timestamp: str,
    chunk_size: int,
    *,
    flags: int,
    key_id: int,
    salt: bytes,
) -> bytes:
    name_b = filename.encode("utf-8")
    station_b = station_id.encode("utf-8")
    ts_b = timestamp.encode("utf-8")
    if max(len(name_b), len(station_b), len(ts_b)) > 65535:
        raise RecordingCryptoError("encryption header field is too long")
    if len(salt) != SALT_LEN:
        raise RecordingCryptoError("file salt must be 32 bytes")
    return b"".join(
        [
            MAGIC,
            struct.pack("!BB", VERSION, flags & 0xFF),
            struct.pack("!I", int(key_id)),
            salt,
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


def _unpack_header_v2(handle: object) -> tuple[str, str, str, int, bytes, int, bytes]:
    version, flags = struct.unpack("!BB", _read_exact(handle, 2))
    if version != VERSION:
        raise RecordingCryptoError("unsupported recording encryption version")
    key_id = struct.unpack("!I", _read_exact(handle, 4))[0]
    salt = _read_exact(handle, SALT_LEN)
    name_len = struct.unpack("!H", _read_exact(handle, 2))[0]
    filename = _read_exact(handle, name_len).decode("utf-8")
    station_len = struct.unpack("!H", _read_exact(handle, 2))[0]
    station_id = _read_exact(handle, station_len).decode("utf-8")
    ts_len = struct.unpack("!H", _read_exact(handle, 2))[0]
    timestamp = _read_exact(handle, ts_len).decode("utf-8")
    chunk_size = struct.unpack("!I", _read_exact(handle, 4))[0]
    if chunk_size < 1024 or chunk_size > 1024 * 1024:
        raise RecordingCryptoError("encrypted recording chunk size is invalid")
    header = _pack_header(
        filename,
        station_id,
        timestamp,
        chunk_size,
        flags=flags,
        key_id=key_id,
        salt=salt,
    )
    return filename, station_id, timestamp, chunk_size, header, key_id, salt


def _aad(header: bytes, chunk_index: int, is_final: bool) -> bytes:
    return header + struct.pack("!I", chunk_index) + (b"\x01" if is_final else b"\x00")


def encrypt_file(
    source: Path,
    dest: Path,
    key: bytes,
    *,
    filename: str,
    station_id: str,
    timestamp: str,
    chunk_size: int = DEFAULT_CHUNK,
    key_id: int = KEY_ID_DEFAULT,
) -> None:
    if len(key) != KEY_LEN:
        raise RecordingCryptoError("recording key must be 32 bytes")
    salt = os.urandom(SALT_LEN)
    header = _pack_header(
        filename,
        station_id,
        timestamp,
        chunk_size,
        flags=0,
        key_id=key_id,
        salt=salt,
    )
    dek = derive_file_key(key, salt, key_id)
    aes = AESGCM(dek)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        with source.open("rb") as incoming, tmp.open("wb") as outgoing:
            outgoing.write(header)
            index = 0
            pending = incoming.read(chunk_size)
            if not pending:
                nonce = _counter_nonce(0)
                sealed = aes.encrypt(nonce, b"", _aad(header, 0, True))
                outgoing.write(nonce)
                outgoing.write(struct.pack("!I", len(sealed)))
                outgoing.write(sealed)
            else:
                while True:
                    nxt = incoming.read(chunk_size)
                    is_final = not nxt
                    nonce = _counter_nonce(index)
                    sealed = aes.encrypt(nonce, pending, _aad(header, index, is_final))
                    outgoing.write(nonce)
                    outgoing.write(struct.pack("!I", len(sealed)))
                    outgoing.write(sealed)
                    index += 1
                    if is_final:
                        break
                    pending = nxt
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
    with source.open("rb") as incoming:
        magic = _read_exact(incoming, 8)
        if magic == MAGIC_V1:
            yield from _decrypt_v1(
                incoming,
                key,
                expected_filename=expected_filename,
                expected_station=expected_station,
                expected_timestamp=expected_timestamp,
            )
            return
        if magic != MAGIC:
            raise RecordingCryptoError("encrypted recording magic mismatch")
        filename, station_id, timestamp, _chunk_size, header, key_id, salt = _unpack_header_v2(
            incoming
        )
        if (
            filename != expected_filename
            or station_id != expected_station
            or timestamp != expected_timestamp
        ):
            raise RecordingCryptoError("encrypted recording metadata mismatch")
        dek = derive_file_key(key, salt, key_id)
        aes = AESGCM(dek)
        index = 0
        saw_final = False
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
            expected_nonce = _counter_nonce(index)
            if nonce != expected_nonce:
                raise RecordingCryptoError("encrypted recording nonce mismatch")
            peek = incoming.read(1)
            is_final = peek == b""
            if peek:
                incoming.seek(-1, os.SEEK_CUR)
            try:
                plain = aes.decrypt(nonce, sealed, _aad(header, index, is_final))
            except InvalidTag as exc:
                raise RecordingCryptoError("encrypted recording failed authentication") from exc
            if is_final:
                saw_final = True
            yield plain
            index += 1
            if is_final:
                break
        if not saw_final:
            raise RecordingCryptoError("encrypted recording is truncated")


def _decrypt_v1(
    incoming: object,
    key: bytes,
    *,
    expected_filename: str,
    expected_station: str,
    expected_timestamp: str,
) -> Iterator[bytes]:
    version, _flags = struct.unpack("!BB", _read_exact(incoming, 2))
    if version != 1:
        raise RecordingCryptoError("unsupported recording encryption version")
    name_len = struct.unpack("!H", _read_exact(incoming, 2))[0]
    filename = _read_exact(incoming, name_len).decode("utf-8")
    station_len = struct.unpack("!H", _read_exact(incoming, 2))[0]
    station_id = _read_exact(incoming, station_len).decode("utf-8")
    ts_len = struct.unpack("!H", _read_exact(incoming, 2))[0]
    timestamp = _read_exact(incoming, ts_len).decode("utf-8")
    chunk_size = struct.unpack("!I", _read_exact(incoming, 4))[0]
    if chunk_size < 1024 or chunk_size > 1024 * 1024:
        raise RecordingCryptoError("encrypted recording chunk size is invalid")
    header = b"".join(
        [
            MAGIC_V1,
            struct.pack("!BB", 1, 0),
            struct.pack("!H", len(filename.encode("utf-8"))),
            filename.encode("utf-8"),
            struct.pack("!H", len(station_id.encode("utf-8"))),
            station_id.encode("utf-8"),
            struct.pack("!H", len(timestamp.encode("utf-8"))),
            timestamp.encode("utf-8"),
            struct.pack("!I", chunk_size),
        ]
    )
    if (
        filename != expected_filename
        or station_id != expected_station
        or timestamp != expected_timestamp
    ):
        raise RecordingCryptoError("encrypted recording metadata mismatch")
    aes = AESGCM(key)
    index = 0
    while True:
        nonce = incoming.read(NONCE_LEN)  # type: ignore[attr-defined]
        if nonce == b"":
            break
        if len(nonce) != NONCE_LEN:
            raise RecordingCryptoError("encrypted recording is truncated")
        length_raw = incoming.read(4)  # type: ignore[attr-defined]
        if len(length_raw) != 4:
            raise RecordingCryptoError("encrypted recording is truncated")
        sealed_len = struct.unpack("!I", length_raw)[0]
        if sealed_len < TAG_LEN or sealed_len > 2 * 1024 * 1024:
            raise RecordingCryptoError("encrypted recording chunk is invalid")
        sealed = incoming.read(sealed_len)  # type: ignore[attr-defined]
        if len(sealed) != sealed_len:
            raise RecordingCryptoError("encrypted recording is truncated")
        try:
            yield aes.decrypt(nonce, sealed, header + struct.pack("!I", index))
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
