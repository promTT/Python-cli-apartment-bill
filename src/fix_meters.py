"""Apply manual meter corrections to previous_meter.json and current_meter.json.

Input format (one correction per line, or one per CLI argument):

    <building>/<room> <water|ไฟ|น้ำ> <current>-<old>

The first number is the CURRENT (เดือนใหม่) reading and the second is the
OLD (เดือนเก่า) reading, matching how corrections are pasted in chat:

    1/214 น้ำ 1918-1918      -> current 1918, old 1918 (no usage)
    2/404 น้ำ 3-0            -> current 3, old 0
    1/411 ไฟ 7158-7249       -> current 7158, old 7249

Stored room keys are "<room>/<building>" (e.g. "214/1"), so "1/214" is
normalised to "214/1". A key already in stored form is accepted as-is.

After writing both meter files the script regenerates
json/final_apartment_bills.json and prints any DRC issues that remain.
"""

import argparse
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
BASIC_INFO_PATH = BASE_DIR / "json" / "basic_info.json"
PREVIOUS_METER_PATH = BASE_DIR / "json" / "previous_meter.json"
CURRENT_METER_PATH = BASE_DIR / "json" / "current_meter.json"
FINAL_BILLS_PATH = BASE_DIR / "json" / "final_apartment_bills.json"

METER_ALIASES = {
    "water": "water",
    "น้ำ": "water",
    "น้ำประปา": "water",
    "electric": "electric",
    "elec": "electric",
    "ไฟ": "electric",
    "ไฟฟ้า": "electric",
}

CORRECTION_RE = re.compile(
    r"^(?P<building>\d+)\s*/\s*(?P<room>\d+)\s+"
    r"(?P<meter>\S+)\s+"
    r"(?P<current>\d+)\s*-\s*(?P<old>\d+)$"
)


class CorrectionError(ValueError):
    pass


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def save_json(path: Path, data):
    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)


def flatten_meters(meter_list):
    flat = {}
    for item in meter_list:
        for unit, value in item.items():
            flat[unit] = value
    return flat


def find_meter_index(meter_list, unit_number):
    for index, item in enumerate(meter_list):
        if unit_number in item:
            return index
    return None


def set_meter_value(meter_list, unit_number, value):
    index = find_meter_index(meter_list, unit_number)
    if index is None:
        meter_list.append({unit_number: value})
        return "added"
    meter_list[index][unit_number] = value
    return "updated"


def normalise_room_key(left: str, right: str, known_rooms) -> str:
    """Accept both "1/214" (building/room) and "214/1" (stored room/building)."""
    as_written = f"{left}/{right}"
    if as_written in known_rooms:
        return as_written
    swapped = f"{right}/{left}"
    if swapped in known_rooms:
        return swapped
    raise CorrectionError(
        f"ไม่พบห้อง {as_written} หรือ {swapped} ใน rooms_config"
    )


def parse_correction(raw: str, known_rooms):
    match = CORRECTION_RE.match(raw.strip())
    if not match:
        raise CorrectionError(
            f"รูปแบบไม่ถูกต้อง: {raw!r} "
            "(ต้องเป็น '<ตึก>/<ห้อง> <น้ำ|ไฟ> <current>-<old>')"
        )

    meter_raw = match.group("meter")
    meter_type = METER_ALIASES.get(meter_raw) or METER_ALIASES.get(
        meter_raw.lower()
    )
    if meter_type is None:
        raise CorrectionError(f"ไม่รู้จักประเภทมิเตอร์: {meter_raw!r} (ใช้ น้ำ หรือ ไฟ)")

    current_value = int(match.group("current"))
    old_value = int(match.group("old"))
    for label, value in (("current", current_value), ("old", old_value)):
        if not 0 <= value <= 9999:
            raise CorrectionError(f"ค่า {label} ต้องอยู่ระหว่าง 0-9999 (ได้ {value})")

    return {
        "unit_number": normalise_room_key(
            match.group("building"), match.group("room"), known_rooms
        ),
        "meter_type": meter_type,
        "old_value": old_value,
        "current_value": current_value,
        "raw": raw.strip(),
    }


def calculate_usage(previous_value, current_value):
    if current_value >= previous_value:
        return current_value - previous_value, False
    return (10000 - previous_value) + current_value, True


