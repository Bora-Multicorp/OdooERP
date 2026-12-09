# -*- coding: utf-8 -*-
from odoo import api, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        moves.filtered('l10n_in_is_withholding')._bora_round_withhold_tax_lines()
        return moves

    def _bora_round_withhold_tax_lines(self):
        """Align generated tax lines on draft withholding entries with rounded TDS amounts."""
        wizard_line_model = self.env['l10n_in.withhold.wizard.line']
        for move in self:
            if move.state != 'draft':
                continue
            if move.company_currency_id.is_zero(sum(move.line_ids.mapped('balance'))):
                continue
            tax_lines = move.line_ids.filtered('tax_repartition_line_id')
            base_lines = move.line_ids.filtered(lambda l: l.tax_ids and not l.tax_repartition_line_id)
            if not tax_lines or not base_lines:
                continue

            expected_by_tax = {}
            for bline in base_lines:
                base_amount = abs(bline.amount_currency or bline.balance)
                for tax in bline.tax_ids:
                    expected_by_tax[tax.id] = (
                        expected_by_tax.get(tax.id, 0.0)
                        + wizard_line_model._tax_compute_all_helper(base_amount, tax)
                    )

            for tax_id, tlines in tax_lines.grouped(lambda l: l.tax_line_id.id).items():
                if tax_id not in expected_by_tax:
                    continue
                expected_abs = expected_by_tax[tax_id]
                current_signed = sum(tlines.mapped('balance'))
                if move.company_currency_id.compare_amounts(abs(current_signed), expected_abs) == 0:
                    continue
                sign = -1.0 if current_signed < 0 else 1.0
                target_signed = sign * expected_abs
                if len(tlines) == 1:
                    tlines.write({
                        'balance': target_signed,
                        'amount_currency': target_signed,
                    })
                else:
                    biggest = max(tlines, key=lambda l: abs(l.balance))
                    new_balance = biggest.balance + (target_signed - current_signed)
                    biggest.write({
                        'balance': new_balance,
                        'amount_currency': new_balance,
                    })
