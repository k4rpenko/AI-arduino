"""Social context and interruption limits. No scheduled conversation jobs."""
import time


class Initiative:
    def __init__(self, memory):
        self.memory = memory
        self.mode = memory.get("social_mode", "active")
        self.recent = memory.get("openers", [])
        self.missed = 0
        self.quiet_until = 0
        self.reset()

    def reset(self):
        self.awaiting = self.context = None
        self.hold_until = 0
        self.previous = None

    def set_mode(self, mode):
        self.mode = mode
        self.memory.put("social_mode", mode)
        self.reset()

    def reply(self):
        self.context = self.awaiting if time.monotonic() < self.hold_until + 510 else None
        self.awaiting = None
        self.hold_until = 0
        self.missed = 0
        self.quiet_until = time.monotonic() + 40

    def allowed(self, mind):
        return (self.mode != "off" and not mind.muted and not mind.sleeping
                and time.monotonic() >= self.quiet_until)

    def changed(self, mind):
        # Only a meaningful change gives the model a new opportunity.
        # Let physical events and model-chosen goals participate as well.
        v = mind.values
        signature = (mind.goal, mind.mood, int(v["curiosity"] // 15),
                     int(v["social_desire"] // 10), int(v["boredom"] // 12))
        if self.previous is None:
            self.previous = signature
            return False
        return self.previous != signature

    def remember(self, mind):
        self.previous = None
        self.changed(mind)

    def shown(self, text):
        self.awaiting = text
        self.recent = (self.recent + [text])[-8:]
        self.memory.put("openers", self.recent)
        self.hold_until = time.monotonic() + 90
        self.quiet_until = time.monotonic() + min(1800, 150 * 2**min(4, self.missed))
        self.missed += 1

