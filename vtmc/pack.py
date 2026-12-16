"""Packing byte streams into compact text for the MakeCode source.

Bytes are LZ77-compressed (simple LZ4-like format, decoded by a few lines of TypeScript) and
written as base64 inside template strings with short lines. Text strings are cheap for the
MakeCode editor and compiler, unlike thousands of img`` literals, which the editor parses and
draws as image previews (that is what made big projects refuse to load or crawl).

LZ format: varint raw_length, then tokens:
    token = (literal_count << 4) | (match_length - 4)    (15 = more in a varint)
    [literal ext varint] literals [offset u16 LE] [match ext varint]
The last token has literals only.
"""
import base64

MIN_MATCH = 4
MAX_CHAIN = 24


def _varint(out, n):
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def lz_compress(data):
    data = bytes(data)
    n = len(data)
    out = bytearray()
    _varint(out, n)
    table = {}
    i = 0
    lit_start = 0

    def emit(lit_end, off, mlen):
        L = lit_end - lit_start
        m = mlen - MIN_MATCH if mlen else 0
        out.append((min(L, 15) << 4) | min(m, 15))
        if L >= 15:
            _varint(out, L - 15)
        out.extend(data[lit_start:lit_end])
        if mlen:
            out.append(off & 0xFF)
            out.append(off >> 8)
            if m >= 15:
                _varint(out, m - 15)

    while i + MIN_MATCH <= n:
        key = data[i:i + MIN_MATCH]
        cands = table.get(key)
        best_len = best_off = 0
        if cands:
            for c in reversed(cands):
                off = i - c
                if off > 65535:
                    break
                l = MIN_MATCH
                while i + l < n and data[c + l] == data[i + l]:
                    l += 1
                if l > best_len:
                    best_len, best_off = l, off
            cands.append(i)
            if len(cands) > MAX_CHAIN * 2:
                del cands[:MAX_CHAIN]
        else:
            table[key] = [i]
        if best_len >= MIN_MATCH:
            emit(i, best_off, best_len)
            end = i + best_len
            for k in range(i + 1, min(end, n - MIN_MATCH + 1)):
                table.setdefault(data[k:k + MIN_MATCH], []).append(k)
            i = end
            lit_start = i
        else:
            i += 1
    if lit_start < n or n == 0:
        emit(n, 0, 0)
    return bytes(out)


def lz_decompress(src):
    ip = 0
    n = sh = 0
    while True:
        c = src[ip]; ip += 1
        n |= (c & 0x7F) << sh; sh += 7
        if not c & 0x80:
            break
    dst = bytearray()
    end = len(src)

    def ext():
        nonlocal ip
        v = s = 0
        while True:
            c = src[ip]; ip += 1
            v |= (c & 0x7F) << s; s += 7
            if not c & 0x80:
                return v

    while ip < end:
        t = src[ip]; ip += 1
        L = t >> 4
        if L == 15:
            L += ext()
        dst += src[ip:ip + L]; ip += L
        if ip >= end:
            break
        off = src[ip] | (src[ip + 1] << 8); ip += 2
        m = (t & 15) + MIN_MATCH
        if (t & 15) == 15:
            m += ext()
        for _ in range(m):
            dst.append(dst[-off])
    assert len(dst) == n, "LZ length mismatch"
    return bytes(dst)


def to_text(data, line=120):
    """Compress + base64 + wrap. Returns the string body (no quotes)."""
    b = base64.b64encode(lz_compress(data)).decode("ascii").rstrip("=")
    return "\n".join(b[i:i + line] for i in range(0, len(b), line))


def from_text(s):
    s = "".join(ch for ch in s if ch.isalnum() or ch in "+/")
    s += "=" * (-len(s) % 4)
    return lz_decompress(base64.b64decode(s))


def to_text_raw(data, line=120):
    """base64 + wrap without LZ (for already entropy-coded data)."""
    b = base64.b64encode(bytes(data)).decode("ascii").rstrip("=")
    return "\n".join(b[i:i + line] for i in range(0, len(b), line))


def from_text_raw(s):
    s = "".join(ch for ch in s if ch.isalnum() or ch in "+/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s)
