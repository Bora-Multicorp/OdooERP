# -*- coding: utf-8 -*-
from odoo import api, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.depends('tax_ids', 'price_subtotal', 'price_total', 'amount_currency')
    def _compute_withhold_tax_amount(self):
        """Compute the withholding tax amount rounded to the nearest integer."""
        withholding_lines = self.filtered('move_id.l10n_in_is_withholding')
        (self - withholding_lines).l10n_in_withhold_tax_amount = False
        wizard_line_model = self.env['l10n_in.withhold.wizard.line']
        for line in withholding_lines:
            if line.tax_ids:
                base_amount = abs(line.price_subtotal or line.amount_currency or line.balance)
                line.l10n_in_withhold_tax_amount = sum(
                    wizard_line_model._tax_compute_all_helper(base_amount, tax)
                    for tax in line.tax_ids
                )
            else:
                line.l10n_in_withhold_tax_amount = 0.0
