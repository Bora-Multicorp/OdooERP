# -*- coding: utf-8 -*-

from odoo import fields, models


class InsuranceGrnThresholdWizard(models.TransientModel):
    _name = 'insurance.grn.threshold.wizard'
    _description = 'Insurance GRN Threshold Warning Wizard'

    picking_ids = fields.Many2many(
        'stock.picking',
        string='GRN Receipts',
        readonly=True,
    )
    warning_message = fields.Html(
        string='Warning Details',
        readonly=True,
    )

    def action_confirm(self):
        """Proceed with GRN validation after the user acknowledges the threshold warning."""
        self.ensure_one()
        picking_ids = self.env.context.get('button_validate_picking_ids') or self.picking_ids.ids
        pickings = self.env['stock.picking'].browse(picking_ids)
        return pickings.with_context(skip_insurance_grn_warning=True).button_validate()
