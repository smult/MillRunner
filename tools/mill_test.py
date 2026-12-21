"""
Testskript for Master Fitness T95 (eller annen tredemølle) over Bluetooth FTMS.

Sjekker om tredemølla:
  1. annonserer FTMS (Fitness Machine Service, 0x1826)
  2. sender treningsdata (fart, stigning)
  3. har Control Point (0x2AD9) og støtter "sett fart" / "sett stigning"
  4. faktisk adlyder en stigningskommando

Bruk:
  python mill_test.py scan                       # finn tredemølla, noter adressen
  python mill_test.py inspect <adresse>          # les funksjoner og data, endrer ingenting
  python mill_test.py control <adresse> --incline 2   # prøv å sette stigning til 2 %
  python mill_test.py control <adresse> --incline 2 --speed 4   # også fart (spør om bekreftelse)

Krav: pip install bleak
Lukk Kinomap/Zwift/mobilapper først: tredemølla tillater som regel bare én tilkobling.
"""

import argparse
import asyncio
import struct
import sys

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakBluetoothNotAvailableError


def uuid16(short: int) -> str:
    return f"0000{short:04x}-0000-1000-8000-00805f9b34fb"


FTMS_SERVICE = uuid16(0x1826)
FEATURE = uuid16(0x2ACC)
TREADMILL_DATA = uuid16(0x2ACD)
TRAINING_STATUS = uuid16(0x2AD3)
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
    """Dekoder feltene fram til og med stigning (resten hoppes over)."""
    out = {}
    flags = struct.unpack_from("<H", data, 0)[0]
    pos = 2
    try:
        if not flags & 0x0001:  # "More data" = 0 -> fart finnes
            out["fart_kmh"] = struct.unpack_from("<H", data, pos)[0] / 100
            pos += 2
        if flags & 0x0002:
            out["snittfart_kmh"] = struct.unpack_from("<H", data, pos)[0] / 100
            pos += 2
        if flags & 0x0004:
            out["distanse_m"] = int.from_bytes(data[pos:pos + 3], "little")
            pos += 3
        if flags & 0x0008:
            incl, ramp = struct.unpack_from("<hh", data, pos)
            out["stigning_pct"] = incl / 10
            out["vinkel_grader"] = ramp / 10
            pos += 4
    except struct.error:
        out["feil"] = "kort pakke"
    return out


async def cmd_scan(seconds: float) -> None:
    print(f"Søker i {seconds:.0f} sekunder ... (slå på tredemølla)")
    found = await BleakScanner.discover(timeout=seconds, return_adv=True)
    rows = []
    for dev, adv in found.values():
        ftms = FTMS_SERVICE in [u.lower() for u in adv.service_uuids]
        rows.append((not ftms, -(adv.rssi or -999), dev.address, dev.name or adv.local_name or "?", ftms, adv.rssi))
    rows.sort()
    for _, _, addr, name, ftms, rssi in rows:
        mark = "  <-- FTMS" if ftms else ""
        print(f"{addr}  {rssi:>4} dBm  {name}{mark}")
    if not any(r[4] for r in rows):
        print("\nIngen enheter annonserte FTMS. Sjekk navnelisten over for noe som ligner tredemølla,")
        print("og prøv 'inspect' på den adressen likevel (noen annonserer ikke tjenesten).")


async def cmd_inspect(address: str, listen: float) -> None:
    async with BleakClient(address, timeout=20) as client:
        print(f"Tilkoblet {address}\n")
        print("Tjenester:")
        for svc in client.services:
            print(f"  {svc.uuid}  {svc.description}")
            for ch in svc.characteristics:
                print(f"      {ch.uuid}  {','.join(ch.properties):<35} {ch.description}")
        print()

        if client.services.get_service(FTMS_SERVICE) is None:
            print("FTMS-tjenesten finnes IKKE. Mølla bruker trolig en egen protokoll (f.eks. FitShow).")
            print("Da er QZ-appen (qdomyos-zwift) beste vei videre.")
            return
        print("FTMS-tjenesten finnes.\n")

        if client.services.get_characteristic(FEATURE):
            raw = await client.read_gatt_char(FEATURE)
            mf, tf = struct.unpack_from("<II", raw, 0)
            print("Maskinen rapporterer:", ", ".join(bits(mf, MACHINE_FEATURES)) or "(ingenting)")
            print("Maskinen kan styres med:", ", ".join(bits(tf, TARGET_FEATURES)) or "(INGENTING)")
            print()

        if client.services.get_characteristic(SPEED_RANGE):
            lo, hi, step = struct.unpack("<HHH", await client.read_gatt_char(SPEED_RANGE))
            print(f"Fartsområde: {lo/100} - {hi/100} km/t, steg {step/100}")
        if client.services.get_characteristic(INCLINE_RANGE):
            lo, hi, step = struct.unpack("<hhH", await client.read_gatt_char(INCLINE_RANGE))
            print(f"Stigningsområde: {lo/10} - {hi/10} %, steg {step/10}")

        cp = client.services.get_characteristic(CONTROL_POINT)
        print(f"Control Point: {'JA (' + ','.join(cp.properties) + ')' if cp else 'NEI'}\n")

        if client.services.get_characteristic(TREADMILL_DATA):
            print(f"Lytter på treningsdata i {listen:.0f} sekunder ...")
            await client.start_notify(TREADMILL_DATA, lambda _, d: print("  ", decode_treadmill_data(d)))
            await asyncio.sleep(listen)
            await client.stop_notify(TREADMILL_DATA)


