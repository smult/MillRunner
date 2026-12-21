"""Kjører en økt på mølla og holder en delt status som GUI og overlay leser."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from .route import RouteRun, fit_incline
from .workout import Segment


@dataclass
class State:
    segs: list[Segment]
    phase: str = "connecting"   # connecting, countdown, starting, running, done, lost, stopped, error
    idx: int = 0
    seg_left: float = 0.0        # sekunder igjen (beregnet for meter-steg)
    seg_left_m: float | None = None  # meter igjen (bare meter-steg)
    seg_elapsed: float = 0.0
    seg_frac: float = 0.0        # andel fullført av steget
    total_left: float = 0.0      # sekunder (estimat)
    distance: float = 0.0        # meter tilbakelagt
    elapsed: float = 0.0         # sekunder totalt
    countdown: float = 0.0
    data: dict = field(default_factory=dict)
    message: str = ""
    finished: bool = False
    route: RouteRun | None = None   # satt når ei rute kjøres
    skip: bool = False              # settes av GUI-et: hopp over resten av delen som går nå
    skipped: int = 0                # hvor mange deler som er hoppet over
    started: float | None = None    # klokkeslett (time.time()) da beltet startet
    track: list = field(default_factory=list)   # (sekunder, meter, km/t, stigning %), omtrent hvert sekund
    laps: list = field(default_factory=list)    # (delens nummer, sekunder ved start, meter ved start)
    ghost: object | None = None     # et tidligere løp av samme rute å måle seg mot (ghost.Run)
    ghost_name: str = ""            # «Forrige løp» eller «Beste løp»


BELT_WAIT = 15.0     # så lenge venter vi på at beltet går etter Start (mølla teller gjerne ned 3-2-1 selv)
RETRY_SECS = 3.0     # så lenge får mølla på seg til å begynne å endre farten før kommandoen sendes igjen
RETRIES = 8
NEAR = 0.25          # km/t: nærmere ønsket fart enn dette regnes som framme
MOVED = 0.2          # km/t: har farten flyttet seg så mye mot målet, har mølla tatt imot kommandoen


async def belt_started(mill, loop, wait: float | None = None) -> bool:
    """
    Venter til mølla melder at beltet går. Mange møller teller ned selv etter Start og starter så på
    laveste fart; fart som sendes før det blir ikke tatt imot.
    """
    if mill.simulated:
        return True
    end = loop.time() + (BELT_WAIT if wait is None else wait)
    while loop.time() < end and mill.connected:
        if mill.data.get("fart_kmh", 0) > 0:
            return True
        await asyncio.sleep(0.1)
    return False


class SpeedKeeper:
    """
    Sender ønsket fart og følger med på at mølla faktisk endrer farten. Gjør den ikke det (kommandoen kom
    for tidlig, eller ble avvist), sendes den på nytt noen ganger. Når mølla har begynt å følge, slipper
    vi taket, så farten kan justeres på mølla underveis.
    """

    def __init__(self, mill, loop, log):
        self.mill, self.loop, self.log = mill, loop, log
        self.target: float | None = None
        self.tries = 0
        self.sent = 0.0
        self.before: float | None = None
        self.ok = False

    async def set(self, kmh: float) -> None:
        self.target, self.tries = kmh, 0
        await self._send()

    async def _send(self) -> None:
        self.tries += 1
        self.before = self.mill.data.get("fart_kmh")
        self.ok = bool(await self.mill.set_speed(self.target))
        self.sent = self.loop.time()

    async def check(self) -> None:
        """Kalles jevnlig mens økta går."""
        if self.target is None:
            return
        now = self.mill.data.get("fart_kmh")
        if now is None:                       # mølla melder ikke fart: da har vi bare svaret å gå etter
            followed = self.ok
        else:
            if self.before is None:
                self.before = now
            toward = (now - self.before) * (1 if self.target >= self.before else -1)
            followed = abs(now - self.target) <= NEAR or toward >= MOVED
        if followed:
            self.target = None
        elif self.loop.time() - self.sent >= RETRY_SECS:
            if self.tries > RETRIES:
                self.log(f"Mølla følger ikke farten {self.target:g} km/t"
                         + (f" (går {now:g} km/t)" if now is not None else "") + ". Sett farten på mølla.")
                self.target = None
            else:
                self.log(f"Mølla har ikke endret farten til {self.target:g} km/t"
                         + (f" (går {now:g} km/t)" if now is not None else "") + ". Sender på nytt.")
                await self._send()


async def run_workout(mill, segs: list[Segment], state: State, delay: float = 10,
                      timescale: float = 1.0, log=print, hold_speed: bool = False, lead: float = 0.0) -> None:
    """
    timescale > 1 bare for simulering.

    lead: så mange sekunder før nedtellingen er ferdig sendes Start, fordi mølla teller ned selv før beltet
    går. Da går beltet omtrent idet nedtellingen når null.

    hold_speed (ruter): farten settes bare ved start, så den kan justeres på mølla underveis. Hvor langt
    du har kommet regnes fra farten mølla faktisk holder, og stigningen tilpasses det mølla støtter.
    """
    state.phase = "connecting"
    await mill.connect()
    state.data = mill.data
    rng = await mill.speed_range()
    if rng:
        bad = sorted({s.speed for s in segs if not rng[0] <= s.speed <= rng[1]})
        if bad:
            raise RuntimeError(f"Mølla støtter {rng[0]:g}–{rng[1]:g} km/t, men økta har "
                               + ", ".join(f"{v:g}" for v in bad) + " km/t.")
    if not await mill.request_control():
        raise RuntimeError("Mølla ga ikke kontroll. Lukk andre apper som er koblet til den.")
    log("Tilkoblet og fikk kontroll over mølla.")
    incline_rng = None
    if hold_speed:
        try:
            incline_rng = await mill.incline_range()
        except Exception:  # noqa: BLE001  uten området sendes stigningen som planlagt
            incline_rng = None
        if incline_rng:
            log(f"Mølla støtter stigning {incline_rng[0]:g}–{incline_rng[1]:g} %, trinn {incline_rng[2]:g}.")

    loop = asyncio.get_running_loop()
    stopped = False
    try:
        started_ok, sent_at = None, 0.0
        if delay > 0:
            state.phase = "countdown"
            end = loop.time() + delay
            while (left := end - loop.time()) > 0:
                state.countdown = left
                if started_ok is None and left <= lead:
                    started_ok, sent_at = await mill.start(), loop.time()
                elif started_ok is not None and not mill.simulated and mill.data.get("fart_kmh", 0) > 0:
                    break                      # beltet går allerede: mølla telte kortere enn antatt
                await asyncio.sleep(0.1)

        state.phase = "starting"
        if started_ok is None:
            started_ok, sent_at = await mill.start(), loop.time()
        if await belt_started(mill, loop):
            if not mill.simulated:
                log(f"Beltet gikk {loop.time() - sent_at:.1f} s etter at Start ble sendt.")
        else:
            if not mill.connected:
                state.phase = "lost"
                log("Mistet forbindelsen før beltet startet.")
                stopped = True
                return
            log("Mølla melder ikke at beltet går" + ("" if started_ok else " (den svarte ikke OK på Start)")
                + ". Trykk Start på mølla hvis det står stille.")
        keeper = SpeedKeeper(mill, loop, log)
        state.skip = False
        state.started = time.time()
        state.phase = "running"
        last = loop.time()
        incline_now, logged = 0.0, -1.0
        for i, seg in enumerate(segs):
            state.idx = i
            state.laps.append((i, state.elapsed, state.distance))
            rest_est = sum(s.seconds for s in segs[i + 1:])
            rest_m = sum(s.meters for s in segs[i + 1:])
            log(f"[{i + 1}/{len(segs)}] {seg.name}: {seg.speed:g} km/t"
                + (f", {seg.incline:g} %" if seg.incline is not None else "")
                + f", {seg.length:g} {seg.unit}")
            if i == 0 or not hold_speed:
                await keeper.set(seg.speed)
            if seg.incline is not None:
                incline = incline_now = fit_incline(seg.incline, incline_rng)
                if not await mill.set_incline(incline) and not mill.simulated:
                    await asyncio.sleep(0.5)          # avvist eller uten svar: ett forsøk til
                    await mill.set_incline(incline)

            seg_time = 0.0
            seg_dist = 0.0
            while True:
                now = loop.time()
                dt = (now - last) * timescale
                last = now
                v = mill.data.get("fart_kmh", seg.speed) if not mill.simulated else seg.speed
                seg_time += dt
                seg_dist += v / 3.6 * dt
                state.elapsed += dt
                state.distance += v / 3.6 * dt

                if seg.unit == "min":
                    total = seg.length * 60
                    left = total - seg_time
                    state.seg_left_m = None
                    state.seg_frac = seg_time / total if total else 1
                else:
                    left_m = seg.length - seg_dist
                    pace = v if hold_speed and v > 0.5 else seg.speed
                    left = left_m / (pace / 3.6)
                    if hold_speed:
                        rest_est = rest_m / (pace / 3.6)
                    state.seg_left_m = max(0.0, left_m)
                    state.seg_frac = seg_dist / seg.length if seg.length else 1
                state.seg_left = max(0.0, left)
                state.seg_elapsed = seg_time
                state.total_left = state.seg_left + rest_est
                if state.elapsed - logged >= 1.0 or left <= 0:
                    logged = state.elapsed
                    state.track.append((state.elapsed, state.distance, v,
                                        incline_now if mill.simulated else mill.data.get("stigning_pct", incline_now)))
                if state.skip:
                    state.skip = False
                    if not hold_speed and left > 0:
                        state.skipped += 1
                        log(f"Hopper over resten av «{seg.name}».")
                        break
                if left <= 0:
                    break
                if not mill.connected:
                    state.phase = "lost"
                    log("Mistet forbindelsen. Mølla går videre med siste fart.")
                    stopped = True
                    return
                await keeper.check()
                await asyncio.sleep(min(0.1, max(0.02, left / timescale)))

        log("Økta er ferdig. Stopper mølla.")
        state.phase = "done"
        await mill.stop()
        stopped = True
    finally:
        if not stopped:
            state.phase = "stopped"
            if mill.connected:
                log("Avbrutt. Stopper mølla.")
                try:
                    await mill.stop()
                except Exception:  # noqa: BLE001
                    pass
        try:
            await mill.disconnect()
        except Exception:  # noqa: BLE001
            pass
