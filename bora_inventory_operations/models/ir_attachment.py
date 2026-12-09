# -*- coding: utf-8 -*-
from odoo import fields, models


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    bora_source_attachment_id = fields.Many2one(
        'ir.attachment',
        string='Source Receipt Attachment',
        index=True,
        copy=False,
        ondelete='cascade',
    )
