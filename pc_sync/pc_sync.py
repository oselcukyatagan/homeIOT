"""
Flashes the ESP32 LEDs on the drum hits (mostly claps / snares) of the music
playing on this PC (PC SYNC mode).

Setup (once):
    py -m pip install pyaudiowpatch numpy

Run:
    py pc_sync.py                 # sends to ESP_IP below
    py pc_sync.py 192.168.1.79    # or give the IP
Stop with Ctrl+C. Each detected hit prints a '*'.
"""
import socket
import sys
from collections import deque

import numpy as np
import pyaudiowpatch as pyaudio
from numpy.lib.stride_tricks import sliding_window_view

ESP_IP = "192.168.1.79"
ESP_PORT = 4210            # PC_SYNC_PORT in config.h
UPDATES_PER_SECOND = 100   # 10 ms per frame
WINDOW_SIZE = 2048         # samples analysed per frame, long enough to see a voice's harmonics

# Claps and snares are short bursts of mid/high frequencies, kicks are low
CLAP_BAND_HZ = (1000, 4000)
KICK_BAND_HZ = (40, 120)
DETECT_KICK = True        # True also flashes on kick drums

SENSITIVITY = 3.0          # lower = more hits, higher = only strong hits
MIN_HIT_GAP_S = 0.3       # ignore hits closer together than this (0.3 still allows every beat up to 200 BPM)
HISTORY_S = 1.0            # how much recent audio the threshold adapts to
SILENCE = 0.003            # loudness below this is treated as silence
RELEASE = 0.90             # fade per frame after a hit, lower = shorter flash

# Vocal rejection
PERCUSSIVE_WIDTH_HZ = 400  # spectrum is smoothed over this width, flattening the narrow peaks of a voice
HIT_FLOOR = 0.58            # a hit must reach this fraction of recent drum hits (0 = off, higher = stricter)
DRUM_MEMORY_S = 15         # how long the strength of past drum hits is remembered (half-life)
DRUM_AVERAGE_HITS = 5      # recent drum hits averaged, so one loud hit does not raise the bar for long

# Echo rejection: a hit this soon after another must be nearly as strong, otherwise it is
# an echo / delay / reverb of the previous drum and is ignored (ECHO_RATIO = 0 turns it off)
ECHO_WINDOW_S = 0.4
ECHO_RATIO = 0.85
SHOW_STRENGTH = False      # True prints each candidate hit vs recent drums: "c+0.82" kept, "k-0.31" ignored
                           # (c = clap/snare, k = kick), "*450ms" flash and time since the previous one


def find_loopback(p):
    """Returns the default speakers opened as an input (WASAPI loopback)."""
    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    speakers = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if speakers["isLoopbackDevice"]:
        return speakers
    for loopback in p.get_loopback_device_info_generator():
        if speakers["name"] in loopback["name"]:
            return loopback
    sys.exit(f"No loopback device found for {speakers['name']}")


class OnsetDetector:
    """Detects sudden energy jumps in one frequency band (spectral flux)."""

    def __init__(self, freqs, band_hz, label):
        self.label = label
        self.bins = (freqs >= band_hz[0]) & (freqs <= band_hz[1])
        self.previous = None
        self.history = deque(maxlen=int(HISTORY_S * UPDATES_PER_SECOND))
        self.drum_strength = 0.0
        self.drum_decay = 0.5 ** (1 / (DRUM_MEMORY_S * UPDATES_PER_SECOND))
        self.last_hit_flux = 0.0
        self.echo_frames = int(ECHO_WINDOW_S * UPDATES_PER_SECOND)
        self.frames_since_hit = self.echo_frames

    def is_hit(self, spectrum):
        band = np.log1p(spectrum[self.bins] * 100)
        if self.previous is None:
            self.previous = band
            return False

        # Only rising energy counts, so sustained notes do not trigger
        flux = np.maximum(band - self.previous, 0).sum()
        self.previous = band

        # Adaptive threshold: a hit must stand out from the last second of music
        hit = False
        if len(self.history) == self.history.maxlen:
            threshold = np.mean(self.history) + SENSITIVITY * np.std(self.history)
            hit = flux > threshold
        self.history.append(flux)

        # The threshold above drops when the drums stop, so vocal onsets would pass it.
        # Hits must also come close to the strength of recent drum hits.
        self.drum_strength *= self.drum_decay
        self.frames_since_hit += 1
        if hit:
            strength = flux / self.drum_strength if self.drum_strength else 1.0
            mark = "+"
            if strength < HIT_FLOOR:
                hit, mark = False, "-"
            elif self.frames_since_hit < self.echo_frames and flux < ECHO_RATIO * self.last_hit_flux:
                hit, mark = False, "e"
            if hit:
                if self.drum_strength:
                    self.drum_strength += (flux - self.drum_strength) / DRUM_AVERAGE_HITS
                else:
                    self.drum_strength = flux
                self.last_hit_flux = flux
                self.frames_since_hit = 0
            if SHOW_STRENGTH:
                print(f"{self.label}{mark}{strength:.2f} ", end="", flush=True)
        return hit


