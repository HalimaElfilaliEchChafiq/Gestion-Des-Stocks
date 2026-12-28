"""Catalogue of Norda Supply. Everything here is invented: no brand, no real company."""

from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Maker:
    """A fictional supplier."""

    code: str
    name: str
    lead_days: int
    spread: str


@dataclass(frozen=True, slots=True)
class Family:
    """Products that differ by size. `cost` grows from the first to the last variant."""

    category: str
    supplier: str
    prefix: str
    picture: str
    name: str
    variants: tuple[str, ...]
    cost: tuple[float, float]
    pack: int
    daily: float
    note: str


@dataclass(frozen=True, slots=True)
class Item:
    """One product of the catalogue."""

    sku: str
    name: str
    family: Family
    cost: float
    daily: float


MAKERS = (
    Maker("ATL", "Atlas Rolling Parts", 9, "2.0"),
    Maker("BRI", "Brightline Safety", 6, "1.0"),
    Maker("CED", "Cedar Filtration", 12, "3.0"),
    Maker("DUN", "Dunmore Fasteners", 5, "1.0"),
    Maker("ELM", "Elmfield Tooling", 14, "3.5"),
    Maker("FAR", "Farrow Lubricants", 8, "1.5"),
    Maker("GAN", "Gannet Tapes", 7, "1.5"),
    Maker("HOL", "Holloway Workwear", 10, "2.5"),
)

CATEGORIES = {
    "Bearings": "Ball, roller and flange bearings for motors and conveyors",
    "Drill bits": "Metal, masonry and step drills",
    "Eye and ear protection": "Glasses, goggles and hearing protection",
    "Fasteners": "Bolts, nuts, washers and anchors",
    "Filters": "Hydraulic, air and oil filters",
    "Gloves": "Hand protection for handling, cutting and chemicals",
    "Lubricants": "Greases, oils and sprays",
    "Tape and sealing": "Tapes, sealants and threadlockers",
}

HANDS = ("size 8", "size 9", "size 10", "size 11")

