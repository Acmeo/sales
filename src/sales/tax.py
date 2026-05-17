"""Tax module for the Sales totality.

Computes the tax owed on a given taxable amount in a given jurisdiction.
In this iteration the jurisdiction-to-rate lookup is a small static table
embedded in the module; in a future iteration this could be replaced by
an external source (database row, configuration service, third-party tax
provider) without changing the function's signature. This module does
not persist anything and does not consume domain aggregates: its inputs
and outputs are plain primitives and ``frozen`` dataclasses.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


class TaxInputError(Exception):
    """Raised when tax input violates an invariant."""


@dataclass(frozen=True)
class TaxBreakdown:
    jurisdiction: str
    rate: Decimal
    taxable_amount: Decimal
    tax: Decimal
    total: Decimal


_TAX_RATES: dict[str, Decimal] = {
    "ES": Decimal("0.21"),  # Spain, standard VAT
    "FR": Decimal("0.20"),  # France
    "DE": Decimal("0.19"),  # Germany
    "PT": Decimal("0.23"),  # Portugal
    "IT": Decimal("0.22"),  # Italy
    "GB": Decimal("0.20"),  # United Kingdom
    "US-CA": Decimal("0.0725"),  # California, US (example)
    "US-NY": Decimal("0.08875"),  # New York, US (example)
}


_TWO_PLACES = Decimal("0.01")


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def compute_tax(taxable_amount: Decimal, jurisdiction: str) -> TaxBreakdown:
    """Compute the tax owed on a given taxable amount in a given jurisdiction.

    Looks up the applicable rate in the static ``_TAX_RATES`` table, applies
    it to the taxable amount, and returns a ``TaxBreakdown`` with the rate,
    the taxable amount, the computed tax, and the resulting total
    (``taxable_amount + tax``). All monetary values are rounded to two
    decimal places with ROUND_HALF_UP.
    """
    if taxable_amount < Decimal("0"):
        raise TaxInputError("taxable_amount must be non-negative")
    if not (isinstance(jurisdiction, str) and jurisdiction.strip()):
        raise TaxInputError("jurisdiction must be non-empty")
    if jurisdiction not in _TAX_RATES:
        raise TaxInputError(f"unknown jurisdiction: {jurisdiction}")

    rate = _TAX_RATES[jurisdiction]
    quantized_taxable = _quantize(taxable_amount)
    tax = _quantize(quantized_taxable * rate)
    total = _quantize(quantized_taxable + tax)

    return TaxBreakdown(
        jurisdiction=jurisdiction,
        rate=rate,
        taxable_amount=quantized_taxable,
        tax=tax,
        total=total,
    )
