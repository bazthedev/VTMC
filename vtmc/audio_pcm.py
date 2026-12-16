"""Sampled audio: the real soundtrack, compressed with the LMS codec (lms_codec.py), played in
the MakeCode simulator through pxsim.AudioContextManager.startSamplePlayback (part of MakeCode's
simulator core; the generated code declares it as a shim).

This avoids the "digital"/robotic character of rebuilding sound from sine tones: it is the
actual recording, band-limited to half the sample rate, with a small amount of codec noise.
MakeCode hardware has no sample playback, so this mode is for the browser simulator.

Chunks of `L` samples (+ `ov` overlap) are independent codec blocks. The player decodes chunk
k+1 a little at a time while chunk k plays, starts every chunk on the video clock (skipping
samples if it is late, so it stays aligned) and cross-fades the overlap.
"""
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import lms_codec

PRESETS = {           # name: (sample rate, bits per residual)
    "high": (16000, 5),
    "standard": (16000, 4),
    "small": (11025, 4),
    "tiny": (8000, 3),
}


def prepare(pcm, sr, target_rms=0.16, peak=0.97):
    """DC/rumble removal (30 Hz high-pass), loudness normalisation and a soft limiter."""
    y = _highpass(pcm.astype(np.float32), sr)
    y = y.astype(np.float64)
    act = np.abs(y) > 1e-4
    rms = float(np.sqrt(np.mean(y[act] ** 2))) if act.any() else 0.0
    if rms > 0:
        y *= target_rms / rms
    knee = 0.7 * peak
    over = np.abs(y) > knee
    y[over] = np.sign(y[over]) * (knee + (peak - knee) *
                                  np.tanh((np.abs(y[over]) - knee) / (peak - knee)))
    return y


def _highpass(x, sr, fc=30.0, block=1 << 20):
    """Zero-phase 30 Hz high-pass done in overlapping FFT blocks, so memory stays small even
    for feature-length audio."""
    pad = int(sr)                      # the filter's response has died out well within 1 s
    n = len(x)
    out = np.empty(n, np.float32)
    for a in range(0, n, block):
        lo, hi = max(0, a - pad), min(n, a + block + pad)
        seg = x[lo:hi].astype(np.float64)
        X = np.fft.rfft(seg)
        f = np.fft.rfftfreq(len(seg), 1.0 / sr)
        X *= 1.0 / np.sqrt(1.0 + (fc / np.maximum(f, 1e-3)) ** 4)
        y = np.fft.irfft(X, len(seg))
        out[a:min(n, a + block)] = y[a - lo:a - lo + min(block, n - a)]
    return out


def _enc(args):
    seg, bits = args
    return lms_codec.encode_block(seg, bits)


def encode(x, sr, bits, chunk_s=8.0, ov_s=0.03, progress=None, workers=None):
    """Returns (chunks [bytes], L, ov, total_samples)."""
    L = int(round(chunk_s * sr))
    ov = int(round(ov_s * sr))
    n = len(x)
    jobs = [(x[k0:min(n, k0 + L + ov)], bits) for k0 in range(0, n, L)]
    workers = workers or max(1, min(len(jobs), (os.cpu_count() or 2) - 1))
    chunks = []
    if workers > 1 and len(jobs) > 1:
        try:
            with ProcessPoolExecutor(workers) as ex:
                for i, c in enumerate(ex.map(_enc, jobs)):
                    chunks.append(c)
                    if progress:
                        progress((i + 1) / len(jobs))
        except Exception:        # worker processes unavailable (e.g. embedded/frozen use)
            chunks = []
    if len(chunks) != len(jobs):
        chunks = []
        for i, j in enumerate(jobs):
            chunks.append(_enc(j))
            if progress:
                progress((i + 1) / len(jobs))
    return chunks, L, ov, n


def render(chunks, L, ov, n, bits):
    """Reference: what the player outputs (ideal timing), including the cross-fades."""
    out = np.zeros(n + ov + 1)
    for k, data in enumerate(chunks):
        k0 = k * L
        m = min(n - k0, L + ov)
        y = lms_codec.decode_block(data, m, bits)
        i = np.arange(m)
        if k > 0:
            y = np.where(i < ov, np.floor(np.round(y * 32768) * i / ov) / 32768, y)
        if k < len(chunks) - 1:
            y = np.where(i >= m - ov, np.floor(np.round(y * 32768) * (m - i) / ov) / 32768, y)
        out[k0:k0 + m] += y
    return out[:n]
