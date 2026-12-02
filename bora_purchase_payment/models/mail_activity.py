# -*- coding: utf-8 -*-
from odoo import models, _


class MailActivity(models.Model):
    _inherit = 'mail.activity'

    def action_feedback(self, feedback=False, attachment_ids=None):
        if not self.env.context.get('skip_activity_approval_hook'):
            for activity in self:
                if activity.res_model == 'account.payment' and activity.res_id:
                    payment = self.env['account.payment'].browse(activity.res_id)
                    if (
                        payment.exists()
                        and payment._is_approval_activity(activity)
                        and payment.state in ('pending_approval', 'edit_pending', 'cancel_pending')
                        and activity.user_id == self.env.user
                    ):
                        active_lines = payment._get_active_approval_lines()
                        if active_lines.filtered(lambda l: l.user_id == activity.user_id):
                            payment.with_context(skip_activity_approval_hook=True)._do_approve(
                                feedback or _('Approved via activity')
                            )
                            return True
        return super().action_feedback(feedback=feedback, attachment_ids=attachment_ids)
