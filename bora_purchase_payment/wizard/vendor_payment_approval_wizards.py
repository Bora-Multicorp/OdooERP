# -*- coding: utf-8 -*-
from odoo import models, _
from odoo.exceptions import UserError

_PENDING_PAYMENT_STATES = ('pending_approval', 'edit_pending', 'cancel_pending')


class VendorPaymentApprovalApproveWizard(models.TransientModel):
    _inherit = 'vendor.payment.approval.approve.wizard'

    def action_approve(self):
        active_model = self.env.context.get('active_model')
        if self.payment_ids or active_model == 'account.payment':
            payments = self.payment_ids or self.env['account.payment'].browse(
                self.env.context.get('active_ids', [])
            )
            if not payments:
                raise UserError(_('No payments selected.'))
            pending = payments.filtered(lambda p: p.state in _PENDING_PAYMENT_STATES)
            if not pending:
                raise UserError(_('None of the selected payments are awaiting approval.'))
            for pay in pending:
                pay._do_approve(self.reason)
            return {'type': 'ir.actions.act_window_close'}
        return super().action_approve()


class VendorPaymentApprovalRejectWizard(models.TransientModel):
    _inherit = 'vendor.payment.approval.reject.wizard'

    def action_reject(self):
        active_model = self.env.context.get('active_model')
        if self.payment_ids or active_model == 'account.payment':
            payments = self.payment_ids or self.env['account.payment'].browse(
                self.env.context.get('active_ids', [])
            )
            if not payments:
                raise UserError(_('No payments selected.'))
            pending = payments.filtered(lambda p: p.state in _PENDING_PAYMENT_STATES)
            if not pending:
                raise UserError(_('None of the selected payments are awaiting approval.'))
            for pay in pending:
                pay._do_reject(self.reason)
            return {'type': 'ir.actions.act_window_close'}
        return super().action_reject()