def percussive(spectrum, width_bins):
    """Median across frequency: keeps broadband energy (drums), flattens narrow peaks (vocals)."""
    padded = np.pad(spectrum, width_bins // 2, mode="edge")
    return np.median(sliding_window_view(padded, width_bins), axis=1)


def main():
    ip = sys.argv[1] if len(sys.argv) > 1 else ESP_IP
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    p = pyaudio.PyAudio()
    device = find_loopback(p)
    rate = int(device["defaultSampleRate"])
    channels = device["maxInputChannels"]
    frames = rate // UPDATES_PER_SECOND

    stream = p.open(format=pyaudio.paInt16, channels=channels, rate=rate,
                    input=True, input_device_index=device["index"],
                    frames_per_buffer=frames)

    print(f"Capturing '{device['name']}', sending to {ip}:{ESP_PORT}. Ctrl+C to stop.")

    freqs = np.fft.rfftfreq(WINDOW_SIZE, 1 / rate)
    window = np.hanning(WINDOW_SIZE)
    recent = np.zeros(WINDOW_SIZE, dtype=np.float32)
    width_bins = int(PERCUSSIVE_WIDTH_HZ / (rate / WINDOW_SIZE)) | 1   # odd, so the median is centred
    clap_detector = OnsetDetector(freqs, CLAP_BAND_HZ, "c")
    kick_detector = OnsetDetector(freqs, KICK_BAND_HZ, "k") if DETECT_KICK else None

    min_gap_frames = int(MIN_HIT_GAP_S * UPDATES_PER_SECOND)
    frames_since_hit = min_gap_frames
    level = 0.0
    try:
        while True:
            data = stream.read(frames, exception_on_overflow=False)
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768
            mono = samples.reshape(-1, channels).mean(axis=1)

            # Analyse the last WINDOW_SIZE samples, still updated every frame
            recent = np.concatenate((recent[len(mono):], mono))
            spectrum = np.abs(np.fft.rfft(recent * window))

            # Every detector runs each frame so its history stays up to date. The kick band
            # is too narrow to smooth, and vocals rarely reach that low.
            hits = [clap_detector.is_hit(percussive(spectrum, width_bins))]
            if kick_detector:
                hits.append(kick_detector.is_hit(spectrum))
            loud_enough = np.sqrt(np.mean(mono ** 2)) >= SILENCE

            frames_since_hit += 1
            if any(hits) and loud_enough and frames_since_hit >= min_gap_frames:
                if SHOW_STRENGTH:
                    # time since the previous flash
                    print(f"*{frames_since_hit * 1000 // UPDATES_PER_SECOND}ms ", end="", flush=True)
                else:
                    print("*", end="", flush=True)
                frames_since_hit = 0
                level = 1.0
            else:
                if any(hits) and SHOW_STRENGTH:
                    print("x ", end="", flush=True)   # kept hit, but too soon after the last flash (or too quiet)
                level *= RELEASE

            sock.sendto(bytes([ord("L"), int(level * 255)]), (ip, ESP_PORT))
    except KeyboardInterrupt:
        pass
    finally:
        sock.sendto(bytes([ord("L"), 0]), (ip, ESP_PORT))
        stream.stop_stream()
        stream.close()
        p.terminate()


if __name__ == "__main__":
    main()
