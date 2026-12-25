# -*- coding: utf-8 -*-

from odoo.tools import float_round

GST_DIVISOR = 1.18


def compute_premium_percentage(premium, sum_insured):
    """Return rounded (3 decimals) premium % excluding 18% GST: (premium / sum_insured) * (100 / 1.18)."""
    if not sum_insured or not premium:
        return 0.0
    return float_round((premium / sum_insured) * (100.0 / GST_DIVISOR), precision_digits=3)


def amount_to_words(amount, currency=None):
    """Convert monetary amount to title-cased English words (Indian format for INR)."""
    if not amount:
        return ''
    try:
        from num2words import num2words

        currency_name = (currency.currency_unit_label or currency.name or '') if currency else ''
        subunit_name = (currency.currency_subunit_label or '') if currency else ''
        lang = 'en_IN' if (currency and currency.name == 'INR') else 'en'

        whole = int(amount)
        frac = round((amount - whole) * 100)
        if frac >= 100:
            whole += 1
            frac = 0

        parts = []
        if whole or not frac:
            whole_text = num2words(whole, lang=lang).title()
            if currency_name:
                whole_text = f'{whole_text} {currency_name}'
            parts.append(whole_text)
        if frac:
            frac_text = num2words(frac, lang=lang).title()
            if subunit_name:
                frac_text = f'{frac_text} {subunit_name}'
            parts.append(frac_text)

        return f"{' And '.join(parts)} Only"
    except Exception:
        return ''
