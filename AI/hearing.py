"""Real-time acoustic perception for Lumo's analog microphone (A0)."""
from collections import deque
from dataclasses import dataclass
import time

clock = time.monotonic


@dataclass
class HearingEvent:
    pattern: str          # "clap" | "rhythm" | "sudden" | "sustained"
    level: int
    baseline: float
    peak: int
    spikes_10s: int
    intensity: str        # "moderate" | "noisy" | "loud"
    at: float


class Hearing:
    """Continuous non-blocking sound analyzer.

    Tracks ambient baseline, rolling peaks, sudden spikes/claps, rhythmic taps,
    sustained noise, and silence duration — even while Lumo is thinking or speaking.
    Self-buzzer noise is masked from corrupting the ambient baseline.
    """

    def __init__(self, spike_cooldown=4.0, sustained_cooldown=14.0):
        self.spike_cooldown = spike_cooldown
        self.sustained_cooldown = sustained_cooldown
        self.reset()

    def reset(self):
        self.samples: deque[tuple[float, int]] = deque()
        self.spikes: deque[float] = deque()
        self.baseline: float | None = None
        self.level: int = 0
        self.average: float = 0.0
        self.peak: int = 0
        self.self_sound: bool = False
        self.sudden: bool = False
        self.pattern: str = "steady"
        self.environment: str = "quiet"
        self.noise_since: float | None = None
        self.silence_since: float | None = None
        self.last_event_at: float = 0.0
        self.last_sustained_at: float = 0.0
        self.last_spike_at: float = 0.0
        self.last_now: float = 0.0

    def _classify_env(self, level: float, baseline: float) -> str:
        delta = max(0.0, level - baseline)
        if level <= 6 and delta <= 4:
            return "silent"
        if delta < 18 and level < 35:
            return "quiet"
        if delta < 55 and level < 110:
            return "moderate"
        if delta < 140 and level < 260:
            return "noisy"
        return "loud"

    def observe(
        self,
        level: int,
        speaking: bool = False,
        now: float | None = None,
        sound_end: float = 0.0,
    ) -> HearingEvent | None:
        now = clock() if now is None else now
        self.last_now = now
        level = max(0, min(1023, int(level)))
        self.level = level

        self.samples.append((now, level))
        while self.samples and now - self.samples[0][0] > 2.5:
            self.samples.popleft()
        while self.spikes and now - self.spikes[0] > 10.0:
            self.spikes.popleft()

        self.average = sum(v for _, v in self.samples) / len(self.samples)
        self.peak = max(v for _, v in self.samples)

        is_self = bool(speaking or now < sound_end + 0.35)
        self.self_sound = is_self

        if self.baseline is None:
            self.baseline = float(level)
            self.silence_since = now
            self.environment = self._classify_env(level, self.baseline)
            self.sudden = False
            self.pattern = "steady"
            return None

        base = self.baseline
        # Normal external spike threshold vs elevated threshold while buzzer plays.
        normal_thresh = max(base * 2.2 + 25.0, base + 35.0)
        elevated_thresh = max(base * 1.6 + 15.0, base + 22.0)
        self_override_thresh = max(base * 3.5 + 110.0, 220.0)

        is_spike = (level > self_override_thresh) if is_self else (level > normal_thresh)
        is_elevated = False if is_self else (level > elevated_thresh)

        self.sudden = is_spike
        self.environment = self._classify_env(level, base)

        if is_elevated or is_spike:
            if self.noise_since is None:
                self.noise_since = now
            self.silence_since = None
        else:
            self.noise_since = None
            if self.silence_since is None:
                self.silence_since = now

        # Update ambient baseline only on calm non-self samples (or very slowly after >8s steady hum).
        if not is_self and not is_spike:
            if not is_elevated:
                self.baseline = base + 0.08 * (level - base)
            elif self.noise_since is not None and (now - self.noise_since >= 8.0):
                self.baseline = base + 0.015 * (level - base)

        event: HearingEvent | None = None
        if is_spike:
            # Deduplicate contiguous frames belonging to the same clap (< 0.35 s).
            if now - self.last_spike_at >= 0.35:
                self.spikes.append(now)
                self.last_spike_at = now
            recent_3s = sum(1 for t in self.spikes if now - t <= 3.0)
            if recent_3s >= 2:
                self.pattern = "rhythm"
            elif (self.noise_since is None) or (now - self.noise_since < 0.6):
                self.pattern = "clap"
            else:
                self.pattern = "sudden"

            if now - self.last_event_at >= self.spike_cooldown:
                self.last_event_at = now
                event = HearingEvent(
                    pattern=self.pattern,
                    level=level,
                    baseline=round(self.baseline, 1),
                    peak=self.peak,
                    spikes_10s=len(self.spikes),
                    intensity=self.environment,
                    at=now,
                )
        elif is_elevated and self.noise_since is not None and (now - self.noise_since >= 1.2):
            self.pattern = "sustained"
            if now - self.last_sustained_at >= self.sustained_cooldown and now - self.last_event_at >= self.spike_cooldown:
                self.last_sustained_at = now
                self.last_event_at = now
                event = HearingEvent(
                    pattern="sustained",
                    level=level,
                    baseline=round(self.baseline, 1),
                    peak=self.peak,
                    spikes_10s=len(self.spikes),
                    intensity=self.environment,
                    at=now,
                )
        else:
            self.pattern = "steady"

        return event

    def noise_duration(self, now: float | None = None) -> float:
        if self.noise_since is None:
            return 0.0
        now = self.last_now if now is None else now
        return max(0.0, round(now - self.noise_since, 1))

    def silence_duration(self, now: float | None = None) -> float:
        if self.silence_since is None:
            return 0.0
        now = self.last_now if now is None else now
        return max(0.0, round(now - self.silence_since, 1))

    def snapshot(self, now: float | None = None) -> dict:
        base = 0.0 if self.baseline is None else self.baseline
        return {
            "level": self.level,
            "baseline": round(base, 1),
            "average": round(self.average, 1),
            "peak": self.peak,
            "environment": self.environment,
            "pattern": self.pattern,
            "sudden": self.sudden,
            "noise_duration": self.noise_duration(now),
            "silence_duration": self.silence_duration(now),
            "spikes_10s": len(self.spikes),
            "self_sound": self.self_sound,
        }

    def format_status(self) -> str:
        s = self.snapshot()
        return (
            f"Слух: рівень={s['level']} | фон={s['baseline']} | пік={s['peak']} | "
            f"середовище={s['environment']} | патерн={s['pattern']} | "
            f"сплески(10с)={s['spikes_10s']} | тиша={s['silence_duration']}с | "
            f"власний_звук={'так' if s['self_sound'] else 'ні'}"
        )
