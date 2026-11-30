# -*- coding: utf-8 -*-

from datetime import timedelta
from odoo import fields, models, _
from odoo.exceptions import UserError


class InsuranceUpdatePolicyNumberWizard(models.TransientModel):
    _name = 'insurance.update.policy.number.wizard'
    _description = 'Update Insurance Policy Number and Date Wizard'

    renewal_history_id = fields.Many2one(
        'insurance.policy.renewal.history',
        string='Renewal Record',
        required=False,
        readonly=True,
    )
    policy_id = fields.Many2one(
        'insurance.policy',
        string='Policy',
        required=True,
        readonly=True,
    )
    old_policy_number = fields.Char(
        string='Expired Policy No',
        readonly=True,
    )
    new_policy_number = fields.Char(
        string='Policy Number',
        required=True,
        help='Enter the fresh policy number issued by the insurer.',
    )
    new_expiry_date = fields.Date(
        string='Expiry Date',
        required=True,
        help='Enter the expiry date issued by the insurer.',
    )

    def action_confirm(self):
        self.ensure_one()
        new_no = (self.new_policy_number or '').strip()
        if not new_no:
            raise UserError(_("Please enter a valid Policy Number."))
        if not self.new_expiry_date:
            raise UserError(_("Please enter the Expiry Date."))

        policy = self.policy_id
        hist = self.renewal_history_id

        if hist and new_no == self.old_policy_number:
            raise UserError(_("The new policy number must be different from the expired policy number."))

        if not hist and policy.start_date and self.new_expiry_date <= policy.start_date:
            raise UserError(_("Expiry Date must be after Start Date (%s).") % policy.start_date)

        # Check uniqueness constraint across other policies
        duplicate = self.env['insurance.policy'].search([
            ('policy_number', '=', new_no),
            ('id', '!=', policy.id),
        ], limit=1)
        if duplicate:
            raise UserError(_(
                "Policy Number '%s' is already in use by policy '%s'. "
                "Each policy must have a unique policy number."
            ) % (new_no, duplicate.policy_number))

        if hist:
            # Renewal flow
            # Determine if policy was active or expired when renewal was initiated
            is_prior_expired = (hist.prior_state == 'expired') if hist.prior_state else (
                bool(hist.end_date and hist.end_date < (hist.create_date.date() if hist.create_date else fields.Date.today()))
            )

            if is_prior_expired:
                # If policy is expired: set insurance.policy.start_date as that of payment date (account.payment.date)
                pay = hist.payment_id or policy.payment_ids.filtered(lambda p: p.is_renewal and p.state in ('in_process', 'posted', 'paid'))[:1]
                if not pay:
                    pay = policy.payment_ids.filtered(lambda p: not p.is_topup and p.state in ('in_process', 'posted', 'paid'))[:1]
                start_date_val = (pay.date if pay and pay.date else False) or hist.new_start_date or fields.Date.today()
            else:
                # If policy is active: start date would be last expiry date + 1 day
                if hist.end_date:
                    start_date_val = hist.end_date + timedelta(days=1)
                elif hist.new_start_date:
                    start_date_val = hist.new_start_date
                else:
                    start_date_val = fields.Date.today()

            if self.new_expiry_date <= start_date_val:
                raise UserError(_("New Expiry Date must be after Start Date (%s).") % start_date_val)

            update_vals = {
                'policy_number': new_no,
                'start_date': start_date_val,
                'expiry_date': self.new_expiry_date,
                'state': 'active',
            }
            if hist.new_sum_insured:
                update_vals['initial_sum_insured'] = hist.new_sum_insured
            if hist.renewal_premium:
                update_vals['premium'] = hist.renewal_premium

            policy.with_context(from_renewal_update=True).write(update_vals)

            hist.write({
                'is_policy_number_updated': True,
                'new_policy_number': new_no,
                'new_start_date': start_date_val,
                'new_end_date': self.new_expiry_date,
            })

            policy.message_post(
                body=_(
                    "<b>Policy Renewed:</b> Fresh policy number <b>%s</b> has been assigned.<br/>"
                    "• Start Date: <b>%s</b> | Expiry Date: <b>%s</b><br/>"
                    "Expired policy number <b>%s</b> preserved in Renewal History."
                ) % (new_no, start_date_val, self.new_expiry_date, self.old_policy_number),
                subtype_xmlid='mail.mt_note',
            )
        else:
            # New policy flow
            update_vals = {
                'policy_number': new_no,
                'expiry_date': self.new_expiry_date,
            }
            policy.with_context(from_renewal_update=True).write(update_vals)

            policy.message_post(
                body=_(
                    "<b>Policy Details Updated:</b> Policy number updated to <b>%s</b> and "
                    "Expiry Date set to <b>%s</b>."
                ) % (new_no, self.new_expiry_date),
                subtype_xmlid='mail.mt_note',
            )

        return {'type': 'ir.actions.act_window_close'}
