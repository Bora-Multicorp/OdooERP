# -*- coding: utf-8 -*-

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Recompute stored premium percentage and premium words after formula/field update."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Policy = env['insurance.policy']
    policies = Policy.search([])
    if policies:
        with env.protecting([
            Policy._fields['premium_percentage'],
            Policy._fields['premium_words'],
        ], policies):
            policies._compute_premium_pct()
            policies._compute_premium_words()

    Topup = env['insurance.topup']
    topups = Topup.search([])
    if topups:
        from odoo.addons.ks_insurance_management.models.insurance_utils import (
            compute_premium_percentage,
        )
        with env.protecting([Topup._fields['new_premium_percentage']], topups):
            for rec in topups:
                rec.new_premium_percentage = compute_premium_percentage(
                    rec.premium, rec.new_sum_insured
                )
    env.flush_all()
