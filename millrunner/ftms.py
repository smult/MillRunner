"""Bluetooth FTMS (Fitness Machine Service) for tredemølle."""

from __future__ import annotations

import asyncio
import struct


def uuid16(short: int) -> str:
    return f"0000{short:04x}-0000-1000-8000-00805f9b34fb"


FTMS_SERVICE = uuid16(0x1826)
FEATURE = uuid16(0x2ACC)
TREADMILL_DATA = uuid16(0x2ACD)
SPEED_RANGE = uuid16(0x2AD4)
INCLINE_RANGE = uuid16(0x2AD5)
CONTROL_POINT = uuid16(0x2AD9)
MACHINE_STATUS = uuid16(0x2ADA)

MACHINE_FEATURES = [
    "Gjennomsnittsfart", "Kadens", "Total distanse", "Stigning", "Høydemeter",
    "Tempo", "Skritteller", "Motstandsnivå", "Stridetall", "Energiforbruk",
    "Puls", "MET", "Tid brukt", "Tid igjen", "Effektmåling",
    "Kraft på belte / effekt", "Lagring av brukerdata",
]
TARGET_FEATURES = [
    "SETT FART", "SETT STIGNING", "Sett motstand", "Sett effekt", "Sett puls",
    "Mål: energiforbruk", "Mål: skritt", "Mål: strides", "Mål: distanse",
    "Mål: treningstid", "Tid i 2 pulssoner", "Tid i 3 pulssoner",
    "Tid i 5 pulssoner", "Sykkelsimulering", "Hjulomkrets", "Spin down",
    "Mål: kadens",
]
OP_NAMES = {0x00: "Request Control", 0x01: "Reset", 0x02: "Set Target Speed",
            0x03: "Set Target Inclination", 0x07: "Start/Resume", 0x08: "Stop/Pause"}
RESULT_NAMES = {0x01: "OK", 0x02: "Ikke støttet", 0x03: "Ugyldig verdi",
                0x04: "Feilet", 0x05: "Kontroll ikke tillatt"}


def bits(value: int, names: list[str]) -> list[str]:
    return [n for i, n in enumerate(names) if value & (1 << i)]


def decode_treadmill_data(data: bytes) -> dict:
    """
    Dekoder det mølla melder: fart, distanse og stigning, og energi og puls hvis mølla sender det.
    Feltene kommer i fast rekkefølge, og flaggene først i meldingen sier hvilke som er med.
    """
    out: dict = {}
    if len(data) < 2:
        return out
    flags = struct.unpack_from("<H", data, 0)[0]
    pos = 2
    try:
        if not flags & 0x0001:
            out["fart_kmh"] = struct.unpack_from("<H", data, pos)[0] / 100
            pos += 2
        if flags & 0x0002:                  # gjennomsnittsfart
            pos += 2
        if flags & 0x0004:
            if len(data) < pos + 3:
                return out
            out["distanse_m"] = int.from_bytes(data[pos:pos + 3], "little")
            pos += 3
        if flags & 0x0008:
            incl, _ramp = struct.unpack_from("<hh", data, pos)
            out["stigning_pct"] = incl / 10
            pos += 4
        if flags & 0x0010:                  # høydemeter opp og ned
            pos += 4
        if flags & 0x0020:                  # tempo nå
            pos += 1
        if flags & 0x0040:                  # gjennomsnittstempo
            pos += 1
        if flags & 0x0080:
            total, _hour, _minute = struct.unpack_from("<HHB", data, pos)
            out["kcal"] = total if total != 0xFFFF else None      # 0xFFFF: mølla har ikke tallet
            pos += 5
        if flags & 0x0100:
            pulse = struct.unpack_from("<B", data, pos)[0]
            out["puls"] = pulse if 30 <= pulse <= 240 else None   # 0: ingen holder i pulsmåleren
            pos += 1
    except struct.error:
        pass
    return out


async def scan(seconds: float = 8.0) -> list[tuple[str, str, int, bool]]:
    """[(adresse, navn, rssi, har_ftms)], FTMS-enheter først."""
    from bleak import BleakScanner
    found = await BleakScanner.discover(timeout=seconds, return_adv=True)
    rows = []
    for dev, adv in found.values():
        ftms = FTMS_SERVICE in [u.lower() for u in adv.service_uuids]
        rows.append((dev.address, dev.name or adv.local_name or "(uten navn)", adv.rssi or -999, ftms))
    rows.sort(key=lambda r: (not r[3], -r[2]))
    return rows


