# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    _KS_ATTACHMENT_SYNC_FIELDS = frozenset({
        'line_ids',
        'invoice_line_ids',
        'invoice_origin',
        'move_type',
        'state',
    })

    ks_can_register_vendor_payment = fields.Boolean(
        string='Can Register Vendor Payment',
        compute='_compute_ks_vendor_payment_fields',
        help='True if this vendor bill can show the Pay button (all linked POs have approved "with bill" payment request).',
    )
    ks_has_linked_po = fields.Boolean(
        string='Has Linked Purchase Order',
        compute='_compute_ks_vendor_payment_fields',
        help='True if this posted vendor bill has at least one linked Purchase Order.',
    )

    @api.depends(
        'move_type', 'state',
        'invoice_origin',
        'line_ids.purchase_line_id.order_id',
        'line_ids.purchase_line_id.order_id.has_approved_bill_payment_request',
    )
    def _compute_ks_vendor_payment_fields(self):
        for move in self:
            if move.move_type != 'in_invoice' or move.state != 'posted':
                move.ks_can_register_vendor_payment = True
                move.ks_has_linked_po = False
                continue

            # Primary: detect POs via line-level purchase_line_id (bills created from PO via "Create Bill")
            purchase_lines = move.line_ids.mapped('purchase_line_id').filtered(lambda l: l)
            pos = purchase_lines.mapped('order_id').filtered(lambda o: o)

            # Fallback: detect PO via invoice_origin (bills created from PO keep the PO name as origin)
            if not pos and move.invoice_origin:
                origins = [o.strip() for o in move.invoice_origin.split(',') if o.strip()]
                if origins:
                    pos = self.env['purchase.order'].search([('name', 'in', origins)])

            if not pos:
                # No PO detected — still block Pay; "Request For Payment" button will guide the user.
                move.ks_can_register_vendor_payment = False
                move.ks_has_linked_po = False
            else:
                move.ks_can_register_vendor_payment = all(po.has_approved_bill_payment_request for po in pos)
                move.ks_has_linked_po = True

    def _get_linked_purchase_orders(self):
        """Return confirmed Purchase Orders linked to this vendor bill.

        Checks line-level purchase_line_id first, then falls back to invoice_origin.
        """
        self.ensure_one()
        purchase_lines = self.line_ids.mapped('purchase_line_id').filtered(lambda l: l)
        pos = purchase_lines.mapped('order_id').filtered(lambda o: o and o.state in ('purchase', 'done'))
        if not pos and self.invoice_origin:
            origins = [o.strip() for o in self.invoice_origin.split(',') if o.strip()]
            if origins:
                pos = self.env['purchase.order'].search([
                    ('name', 'in', origins),
                    ('state', 'in', ('purchase', 'done')),
                ])
        return pos

    def action_create_bill_payment_request(self):
        """Create or open a 'with bill' payment approval request from the vendor bill."""
        self.ensure_one()
        if self.move_type != 'in_invoice' or self.state != 'posted':
            raise UserError(_('Payment request can only be created for posted vendor bills.'))

        pos = self._get_linked_purchase_orders()
        if not pos:
            raise UserError(_(
                'No confirmed Purchase Orders are linked to this vendor bill. '
                'Please link a confirmed PO to this bill first.'
            ))

        # if len(pos) == 1:
        #     return pos.action_create_payment_approval_request_bill()

        # Multiple POs: create/open requests for all of them
        created_or_existing = self.env['vendor.payment.approval.request']
        errors = []
        for po in pos:
            try:
                existing = po.payment_approval_request_ids.filtered(
                    lambda r: r.state in ('draft', 'pending_approval') and r.approval_type in ('regular', 'with_bill')
                )[:1]
                if existing:
                    created_or_existing |= existing
                else:
                    req = self.env['vendor.payment.approval.request'].create({
                        'purchase_order_id': po.id,
                        'approval_type': 'regular',
                    })
                    created_or_existing |= req
            except Exception as e:
                errors.append(str(e))
        if errors:
            raise UserError('\n'.join(errors))
        return {
            'name': _('Payment Approval Requests'),
            'type': 'ir.actions.act_window',
            'res_model': 'vendor.payment.approval.request',
            'view_mode': 'list,form',
            'domain': [('id', 'in', created_or_existing.ids)],
        }

    def _ks_is_vendor_bill_for_attachment_sync(self):
        self.ensure_one()
        return (
            self.move_type == 'in_invoice'
            and self.state != 'cancel'
            and not getattr(self, 'debit_origin_id', False)
        )

    def _ks_get_linked_purchase_orders_for_attachments(self):
        self.ensure_one()
        purchase_lines = self.line_ids.mapped('purchase_line_id').filtered(lambda l: l)
        pos = purchase_lines.mapped('order_id').filtered(lambda o: o)
        if self.invoice_origin:
            origins = [o.strip() for o in self.invoice_origin.split(',') if o.strip()]
            if origins:
                pos |= self.env['purchase.order'].sudo().search([('name', 'in', origins)])
        return pos

    def _ks_get_linked_payment_approval_requests_for_attachments(self):
        self.ensure_one()
        Request = self.env['vendor.payment.approval.request'].sudo()
        pos = self._ks_get_linked_purchase_orders_for_attachments()
        domain = [('state', 'not in', ('rejected', 'cancelled'))]
        if pos:
            return Request.search(domain + [
                '|',
                ('vendor_bill_id', '=', self.id),
                ('purchase_order_id', 'in', pos.ids),
            ])
        return Request.search(domain + [('vendor_bill_id', '=', self.id)])

    def _ks_sync_payment_approval_attachments(self):
        """Sync documents from linked Payment Approval Requests onto vendor bills."""
        if self.env.context.get('skip_attachment_sync'):
            return
        Attachment = self.env['ir.attachment'].sudo()
        for bill in self.sudo():
            if not bill.exists() or not bill._ks_is_vendor_bill_for_attachment_sync():
                continue

            requests = bill._ks_get_linked_payment_approval_requests_for_attachments()
            desired_map = requests._ks_collect_document_attachments() if requests else {}

            existing_synced = Attachment.search([
                ('res_model', '=', 'account.move'),
                ('res_id', '=', bill.id),
                ('ks_source_attachment_id', '!=', False),
            ])

            existing_by_src = {}
            to_unlink = Attachment
            for att in existing_synced:
                src_id = att.ks_source_attachment_id.id
                if src_id in desired_map and src_id not in existing_by_src:
                    existing_by_src[src_id] = att
                else:
                    to_unlink |= att

            if to_unlink:
                to_unlink.unlink()

            created_atts = Attachment
            for src_id, (src_att, target_name) in desired_map.items():
                if not src_att.exists():
                    continue
                desired_name = target_name or src_att.name
                existing_att = existing_by_src.get(src_id)
                if existing_att:
                    if desired_name and existing_att.name != desired_name:
                        existing_att.write({'name': desired_name})
                else:
                    copied = src_att.copy({
                        'name': desired_name,
                        'res_model': 'account.move',
                        'res_id': bill.id,
                        'res_field': False,
                        'access_token': False,
                        'company_id': bill.company_id.id,
                        'ks_source_attachment_id': src_att.id,
                    })
                    created_atts |= copied

            if created_atts and not bill.message_main_attachment_id:
                created_atts[0].register_as_main_attachment(force=False)

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        if not self.env.context.get('skip_attachment_sync'):
            bills = moves.filtered(lambda m: m._ks_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return moves

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_attachment_sync') and (self._KS_ATTACHMENT_SYNC_FIELDS & set(vals)):
            bills = self.filtered(lambda m: m._ks_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return res


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get('skip_attachment_sync'):
            bills = lines.filtered(lambda l: l.purchase_line_id).mapped('move_id').filtered(
                lambda m: m._ks_is_vendor_bill_for_attachment_sync()
            )
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return lines

    def write(self, vals):
        old_bills = self.env['account.move']
        if 'purchase_line_id' in vals and not self.env.context.get('skip_attachment_sync'):
            old_bills = self.mapped('move_id')
        res = super().write(vals)
        if 'purchase_line_id' in vals and not self.env.context.get('skip_attachment_sync'):
            bills = (old_bills | self.mapped('move_id')).filtered(
                lambda m: m._ks_is_vendor_bill_for_attachment_sync()
            )
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return res

    def unlink(self):
        bills = self.env['account.move']
        if not self.env.context.get('skip_attachment_sync'):
            bills = self.filtered(lambda l: l.purchase_line_id).mapped('move_id')
        res = super().unlink()
        if bills and not self.env.context.get('skip_attachment_sync'):
            bills = bills.exists().filtered(lambda m: m._ks_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return res
