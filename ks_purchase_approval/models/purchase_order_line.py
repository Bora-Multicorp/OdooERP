# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_round


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    ks_is_manual_price = fields.Boolean(
        string='Manual Unit Price',
        default=False,
        copy=False,
        help='True when the unit price was manually entered or edited by a user.',
    )
    ks_computed_price_unit = fields.Float(
        string='Last Computed Unit Price',
        digits='Product Price',
        default=0.0,
        copy=False,
        help='Tracks the last seller/standard unit price computed automatically for onchange comparison.',
    )

    def _ks_should_preserve_price_unit(self):
        """Return True when an existing/manual unit price must not be overwritten by seller history."""
        self.ensure_one()
        if not self.product_id or self.display_type or self.invoice_lines:
            return False

        if self.ks_is_manual_price:
            return True

        if self._origin and self.order_id.state in ('purchase', 'done'):
            origin = self._origin
            if (
                self.product_id == origin.product_id
                and self.product_uom == origin.product_uom
                and self.order_id.partner_id == origin.order_id.partner_id
                and self.company_id == origin.company_id
            ):
                return True

        return False

    @api.onchange('product_id')
    def onchange_product_id(self):
        for line in self:
            line.ks_is_manual_price = False
            line.ks_computed_price_unit = 0.0
        return super().onchange_product_id()

    @api.onchange('product_uom', 'order_id.partner_id')
    def _onchange_ks_reset_manual_price_on_uom_or_vendor(self):
        for line in self:
            line.ks_is_manual_price = False

    @api.onchange('price_unit')
    def _onchange_ks_mark_manual_price(self):
        for line in self:
            if not line.product_id or line.display_type:
                continue
            rounding = line.currency_id.rounding if line.currency_id else 0.01
            if float_compare(line.price_unit, line.ks_computed_price_unit, precision_rounding=rounding) != 0:
                line.ks_is_manual_price = True

    def _compute_price_unit_and_date_planned_and_name(self):
        preserved = {}
        for idx, line in enumerate(self):
            if line._ks_should_preserve_price_unit():
                preserved[idx] = (line.price_unit, line.discount)

        super()._compute_price_unit_and_date_planned_and_name()

        for idx, line in enumerate(self):
            if idx in preserved:
                saved_price, saved_discount = preserved[idx]
                line.price_unit = saved_price
                discount_amount = getattr(line, 'discount_amount', 0.0)
                if discount_amount and saved_price * line.product_qty > 0:
                    line.discount = float_round(
                        (discount_amount / (saved_price * line.product_qty)) * 100.0,
                        precision_digits=2,
                    )
                elif not discount_amount:
                    line.discount = saved_discount
            else:
                line.ks_computed_price_unit = line.price_unit
                if line._origin and (
                    line.product_id != line._origin.product_id
                    or line.product_uom != line._origin.product_uom
                    or line.order_id.partner_id != line._origin.order_id.partner_id
                    or line.company_id != line._origin.company_id
                ):
                    line.ks_is_manual_price = False

    def _ks_can_unlink_confirmed_line(self):
        self.ensure_one()
        order = self.order_id
        if not order:
            return False
        if getattr(self, 'ks_is_advance_line', False):
            return False
        if not order._requires_approval():
            return True
        if order.ks_is_pm_user:
            return True
        if order.ks_edit_approved and order.ks_edit_request_user_id == self.env.user:
            return True
        return False

    @api.ondelete(at_uninstall=False)
    def _unlink_except_purchase_or_done(self):
        """Allow deleting unreceived, unbilled lines on confirmed POs during approved edit or by PMs."""
        lines_to_check = self.env['purchase.order.line']
        for line in self:
            order = line.order_id
            if (
                order
                and order.state == 'purchase'
                and line.display_type not in ('line_note', 'line_section')
                and line._ks_can_unlink_confirmed_line()
            ):
                rounding = (line.product_uom.rounding if line.product_uom else 0.01) or 0.01
                if float_compare(line.qty_received, 0.0, precision_rounding=rounding) > 0:
                    raise UserError(_(
                        "Cannot delete order line '%s' because goods have already been received."
                    ) % (line.name or line.product_id.display_name or ''))
                if line.invoice_lines or float_compare(line.qty_invoiced, 0.0, precision_rounding=rounding) > 0:
                    raise UserError(_(
                        "Cannot delete order line '%s' because it is already linked to a vendor bill."
                    ) % (line.name or line.product_id.display_name or ''))
                continue
            lines_to_check |= line

        if lines_to_check:
            return super(PurchaseOrderLine, lines_to_check)._unlink_except_purchase_or_done()

    def _compute_tax_id(self):
        AccountFiscalPosition = self.env['account.fiscal.position']
        for line in self:
            if line.display_type:
                line.taxes_id = False
                continue
            if getattr(line.order_id, 'ks_no_tax_allowed', False):
                line.taxes_id = False
                continue
            line_company = line.with_company(line.company_id)
            order = line_company.order_id
            if order._is_indian_gst_company():
                fpos = order.fiscal_position_id or order._get_in_purchase_fiscal_position()
            else:
                fpos = order.fiscal_position_id or order.fiscal_position_id._get_fiscal_position(order.partner_id)
            taxes = line_company.product_id.supplier_taxes_id._filter_taxes_by_company(line_company.company_id)
            mapped_taxes = fpos.map_tax(taxes)
            if order._is_indian_gst_company() and not fpos and mapped_taxes:
                # Guard against a product having both GST and IGST when no fiscal position is set
                kinds = [AccountFiscalPosition._get_in_gst_tax_kind_and_rate(t)[0] for t in mapped_taxes]
                has_gst = any(k in ('gst_group', 'cgst', 'sgst') for k in kinds)
                has_igst = any(k == 'igst' for k in kinds)
                if has_gst and has_igst:
                    mapped_taxes = mapped_taxes.filtered(
                        lambda t: AccountFiscalPosition._get_in_gst_tax_kind_and_rate(t)[0] != 'igst'
                    )
            line.taxes_id = mapped_taxes

    def write(self, vals):
        """Block normal users from changing taxes_id on confirmed/locked POs and track manual prices."""
        if 'taxes_id' in vals and not (
            self.env.su
            or self.env.context.get('ks_skip_po_edit_protection')
            or self.env.context.get('_ks_recomputing_taxes_from_fp')
        ):
            for line in self:
                if not line.order_id:
                    continue
                if line.order_id.state not in ('purchase', 'pending_approval', 'cancel_pending', 'edit_pending'):
                    continue
                if not line.order_id._has_approval_config():
                    continue
                all_approvers = line.order_id._get_approval_config().get_all_approvers()
                if self.env.user in all_approvers:
                    continue
                edit_approved = (
                    line.order_id.ks_edit_approved and
                    line.order_id.ks_edit_request_user_id == self.env.user
                )
                if not edit_approved:
                    raise UserError(_(
                        "You do not have permission to change taxes on order lines. "
                        "Please use 'Request Edit' to get edit approval first."
                    ))
        if (
            'price_unit' in vals
            and 'ks_is_manual_price' not in vals
            and not any(f in vals for f in ('product_id', 'product_uom'))
        ):
            vals = dict(vals, ks_is_manual_price=True)
        return super().write(vals)