async def cmd_control(address: str, incline: float, speed: float | None, hold: float) -> None:
    if speed is not None:
        print(f"ADVARSEL: skriptet vil sette farten til {speed} km/t. Stå trygt og ha sikkerhetsnøkkelen festet.")
        if input("Skriv 'ja' for å fortsette: ").strip().lower() != "ja":
            print("Avbrutt.")
            return

    responses: asyncio.Queue = asyncio.Queue()

    def on_cp(_, data: bytearray) -> None:
        if len(data) >= 3 and data[0] == 0x80:
            print(f"   svar: {OP_NAMES.get(data[1], hex(data[1]))} -> {RESULT_NAMES.get(data[2], hex(data[2]))}")
            responses.put_nowait((data[1], data[2]))
        else:
            print("   ukjent svar:", data.hex())

    last = {}

    def on_data(_, data: bytearray) -> None:
        last.update(decode_treadmill_data(data))

    async with BleakClient(address, timeout=20) as client:
        cp = client.services.get_characteristic(CONTROL_POINT)
        if cp is None:
            print("Ingen Control Point: denne mølla kan ikke styres via FTMS.")
            return
        with_response = "write" in cp.properties

        async def send(payload: bytes) -> int | None:
            print(f"-> {OP_NAMES.get(payload[0], hex(payload[0]))} ({payload.hex()})")
            await client.write_gatt_char(CONTROL_POINT, payload, response=with_response)
            try:
                op, res = await asyncio.wait_for(responses.get(), timeout=3)
                return res
            except asyncio.TimeoutError:
                print("   (ikke noe svar innen 3 s)")
                return None

        await client.start_notify(CONTROL_POINT, on_cp)
        if client.services.get_characteristic(TREADMILL_DATA):
            await client.start_notify(TREADMILL_DATA, on_data)
        if client.services.get_characteristic(MACHINE_STATUS):
            await client.start_notify(MACHINE_STATUS, lambda _, d: print("   status:", d.hex()))

        await asyncio.sleep(1.5)
        start_incline = last.get("stigning_pct")
        print(f"Nå: {last or '(ingen data mottatt)'}\n")

        res = await send(bytes([0x00]))
        if res not in (0x01, None):
            print("Mølla nektet kontroll. Avslutter.")
            return

        await send(bytes([0x03]) + struct.pack("<h", round(incline * 10)))
        if speed is not None:
            await send(bytes([0x02]) + struct.pack("<H", round(speed * 100)))

        print(f"\nVenter {hold:.0f} s og ser om mølla endrer seg ...")
        for _ in range(int(hold)):
            await asyncio.sleep(1)
            print("  ", {k: v for k, v in last.items() if k in ("fart_kmh", "stigning_pct")})

        if start_incline is not None:
            print(f"\nSetter stigningen tilbake til {start_incline} %")
            await send(bytes([0x03]) + struct.pack("<h", round(start_incline * 10)))
            await asyncio.sleep(2)

    print("\nFerdig. Endret mølla seg fysisk, kan den styres eksternt.")


def main() -> None:
    p = argparse.ArgumentParser(description="Test FTMS-styring av tredemølle")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="finn Bluetooth-enheter")
    s.add_argument("--seconds", type=float, default=10)
    i = sub.add_parser("inspect", help="les funksjoner og data (endrer ingenting)")
    i.add_argument("address")
    i.add_argument("--listen", type=float, default=5)
    c = sub.add_parser("control", help="prøv å styre stigning (og evt. fart)")
    c.add_argument("address")
    c.add_argument("--incline", type=float, default=2.0, help="ønsket stigning i prosent")
    c.add_argument("--speed", type=float, help="ønsket fart i km/t (valgfritt, spør om bekreftelse)")
    c.add_argument("--hold", type=float, default=10, help="sekunder å observere")
    a = p.parse_args()

    try:
        if a.cmd == "scan":
            asyncio.run(cmd_scan(a.seconds))
        elif a.cmd == "inspect":
            asyncio.run(cmd_inspect(a.address, a.listen))
        else:
            asyncio.run(cmd_control(a.address, a.incline, a.speed, a.hold))
    except BleakBluetoothNotAvailableError:
        sys.exit("Fant ingen Bluetooth-adapter på denne maskinen. Kjør skriptet på en PC med Bluetooth "
                 "(eller sett inn en USB Bluetooth-dongle).")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    main()
