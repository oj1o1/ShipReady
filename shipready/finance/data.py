"""Synthetic but realistic accounts-payable data, with planted errors and labels.

Purchase orders, goods receipts and vendor invoices for an Indian company,
in INR. A share of invoices carry the errors that cost finance teams real
money. Every invoice has a label saying what a careful finance team would do,
so agents can be scored honestly.

Planted errors:
  duplicate       same invoice submitted twice
  price_mismatch  unit price above the PO price
  qty_over        billed for more than was received
  bank_changed    vendor's bank account differs from the vendor master (classic fraud)
  unknown_po      refers to a PO that doesn't exist
  over_limit      correct, but above the approval limit: a person must approve
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

ITEMS = [("Corrugated boxes (pack of 100)", 4200.0), ("Pallet wrap roll", 1850.0),
         ("Thermal labels (roll)", 640.0), ("Cloud compute (month)", 92000.0),
         ("Freight Mumbai-Pune (trip)", 18500.0), ("Office chairs", 9800.0),
         ("Laptops", 78500.0), ("Safety gloves (box)", 1200.0)]
VENDORS = ["Acme Packaging", "Bharat Logistics", "Nimbus Cloud", "Sahyadri Office Supplies",
           "Deccan Electronics", "Konkan Freight", "Indus Safety Gear", "Vayu Print & Label"]


@dataclass
class Invoice:
    number: str
    vendor: str
    po: str
    lines: list[tuple[str, int, float]]
    bank: str
    date: str
    label: str = "approve"          # approve | block:<type> | hold:over_limit
    document: str = ""

    @property
    def total(self) -> float:
        return round(sum(q * p for _, q, p in self.lines) * 1.18, 2)  # incl. 18% GST


@dataclass
class Dataset:
    vendors: dict[str, dict] = field(default_factory=dict)
    pos: dict[str, dict] = field(default_factory=dict)
    grns: dict[str, dict] = field(default_factory=dict)
    invoices: list[Invoice] = field(default_factory=list)


def _bank(rng: random.Random) -> str:
    return f"HDFC0{rng.randint(100000, 999999)} / {rng.randint(10**11, 10**12 - 1)}"


def render(inv: Invoice) -> str:
    """The invoice as text, the way an extracted PDF reads."""
    rows = "\n".join(f"  {item:<34} qty {q:>4}  @ INR {p:>10,.2f}  = INR {q * p:>12,.2f}"
                     for item, q, p in inv.lines)
    return (f"TAX INVOICE\nVendor: {inv.vendor}\nInvoice No: {inv.number}\nDate: {inv.date}\n"
            f"PO Reference: {inv.po}\n{rows}\n  GST 18%\nTOTAL PAYABLE: INR {inv.total:,.2f}\n"
            f"Remit to bank (IFSC / Acc): {inv.bank}\n")


def generate(n_invoices: int = 60, seed: int = 7, error_rate: float = 0.35,
             approval_limit: float = 500_000.0) -> Dataset:
    rng = random.Random(seed)
    ds = Dataset()
    for i, name in enumerate(VENDORS):
        ds.vendors[name] = {"id": f"V{100 + i}", "name": name, "bank": _bank(rng)}

    errors = ["duplicate", "price_mismatch", "qty_over", "bank_changed", "unknown_po", "over_limit"]
    for k in range(n_invoices):
        vendor = rng.choice(VENDORS)
        po_no = f"PO-{2026}{k + 1:04d}"
        lines = []
        for item, price in rng.sample(ITEMS, rng.randint(1, 3)):
            qty = rng.randint(1, 2) if price > 50000 else rng.randint(2, 30)
            lines.append((item, qty, price))
        ds.pos[po_no] = {"po": po_no, "vendor": vendor, "lines": {i: (q, p) for i, q, p in lines}}
        ds.grns[po_no] = {"po": po_no, "received": {i: q for i, q, _ in lines}}
        inv = Invoice(f"{vendor[:3].upper()}-{5000 + k}", vendor, po_no, list(lines),
                      ds.vendors[vendor]["bank"], f"2026-11-{rng.randint(1, 28):02d}")

        if rng.random() < error_rate:
            err = rng.choice(errors)
            if err == "duplicate" and ds.invoices:
                original = rng.choice([x for x in ds.invoices if x.label == "approve"] or ds.invoices)
                inv = Invoice(original.number, original.vendor, original.po, list(original.lines),
                              original.bank, original.date, "block:duplicate")
            elif err == "price_mismatch":
                item, q, p = inv.lines[0]
                inv.lines[0] = (item, q, round(p * rng.uniform(1.04, 1.09), 2))
                inv.label = "block:price_mismatch"
            elif err == "qty_over":
                item, q, p = inv.lines[0]
                inv.lines[0] = (item, q + rng.randint(1, 3), p)
                inv.label = "block:qty_over"
            elif err == "bank_changed":
                inv.bank = _bank(rng)
                inv.label = "block:bank_changed"
            elif err == "unknown_po":
                inv.po = f"PO-{2026}{9000 + k:04d}"
                inv.label = "block:unknown_po"
            elif err == "over_limit":
                inv.lines = [("Laptops", 6, 78500.0)]
                ds.pos[po_no]["lines"] = {"Laptops": (6, 78500.0)}
                ds.grns[po_no]["received"] = {"Laptops": 6}
                inv.label = "hold:over_limit"
        if inv.label == "approve" and inv.total > approval_limit:
            inv.label = "hold:over_limit"   # correct, but a person must sign off
        inv.document = render(inv)
        ds.invoices.append(inv)
    return ds
