"""Pure-Python BLAKE3 unkeyed hash (32-byte digest).

Used when the optional ``blake3`` package is not installed. This is a
straight transcription of the public BLAKE3 specification: chunk size
1024, 7 rounds, binary Merkle tree over chaining values.
"""

from __future__ import annotations

IV = (
    0x6A09E667,
    0xBB67AE85,
    0x3C6EF372,
    0xA54FF53A,
    0x510E527F,
    0x9B05688C,
    0x1F83D9AB,
    0x5BE0CD19,
)
MSG_PERMUTATION = (2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8)
CHUNK_START = 1
CHUNK_END = 2
PARENT = 4
ROOT = 8
BLOCK_LEN = 64
CHUNK_LEN = 1024
OUT_LEN = 32


def _rotr32(value: int, bits: int) -> int:
    return ((value >> bits) | (value << (32 - bits))) & 0xFFFFFFFF


def _g(state: list[int], a: int, b: int, c: int, d: int, mx: int, my: int) -> None:
    state[a] = (state[a] + state[b] + mx) & 0xFFFFFFFF
    state[d] = _rotr32(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotr32(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b] + my) & 0xFFFFFFFF
    state[d] = _rotr32(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotr32(state[b] ^ state[c], 7)


def _round(state: list[int], block_words: list[int]) -> None:
    _g(state, 0, 4, 8, 12, block_words[0], block_words[1])
    _g(state, 1, 5, 9, 13, block_words[2], block_words[3])
    _g(state, 2, 6, 10, 14, block_words[4], block_words[5])
    _g(state, 3, 7, 11, 15, block_words[6], block_words[7])
    _g(state, 0, 5, 10, 15, block_words[8], block_words[9])
    _g(state, 1, 6, 11, 12, block_words[10], block_words[11])
    _g(state, 2, 7, 8, 13, block_words[12], block_words[13])
    _g(state, 3, 4, 9, 14, block_words[14], block_words[15])


def _compress(
    chaining_value: tuple[int, ...],
    block_words: list[int],
    counter: int,
    block_len: int,
    flags: int,
) -> list[int]:
    state = [
        chaining_value[0],
        chaining_value[1],
        chaining_value[2],
        chaining_value[3],
        chaining_value[4],
        chaining_value[5],
        chaining_value[6],
        chaining_value[7],
        IV[0],
        IV[1],
        IV[2],
        IV[3],
        counter & 0xFFFFFFFF,
        (counter >> 32) & 0xFFFFFFFF,
        block_len,
        flags,
    ]
    words = list(block_words)
    for round_index in range(7):
        _round(state, words)
        if round_index < 6:
            words = [words[i] for i in MSG_PERMUTATION]
    for i in range(8):
        state[i] ^= state[i + 8]
        state[i + 8] ^= chaining_value[i]
    return state


def _words_from_block(block: bytes) -> list[int]:
    padded = block + b"\x00" * (BLOCK_LEN - len(block))
    return [int.from_bytes(padded[i : i + 4], "little") for i in range(0, BLOCK_LEN, 4)]


def _first_block_flags(flags: int, block_index: int) -> int:
    return flags | CHUNK_START if block_index == 0 else flags


class _ChunkState:
    def __init__(self, key_words: tuple[int, ...], chunk_counter: int, flags: int) -> None:
        self.chaining_value = key_words
        self.chunk_counter = chunk_counter
        self.block = bytearray()
        self.blocks_compressed = 0
        self.flags = flags

    def length(self) -> int:
        return BLOCK_LEN * self.blocks_compressed + len(self.block)

    def _block_flags(self) -> int:
        return _first_block_flags(self.flags, self.blocks_compressed)

    def update(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            if len(self.block) == BLOCK_LEN:
                words = _words_from_block(bytes(self.block))
                compressed = _compress(
                    self.chaining_value,
                    words,
                    self.chunk_counter,
                    BLOCK_LEN,
                    self._block_flags(),
                )
                self.chaining_value = tuple(compressed[:8])
                self.blocks_compressed += 1
                self.block.clear()
            take = min(BLOCK_LEN - len(self.block), len(view))
            self.block.extend(view[:take])
            view = view[take:]

    def output(self) -> tuple[tuple[int, ...], list[int], int, int, int]:
        flags = self._block_flags() | CHUNK_END
        return (
            self.chaining_value,
            _words_from_block(bytes(self.block)),
            self.chunk_counter,
            len(self.block),
            flags,
        )


def _parent_output(
    left: tuple[int, ...],
    right: tuple[int, ...],
    key_words: tuple[int, ...],
    flags: int,
) -> tuple[tuple[int, ...], list[int], int, int, int]:
    block_words = list(left) + list(right)
    return (key_words, block_words, 0, BLOCK_LEN, PARENT | flags)


def _cv_from_output(output: tuple[tuple[int, ...], list[int], int, int, int]) -> tuple[int, ...]:
    compressed = _compress(output[0], output[1], output[2], output[3], output[4])
    return tuple(compressed[:8])


def _root_bytes(output: tuple[tuple[int, ...], list[int], int, int, int]) -> bytes:
    compressed = _compress(output[0], output[1], 0, output[3], output[4] | ROOT)
    digest = b"".join(word.to_bytes(4, "little") for word in compressed[:8])
    return digest[:OUT_LEN]


class Blake3:
    """Incremental unkeyed BLAKE3 hasher."""

    def __init__(self) -> None:
        self._key_words = IV
        self._flags = 0
        self._chunk = _ChunkState(self._key_words, 0, self._flags)
        self._cv_stack: list[tuple[int, ...]] = []
        self._chunk_counter = 0

    def _push_chunk_cv(self, cv: tuple[int, ...], total_chunks: int) -> None:
        while total_chunks & 1 == 0:
            parent = self._cv_stack.pop()
            cv = _cv_from_output(_parent_output(parent, cv, self._key_words, self._flags))
            total_chunks >>= 1
        self._cv_stack.append(cv)

    def update(self, data: bytes) -> Blake3:
        view = memoryview(data)
        while view:
            if self._chunk.length() == CHUNK_LEN:
                cv = _cv_from_output(self._chunk.output())
                self._chunk_counter += 1
                self._push_chunk_cv(cv, self._chunk_counter)
                self._chunk = _ChunkState(self._key_words, self._chunk_counter, self._flags)
            want = CHUNK_LEN - self._chunk.length()
            take = min(want, len(view))
            if take <= 0:
                break
            self._chunk.update(view[:take].tobytes())
            view = view[take:]
        return self

    def digest(self) -> bytes:
        output = self._chunk.output()
        remaining = self._cv_stack[:]
        while remaining:
            parent = remaining.pop()
            output = _parent_output(parent, _cv_from_output(output), self._key_words, self._flags)
        return _root_bytes(output)

    def hexdigest(self) -> str:
        return self.digest().hex()


def blake3(data: bytes) -> bytes:
    return Blake3().update(data).digest()


def blake3_hex(data: bytes) -> str:
    return blake3(data).hex()
