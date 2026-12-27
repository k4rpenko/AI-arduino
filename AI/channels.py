"""Real-time concurrent multi-channel body controller & priority serial bus.

Lets RGB, LCD, and Buzzer run concurrently without blocking each other, while
a priority wire scheduler lets urgent stop/body commands preempt state polling.
"""
import asyncio
import contextlib
import itertools
import math
import time

from body import prepare, screens

clock = time.monotonic

PRI_STOP = 0
PRI_BODY = 1
PRI_STATE = 2

MOOD_GLOW = {
    "curious": (0, 75, 115),
    "happy": (95, 70, 0),
    "sleepy": (25, 10, 55),
    "calm": (0, 65, 55),
    "playful": (95, 15, 85),
}


def priority_for(command: dict) -> int:
    device = command.get("device")
    if device == "stop":
        return PRI_STOP
    if device == "state":
        return PRI_STATE
    return PRI_BODY


class PriorityWire:
    """Priority dispatcher over a single underlying wire (`send(cmd)`).

    Multiple independent async channels (RGB, LCD, Buzzer, Ear polling) can submit
    commands simultaneously; higher-priority commands (stop > body > state) execute
    first without starving any channel.
    """

    def __init__(self, transport):
        self.transport = transport
        self._queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._seq = itertools.count()
        self.epoch = 0
        self._worker_task: asyncio.Task | None = None

    def start(self):
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker())

    async def close(self):
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker_task
        self._worker_task = None

    async def _worker(self):
        while True:
            _, _, cmd, fut, epoch = await self._queue.get()
            try:
                if fut.cancelled():
                    continue
                if epoch != self.epoch and cmd["device"] not in ("state", "stop"):
                    fut.set_result(False)
                    continue
                result = await self.transport.send(cmd)
                if not fut.done():
                    fut.set_result(result)
            except asyncio.CancelledError:
                fut.cancel()
                raise
            except Exception as exc:
                if not fut.done():
                    fut.set_exception(exc)
            finally:
                self._queue.task_done()

    async def send(self, command: dict, priority: int | None = None):
        # If worker isn't started (e.g. direct unit tests), delegate cleanly.
        if self._worker_task is None or self._worker_task.done():
            return await self.transport.send(command)
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        pri = priority_for(command) if priority is None else priority
        await self._queue.put((pri, next(self._seq), command, fut, self.epoch))
        return await fut


