# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.tools import float_round


class L10nInWithholdWizard(models.TransientModel):
    _inherit = 'l10n_in.withhold.wizard'

    @api.model
    def default_get(self, fields_list):
        result = super().default_get(fields_list)
        active_model = self._context.get('active_model')
        active_ids = self._context.get('active_ids', [])
        if active_model in ('account.move', 'account.payment') and active_ids:
            active_record = self.env[active_model].browse(active_ids[0])
            if active_record.company_id:
                result['company_id'] = active_record.company_id.id
        return result

    def action_create_and_post_withhold(self):
        self.ensure_one()
        # If branch/sub-company has no withholding account set, inherit from parent company
        if not self.company_id.l10n_in_withholding_account_id:
            parent = self.company_id.parent_id
            while parent:
                if parent.l10n_in_withholding_account_id:
                    self.company_id.sudo().l10n_in_withholding_account_id = parent.l10n_in_withholding_account_id
                    break
                parent = parent.parent_id
        return super().action_create_and_post_withhold()


class L10nInWithholdWizardLine(models.TransientModel):
    _inherit = 'l10n_in.withhold.wizard.line'

    company_id = fields.Many2one(
        related='withhold_id.company_id',
        string="Company",
        store=True,
    )

    @api.model
    def _tax_compute_all_helper(self, base, tax_id):
        """Compute withholding tax amount and round it off to the nearest integer."""
        taxes_res = tax_id.compute_all(
            base,
            currency=tax_id.sudo().company_id.currency_id,
            quantity=1.0,
            product=False,
            partner=False,
            is_refund=False,
            rounding_method='round_globally',
        )
        tax_amount = abs(taxes_res['total_included'] - taxes_res['total_excluded'])
        return float_round(tax_amount, precision_digits=0, rounding_method='HALF-UP')