def apply_corrections(corrections, prev_meter, curr_meter):
    applied = []
    for correction in corrections:
        meter_type = correction["meter_type"]
        unit_number = correction["unit_number"]

        prev_before = flatten_meters(prev_meter[meter_type]).get(unit_number)
        curr_before = flatten_meters(curr_meter[meter_type]).get(unit_number)

        prev_action = set_meter_value(
            prev_meter[meter_type], unit_number, correction["old_value"]
        )
        curr_action = set_meter_value(
            curr_meter[meter_type], unit_number, correction["current_value"]
        )

        applied.append({
            **correction,
            "prev_before": prev_before,
            "curr_before": curr_before,
            "prev_action": prev_action,
            "curr_action": curr_action,
        })
    return applied


def describe_meter_type(meter_type):
    return "น้ำ" if meter_type == "water" else "ไฟ"


def print_report(applied, prev_meter, curr_meter):
    print("=" * 78)
    print("แก้ไขมิเตอร์")
    for item in applied:
        meter_label = describe_meter_type(item["meter_type"])
        old_usage, old_rollover = calculate_usage(
            item["prev_before"] or 0, item["curr_before"] or 0
        )
        new_usage, new_rollover = calculate_usage(
            item["old_value"], item["current_value"]
        )
        print(f"\nห้อง {item['unit_number']} | {meter_label}")
        print(
            f"  old {item['prev_before']} -> {item['old_value']} "
            f"({item['prev_action']})"
        )
        print(
            f"  current {item['curr_before']} -> {item['current_value']} "
            f"({item['curr_action']})"
        )
        print(
            f"  usage {old_usage}{' (rollover)' if old_rollover else ''} "
            f"-> {new_usage}{' (rollover)' if new_rollover else ''}"
        )
    print("=" * 78)


def print_remaining_issues(info, prev_meter, curr_meter):
    from src.drc import build_issues

    issues = build_issues(info, prev_meter, curr_meter)
    if not issues:
        print("DRC: ไม่เหลือรายการที่ต้องตรวจสอบ")
        return 0

    print(f"DRC: ยังเหลือ {len(issues)} รายการ")
    for issue in issues:
        print(
            f"  - ห้อง {issue['unit_number']} | "
            f"{describe_meter_type(issue['meter_type'])} | "
            f"{issue['previous_value']} -> {issue['current_value']} | "
            f"{issue['issue_type']}"
        )
    return len(issues)


def regenerate_final_bill():
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from src.processes import get_calculated_bill_data

    bill_data = get_calculated_bill_data()
    if not bill_data:
        raise RuntimeError("คำนวณบิลใหม่ไม่สำเร็จ")
    save_json(FINAL_BILLS_PATH, bill_data)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="แก้ค่า old/current ของมิเตอร์จากรายการที่พิมพ์มา"
    )
    parser.add_argument(
        "corrections",
        nargs="*",
        help="'<ตึก>/<ห้อง> <น้ำ|ไฟ> <current>-<old>' หลายรายการได้",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="แสดงผลโดยไม่เขียนไฟล์",
    )
    args = parser.parse_args(argv)

    raw_lines = args.corrections
    if not raw_lines and not sys.stdin.isatty():
        raw_lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
    if not raw_lines:
        parser.error("ไม่มีรายการแก้ไข (ใส่ argument หรือ pipe ทาง stdin)")

    info = load_json(BASIC_INFO_PATH)
    known_rooms = set(info.get("rooms_config", {}))
    prev_meter = load_json(PREVIOUS_METER_PATH)
    curr_meter = load_json(CURRENT_METER_PATH)

    try:
        corrections = [
            parse_correction(line, known_rooms) for line in raw_lines
        ]
    except CorrectionError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    applied = apply_corrections(corrections, prev_meter, curr_meter)
    print_report(applied, prev_meter, curr_meter)

    if args.dry_run:
        print("dry-run: ไม่ได้เขียนไฟล์")
        return 0

    save_json(PREVIOUS_METER_PATH, prev_meter)
    save_json(CURRENT_METER_PATH, curr_meter)
    regenerate_final_bill()
    print(
        "บันทึก previous_meter.json, current_meter.json "
        "และคำนวณ final_apartment_bills.json ใหม่แล้ว"
    )

    return 1 if print_remaining_issues(info, prev_meter, curr_meter) else 0


if __name__ == "__main__":
    raise SystemExit(main())
