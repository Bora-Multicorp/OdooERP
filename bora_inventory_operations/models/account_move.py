# -*- coding: utf-8 -*-
from odoo import api, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    _BORA_ATTACHMENT_SYNC_FIELDS = frozenset({
        'line_ids',
        'invoice_line_ids',
        'invoice_origin',
        'move_type',
        'state',
    })

    def _bora_is_vendor_bill_for_attachment_sync(self):
        self.ensure_one()
        return (
            self.move_type == 'in_invoice'
            and self.state != 'cancel'
            and not getattr(self, 'debit_origin_id', False)
        )

    def _bora_get_linked_purchase_orders_for_attachments(self):
        self.ensure_one()
        purchase_lines = self.line_ids.mapped('purchase_line_id').filtered(lambda l: l)
        pos = purchase_lines.mapped('order_id').filtered(lambda o: o)
        if self.invoice_origin:
            origins = [o.strip() for o in self.invoice_origin.split(',') if o.strip()]
            if origins:
                pos |= self.env['purchase.order'].sudo().search([('name', 'in', origins)])
        return pos

    def _bora_get_linked_receipts_for_attachments(self):
        self.ensure_one()
        Picking = self.env['stock.picking'].sudo()
        pos = self._bora_get_linked_purchase_orders_for_attachments()
        if not pos:
            return Picking

        pickings = Picking.search([
            ('picking_type_code', '=', 'incoming'),
            ('state', '!=', 'cancel'),
            ('move_ids.purchase_line_id.order_id', 'in', pos.ids),
        ])

        po_names = {p.name for p in pos if p.name}
        if po_names:
            name_list = list(po_names)
            domain = [('picking_type_code', '=', 'incoming'), ('state', '!=', 'cancel')]
            if len(name_list) == 1:
                domain.append(('origin', 'ilike', name_list[0]))
            else:
                domain.extend(['|'] * (len(name_list) - 1))
                for name in name_list:
                    domain.append(('origin', 'ilike', name))
            origin_pickings = Picking.search(domain).filtered(
                lambda p: bool({o.strip() for o in (p.origin or '').split(',') if o.strip()} & po_names)
            )
            pickings |= origin_pickings

        return pickings

    def _bora_sync_receipt_e_invoice_attachments(self):
        """Sync E-Invoice attachments from linked incoming receipts onto vendor bills."""
        if self.env.context.get('skip_attachment_sync'):
            return
        Attachment = self.env['ir.attachment'].sudo()
        for bill in self.sudo():
            if not bill.exists() or not bill._bora_is_vendor_bill_for_attachment_sync():
                continue

            pickings = bill._bora_get_linked_receipts_for_attachments()
            desired_map = {}
            for picking in pickings:
                for att in picking.e_invoice:
                    if att.exists() and att.id not in desired_map:
                        desired_map[att.id] = att

            existing_synced = Attachment.search([
                ('res_model', '=', 'account.move'),
                ('res_id', '=', bill.id),
                ('bora_source_attachment_id', '!=', False),
            ])

            existing_by_src = {}
            to_unlink = Attachment
            for att in existing_synced:
                src_id = att.bora_source_attachment_id.id
                if src_id in desired_map and src_id not in existing_by_src:
                    existing_by_src[src_id] = att
                else:
                    to_unlink |= att

            if to_unlink:
                to_unlink.unlink()

            created_atts = Attachment
            for src_id, src_att in desired_map.items():
                if src_id not in existing_by_src:
                    copied = src_att.copy({
                        'name': src_att.name,
                        'res_model': 'account.move',
                        'res_id': bill.id,
                        'res_field': False,
                        'access_token': False,
                        'company_id': bill.company_id.id,
                        'bora_source_attachment_id': src_att.id,
                    })
                    created_atts |= copied

            if created_atts and not bill.message_main_attachment_id:
                created_atts[0].register_as_main_attachment(force=False)

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        if not self.env.context.get('skip_attachment_sync'):
            bills = moves.filtered(lambda m: m._bora_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._bora_sync_receipt_e_invoice_attachments()
        return moves

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_attachment_sync') and (self._BORA_ATTACHMENT_SYNC_FIELDS & set(vals)):
            bills = self.filtered(lambda m: m._bora_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._bora_sync_receipt_e_invoice_attachments()
        return res


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get('skip_attachment_sync'):
            bills = lines.filtered(lambda l: l.purchase_line_id).mapped('move_id').filtered(
                lambda m: m._bora_is_vendor_bill_for_attachment_sync()
            )
            if bills:
                bills._bora_sync_receipt_e_invoice_attachments()
        return lines

    def write(self, vals):
        old_bills = self.env['account.move']
        if 'purchase_line_id' in vals and not self.env.context.get('skip_attachment_sync'):
            old_bills = self.mapped('move_id')
        res = super().write(vals)
        if 'purchase_line_id' in vals and not self.env.context.get('skip_attachment_sync'):
            bills = (old_bills | self.mapped('move_id')).filtered(
                lambda m: m._bora_is_vendor_bill_for_attachment_sync()
            )
            if bills:
                bills._bora_sync_receipt_e_invoice_attachments()
        return res

    def unlink(self):
        bills = self.env['account.move']
        if not self.env.context.get('skip_attachment_sync'):
            bills = self.filtered(lambda l: l.purchase_line_id).mapped('move_id')
        res = super().unlink()
        if bills and not self.env.context.get('skip_attachment_sync'):
            bills = bills.exists().filtered(lambda m: m._bora_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._bora_sync_receipt_e_invoice_attachments()
        return res
