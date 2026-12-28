"""Insert one demo cohort. No agent inputs or expectations live in these rows."""

from datetime import date, time

from sqlalchemy.orm import Session

from app.db.models import Approval, Customer, Slot, Technician, Visit, Waiting
from app.repositories.relational import assign, once

BOOKINGS = [
    ("Anaya Rao", "AC", "Lotus Gate"),
    ("Ravi Sethi", "Refrigerator", "Blue Temple"),
    ("Meera Das", "Washing machine", "Cedar Park"),
    ("Arjun Lal", "Microwave", "Mango Market"),
    ("Zoya Khan", "Refrigerator", "Spring School"),
    ("Kabir Shah", "AC", "River Library"),
    ("Tara Sen", "Washing machine", "Amber Mall"),
    ("Nikhil Pal", "Refrigerator", "Rose Arcade"),
    ("Leena Bose", "AC", "Clock Square"),
    ("Aman Roy", "Microwave", "Hill Bakery"),
]
QUEUE = [
    ("Naina Jha", "AC", "No cooling", [9, 14]),
    ("Dev Nair", "Microwave", "Display flickers", [11, 16]),
    ("Isha Patel", "Refrigerator", "Leaking water", [9, 11]),
    ("Om Gill", "Washing machine", "Drum rattles", [14, 16]),
]
SLOTS = (9, 11, 14, 16)


def seed(s: Session, day: date):
    return once(s, "demo-cohort-v1", "seed", {"date": day.isoformat()}, lambda: _insert(s, day))


def _insert(s: Session, day: date):
    for hour in SLOTS:
        s.add(
            Slot(
                id=hour,
                starts=time(hour),
                ends=time(hour + 2),
                label=f"{hour:02}:00-{hour + 2}:00",
            )
        )
    for n, name in enumerate(["Samir Dey", "Priya Jain", "Neel Kapoor"], 1):
        s.add(Technician(id=f"T{n:03}", name=name))
    for prefix, people in [("C", BOOKINGS), ("W", QUEUE)]:
        for n, person in enumerate(people, 1):
            ref = f"{prefix}{n:03}"
            s.add(
                Customer(
                    id=ref,
                    name=person[0],
                    contact=f"mock:{ref}",
                    address=f"Flat {n}, Block {prefix}, Maple Enclave",
                    language="hi" if ref == "C002" else "en",
                )
            )
    s.flush()
    for i, (_, appliance, landmark) in enumerate(BOOKINGS):
        ref = f"V{i + 1:03}"
        s.add(
            Visit(
                id=ref,
                customer_id=f"C{i + 1:03}",
                appliance=appliance,
                landmark=landmark,
                visit_date=day,
            )
        )
        s.flush()
        assign(s, ref, f"T{i % 3 + 1:03}", SLOTS[i // 3], "seed")
    for n, (_, appliance, problem, hours) in enumerate(QUEUE, 1):
        ref = f"W{n:03}"
        s.add(
            Waiting(
                customer_id=ref,
                eligible_date=day,
                appliance=appliance,
                problem=problem,
                position=n,
            )
        )
        s.flush()
        s.add_all(Approval(customer_id=ref, slot_id=hour) for hour in hours)
    return {"seeded_for": day.isoformat()}
