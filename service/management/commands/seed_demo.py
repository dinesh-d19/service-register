"""Load realistic demo data: models, spares, users per role and 15 jobs across
the workflow. Every job is pushed through the real services, so history is consistent.

    python manage.py seed_demo                # refuses if jobs already exist
    python manage.py seed_demo --password X   # password for all demo users (default demo1234)
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts import roles
from accounts.models import User
from masters.models import Courier, Product, SenderType, Spare, SpareCategory
from service import services, workflow
from service.constants import HoldReason, Outcome, PaymentMode, Priority, Warranty
from service.models import JobUnit

PRODUCTS = [
    ("Aero 1200 BLDC", "BLDC", "1200 mm", "Matte Black, Pearl White, Champagne Gold"),
    ("Aero 1400 BLDC", "BLDC", "1400 mm", "Matte Black, Pearl White"),
    ("Zephyr 1200", "Premium", "1200 mm", "Satin Nickel, Bronze"),
    ("Zephyr Deco 1320", "Decorative", "1320 mm", "Walnut, Teak, Ivory"),
    ("Breeze Pro 900", "Premium", "900 mm", "White, Silver"),
    ("Orbit Smart 1200", "Smart BLDC", "1200 mm", "Graphite, Pearl White"),
    ("Lumina 1200 Light", "Decorative", "1200 mm", "Rose Gold, Matte Black"),
    ("Stealth BLDC 1200", "BLDC", "1200 mm", "Matte Black, Espresso"),
    ("Heritage Wood 1320", "Designer", "1320 mm", "Dark Walnut, Natural Oak"),
    ("Nova High-Speed 600", "Compact", "600 mm", "White, Ocean Blue"),
]

SPARES = [
    ("CAP-25", "Capacitor 2.5 µF", SpareCategory.CAPACITOR, 45, "all"),
    ("CAP-35", "Capacitor 3.5 µF", SpareCategory.CAPACITOR, 55, "all"),
    ("PCB-BL12", "BLDC controller board 1200", SpareCategory.PCB, 1450, "BLDC"),
    ("PCB-BL14", "BLDC controller board 1400", SpareCategory.PCB, 1650, "BLDC"),
    ("PCB-SM", "Smart Wi-Fi controller", SpareCategory.PCB, 2100, "Smart BLDC"),
    ("RMT-IR", "IR remote (6-speed)", SpareCategory.REMOTE, 380, "BLDC"),
    ("RMT-SM", "Smart remote with light key", SpareCategory.REMOTE, 520, "Smart BLDC"),
    ("SNS-IR", "IR receiver sensor", SpareCategory.SENSOR, 160, "BLDC"),
    ("BRG-6201", "Ball bearing 6201", SpareCategory.BEARING, 120, "all"),
    ("BRG-6202", "Ball bearing 6202", SpareCategory.BEARING, 140, "all"),
    ("MTR-BL12", "BLDC motor assembly 1200", SpareCategory.MOTOR, 3200, "BLDC"),
    ("MTR-IND12", "Induction motor 1200", SpareCategory.MOTOR, 2400, "Premium"),
    ("WND-12", "Stator winding 1200", SpareCategory.MOTOR, 900, "all"),
    ("BLD-AERO", "Blade set – Aero", SpareCategory.BLADE, 1100, "Aero"),
    ("BLD-ZEP", "Blade set – Zephyr", SpareCategory.BLADE, 980, "Zephyr"),
    ("BLD-WOOD", "Wooden blade set – Heritage", SpareCategory.BLADE, 2600, "Heritage"),
    ("CNP-STD", "Canopy set standard", SpareCategory.BODY, 260, "all"),
    ("DRD-12", "Downrod 12 inch", SpareCategory.BODY, 180, "all"),
    ("DRD-24", "Downrod 24 inch", SpareCategory.BODY, 240, "all"),
    ("LED-DRV", "LED driver 18W", SpareCategory.LIGHT, 450, "Lumina"),
    ("LED-PNL", "LED light panel 18W", SpareCategory.LIGHT, 650, "Lumina"),
    ("HW-KIT", "Hardware kit (bolts, pins, clips)", SpareCategory.HARDWARE, 60, "all"),
    ("SHK-PIN", "Shackle and safety pin", SpareCategory.HARDWARE, 35, "all"),
    ("TRM-BLK", "Terminal block 3-way", SpareCategory.HARDWARE, 25, "all"),
    ("RBR-SET", "Anti-vibration rubber set", SpareCategory.HARDWARE, 40, "all"),
]

SENDERS = [
    (SenderType.DEALER, "Sharma Electricals", "9000000001", "Jaipur"),
    (SenderType.CUSTOMER, "Ananya Kulkarni", "9000000003", "Pune"),
    (SenderType.BRANCH, "Acme Lucknow Branch", "9000000004", "Lucknow"),
    (SenderType.DEALER, "Patel Home Appliances", "9000000005", "Surat"),
    (SenderType.SITE, "Prestige Lakeside Project", "9000000006", "Bengaluru"),
    (SenderType.CUSTOMER, "Rohit Verma", "9000000007", "Indore"),
]

USERS = [
    ("admin", "Asha", "Admin", [roles.ADMIN]),
    ("priya", "Priya", "Nair", [roles.COORDINATOR]),
    ("ravi", "Ravi", "Kumar", [roles.TECHNICIAN]),
    ("mohan", "Mohan", "Das", [roles.STORE]),
    ("lokesh", "Lokesh", "Rao", [roles.LOGISTICS]),
    ("vikram", "Vikram", "Mehta", [roles.MANAGER]),
]


class Command(BaseCommand):
    help = "Load Acme-style demo data (masters, users, 15 jobs across the workflow)."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="demo1234")

    def handle(self, *args, **options):
        if JobUnit.objects.exists():
            raise CommandError("Jobs already exist — demo data is only for an empty database.")
        with transaction.atomic():
            self.users = self.make_users(options["password"])
            self.make_masters()
            self.make_jobs()
        self.stdout.write(self.style.SUCCESS("Demo data loaded."))
        self.stdout.write("Users: " + ", ".join(u for u, *_ in USERS))

    def make_users(self, password):
        made = {}
        for username, first, last, role_names in USERS:
            user = User.objects.create_user(
                username=username, password=password, first_name=first, last_name=last
            )
            if roles.ADMIN in role_names:
                user.is_staff = user.is_superuser = True
                user.save()
            for name in role_names:
                user.groups.add(Group.objects.get(name=name))
            made[username] = user
        return made

    def make_masters(self):
        admin = self.users["admin"]
        self.products = {}
        for name, category, sweep, _finishes in PRODUCTS:
            p = Product(name=name, category=category, sweep_size=sweep)
            p.stamp(admin)
            p.save()
            self.products[name] = p
        for name in ["DTDC", "Blue Dart", "Delhivery", "VRL Logistics", "Hand delivery"]:
            c = Courier(name=name)
            c.stamp(admin)
            c.save()
        self.spares = {}
        for code, name, category, rate, fits in SPARES:  # code: only a key in this script
            s = Spare(
                spare_name=name,
                category=category,
                standard_rate=Decimal(rate),
                rack_location=f"R{len(self.spares) // 5 + 1}-{len(self.spares) % 5 + 1}",
            )
            s.stamp(admin)
            s.save()
            for p in self.products.values():
                if fits == "all" or fits in (p.category, p.name.split()[0]):
                    s.compatible_models.add(p)
            self.spares[code] = s

    def inward(self, sender_idx, days_ago, fans):
        sender_type, name, mobile, city = SENDERS[sender_idx]
        data = {
            "received_date": timezone.localdate() - datetime.timedelta(days=days_ago),
            "sender_type": sender_type,
            "sender_name": name,
            "sender_mobile": mobile,
            "sender_city": city,
            "courier": Courier.objects.get(name="DTDC"),
            "docket_lr_no": f"D{700000 + days_ago * 37}",
            "no_of_boxes": 1,
        }
        rows = []
        for product, issue, warranty in fans:
            p = self.products[product]
            rows.append(
                {
                    "product": p,
                    "warranty_status": warranty,
                    "reported_issue": issue,
                    "accessories_received": "Blades, canopy, downrod",
                    "physical_condition": "Good",
                    "priority": Priority.URGENT if days_ago > 12 else Priority.NORMAL,
                }
            )
        return list(services.create_inward(self.users["priya"], data, rows).jobs.order_by("id"))

    def make_jobs(self):
        # The workshop has one technician; inward assigns every fan to him automatically.
        desk, ravi, store = self.users["priya"], self.users["ravi"], self.users["mohan"]
        logistics = self.users["lokesh"]
        IW, CH = Warranty.IN_WARRANTY, Warranty.CHARGEABLE
        sp = self.spares

        def diagnose(job, tech, outcome, fault, lines=()):
            services.record_diagnosis(
                job,
                tech,
                fault_description={
                    0: "Winding open, motor does not start",
                    1: "Controller board burnt near MOSFET",
                    2: "Bearing worn, grinding noise at high speed",
                    3: "IR sensor not responding to remote",
                    4: "LED driver failed",
                }[fault],
                outcome=outcome,
                spare_lines=[(sp[c], Decimal(q), "") for c, q in lines],
            )

        def estimate_and_pay(job, amount, pay=True):
            services.create_estimate(
                job,
                desk,
                spares_amount=Decimal(amount),
                labour_amount=Decimal(350),
                tax_amount=(Decimal(amount) + 350) * Decimal("0.18"),
            )
            services.record_estimate_response(job, desk, approved=True)
            if pay:
                services.record_payment(
                    job,
                    desk,
                    amount=job.latest_estimate.total_amount,
                    mode=PaymentMode.UPI,
                    reference_no="UPI4581230",
                )

        # Box 1 — dealer, 4 fans, 18 days ago: mostly done.
        a, b, c, d = self.inward(
            0,
            18,
            [
                ("Aero 1200 BLDC", "Not starting", IW),
                ("Aero 1200 BLDC", "Noise at speed 5", IW),
                ("Stealth BLDC 1200", "Remote not working", IW),
                ("Zephyr 1200", "Fan slow", CH),
            ],
        )
        diagnose(a, ravi, Outcome.NO_FAULT, 0)
        services.mark_packed(a, store)  # the store packs it, the desk sends it on
        services.send_to_dispatch(a, desk)
        services.create_dispatch(
            logistics,
            [a],
            {
                "courier": Courier.objects.get(name="DTDC"),
                "docket_lr_no": "D99812",
            },
        )
        # dispatching closes the job
        diagnose(b, ravi, Outcome.REPAIRABLE_NO_SPARES, 2)
        services.complete_repair(b, ravi, work_done="Re-balanced blades, tightened canopy")
        diagnose(c, ravi, Outcome.REPAIRABLE_SPARES, 3, [("SNS-IR", 1)])
        services.approve_receipt(c, desk)
        issue = services.issue_spares(c.active_receipt, store)
        services.acknowledge_issue(issue, ravi)
        c.refresh_from_db()
        services.complete_repair(c, ravi, work_done="Replaced IR sensor, paired remote")
        services.mark_packed(c, store)  # b waits for store packing
        services.send_to_dispatch(c, desk)
        diagnose(d, ravi, Outcome.BEYOND_REPAIR, 0)

        # Box 2 — customer, 2 fans, 12 days ago: at the store.
        e, f = self.inward(
            1,
            12,
            [
                ("Orbit Smart 1200", "Wi-Fi not connecting, fan dead", IW),
                ("Lumina 1200 Light", "Light flickering", IW),
            ],
        )
        diagnose(e, ravi, Outcome.REPAIRABLE_SPARES, 1, [("PCB-SM", 1)])
        services.approve_receipt(e, desk)
        services.report_shortage(
            e.active_receipt,
            store,
            short_line_ids=[e.active_receipt.lines.get().pk],
            remarks="PO raised with vendor",
        )
        diagnose(f, ravi, Outcome.REPAIRABLE_SPARES, 4, [("LED-DRV", 1)])
        services.approve_receipt(f, desk)
        services.issue_spares(f.active_receipt, store)  # waiting for Ravi to acknowledge

        # Box 3 — branch, 3 fans, 8 days ago: chargeable flows.
        g, h, i = self.inward(
            2,
            8,
            [
                ("Heritage Wood 1320", "Blade cracked", CH),
                ("Zephyr Deco 1320", "Motor humming, not rotating", CH),
                ("Aero 1400 BLDC", "Stops after 10 minutes", IW),
            ],
        )
        diagnose(g, ravi, Outcome.REPAIRABLE_SPARES, 2, [("BLD-WOOD", 1)])
        estimate_and_pay(g, 2600, pay=False)
        workflow.put_on_hold(g, HoldReason.PAYMENT, desk, "Branch to collect from customer")
        diagnose(h, ravi, Outcome.REPAIRABLE_SPARES, 0, [("WND-12", 1), ("BRG-6201", 2)])
        services.create_estimate(
            h,
            desk,
            spares_amount=Decimal(1140),
            labour_amount=Decimal(500),
            tax_amount=Decimal("295.20"),
        )
        diagnose(i, ravi, Outcome.REPAIRABLE_SPARES, 1, [("PCB-BL14", 1)])
        services.approve_receipt(i, desk)

        # Box 4 — dealer, 2 fans, 5 days ago.
        j, k = self.inward(
            3,
            5,
            [
                ("Breeze Pro 900", "Wobbling", IW),
                ("Aero 1200 BLDC", "Speed stuck at 1", CH),
            ],
        )
        diagnose(j, ravi, Outcome.REPAIRABLE_SPARES, 2, [("BRG-6202", 1), ("RBR-SET", 1)])
        services.approve_receipt(j, desk)
        issue = services.issue_spares(j.active_receipt, store)
        services.acknowledge_issue(issue, ravi)
        diagnose(k, ravi, Outcome.REPAIRABLE_SPARES, 1, [("PCB-BL12", 1), ("RMT-IR", 1)])

        # Box 5 — site, 2 fans today; Box 6 — customer, 2 fans yesterday.
        l_, m = self.inward(
            4,
            0,
            [
                ("Nova High-Speed 600", "Not starting", IW),
                ("Nova High-Speed 600", "Not starting", IW),
            ],
        )
        n, o = self.inward(
            5,
            1,
            [
                ("Stealth BLDC 1200", "Making clicking sound", IW),
                ("Zephyr 1200", "Capacitor burnt smell", CH),
            ],
        )
        services.start_diagnosis(o, ravi)