class BodyChannels:
    """Independent concurrent channels for RGB light, LCD face, and Buzzer voice.

    - RGB can breathe/pulse while Brain is thinking, react instantly to sounds,
      and change color simultaneously with LCD and Buzzer.
    - LCD updates page 1 immediately and turns subsequent pages in parallel with
      any ongoing melody instead of waiting for notes to finish.
    - Buzzer plays multi-note melodies on its own timeline and aborts within ~20ms
      on interrupt/stop.
    """

    def __init__(
        self,
        wire,
        is_active,
        get_generation,
        on_error,
        on_ack=None,
        on_sound_start=None,
        on_lcd_first=None,
        page_seconds: float = 2.2,
    ):
        self.wire = wire
        self.is_active = is_active
        self.get_generation = get_generation
        self.on_error = on_error
        self.on_ack = on_ack
        self.on_sound_start = on_sound_start
        self.on_lcd_first = on_lcd_first
        self.page_seconds = page_seconds

        self.last_rgb: list[int] | None = None
        self.playing_sound: bool = False
        self._thinking_task: asyncio.Task | None = None
        self._reflex_task: asyncio.Task | None = None
        self._active_tasks: set[asyncio.Task] = set()

    async def _send_cmd(self, cmd: dict, intent: str, version: int | None = None) -> bool:
        if version is not None and version != self.get_generation():
            return False
        if not self.is_active():
            return False
        if cmd["device"] == "rgb":
            rgb = [cmd["red"], cmd["green"], cmd["blue"]]
            if self.last_rgb == rgb:
                return True
        try:
            if await self.wire.send(cmd) is False:
                return False
        except Exception as exc:
            self.on_error(cmd, exc)
            return False
        if cmd["device"] == "rgb":
            self.last_rgb = [cmd["red"], cmd["green"], cmd["blue"]]
        if self.on_ack:
            self.on_ack(cmd, intent)
        if cmd["device"] == "buzzer" and self.on_sound_start:
            self.on_sound_start(cmd)
        return True

    async def _sleep_guarded(self, seconds: float, version: int) -> bool:
        end = clock() + max(0.0, seconds)
        while clock() < end:
            if version != self.get_generation() or not self.is_active():
                return False
            await asyncio.sleep(min(0.025, max(0.0, end - clock())))
        return version == self.get_generation() and self.is_active()

    async def stop_background(self):
        """Cancel any ambient thinking glow or reflex flash immediately."""
        for attr in ("_thinking_task", "_reflex_task"):
            task = getattr(self, attr)
            if task and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            setattr(self, attr, None)

    def start_thinking(
        self,
        mood: str,
        version: int,
        show_lcd: bool = False,
        grace: float = 0.10,
        step_interval: float = 0.22,
    ):
        """Start concurrent live RGB breathing (and optional subtle LCD indicator)
        while the LLM is thinking. Automatically stops on decision or interrupt.
        """
        if self._thinking_task and not self._thinking_task.done():
            self._thinking_task.cancel()

        async def _pulse():
            if not await self._sleep_guarded(grace, version):
                return
            base = MOOD_GLOW.get(mood, MOOD_GLOW["curious"])
            shown_face = False
            step = 0
            while version == self.get_generation() and self.is_active():
                phase = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(step * 0.85))
                r = max(0, min(255, round(base[0] * phase)))
                g = max(0, min(255, round(base[1] * phase)))
                b = max(0, min(255, round(base[2] * phase)))
                cmd = prepare(dict(device="rgb", red=r, green=g, blue=b))
                # Ambient frame: do not log into episode acks or fail hard on skip.
                if self.last_rgb != [r, g, b]:
                    try:
                        await self.wire.send(cmd)
                        self.last_rgb = [r, g, b]
                    except Exception:
                        return
                if show_lcd and not shown_face and step >= 1:
                    shown_face = True
                    face = prepare(dict(device="lcd", top="o_O", bottom=""))
                    try:
                        await self.wire.send(face)
                    except Exception:
                        return
                step += 1
                if not await self._sleep_guarded(step_interval, version):
                    return

        self._thinking_task = asyncio.create_task(_pulse())
        return self._thinking_task

    def flash_reflex(self, rgb: list[int], restore_rgb: list[int] | None, version: int, hold: float = 0.32):
        """Instant non-blocking light reflex (e.g. sudden clap heard)."""
        if self._reflex_task and not self._reflex_task.done():
            self._reflex_task.cancel()

        async def _flash():
            if version != self.get_generation() or not self.is_active():
                return
            cmd = prepare(dict(device="rgb", red=rgb[0], green=rgb[1], blue=rgb[2]))
            try:
                await self.wire.send(cmd)
                self.last_rgb = list(rgb)
            except Exception:
                return
            if not await self._sleep_guarded(hold, version):
                return
            if restore_rgb and len(restore_rgb) == 3 and version == self.get_generation() and self.is_active():
                back = prepare(dict(device="rgb", red=restore_rgb[0], green=restore_rgb[1], blue=restore_rgb[2]))
                with contextlib.suppress(Exception):
                    await self.wire.send(back)
                    self.last_rgb = list(restore_rgb)

        self._reflex_task = asyncio.create_task(_flash())
        return self._reflex_task

    async def execute_parallel(self, plan, silent: bool, version: int, task_id=None) -> bool:
        """Execute RGB, LCD, and Buzzer simultaneously across parallel channels.

        Returns True only if every channel completed without error or interruption.
        """
        await self.stop_background()
        if version != self.get_generation() or not self.is_active():
            return False

        rgb_cmd = None
        if plan.rgb:
            if len(plan.rgb) != 3:
                raise ValueError("RGB needs three values")
            r, g, b = plan.rgb
            rgb_cmd = prepare(dict(device="rgb", red=r, green=g, blue=b))

        if sum(n.duration for n in plan.notes) > 6000:
            raise ValueError("Sound budget exceeded")
        if any(x in plan.reply for x in ("{", "}", "<tool_call")):
            raise ValueError("Invalid LCD response")

        pages = screens(plan.reply)
        notes = [] if silent else [
            (prepare(dict(device="buzzer", **n.model_dump())), (n.duration + n.gap_ms) / 1000.0)
            for n in plan.notes
        ]

        if not rgb_cmd and not pages and not notes:
            return False

        # Force RGB write even if last_rgb matched an ambient thinking pulse,
        # so the plan's actual target color is always confirmed and logged.
        if rgb_cmd is not None:
            self.last_rgb = None

        async def run_rgb() -> bool:
            if rgb_cmd is None:
                return True
            return await self._send_cmd(rgb_cmd, plan.intent, version)

        async def run_lcd() -> bool:
            if not pages:
                return True
            for idx, page in enumerate(pages):
                if idx > 0:
                    if not await self._sleep_guarded(self.page_seconds, version):
                        return False
                ok = await self._send_cmd(page, plan.intent, version)
                if not ok:
                    return False
                if idx == 0 and task_id is not None and self.on_lcd_first:
                    self.on_lcd_first(task_id)
            return True

        async def run_buzzer() -> bool:
            if not notes:
                return True
            self.playing_sound = True
            try:
                for cmd, pause in notes:
                    ok = await self._send_cmd(cmd, plan.intent, version)
                    if not ok:
                        return False
                    if not await self._sleep_guarded(pause, version):
                        return False
                return True
            finally:
                self.playing_sound = False

        # Fire all three hardware channels concurrently!
        results = await asyncio.gather(run_rgb(), run_lcd(), run_buzzer())
        return all(results) and version == self.get_generation() and self.is_active()
