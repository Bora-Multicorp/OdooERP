# -*- coding: utf-8 -*-
from odoo import fields, models


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    ks_source_attachment_id = fields.Many2one(
        'ir.attachment',
        string='Source Payment Approval Attachment',
        index=True,
        copy=False,
        ondelete='cascade',
    )
