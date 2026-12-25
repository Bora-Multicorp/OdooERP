# -*- coding: utf-8 -*-

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Recompute stored premium percentage and premium words after formula/field update."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    policies = env['insurance.policy'].search([])
    if policies:
        policies._compute_premium_pct()
        policies._compute_premium_words()

    topups = env['insurance.topup'].search([])
    if topups:
        from odoo.addons.ks_insurance_management.models.insurance_utils import (
            compute_premium_percentage,
        )
        for rec in topups:
            rec.new_premium_percentage = compute_premium_percentage(
                rec.premium, rec.new_sum_insured
            )
    env.flush_all()