FAMILIES = (
    Family("Bearings", "ATL", "BRG-B", "bearing", "Deep groove ball bearing",
           ("6000", "6001", "6002", "6003", "6004", "6005", "6204", "6205", "6206", "6305", "6306", "6307"),
           (11, 58), 5, 2.4, "Sealed on both sides, steel cage."),
    Family("Bearings", "ATL", "BRG-T", "roller", "Tapered roller bearing",
           ("30204", "30205", "30206", "32008"), (46, 118), 2, 0.7, "Single row, for axial load."),
    Family("Bearings", "ATL", "BRG-F", "flange", "Flange bearing unit",
           ("20 mm", "25 mm", "30 mm", "35 mm", "40 mm"), (62, 148), 1, 0.45, "Cast housing, two bolts."),
    Family("Drill bits", "ELM", "DRL-H", "drill", "HSS cobalt drill bit",
           ("3 mm", "3.5 mm", "4 mm", "4.2 mm", "5 mm", "6 mm", "6.5 mm", "8 mm", "10 mm", "12 mm"), (9, 64), 10, 3.6,
           "For stainless steel and hard metals."),
    Family("Drill bits", "ELM", "DRL-M", "masonry", "Masonry drill bit",
           ("6 x 110 mm", "8 x 160 mm", "10 x 160 mm", "12 x 210 mm", "14 x 210 mm", "16 x 210 mm"), (14, 52), 5,
           1.6, "Carbide tip, for concrete and brick."),
    Family("Drill bits", "ELM", "DRL-S", "step", "Step drill",
           ("4-12 mm", "4-20 mm", "6-30 mm"), (72, 168), 1, 0.35, "For sheet metal."),
    Family("Eye and ear protection", "BRI", "EYE-G", "glasses", "Safety glasses",
           ("clear", "grey", "yellow"), (16, 21), 10, 5.5, "Anti-scratch lens, soft bridge."),
    Family("Eye and ear protection", "BRI", "EYE-S", "goggles", "Sealed safety goggles",
           ("standard", "anti-fog", "over-glasses"), (38, 61), 5, 1.4, "Indirect ventilation."),
    Family("Eye and ear protection", "BRI", "EAR-P", "earplugs", "Foam ear plugs, box of 200",
           ("33 dB", "37 dB"), (92, 104), 1, 1.1, "Single use, individually wrapped."),
    Family("Eye and ear protection", "BRI", "EAR-M", "earmuffs", "Ear defenders",
           ("27 dB", "31 dB", "35 dB"), (68, 145), 1, 0.6, "Folding headband."),
    Family("Fasteners", "DUN", "FST-B", "bolt", "Hex bolt, box of 100",
           ("M6 x 30", "M6 x 50", "M8 x 40", "M8 x 60", "M10 x 50", "M10 x 80", "M12 x 60", "M12 x 80", "M16 x 60"),
           (24, 112), 1, 3.0, "Zinc plated steel, class 8.8."),
    Family("Fasteners", "DUN", "FST-N", "nut", "Lock nut, box of 200",
           ("M6", "M8", "M10", "M12", "M16"), (19, 88), 1, 2.6, "Nylon insert."),
    Family("Fasteners", "DUN", "FST-W", "washer", "Flat washer, box of 500",
           ("M6", "M8", "M10", "M12", "M16"), (15, 58), 1, 2.1, "Zinc plated steel."),
    Family("Fasteners", "DUN", "FST-A", "anchor", "Wedge anchor, box of 50",
           ("M8 x 75", "M10 x 95", "M12 x 110", "M16 x 145"), (64, 188), 1, 0.9, "For cracked concrete."),
    Family("Fasteners", "DUN", "FST-S", "screw", "Self-drilling screw, box of 500",
           ("4.2 x 19", "4.8 x 25", "5.5 x 38", "5.5 x 50", "6.3 x 50"), (42, 96), 1, 1.3, "Hex head, washer."),
    Family("Filters", "CED", "FLT-H", "hydraulic", "Hydraulic filter element",
           ("10 micron", "16 micron", "25 micron", "40 micron"), (128, 214), 1, 1.0,
           "Glass fibre, high dirt capacity."),
    Family("Filters", "CED", "FLT-A", "airfilter", "Compressor air filter",
           ("C 1140", "C 1250", "C 1633", "C 2039"), (74, 156), 1, 0.8, "Pleated paper."),
    Family("Filters", "CED", "FLT-O", "oilfilter", "Spin-on oil filter",
           ("W 712", "W 719", "W 930", "W 940", "W 962"), (36, 78), 4, 1.9, "With bypass valve."),
    Family("Filters", "CED", "FLT-P", "panel", "Ventilation panel filter G4",
           ("287 x 592", "490 x 592", "592 x 592", "592 x 892"), (31, 62), 5, 1.5, "Cardboard frame."),
    Family("Gloves", "HOL", "GLV-N", "glove", "Nitrile coated gloves",
           HANDS, (12, 14), 12, 9.0, "Thin coating, good feel."),
    Family("Gloves", "HOL", "GLV-C", "cutglove", "Cut-resistant gloves level D",
           HANDS, (44, 49), 6, 3.4, "For sheet metal and glass."),
    Family("Gloves", "HOL", "GLV-L", "leather", "Leather rigger gloves",
           HANDS[1:], (29, 32), 6, 2.0, "Reinforced palm."),
    Family("Gloves", "HOL", "GLV-X", "chemical", "Chemical-resistant gloves",
           HANDS, (52, 58), 6, 0.9, "Neoprene, 38 cm cuff."),
    Family("Gloves", "HOL", "GLV-D", "disposable", "Disposable nitrile gloves, box of 100",
           ("M", "L", "XL"), (58, 62), 1, 4.2, "Powder free."),
    Family("Lubricants", "FAR", "LUB-G", "grease", "Lithium grease cartridge 400 g",
           ("EP 0", "EP 1", "EP 2", "high temperature"), (27, 61), 12, 2.8, "Multi-purpose."),
    Family("Lubricants", "FAR", "LUB-S", "spray", "Lubricant spray 400 ml",
           ("penetrating oil", "silicone", "chain", "dry PTFE", "contact cleaner", "white grease"), (31, 57), 6,
           3.2, "Aerosol with a precision straw."),
    Family("Lubricants", "FAR", "LUB-O", "oilcan", "Hydraulic oil 20 L",
           ("ISO 32", "ISO 46", "ISO 68"), (412, 446), 1, 0.7, "Anti-wear."),
    Family("Lubricants", "FAR", "LUB-C", "bottle", "Gear oil 5 L",
           ("ISO 150", "ISO 220", "ISO 320"), (138, 156), 2, 0.6, "For closed gearboxes."),
    Family("Tape and sealing", "GAN", "TAP-I", "tape", "Insulating tape 19 mm x 20 m",
           ("black", "red", "blue", "green-yellow"), (6, 7), 10, 5.0, "Flame retardant PVC."),
    Family("Tape and sealing", "GAN", "TAP-D", "ducttape", "Cloth tape 50 mm x 50 m",
           ("silver", "black", "olive"), (33, 36), 6, 3.0, "Tears by hand."),
    Family("Tape and sealing", "GAN", "TAP-P", "ptfe", "PTFE thread seal tape",
           ("12 mm x 12 m", "19 mm x 15 m", "25 mm x 15 m"), (4, 12), 20, 4.4, "For water and gas fittings."),
    Family("Tape and sealing", "GAN", "TAP-W", "warning", "Hazard floor tape 50 mm x 33 m",
           ("yellow-black", "red-white", "yellow"), (54, 61), 2, 0.8, "Wear-resistant."),
    Family("Tape and sealing", "GAN", "SEA-S", "cartridge", "Silicone sealant 300 ml",
           ("clear", "white", "grey"), (28, 31), 12, 2.6, "Neutral cure."),
    Family("Tape and sealing", "GAN", "SEA-T", "threadlock", "Threadlocker 50 ml",
           ("low strength", "medium strength", "high strength"), (84, 97), 1, 0.7, "For metal."),
)  # fmt: skip


def items() -> Iterator[Item]:
    """Every product. Middle sizes sell more than the smallest and the largest."""
    for family in FAMILIES:
        last = max(len(family.variants) - 1, 1)
        low, high = family.cost
        for index, variant in enumerate(family.variants):
            position = index / last
            demand = family.daily * (1.35 - 1.3 * abs(position - 0.45))
            yield Item(
                sku=f"{family.prefix}{index + 1:02d}",
                name=f"{family.name}, {variant}"
                if "," not in family.name
                else f"{family.name.split(',')[0]} {variant},{family.name.split(',')[1]}",
                family=family,
                cost=round(low + (high - low) * position, 1),
                daily=round(demand, 2),
            )