class Treadmill:
    """FTMS-tredemølle over Bluetooth."""

    simulated = False

    def __init__(self, address: str, log=print):
        from bleak import BleakClient
        self.client = BleakClient(address, timeout=20, disconnected_callback=self._on_disconnect)
        self.data: dict = {}
        self.connected = False
        self.log = log
        self._responses: asyncio.Queue = asyncio.Queue()
        self._with_response = True

    def _on_disconnect(self, _):
        self.connected = False

    async def connect(self) -> None:
        await self.client.connect()
        self.connected = True
        cp = self.client.services.get_characteristic(CONTROL_POINT)
        if cp is None:
            raise RuntimeError("Mølla har ikke FTMS Control Point og kan ikke styres.")
        self._with_response = "write" in cp.properties
        await self.client.start_notify(CONTROL_POINT, self._on_cp)
        if self.client.services.get_characteristic(TREADMILL_DATA):
            await self.client.start_notify(TREADMILL_DATA, lambda _, d: self.data.update(decode_treadmill_data(d)))
        if self.client.services.get_characteristic(MACHINE_STATUS):
            await self.client.start_notify(MACHINE_STATUS, lambda _, d: None)

    async def speed_range(self) -> tuple[float, float] | None:
        if self.client.services.get_characteristic(SPEED_RANGE):
            lo, hi, _ = struct.unpack("<HHH", await self.client.read_gatt_char(SPEED_RANGE))
            return lo / 100, hi / 100
        return None

    async def incline_range(self) -> tuple[float, float, float] | None:
        """(laveste, høyeste, trinn) i prosent, hvis mølla oppgir det."""
        if self.client.services.get_characteristic(INCLINE_RANGE):
            lo, hi, step = struct.unpack("<hhH", await self.client.read_gatt_char(INCLINE_RANGE))
            return lo / 10, hi / 10, step / 10
        return None

    def _on_cp(self, _, data: bytearray) -> None:
        if len(data) >= 3 and data[0] == 0x80:
            self._responses.put_nowait((data[1], data[2]))

    async def _send(self, payload: bytes, quiet: bool = False) -> bool:
        while not self._responses.empty():
            self._responses.get_nowait()
        await self.client.write_gatt_char(CONTROL_POINT, payload, response=self._with_response)
        try:
            _, res = await asyncio.wait_for(self._responses.get(), timeout=3)
        except asyncio.TimeoutError:
            res = None
        ok = res == 0x01
        if not ok and not quiet:
            self.log(f"{OP_NAMES.get(payload[0], hex(payload[0]))}: {RESULT_NAMES.get(res, 'ingen svar')}")
        return ok

    async def request_control(self) -> bool:
        return await self._send(bytes([0x00]))

    async def start(self) -> bool:
        return await self._send(bytes([0x07]), quiet=True)

    async def stop(self) -> None:
        await self._send(bytes([0x08, 0x01]), quiet=True)

    async def set_speed(self, kmh: float) -> bool:
        return await self._send(bytes([0x02]) + struct.pack("<H", round(kmh * 100)))

    async def set_incline(self, pct: float) -> bool:
        return await self._send(bytes([0x03]) + struct.pack("<h", round(pct * 10)))

    async def disconnect(self) -> None:
        if self.connected:
            await self.client.disconnect()


class SimulatedTreadmill:
    """Later som den er en mølle, for testing uten Bluetooth."""

    simulated = True

    def __init__(self, log=print):
        self.data: dict = {"fart_kmh": 0.0, "stigning_pct": 0.0}
        self.connected = True
        self.log = log

    async def connect(self): pass
    async def speed_range(self): return (1.0, 22.0)
    async def incline_range(self): return (0.0, 15.0, 0.5)
    async def request_control(self): return True
    async def start(self): return True
    async def disconnect(self): pass

    async def stop(self):
        self.data["fart_kmh"] = 0.0

    async def set_speed(self, kmh):
        self.data["fart_kmh"] = kmh
        return True

    async def set_incline(self, pct):
        self.data["stigning_pct"] = pct
        return True


async def inspect(address: str, listen: float = 4.0) -> list[str]:
    """Leser hva mølla støtter. Endrer ingenting. Returnerer en rapport som tekstlinjer."""
    from bleak import BleakClient
    out: list[str] = []
    async with BleakClient(address, timeout=20) as client:
        out.append(f"Tilkoblet {address}")
        if client.services.get_service(FTMS_SERVICE) is None:
            out.append("")
            out.append("FTMS-tjenesten finnes IKKE. Mølla bruker en egen protokoll og kan ikke styres herfra.")
            out.append("Tjenester funnet: " + ", ".join(s.uuid[4:8] for s in client.services))
            return out
        out.append("FTMS-tjenesten finnes.")
        can_speed = can_incline = False
        if client.services.get_characteristic(FEATURE):
            raw = await client.read_gatt_char(FEATURE)
            mf, tf = struct.unpack_from("<II", raw, 0)
            can_speed, can_incline = bool(tf & 1), bool(tf & 2)
            out.append("Rapporterer: " + (", ".join(bits(mf, MACHINE_FEATURES)) or "(ingenting)"))
            out.append("Kan styres med: " + (", ".join(bits(tf, TARGET_FEATURES)) or "(INGENTING)"))
        if client.services.get_characteristic(SPEED_RANGE):
            lo, hi, step = struct.unpack("<HHH", await client.read_gatt_char(SPEED_RANGE))
            out.append(f"Fartsområde: {lo / 100:g}–{hi / 100:g} km/t, steg {step / 100:g}")
        if client.services.get_characteristic(INCLINE_RANGE):
            lo, hi, step = struct.unpack("<hhH", await client.read_gatt_char(INCLINE_RANGE))
            out.append(f"Stigningsområde: {lo / 10:g}–{hi / 10:g} %, steg {step / 10:g}")
        cp = client.services.get_characteristic(CONTROL_POINT)
        out.append(f"Control Point: {'JA' if cp else 'NEI'}")
        if client.services.get_characteristic(TREADMILL_DATA):
            got: list[dict] = []
            await client.start_notify(TREADMILL_DATA, lambda _, d: got.append(decode_treadmill_data(d)))
            await asyncio.sleep(listen)
            await client.stop_notify(TREADMILL_DATA)
            out.append(f"Treningsdata: {len(got)} meldinger på {listen:g} s" + (f", siste: {got[-1]}" if got else ""))
        out.append("")
        if cp and can_speed:
            out.append("KONKLUSJON: Mølla kan styres (fart" + (" og stigning" if can_incline else ", men ikke stigning") + ").")
        elif cp:
            out.append("KONKLUSJON: Control Point finnes, men mølla oppgir ikke fartsstyring. Prøv en testøkt forsiktig.")
        else:
            out.append("KONKLUSJON: Mølla sender data, men kan ikke styres via FTMS.")
    return out
