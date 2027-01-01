# -*- coding: utf-8 -*-

import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from .insurance_utils import amount_to_words, compute_premium_percentage

_logger = logging.getLogger(__name__)


class InsurancePolicy(models.Model):
    _name = 'insurance.policy'
    _description = 'Insurance Policy'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc'
    _rec_name = 'policy_number'

    _sql_constraints = [
        ('policy_number_unique', 'UNIQUE(policy_number)',
         'Policy Number must be unique. Another policy with this number already exists.'),
    ]

    policy_number = fields.Char(
        string='Policy Number',
        tracking=True,
        help='Official policy number issued by the insurance company. '
             'This is entered manually after receiving the policy document.',
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        help='The legal entity (your company) for which this insurance policy is taken.',
    )
    insurance_type_id = fields.Many2one(
        'insurance.type',
        string='Insurance Type',
        required=True,
        tracking=True,
        help='The specific type of insurance (e.g. Marine Open Cover, Fire Insurance, GMC). '
             'The type determines the category and applicable report.',
    )
    insurance_category_id = fields.Many2one(
        related='insurance_type_id.category_id',
        string='Category',
        store=True,
        help='High-level category automatically derived from the Insurance Type '
             '(e.g. Marine, Fire, GMC). Used for report grouping.',
    )
    is_category_marine = fields.Boolean(
        string='Is Marine Category',
        compute='_compute_category_flags',
        store=True,
        help='True strictly when the Insurance Type Category is Marine.',
    )
    is_category_fire = fields.Boolean(
        string='Is Fire Category',
        compute='_compute_category_flags',
        store=True,
        help='True strictly when the Insurance Type Category is Fire.',
    )
    additional_company_ids = fields.Many2many(
        'res.company',
        'insurance_policy_additional_company_rel',
        'policy_id',
        'company_id',
        string='Additional Company',
        domain="[('id', '!=', company_id)]",
        help='Additional companies covered under this Floater policy alongside the main company.',
    )
    insurance_company_id = fields.Many2one(
        'insurance.company',
        string='Insurance Company',
        required=True,
        help='The insurer (insurance provider) who issued this policy '
             '(e.g. New India Assurance, United India Insurance).',
    )
    agent_id = fields.Many2one(
        'insurance.agent',
        string='Agent',
        help='The insurance broker or agent who arranged this policy. '
             'Used for contact and commission tracking.',
    )
    policy_type = fields.Selection([
        ('individual', 'Individual'), ('floater', 'Floater/Multi-Company'),
    ], string='Policy Type', default='individual', required=True,
        help='Individual: covers a single location/entity.\n'
             'Floater: a single policy that covers multiple warehouse locations '
             'of the same company under one sum insured.',
    )
    floater_location_ids = fields.Many2many(
        'stock.warehouse',
        string='Covered Locations',
        domain="['|', ('company_id', '=', company_id), ('company_id', 'in', additional_company_ids)]",
        help='Applicable only for Floater policies. '
             'Select all warehouse locations covered under this single floater policy '
             'from Company and Additional Companies.',
    )
    property_ids = fields.Many2many(
        'insurance.property',
        'insurance_policy_property_rel',
        'policy_id',
        'property_id',
        string='Collateral Security Properties',
        help='Properties selected as collateral security for this policy.',
    )
    warehouse_id = fields.Many2one(
        'stock.warehouse',
        string='Warehouse',
        domain="[('company_id', '=', company_id)]",
        help='For individual policies: the warehouse this policy covers.\n'
             'Marine: Sum Insured reduces as goods are shipped out from this warehouse '
             '(excluding same-premises transfers).\n'
             'Fire & Burglary: Balance Sum Insured = Sum Insured minus current stock value here.',
    )

    # ── Original policy limit (manually entered at creation, never auto-changed) ──────────
    initial_sum_insured = fields.Float(
        string='Sum Insured',
        required=True,
        tracking=True,
        help='The maximum amount purchased from the insurer (the policy limit).\n'
             'Marine: this is the opening coverage; it reduces as goods are shipped out.\n'
             'Fire & Burglary: this stays fixed; the Balance Sum Insured reflects available capacity.',
    )

    # ── Effective / remaining sum insured (computed) ──────────────────────────────────────
    # Marine   : initial_sum_insured − total value of goods shipped from the warehouse
    #            (same-premises transfers are excluded — goods must physically leave).
    # F&B      : same as initial_sum_insured (no shipment-based deduction).
    # Others   : same as initial_sum_insured.
    sum_insured = fields.Float(
        string='Remaining Sum Insured',
        compute='_compute_sum_insured',
        store=False,
        help='Marine: the policy limit after deducting the value of goods already shipped '
             'from the covered warehouse. Reduces with each outgoing delivery.\n'
             'Fire & Burglary / Others: same as the original Sum Insured (no deduction).',
    )

    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        default=lambda self: self.env.company.currency_id,
        required=True,
        help='Currency in which the sum insured and premium are denominated.',
    )
    sum_insured_words = fields.Char(
        string='Sum Insured (in Words)',
        compute='_compute_sum_insured_words',
        store=True,
        help='Original Sum Insured converted to English words (Indian format) '
             'for use in official letters and certificates.',
    )
    premium = fields.Float(
        string='Premium (Incl. GST)',
        required=True,
        tracking=True,
        help='Total premium amount paid for this policy, inclusive of GST. '
             'Auto-filled from the linked payment.',
    )
    premium_words = fields.Char(
        string='Premium (in Words)',
        compute='_compute_premium_words',
        store=True,
        help='Premium (Incl. GST) converted to English words '
             'for use in official letters and certificates.',
    )
    premium_percentage = fields.Float(
        string='Premium %',
        compute='_compute_premium_pct',
        store=True,
        digits=(16, 3),
        help='Premium as a percentage of the original Sum Insured. '
             'Formula: (Premium / Sum Insured) × (100 / 1.18). Used in insurance reports.',
    )

    # ── Balance sum insured (computed, Fire & Burglary only) ─────────────────────────────
    # F&B: initial_sum_insured − current inventory value at the covered warehouse(es).
    #      Increases when goods are shipped out; decreases when goods arrive.
    # Marine / Others: not applicable (shown as 0).
    balance_sum_insured = fields.Float(
        string='Balance Sum Insured',
        compute='_compute_balance_sum_insured',
        store=False,
        help='Fire & Burglary: Sum Insured minus the current inventory value '
             '(including purchase GST) at the covered warehouse(es). Reflects how much '
             'coverage is available above the stock currently held (increases when goods '
             'ship out, decreases when stock arrives).\n'
             'Marine: not applicable — use Remaining Sum Insured instead.\n'
             'Returns 0 when the policy is expired.',
    )

    start_date = fields.Date(
        string='Start Date',
        default=fields.Date.today,
        help='Date from which this insurance policy is effective.',
    )
    expiry_date = fields.Date(
        string='Expiry Date',
        required=False,
        tracking=True,
        help='Date on which this policy expires. '
             'An automated job checks daily and marks policies as Expired. '
             'A 30-day reminder notification is also sent automatically.',
    )
    state = fields.Selection([
        ('draft', 'Inactive'),
        ('active', 'Active'),
        ('expired', 'Expired'),
        ('under_renewal', 'Under Renewal'),
    ], string='Status', default='draft', tracking=True,
        help='Inactive: policy created but premium not yet paid.\n'
             'Active: policy is valid and in force (set automatically after payment).\n'
             'Expired: policy has passed its expiry date or was manually expired.\n'
             'Under Renewal: policy renewal initiated, awaiting renewal payment and policy number update.',
    )
    payment_status = fields.Selection([
        ('draft', 'Draft'),
        ('requested', 'Payment Requested'),
        ('approved', 'Approved'),
        ('paid', 'Paid'),
    ], string='Payment Status', default='draft', tracking=True,
        copy=False,
        help='Tracks the premium payment lifecycle for this policy.\n'
             'Draft: no payment request raised yet.\n'
             'Payment Requested: request submitted and pending approver action.\n'
             'Approved: approver has approved; awaiting banking team to post payment.\n'
             'Paid: payment posted and confirmed by the banking team.',
    )
    is_paid = fields.Boolean(
        string='Is Paid',
        default=False,
        copy=False,
        tracking=True,
        help='Set to True once the banking team confirms premium payment. '
             'A policy cannot be manually set to Active state unless this flag is True.',
    )
    topup_flag = fields.Boolean(
        string='Has Top-up',
        default=False,
        copy=False,
        help='Automatically set to True when any top-up is approved on this policy.',
    )
    is_marine = fields.Boolean(
        related='insurance_type_id.is_marine',
        store=True,
        help='Indicates this is a Marine insurance policy. '
             'Marine policies track balance sum insured and require periodic sales declarations.',
    )
    is_fire_burglary = fields.Boolean(
        related='insurance_type_id.is_fire_burglary',
        store=True,
        help='Indicates this is a Fire & Burglary insurance policy.',
    )
    is_misc = fields.Boolean(
        related='insurance_category_id.is_misc',
        store=True,
        help='Indicates this policy belongs to a Miscellaneous category '
             '(e.g. GMC, GPA, Vehicle). These appear in the Miscellaneous Insurance Report.',
    )
    payment_id = fields.Many2one(
        'account.payment',
        string='Source Payment',
        help='The original payment from which this policy was created via the Insurance Details popup.',
    )
    payment_ids = fields.One2many(
        'account.payment',
        'insurance_policy_id',
        string='Payments',
        help='All premium payments linked to this policy. '
             'New top-up or renewal payments can be linked here.',
    )
    topup_ids = fields.One2many(
        'insurance.topup',
        'policy_id',
        string='Top-up History',
    )
    total_premium_paid = fields.Float(
        string='Total Premium Paid',
        compute='_compute_total_premium',
        store=True,
        help='Sum of all linked payment amounts. Provides the total premium outflow for this policy.',
    )
    declaration_ids = fields.One2many(
        'insurance.declaration',
        'policy_id',
        string='Declarations',
        help='Periodic declarations submitted to the insurer. '
             'Marine policies require monthly/weekly sales declarations.',
    )
    renewal_history_ids = fields.One2many(
        'insurance.policy.renewal.history',
        'policy_id',
        string='Renewal History',
        help='History of previous policy terms and renewal payments.',
    )
    has_pending_renewal = fields.Boolean(
        string='Has Pending Renewal',
        compute='_compute_has_pending_renewal',
        help='True if there is an in-progress renewal awaiting payment or policy number update.',
    )
    can_update_policy_number = fields.Boolean(
        string='Can Update Policy Number',
        compute='_compute_can_update_policy_number',
        help='True if the latest renewal payment is paid and fresh policy number can be entered.',
    )
    show_update_policy_number_and_date = fields.Boolean(
        string='Show Update Policy Number and Date',
        compute='_compute_show_update_policy_number_and_date',
        help='Visible when payment is approved/paid, is_paid=True, state=Active, and expiry_date is null. '
             'Hides permanently once policy number and expiry date are updated.',
    )
    show_renew_policy = fields.Boolean(
        string='Show Renew Policy',
        compute='_compute_show_renew_policy',
        help='Visible when no renewal is in progress and the policy is Expired, '
             'or Active with expiry_date within 30 days from today.',
    )
    is_policy_number_editable = fields.Boolean(
        string='Is Policy Number Editable',
        compute='_compute_is_policy_number_editable',
    )
    pending_topup_amount = fields.Float(
        string='Pending Top-up Amount',
        default=0.0,
        copy=False,
        help='Internal: stores the top-up amount between wizard confirm and approval.',
    )
    pending_topup_premium = fields.Float(
        string='Pending Top-up Premium',
        default=0.0,
        copy=False,
        help='Internal: stores the updated premium between wizard confirm and approval.',
    )
    pending_topup_approver_id = fields.Many2one(
        'insurance.payment.approver',
        string='Pending Approver',
        copy=False,
        help='Internal: stores the approver selected in the top-up wizard.',
    )
    pending_payment_approver_id = fields.Many2one(
        'insurance.payment.approver',
        string='Pending Payment Approver',
        copy=False,
        help='Internal: stores the approver selected in the payment request wizard.',
    )
    is_pending_approver = fields.Boolean(
        compute='_compute_is_pending_approver',
        store=False,
    )
    can_review_topup_approval = fields.Boolean(
        compute='_compute_can_review_topup_approval',
        string='Can Review Top-up Approval',
    )
    pending_activity_type = fields.Selection([
        ('new_policy', 'New Policy Approval'),
        ('topup', 'Top-up Approval'),
        ('renewal', 'Renewal Approval'),
    ], string='Pending Activity', compute='_compute_pending_activity_type', store=True, tracking=True)

    @api.depends('payment_status', 'pending_topup_amount', 'state', 'topup_ids.state')
    def _compute_pending_activity_type(self):
        for rec in self:
            if rec.payment_status == 'requested':
                has_pending_topup = bool(
                    rec.pending_topup_amount > 0 or (
                        hasattr(rec, 'topup_ids') and any(t.state == 'pending' for t in rec.topup_ids)
                    )
                )
                if has_pending_topup:
                    rec.pending_activity_type = 'topup'
                elif rec.state == 'under_renewal':
                    rec.pending_activity_type = 'renewal'
                else:
                    rec.pending_activity_type = 'new_policy'
            else:
                rec.pending_activity_type = False

    @api.depends('pending_topup_approver_id', 'pending_payment_approver_id')
    @api.depends_context('uid')
    def _compute_is_pending_approver(self):
        for rec in self:
            approver = rec.pending_topup_approver_id or rec.pending_payment_approver_id
            rec.is_pending_approver = bool(
                approver and approver.user_id.id == self.env.uid
            )

    @api.depends_context('uid')
    @api.depends('payment_status', 'pending_topup_amount', 'is_pending_approver')
    def _compute_can_review_topup_approval(self):
        for rec in self:
            can = False
            if rec.payment_status == 'requested' and rec.pending_topup_amount > 0:
                if rec._is_insurance_admin():
                    can = True
                elif hasattr(rec, 'bora_show_insurance_approve_button') and (rec.bora_show_insurance_approve_button or rec.bora_show_insurance_reject_button):
                    can = True
                elif rec.is_pending_approver:
                    can = True
                elif any(t.can_approve_reject for t in rec.topup_ids.filtered(lambda x: x.state == 'pending')):
                    can = True
            rec.can_review_topup_approval = can

    payment_count = fields.Integer(
        string='Payments',
        compute='_compute_payment_count',
    )

    @api.depends('payment_ids')
    def _compute_payment_count(self):
        saved = self.filtered('id')
        counts = {}
        if saved:
            counts = {
                policy.id: count
                for policy, count in self.env['account.payment'].sudo()._read_group(
                    [('insurance_policy_id', 'in', saved.ids)],
                    ['insurance_policy_id'],
                    ['__count'],
                )
                if policy
            }
        for rec in self:
            if rec.id:
                rec.payment_count = counts.get(rec.id, 0)
            else:
                rec.payment_count = len(rec.payment_ids)

    # ── Payment workflow helpers ──────────────────────────────────────────────

    def _get_approver(self):
        """Return the single active approver for this policy's company."""
        return self.env['insurance.payment.approver'].search([
            ('company_id', '=', self.company_id.id),
            ('active', '=', True),
        ], limit=1)

    def _is_insurance_admin(self):
        """True if the current user is an Insurance Administrator or system admin."""
        return (
            self.env.user.has_group('ks_insurance_management.group_insurance_admin')
            or self.env.user._is_admin()
        )

    def _send_approval_bus_notification(self, approver_or_user, approval_type=None, extra_info=None):
        """Send a real-time web bus notification to the approval authority.
        approval_type: 'insurance' or 'topup'. Auto-detected from pending_topup_amount if omitted.
        """
        for rec in self:
            user = approver_or_user
            if hasattr(approver_or_user, 'user_id'):
                user = approver_or_user.user_id
            if not user or not user.partner_id:
                continue

            is_topup = (approval_type == 'topup') if approval_type else bool(rec.pending_topup_amount > 0)

            if is_topup:
                amount = (extra_info.get('amount') if extra_info else None) or rec.pending_topup_amount
                new_sum = (rec.initial_sum_insured or 0.0) + (amount or 0.0)
                title = _("Top-up Approval Required: %s") % rec.policy_number
                msg = _(
                    "Top-up approval request submitted for Insurance Policy %(policy)s by %(user)s.\n"
                    "Top-up Amount: ₹%(amount)s | New Sum Insured: ₹%(new_sum)s"
                ) % {
                    'policy': rec.policy_number,
                    'user': self.env.user.name,
                    'amount': f"{amount:,.2f}" if amount else "0.00",
                    'new_sum': f"{new_sum:,.2f}" if new_sum else "0.00",
                }
            else:
                premium = (extra_info.get('premium') if extra_info else None) or rec.premium
                title = _("Insurance Approval Required: %s") % rec.policy_number
                msg = _(
                    "Insurance payment approval requested for Policy %(policy)s (%(type)s) by %(user)s.\n"
                    "Premium Amount: ₹%(premium)s"
                ) % {
                    'policy': rec.policy_number,
                    'type': rec.insurance_type_id.name or '',
                    'user': self.env.user.name,
                    'premium': f"{premium:,.2f}" if premium else "0.00",
                }

            try:
                self.env['bus.bus']._sendone(
                    user.partner_id,
                    'simple_notification',
                    {
                        'type': 'warning',
                        'title': title,
                        'message': msg,
                        'sticky': True,
                    },
                )
            except Exception:
                pass

    def _notify_approver(self, approver, summary=None, note=None, approval_type=None, extra_info=None):
        """Create an activity on this policy for the approver and send a bus notification."""
        for rec in self:
            user = approver.user_id if hasattr(approver, 'user_id') and approver.user_id else approver
            if not user:
                continue

            is_topup = (approval_type == 'topup') if approval_type else bool(
                rec.pending_topup_amount > 0 or (
                    hasattr(rec, 'topup_ids') and any(t.state == 'pending' for t in rec.topup_ids)
                )
            )

            if is_topup:
                act_type = self.env.ref(
                    'bora_insurance_approval.mail_activity_data_insurance_topup_approval',
                    raise_if_not_found=False
                )
                act_type_xmlid = 'bora_insurance_approval.mail_activity_data_insurance_topup_approval' if act_type else 'mail.mail_activity_data_todo'
                default_summary = _('Top-up Approval required')
                default_note = _('Top-up Approval requested for Policy %s.') % rec.policy_number
            else:
                act_type = self.env.ref(
                    'bora_insurance_approval.mail_activity_data_insurance_approval',
                    raise_if_not_found=False
                )
                act_type_xmlid = 'bora_insurance_approval.mail_activity_data_insurance_approval' if act_type else 'mail.mail_activity_data_todo'
                default_summary = _('Insurance Approval required')
                default_note = _('Insurance Approval requested for Policy %s.') % rec.policy_number

            # Clear any existing approval activities on this policy for this user
            all_act_xmlids = [
                'bora_insurance_approval.mail_activity_data_insurance_approval',
                'bora_insurance_approval.mail_activity_data_insurance_topup_approval',
                'mail.mail_activity_data_todo',
            ]
            all_act_type_ids = [
                self.env.ref(xid, raise_if_not_found=False).id
                for xid in all_act_xmlids
                if self.env.ref(xid, raise_if_not_found=False)
            ]

            old_acts = rec.activity_ids.filtered(
                lambda a: a.user_id == user and (a.activity_type_id.id in all_act_type_ids)
            )
            old_acts.unlink()
            rec.activity_schedule(
                act_type_xmlid=act_type_xmlid,
                user_id=user.id,
                summary=summary or default_summary,
                note=note or default_note,
            )
            rec._send_approval_bus_notification(user, approval_type='topup' if is_topup else 'insurance', extra_info=extra_info)

    def _notify_banking_team(self, payment):
        """Notify Approver 2 users of Global Vendor Payment Approval Configuration for this draft payment."""
        if payment and hasattr(payment, '_notify_insurance_draft_payment'):
            payment._notify_insurance_draft_payment()

    def _notify_insurance_team(self):
        """Create a To-Do activity on this policy for every insurance user."""
        # ins_group = self.env.ref(
        #     'ks_insurance_management.group_insurance_user', raise_if_not_found=False)
        # if not ins_group:
        #     return
        # for user in ins_group.users:
        #     self.activity_schedule(
        #         'mail.mail_activity_data_todo',
        #         user_id=user.id,
        #         summary=f'Insurance Payment Completed — {self.policy_number}',
        #         note=f'Payment for policy <b>{self.policy_number}</b> has been posted and confirmed.',
        #     )
        pass

    # ── Payment workflow actions ──────────────────────────────────────────────

    def action_request_payment(self):
        """Open the payment request wizard. Works from form (single) and list (multi-select)."""
        # Pre-fill the active approver for this company
        approver = self._get_approver()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Request Payment',
            'res_model': 'insurance.payment.request.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_policy_ids': self.ids,
                'default_approver_id': approver.id if approver else False,
            },
        }

    def action_approve_payment(self):
        """Approver (or admin) approves: create draft account.payment, notify banking team."""
        self.ensure_one()
        # Use the wizard-selected approver if set, otherwise fall back to config
        approver = self.pending_topup_approver_id or self.pending_payment_approver_id or self._get_approver()
        if not self._is_insurance_admin():
            if not approver or approver.user_id != self.env.user:
                raise UserError("Only the designated payment approver can approve this request.")
        if self.payment_status != 'requested':
            raise UserError("This policy does not have a pending payment request.")

        is_topup = bool(self.pending_topup_amount > 0 or self.pending_topup_premium > 0)
        amount = self.pending_topup_premium if (is_topup and self.pending_topup_premium) else self.premium
        if not amount:
            raise UserError(
                "No payment amount found. "
                "Please set a Premium on the policy or re-submit the top-up request."
            )

        # Find a bank/cash journal for this company
        journal = self.env['account.journal'].search([
            ('type', 'in', ['bank', 'cash']),
            ('company_id', '=', self.company_id.id),
        ], limit=1)
        if not journal:
            raise UserError(
                "No bank or cash journal found for this company. "
                "Please configure one in Accounting → Configuration → Journals."
            )

        is_renewal = bool(self.state == 'under_renewal' or self.has_pending_renewal)
        payment_type_label = 'Top-up' if is_topup else ('Renewal Premium' if is_renewal else 'Premium')
        payment_label = (
            f"Insurance {payment_type_label} — "
            f"{self.policy_number}"
        )
        payment = self.env['account.payment'].create({
            'payment_type': 'outbound',
            'amount': amount,
            'date': fields.Date.today(),
            'journal_id': journal.id,
            'memo': payment_label,
            'company_id': self.company_id.id,
            'currency_id': self.currency_id.id,
            'is_insurance_payment': True,
            'is_topup': is_topup,
            'is_renewal': is_renewal,
            'insurance_policy_id': self.id,
            # Populate insurance details from the linked policy
            'ins_company_id': self.company_id.id,
            'ins_type_id': self.insurance_type_id.id,
            'ins_policy_number': self.policy_number,
            'ins_sum_insured': self.initial_sum_insured,
            'ins_agent': self.agent_id.name if self.agent_id else False,
            'ins_insurance_company_id': self.insurance_company_id.id,
            'ins_expiry_date': self.expiry_date,
            'ins_policy_type': self.policy_type,
            'ins_floater_location_ids': [(6, 0, self.floater_location_ids.ids)],
        })

        if is_renewal:
            pending_hist = self.renewal_history_ids.filtered(
                lambda r: not r.is_policy_number_updated and not r.payment_id
            )
            if pending_hist:
                pending_hist[:1].payment_id = payment.id

        if is_topup:
            pending_topup = self.topup_ids.filtered(
                lambda t: not t.payment_id and t.state in ('draft', 'pending')
            )
            if pending_topup:
                pending_topup[:1].write({
                    'payment_id': payment.id,
                    'payment_date': payment.date,
                    'state': 'approved',
                    'approved_by': self.env.user.id,
                    'approved_date': fields.Datetime.now(),
                })

        self.write({
            'payment_ids': [(4, payment.id)],
            'payment_status': 'approved',
            'pending_topup_approver_id': False,
            'pending_payment_approver_id': False,
        })

        # Mark approver's activity as done
        act_types = ['mail.mail_activity_data_todo']
        if self.env.ref('bora_insurance_approval.mail_activity_data_insurance_approval', raise_if_not_found=False):
            act_types.append('bora_insurance_approval.mail_activity_data_insurance_approval')
        if self.env.ref('bora_insurance_approval.mail_activity_data_insurance_topup_approval', raise_if_not_found=False):
            act_types.append('bora_insurance_approval.mail_activity_data_insurance_topup_approval')
        self.activity_feedback(
            act_types,
            feedback=f'Approved by {self.env.user.name}',
        )

        # Notify banking team via activity on the payment record
        self._notify_banking_team(payment)

        self.message_post(
            body=(
                f'Payment approved by <b>{self.env.user.name}</b>. '
                f'Draft payment <b>{payment.memo}</b> created. '
                f'Banking team notified.'
            ),
        )
        return {
            'type': 'ir.actions.act_window',
            'name': 'Draft Payment',
            'res_model': 'account.payment',
            'res_id': payment.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_reject_payment(self):
        """Approver (or admin) rejects the payment request. Rolls back top-up if applicable."""
        self.ensure_one()
        approver = self._get_approver()
        if not self._is_insurance_admin():
            if not approver or approver.user_id != self.env.user:
                raise UserError("Only the designated payment approver can reject this request.")
        if self.payment_status != 'requested':
            raise UserError("This policy does not have a pending payment request.")

        vals = {}

        # Roll back top-up if this was a top-up request
        if self.pending_topup_amount > 0:
            completed_topups = self.payment_ids.filtered(
                lambda p: p.is_topup and p.state == 'posted'
            )
            vals.update({
                'pending_topup_amount': 0.0,
                'topup_flag': bool(completed_topups),
            })
            pending_topups = self.topup_ids.filtered(lambda t: t.state in ('draft', 'pending'))
            if pending_topups:
                pending_topups.write({'state': 'rejected'})

        vals.update({
            'payment_status': 'paid' if self.is_paid else 'draft',
            'pending_topup_approver_id': False,
            'pending_payment_approver_id': False,
            'pending_topup_premium': 0.0,
        })
        self.write(vals)

        act_types = ['mail.mail_activity_data_todo']
        if self.env.ref('bora_insurance_approval.mail_activity_data_insurance_approval', raise_if_not_found=False):
            act_types.append('bora_insurance_approval.mail_activity_data_insurance_approval')
        if self.env.ref('bora_insurance_approval.mail_activity_data_insurance_topup_approval', raise_if_not_found=False):
            act_types.append('bora_insurance_approval.mail_activity_data_insurance_topup_approval')
        self.activity_feedback(
            act_types,
            feedback=f'Rejected by {self.env.user.name}',
        )
        self.message_post(
            body=f'Payment request <b>rejected</b> by <b>{self.env.user.name}</b>.',
        )

    def action_topup_addon(self):
        """Open the top-up wizard. Policy must be active and paid."""
        self.ensure_one()
        if not self.is_paid:
            raise UserError(
                "Top-up is only available on paid policies. "
                "Please complete the premium payment first."
            )
        if self.state != 'active':
            raise UserError("Top-up is only allowed on active policies.")
        return {
            'type': 'ir.actions.act_window',
            'name': 'Top Up Addon',
            'res_model': 'insurance.policy.payment.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_policy_id': self.id},
        }

    def action_open_topup_approval_wizard(self):
        """Open the top-up details wizard so approver authority can review and approve/reject."""
        self.ensure_one()
        topup = self.topup_ids.filtered(lambda t: t.state in ('draft', 'pending'))[:1]
        if not topup:
            topup = self.topup_ids.filtered(lambda t: t.state == 'approved' and not t.payment_id)[:1]
        if not topup:
            raise UserError(_("No pending top-up request found for this policy."))
        view_id = self.env.ref('ks_insurance_management.insurance_topup_details_wizard_form', raise_if_not_found=False)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Approve / Reject Top-up'),
            'res_model': 'insurance.topup',
            'res_id': topup.id,
            'view_mode': 'form',
            'views': [(view_id.id if view_id else False, 'form')],
            'target': 'new',
            'context': {'default_policy_id': self.id},
        }

    def action_view_policy_payments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Payments',
            'res_model': 'account.payment',
            'view_mode': 'list,form',
            'domain': [('insurance_policy_id', '=', self.id)],
            'context': {
                'default_insurance_policy_id': self.id,
                'default_is_insurance_payment': True,
                'default_ins_company_id': self.company_id.id,
                'default_ins_type_id': self.insurance_type_id.id,
                'default_ins_policy_number': self.policy_number,
                'default_ins_sum_insured': self.initial_sum_insured,
                'default_ins_agent': self.agent_id.name if self.agent_id else False,
                'default_ins_insurance_company_id': self.insurance_company_id.id,
                'default_ins_expiry_date': str(self.expiry_date) if self.expiry_date else False,
                'default_ins_policy_type': self.policy_type,
                'default_ins_floater_location_ids': self.floater_location_ids.ids,
            },
        }

    tolerance_percent = fields.Float(
        string='Tolerance (%)',
        default=20.0,
        help='Alert threshold as a percentage of the original Sum Insured.\n'
             'Marine: a notification is sent to the Insurance team when the '
             'Remaining Sum Insured drops to or below this percentage.\n'
             'Fire & Burglary: notification is sent when the Balance Sum Insured '
             'drops to or below this percentage.\n'
             'Set to 0 to disable tolerance alerts for this policy.',
    )
    tolerance_notified = fields.Boolean(
        string='Tolerance Alert Sent',
        default=False,
        copy=False,
        help='Internal flag. Set when a tolerance-breach notification has already been '
             'sent for the current breach. Automatically reset when the remaining coverage '
             'recovers above the threshold (e.g. for F&B when stock ships out).',
    )
    notes = fields.Text(
        string='Notes',
        help='Internal remarks or additional details about this policy '
             '(e.g. special clauses, renewal conditions, coverage exclusions).',
    )

    # ── Compute: sum_insured (remaining, Marine-specific) ────────────────────────────────

    @api.depends('initial_sum_insured', 'warehouse_id', 'is_marine', 'state', 'start_date')
    def _compute_sum_insured(self):
        marine_policies = self.filtered(lambda r: r.is_marine and r.warehouse_id and r.state == 'active')
        for rec in (self - marine_policies):
            rec.sum_insured = rec.initial_sum_insured
        if not marine_policies:
            return

        unique_reqs = {}
        for rec in marine_policies:
            key = (rec.warehouse_id.id, rec.start_date)
            if key not in unique_reqs:
                unique_reqs[key] = len(unique_reqs)

        warehouses = marine_policies.mapped('warehouse_id').sudo()
        same_premises_by_wh = self._get_warehouse_child_location_map(
            warehouses, loc_field='view_location_id'
        )

        req_idxs, req_wh_ids, req_start_dts = [], [], []
        for (wh_id, start_date), idx in unique_reqs.items():
            req_idxs.append(idx)
            req_wh_ids.append(wh_id)
            req_start_dts.append(fields.Datetime.to_datetime(start_date) if start_date else None)

        excl_wh_ids, excl_loc_ids = [], []
        for wh_id, loc_ids in same_premises_by_wh.items():
            for lid in loc_ids:
                excl_wh_ids.append(wh_id)
                excl_loc_ids.append(lid)

        self.env.cr.execute(
            """
            WITH reqs (req_idx, wh_id, start_dt) AS (
                SELECT * FROM UNNEST(%s::int[], %s::int[], %s::timestamp[])
            ),
            excl (wh_id, loc_id) AS (
                SELECT * FROM UNNEST(%s::int[], %s::int[])
            )
            SELECT reqs.req_idx, sm.product_id, SUM(sm.quantity)
            FROM reqs
            JOIN stock_picking_type spt
              ON spt.warehouse_id = reqs.wh_id
             AND spt.code = 'outgoing'
            JOIN stock_picking sp
              ON sp.picking_type_id = spt.id
             AND sp.state = 'done'
             AND (reqs.start_dt IS NULL OR sp.date_done >= reqs.start_dt)
            JOIN stock_move sm
              ON sm.picking_id = sp.id
             AND sm.state = 'done'
            WHERE sm.product_id IS NOT NULL
              AND sm.quantity != 0
              AND NOT EXISTS (
                  SELECT 1 FROM excl
                  WHERE excl.wh_id = reqs.wh_id
                    AND excl.loc_id = sp.location_dest_id
              )
            GROUP BY reqs.req_idx, sm.product_id
            """,
            (req_idxs, req_wh_ids, req_start_dts, excl_wh_ids, excl_loc_ids),
        )
        rows = self.env.cr.fetchall()

        shipped_by_req = {}
        if rows:
            prod_ids = list({r[1] for r in rows})
            products = self.env['product.product'].sudo().browse(prod_ids)
            products.fetch(['standard_price'])
            price_by_pid = {p.id: (p.standard_price or 0.0) for p in products}
            for req_idx, pid, qty in rows:
                if qty:
                    shipped_by_req[req_idx] = shipped_by_req.get(req_idx, 0.0) + (
                        qty * price_by_pid.get(pid, 0.0)
                    )

        for rec in marine_policies:
            idx = unique_reqs[(rec.warehouse_id.id, rec.start_date)]
            total_shipped = shipped_by_req.get(idx, 0.0)
            rec.sum_insured = max(rec.initial_sum_insured - total_shipped, 0.0)

    def _get_warehouse_child_location_map(self, warehouses, loc_field='lot_stock_id'):
        """Return {wh.id: [child_location_ids]} for `warehouses` in 1 batch query."""
        StockLocation = self.env['stock.location'].sudo()
        root_loc_by_wh = {}
        root_ids = set()
        for wh in warehouses:
            loc = getattr(wh, loc_field, False)
            if loc:
                root_loc_by_wh[wh.id] = loc.id
                root_ids.add(loc.id)
        if not root_ids:
            return {}

        all_locs = StockLocation.search_read(
            [('id', 'child_of', list(root_ids))],
            ['id', 'parent_path'],
        )
        path_by_id = {row['id']: row.get('parent_path') or '' for row in all_locs}
        result = {}
        for wh_id, root_id in root_loc_by_wh.items():
            root_path = path_by_id.get(root_id, '')
            if root_path:
                result[wh_id] = [
                    row['id'] for row in all_locs
                    if (row.get('parent_path') or '').startswith(root_path)
                ]
            else:
                result[wh_id] = StockLocation.search([('id', 'child_of', root_id)]).ids
        return result

    def _get_marine_shipped_total(self, warehouse, start_date, same_premises_cache=None):
        """Return total standard_price value of goods shipped out of `warehouse` since `start_date`."""
        view_loc = warehouse.sudo().view_location_id
        same_premises_ids = []
        if view_loc:
            if same_premises_cache is not None and view_loc.id in same_premises_cache:
                same_premises_ids = same_premises_cache[view_loc.id]
            else:
                same_premises_ids = self.env['stock.location'].sudo().search(
                    [('id', 'child_of', view_loc.id)]
                ).ids
                if same_premises_cache is not None:
                    same_premises_cache[view_loc.id] = same_premises_ids

        start_dt = fields.Datetime.to_datetime(start_date) if start_date else None
        self.env.cr.execute(
            """
            SELECT sm.product_id, SUM(sm.quantity)
            FROM stock_picking_type spt
            JOIN stock_picking sp
              ON sp.picking_type_id = spt.id
             AND sp.state = 'done'
             AND (%s::timestamp IS NULL OR sp.date_done >= %s::timestamp)
            JOIN stock_move sm
              ON sm.picking_id = sp.id
             AND sm.state = 'done'
            WHERE spt.warehouse_id = %s
              AND spt.code = 'outgoing'
              AND sm.product_id IS NOT NULL
              AND sm.quantity != 0
              AND NOT (sp.location_dest_id = ANY(%s::int[]))
            GROUP BY sm.product_id
            """,
            (start_dt, start_dt, warehouse.id, same_premises_ids),
        )
        rows = self.env.cr.fetchall()
        if not rows:
            return 0.0

        products = self.env['product.product'].sudo().browse([r[0] for r in rows])
        products.fetch(['standard_price'])
        price_by_pid = {p.id: (p.standard_price or 0.0) for p in products}
        return sum(qty * price_by_pid.get(pid, 0.0) for pid, qty in rows if qty)

    def _get_marine_remaining(self):
        """
        Marine sum_insured = initial_sum_insured − value of goods that physically left
        this warehouse since the policy start date.

        Same-premises rule: if the destination location belongs to the SAME warehouse's
        location tree, the goods have not physically moved — skip those pickings.
        This covers inter-company transfers where both companies share the same warehouse
        (e.g. Bora LLP Lullanagar → Arya Enterprise Pune using the same Warehouse A).
        Only when they use DIFFERENT warehouses (Warehouse B → Warehouse C) does the
        shipment count against the insured amount.
        """
        self.ensure_one()
        total_shipped = self._get_marine_shipped_total(self.warehouse_id, self.start_date)
        return max(self.initial_sum_insured - total_shipped, 0.0)

    # ── Compute: balance_sum_insured (F&B only) ──────────────────────────────────────────

    @api.depends('insurance_category_id', 'insurance_category_id.name', 'insurance_category_id.code')
    def _compute_category_flags(self):
        for rec in self:
            cat = rec.insurance_category_id
            code = (cat.code or '').strip().upper() if cat else ''
            name = (cat.name or '').strip().lower() if cat else ''
            rec.is_category_marine = bool(cat and (code == 'MARINE' or name == 'marine'))
            rec.is_category_fire = bool(cat and (code == 'FIRE' or name == 'fire'))

    @api.onchange('company_id')
    def _onchange_company_id_additional(self):
        if self.company_id and self.company_id in self.additional_company_ids:
            self.additional_company_ids = [(3, self.company_id.id)]
        if self.warehouse_id and self.warehouse_id.company_id != self.company_id:
            self.warehouse_id = False
        self._filter_floater_locations_by_companies()

    @api.onchange('additional_company_ids')
    def _onchange_additional_company_ids(self):
        self._filter_floater_locations_by_companies()

    def _filter_floater_locations_by_companies(self):
        allowed_companies = self.company_id | self.additional_company_ids
        if self.floater_location_ids:
            valid = self.floater_location_ids.filtered(
                lambda wh: wh.company_id in allowed_companies
            )
            if len(valid) != len(self.floater_location_ids):
                self.floater_location_ids = [(6, 0, valid.ids)]

    @api.onchange('policy_type')
    def _onchange_clear_additional_multicompany(self):
        if self.policy_type != 'floater':
            self.additional_company_ids = [(5, 0, 0)]
            self.floater_location_ids = [(5, 0, 0)]
        else:
            self.warehouse_id = False

    @api.depends('initial_sum_insured', 'warehouse_id',
                 'floater_location_ids', 'is_fire_burglary', 'state', 'policy_type',
                 'company_id', 'additional_company_ids', 'currency_id')
    def _compute_balance_sum_insured(self):
        fb_policies = self.filtered(lambda r: r.is_fire_burglary and r.state != 'expired')
        for rec in (self - fb_policies):
            rec.balance_sum_insured = 0.0
        if not fb_policies:
            return

        # Resolve warehouses for all F&B policies in batch
        fallback_company_ids = {
            rec.company_id.id
            for rec in fb_policies
            if not (
                (rec.policy_type == 'individual' and rec.warehouse_id)
                or (rec.policy_type == 'floater' and rec.floater_location_ids)
            )
        }
        whs_by_company = {}
        if fallback_company_ids:
            for wh in self.env['stock.warehouse'].sudo().search(
                [('company_id', 'in', list(fallback_company_ids))]
            ):
                whs_by_company.setdefault(wh.company_id.id, self.env['stock.warehouse'].sudo())
                whs_by_company[wh.company_id.id] |= wh

        policy_whs = {}
        all_warehouses = self.env['stock.warehouse'].sudo()
        for rec in fb_policies:
            if rec.policy_type == 'individual' and rec.warehouse_id:
                whs = rec.warehouse_id.sudo()
            elif rec.policy_type == 'floater' and rec.floater_location_ids:
                whs = rec.floater_location_ids.sudo()
            else:
                whs = whs_by_company.get(rec.company_id.id, self.env['stock.warehouse'].sudo())
            policy_whs[rec.id] = whs
            all_warehouses |= whs

        has_value_field = 'value' in self.env['stock.quant']._fields
        if not has_value_field:
            shared_cache = {}
            inv_cache = {}
            for rec in fb_policies:
                whs = policy_whs[rec.id]
                inv_key = (tuple(whs.ids), rec.company_id.id, rec.currency_id.id)
                if inv_key not in inv_cache:
                    inv_cache[inv_key] = rec._compute_warehouses_inventory_value(
                        whs, shared_cache=shared_cache
                    )
                rec.balance_sum_insured = max(rec.initial_sum_insured - inv_cache[inv_key], 0.0)
            return

        # Batch SQL path: resolve child locations for all warehouses in 1 query
        wh_loc_map = self._get_warehouse_child_location_map(all_warehouses, loc_field='lot_stock_id')

        # Split policies into disjoint-warehouse policies (batchable per warehouse) vs overlapping
        disjoint_whs = self.env['stock.warehouse'].sudo()
        overlapping_policies = self.env['insurance.policy']
        disjoint_policies = self.env['insurance.policy']
        for rec in fb_policies:
            whs = policy_whs[rec.id]
            seen = set()
            overlap = False
            for wh in whs:
                lids = wh_loc_map.get(wh.id, ())
                if seen.intersection(lids):
                    overlap = True
                    break
                seen.update(lids)
            if overlap:
                overlapping_policies |= rec
            else:
                disjoint_policies |= rec
                disjoint_whs |= whs

        # Evaluate all disjoint warehouses in ONE SQL query + ONE batch GST pass
        wh_total_cache = {}  # (wh.id, policy_company_id) -> wh_total in wh_currency
        if disjoint_whs:
            wh_base_map = self._query_warehouses_base_values_sql(disjoint_whs, wh_loc_map)
            # Group by (wh_company, fallback_policy_company) for GST
            all_pids = list({pid for prod_map in wh_base_map.values() for pid in prod_map})
            tax_ctx_cache = {}
            prod_tax_ids_map = self._prefetch_product_taxes_map(all_pids) if all_pids else {}

            # For a policy with fallback company == rec.company_id (only matters when wh_company has no matching tax)
            # Cache GST total per (wh.id, rec.company_id)
            for rec in disjoint_policies:
                for wh in policy_whs[rec.id]:
                    cache_key = (wh.id, rec.company_id.id)
                    if cache_key in wh_total_cache:
                        continue
                    prod_map = wh_base_map.get(wh.id)
                    if not prod_map:
                        wh_total_cache[cache_key] = 0.0
                        continue
                    wh_company = wh.company_id or rec.company_id
                    wh_currency = wh_company.currency_id or rec.currency_id
                    wh_total_cache[cache_key] = self._sum_gst_included_values(
                        prod_map, wh_company, wh_currency, rec.company_id,
                        prod_tax_ids_map, tax_ctx_cache,
                    )

        today = fields.Date.context_today(self)
        conv_cache = {}
        for rec in disjoint_policies:
            total_inv = 0.0
            for wh in policy_whs[rec.id]:
                wh_total = wh_total_cache.get((wh.id, rec.company_id.id), 0.0)
                if not wh_total:
                    continue
                wh_company = wh.company_id or rec.company_id
                wh_currency = wh_company.currency_id or rec.currency_id
                if rec.currency_id and wh_currency and wh_currency != rec.currency_id:
                    ckey = (wh_currency.id, rec.currency_id.id, rec.company_id.id, wh_total)
                    if ckey not in conv_cache:
                        conv_cache[ckey] = wh_currency._convert(
                            wh_total, rec.currency_id, rec.company_id, today
                        )
                    wh_total = conv_cache[ckey]
                total_inv += wh_total
            rec.balance_sum_insured = max(rec.initial_sum_insured - total_inv, 0.0)

        if overlapping_policies:
            shared_cache = {}
            for rec in overlapping_policies:
                total_inv = rec._compute_warehouses_inventory_value(
                    policy_whs[rec.id], shared_cache=shared_cache
                )
                rec.balance_sum_insured = max(rec.initial_sum_insured - total_inv, 0.0)

    def _get_fb_warehouses(self):
        """Return the stock.warehouse recordset covered by this Fire & Burglary policy."""
        self.ensure_one()
        if self.policy_type == 'individual' and self.warehouse_id:
            return self.warehouse_id.sudo()
        if self.policy_type == 'floater' and self.floater_location_ids:
            return self.floater_location_ids.sudo()
        return self.env['stock.warehouse'].sudo().search(
            [('company_id', '=', self.company_id.id)]
        )

    @api.model
    def _get_quant_base_value(self, quant, wh_company):
        """Return the tax-excluded stock valuation amount for a quant in wh_company."""
        if 'value' in quant._fields and quant.company_id:
            return quant.value
        product = quant.product_id.with_company(wh_company)
        if 'avg_cost' in product._fields:
            if product.lot_valuated and quant.lot_id:
                unit_cost = quant.lot_id.with_company(wh_company).avg_cost
            else:
                unit_cost = product.avg_cost
            return quant.quantity * unit_cost
        return quant.quantity * product.standard_price

    def _apply_purchase_gst(self, product, base_value, company, currency):
        """Apply the product's purchase taxes (GST) to a tax-excluded stock value."""
        if base_value <= 0:
            return 0.0
        all_taxes = product.sudo().supplier_taxes_id
        taxes = all_taxes._filter_taxes_by_company(company)
        if not taxes and self.company_id and self.company_id != company:
            taxes = all_taxes._filter_taxes_by_company(self.company_id)
        if not taxes:
            return currency.round(base_value) if currency else base_value
        res = taxes.sudo().with_context(force_price_include=False).compute_all(
            base_value,
            currency=currency,
            quantity=1.0,
            product=product.sudo().with_company(company),
            handle_price_include=False,
        )
        return res['total_included']

    def _populate_product_unit_costs(self, missing_by_comp, has_value_field, unit_cost_cache):
        """Batch-populate unit_cost_cache[(product_id, company_id)] across companies."""
        if not missing_by_comp:
            return
        SVL = self.env['stock.valuation.layer'].sudo()
        Product = self.env['product.product'].sudo()
        has_avg_cost = 'avg_cost' in Product._fields
        for comp, pids in missing_by_comp.items():
            pid_list = list(pids)
            if not pid_list:
                continue
            if has_value_field:
                comp_currency = comp.currency_id
                found_pids = set()
                for i in range(0, len(pid_list), 5000):
                    chunk = pid_list[i:i + 5000]
                    svl_groups = SVL._read_group(
                        [*SVL._check_company_domain(comp.id), ('product_id', 'in', chunk)],
                        ['product_id'],
                        ['value:sum', 'quantity:sum'],
                    )
                    for svl_prod, val_sum, qty_sum in svl_groups:
                        if not svl_prod:
                            continue
                        found_pids.add(svl_prod.id)
                        val_svl = comp_currency.round(val_sum) if comp_currency else val_sum
                        unit_cost_cache[(svl_prod.id, comp.id)] = (val_svl / qty_sum) if qty_sum else 0.0
                for pid in pid_list:
                    if pid not in found_pids:
                        unit_cost_cache[(pid, comp.id)] = 0.0
            else:
                prods = Product.with_company(comp).browse(pid_list)
                field_name = 'avg_cost' if has_avg_cost else 'standard_price'
                prods.fetch([field_name])
                for prod in prods:
                    unit_cost_cache[(prod.id, comp.id)] = getattr(prod, field_name) or 0.0

    def _populate_lot_unit_costs(self, missing_lots_by_comp, has_value_field, lot_cost_cache):
        """Batch-populate lot_cost_cache[(lot_id, company_id)] across companies."""
        if not missing_lots_by_comp:
            return
        SVL = self.env['stock.valuation.layer'].sudo()
        Lot = self.env['stock.lot'].sudo()
        Product = self.env['product.product'].sudo()
        has_avg_cost = 'avg_cost' in Product._fields
        for comp, lot_map in missing_lots_by_comp.items():
            lid_list = list(lot_map.keys())
            if not lid_list:
                continue
            if has_value_field:
                comp_currency = comp.currency_id
                found_lids = set()
                for i in range(0, len(lid_list), 5000):
                    chunk = lid_list[i:i + 5000]
                    svl_groups = SVL._read_group(
                        [*SVL._check_company_domain(comp.id), ('lot_id', 'in', chunk)],
                        ['lot_id'],
                        ['value:sum', 'quantity:sum'],
                    )
                    for svl_lot, val_sum, qty_sum in svl_groups:
                        if not svl_lot:
                            continue
                        found_lids.add(svl_lot.id)
                        val_svl = comp_currency.round(val_sum) if comp_currency else val_sum
                        lot_cost_cache[(svl_lot.id, comp.id)] = (val_svl / qty_sum) if qty_sum else 0.0
                for lid in lid_list:
                    if lid not in found_lids:
                        lot_cost_cache[(lid, comp.id)] = 0.0
            elif has_avg_cost:
                lots = Lot.with_company(comp).browse(lid_list)
                lots.fetch(['avg_cost'])
                for lot in lots:
                    lot_cost_cache[(lot.id, comp.id)] = lot.avg_cost or 0.0
            else:
                prod_ids = list({prod.id for prod in lot_map.values()})
                prods = Product.with_company(comp).browse(prod_ids)
                prods.fetch(['standard_price'])
                price_by_pid = {p.id: (p.standard_price or 0.0) for p in prods}
                for lid, prod in lot_map.items():
                    lot_cost_cache[(lid, comp.id)] = price_by_pid.get(prod.id, 0.0)

    def _prefetch_product_taxes_map(self, product_ids):
        """Return {product_id: account.tax recordset} for `product_ids` in batch."""
        if not product_ids:
            return {}
        Product = self.env['product.product'].sudo()
        prods = Product.browse(product_ids)
        prods.fetch(['supplier_taxes_id'])
        all_taxes = prods.mapped('supplier_taxes_id')
        if all_taxes:
            all_taxes.fetch([
                'company_id', 'amount_type', 'amount',
                'price_include', 'include_base_amount', 'is_base_affected',
                'children_tax_ids',
            ])
            child_taxes = all_taxes.mapped('children_tax_ids')
            if child_taxes:
                child_taxes.fetch([
                    'company_id', 'amount_type', 'amount',
                    'price_include', 'include_base_amount', 'is_base_affected',
                ])
        return {p.id: p.supplier_taxes_id for p in prods}

    def _sum_gst_included_values(self, prod_base_map, company, currency, fallback_company,
                                 prod_tax_ids_map, tax_ctx_cache):
        """Compute sum of GST-included stock values for {product_id: base_value}."""
        if not prod_base_map:
            return 0.0
        Product = self.env['product.product'].sudo()
        round_fn = currency.round if currency else (lambda v: v)
        rounding_method = company.tax_calculation_rounding_method if company else 'round_per_line'
        total = 0.0

        for pid, base_value in prod_base_map.items():
            if base_value <= 0:
                continue
            all_taxes = prod_tax_ids_map.get(pid)
            if not all_taxes:
                total += round_fn(base_value)
                continue

            tkey = (
                tuple(all_taxes.ids),
                company.id if company else 0,
                fallback_company.id if fallback_company else 0,
                currency.id if currency else 0,
            )
            spec = tax_ctx_cache.get(tkey)
            if spec is None:
                taxes = all_taxes._filter_taxes_by_company(company)
                if not taxes and fallback_company and fallback_company != company:
                    taxes = all_taxes._filter_taxes_by_company(fallback_company)
                if not taxes:
                    spec = ('none', None)
                else:
                    # Expand group taxes to check if pure additive percentage GST
                    leaf_taxes = self.env['account.tax'].sudo()
                    is_simple = True
                    for t in taxes:
                        if t.amount_type == 'group':
                            leaf_taxes |= t.children_tax_ids
                        else:
                            leaf_taxes |= t
                    for t in leaf_taxes:
                        if (
                            t.amount_type != 'percent'
                            or t.include_base_amount
                            or t.is_base_affected
                        ):
                            is_simple = False
                            break
                    if is_simple and leaf_taxes:
                        amounts = tuple(t.amount / 100.0 for t in leaf_taxes)
                        spec = ('percent', amounts)
                    else:
                        spec = ('compute_all', taxes.sudo().with_context(force_price_include=False))
                tax_ctx_cache[tkey] = spec

            mode, payload = spec
            if mode == 'none':
                total += round_fn(base_value)
            elif mode == 'percent':
                if rounding_method == 'round_globally':
                    total += round_fn(base_value * (1.0 + sum(payload)))
                else:
                    total += round_fn(base_value) + sum(round_fn(base_value * rate) for rate in payload)
            else:
                res = payload.compute_all(
                    base_value,
                    currency=currency,
                    quantity=1.0,
                    product=Product.browse(pid).with_company(company),
                    handle_price_include=False,
                )
                total += res['total_included']

        return total

    def _query_warehouses_base_values_sql(self, warehouses, wh_loc_map, deduplicate_locations=False):
        """Run a single SQL query across `warehouses` to compute {wh_id: {product_id: base_val}}."""
        loc_ids_arg, wh_ids_arg, wh_cids_arg = [], [], []
        seen_lids = set()
        for wh in warehouses:
            wh_comp_id = (wh.company_id or self.company_id).id
            for lid in wh_loc_map.get(wh.id, ()):
                if deduplicate_locations:
                    if lid in seen_lids:
                        continue
                    seen_lids.add(lid)
                loc_ids_arg.append(lid)
                wh_ids_arg.append(wh.id)
                wh_cids_arg.append(wh_comp_id)

        if not loc_ids_arg:
            return {}

        has_lot_valuated = 'lot_valuated' in self.env['product.product']._fields
        lot_val_expr = "COALESCE(pt.lot_valuated, FALSE)" if has_lot_valuated else "FALSE"

        self.env.cr.execute(
            f"""
            WITH wh_locs (loc_id, wh_id, wh_company_id) AS (
                SELECT * FROM UNNEST(%s::int[], %s::int[], %s::int[])
            ),
            loc_quants AS (
                SELECT wl.wh_id,
                       sq.product_id,
                       sq.lot_id,
                       COALESCE(sq.company_id, wl.wh_company_id) AS cost_company_id,
                       sq.quantity,
                       {lot_val_expr} AS is_lot_valuated
                FROM stock_quant sq
                JOIN wh_locs wl ON wl.loc_id = sq.location_id
                JOIN product_product pp ON pp.id = sq.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                JOIN stock_location sl ON sl.id = sq.location_id
                LEFT JOIN res_company rc ON rc.id = sq.company_id
                WHERE sq.quantity != 0
                  AND (
                      sq.company_id IS NULL
                      OR (
                          (sl.usage = 'internal' OR (sl.usage = 'transit' AND sl.company_id IS NOT NULL))
                          AND (sq.owner_id IS NULL OR sq.owner_id = rc.partner_id)
                      )
                  )
            ),
            prod_agg AS (
                SELECT wh_id, product_id, cost_company_id, SUM(quantity) AS qty
                FROM loc_quants
                WHERE NOT is_lot_valuated OR lot_id IS NULL
                GROUP BY wh_id, product_id, cost_company_id
            ),
            lot_agg AS (
                SELECT wh_id, product_id, lot_id, cost_company_id, SUM(quantity) AS qty
                FROM loc_quants
                WHERE is_lot_valuated AND lot_id IS NOT NULL
                GROUP BY wh_id, product_id, lot_id, cost_company_id
            ),
            prod_svl AS (
                SELECT svl.product_id,
                       svl.company_id,
                       SUM(svl.value) AS val_sum,
                       SUM(svl.quantity) AS qty_sum
                FROM stock_valuation_layer svl
                JOIN (SELECT DISTINCT product_id, cost_company_id FROM prod_agg) pkeys
                  ON pkeys.product_id = svl.product_id
                 AND pkeys.cost_company_id = svl.company_id
                GROUP BY svl.product_id, svl.company_id
            ),
            lot_svl AS (
                SELECT svl.lot_id,
                       svl.company_id,
                       SUM(svl.value) AS val_sum,
                       SUM(svl.quantity) AS qty_sum
                FROM stock_valuation_layer svl
                JOIN (SELECT DISTINCT lot_id, cost_company_id FROM lot_agg) lkeys
                  ON lkeys.lot_id = svl.lot_id
                 AND lkeys.cost_company_id = svl.company_id
                GROUP BY svl.lot_id, svl.company_id
            )
            SELECT wh_id, product_id, SUM(base_val) AS total_base_val
            FROM (
                SELECT pa.wh_id,
                       pa.product_id,
                       pa.qty * CASE
                           WHEN COALESCE(ps.qty_sum, 0) != 0
                           THEN ROUND(ps.val_sum::numeric, COALESCE(cur.decimal_places, 2))::double precision / ps.qty_sum
                           ELSE 0.0
                       END AS base_val
                FROM prod_agg pa
                LEFT JOIN prod_svl ps
                    ON ps.product_id = pa.product_id AND ps.company_id = pa.cost_company_id
                LEFT JOIN res_company comp ON comp.id = pa.cost_company_id
                LEFT JOIN res_currency cur ON cur.id = comp.currency_id

                UNION ALL

                SELECT la.wh_id,
                       la.product_id,
                       la.qty * CASE
                           WHEN COALESCE(ls.qty_sum, 0) != 0
                           THEN ROUND(ls.val_sum::numeric, COALESCE(cur.decimal_places, 2))::double precision / ls.qty_sum
                           ELSE 0.0
                       END AS base_val
                FROM lot_agg la
                LEFT JOIN lot_svl ls
                    ON ls.lot_id = la.lot_id AND ls.company_id = la.cost_company_id
                LEFT JOIN res_company comp ON comp.id = la.cost_company_id
                LEFT JOIN res_currency cur ON cur.id = comp.currency_id
            ) t
            GROUP BY wh_id, product_id
            HAVING SUM(base_val) > 0
            """,
            (loc_ids_arg, wh_ids_arg, wh_cids_arg),
        )
        result = {}
        for wh_id, pid, total_base_val in self.env.cr.fetchall():
            result.setdefault(wh_id, {})[pid] = total_base_val
        return result

    def _compute_warehouses_inventory_value(self, warehouses, shared_cache=None):
        """Aggregate stock value (incl. purchase GST) across warehouses."""
        self.ensure_one()
        if not warehouses:
            return 0.0

        StockQuant = self.env['stock.quant'].sudo()
        has_value_field = 'value' in StockQuant._fields
        today = fields.Date.context_today(self)

        if has_value_field:
            wh_loc_map = self._get_warehouse_child_location_map(warehouses, loc_field='lot_stock_id')
            wh_base_map = self._query_warehouses_base_values_sql(
                warehouses, wh_loc_map, deduplicate_locations=True
            )
            if not wh_base_map:
                return 0.0
            all_pids = list({pid for prod_map in wh_base_map.values() for pid in prod_map})
            prod_tax_ids_map = self._prefetch_product_taxes_map(all_pids)
            tax_ctx_cache = {}
            total_inventory = 0.0
            for wh in warehouses:
                prod_map = wh_base_map.get(wh.id)
                if not prod_map:
                    continue
                wh_company = wh.company_id or self.company_id
                wh_currency = wh_company.currency_id or self.currency_id
                wh_total = self._sum_gst_included_values(
                    prod_map, wh_company, wh_currency, self.company_id,
                    prod_tax_ids_map, tax_ctx_cache,
                )
                if self.currency_id and wh_currency and wh_currency != self.currency_id:
                    wh_total = wh_currency._convert(wh_total, self.currency_id, self.company_id, today)
                total_inventory += wh_total
            return total_inventory

        StockLocation = self.env['stock.location'].sudo()
        Product = self.env['product.product'].sudo()
        has_lot_valuated = 'lot_valuated' in Product._fields
        seen_location_ids = set()
        total_inventory = 0.0

        if shared_cache is None:
            shared_cache = {}
        wh_loc_cache = shared_cache.setdefault('wh_loc_cache', {})
        valued_loc_cache = shared_cache.setdefault('valued_loc_cache', {})
        unit_cost_cache = shared_cache.setdefault('unit_cost_cache', {})
        lot_cost_cache = shared_cache.setdefault('lot_cost_cache', {})
        comp_partner_cache = shared_cache.setdefault('comp_partner_cache', {})

        def _ensure_company_partners(companies):
            missing_cids = [c.id for c in companies if c and c.id not in comp_partner_cache]
            if missing_cids:
                for row in self.env['res.company'].sudo().search_read(
                    [('id', 'in', missing_cids)], ['partner_id']
                ):
                    pid = row['partner_id'][0] if row['partner_id'] else False
                    comp_partner_cache[row['id']] = pid

        for wh in warehouses:
            if not wh.lot_stock_id:
                continue
            wh_company = wh.company_id or self.company_id
            wh_currency = wh_company.currency_id or self.currency_id

            lot_stock_id = wh.lot_stock_id.id
            if lot_stock_id not in wh_loc_cache:
                wh_loc_cache[lot_stock_id] = StockLocation.search(
                    [('id', 'child_of', lot_stock_id)]
                ).ids
            wh_loc_ids = wh_loc_cache[lot_stock_id]
            new_loc_ids = [lid for lid in wh_loc_ids if lid not in seen_location_ids]
            if not new_loc_ids:
                continue
            seen_location_ids.update(new_loc_ids)

            all_valued = True
            if has_value_field:
                uncached_lids = [lid for lid in new_loc_ids if lid not in valued_loc_cache]
                if uncached_lids:
                    for row in StockLocation.search_read(
                        [('id', 'in', uncached_lids)], ['usage', 'company_id']
                    ):
                        valued_loc_cache[row['id']] = (
                            row['usage'] == 'internal'
                            or (row['usage'] == 'transit' and bool(row['company_id']))
                        )
                    for lid in uncached_lids:
                        valued_loc_cache.setdefault(lid, False)
                all_valued = all(valued_loc_cache.get(lid, False) for lid in new_loc_ids)

            include_loc_group = has_value_field and not all_valued
            groupby_fields = ['product_id', 'company_id', 'owner_id']
            if include_loc_group:
                groupby_fields.append('location_id')

            grouped = StockQuant._read_group(
                [('location_id', 'in', new_loc_ids), ('quantity', '!=', 0)],
                groupby_fields,
                ['quantity:sum'],
            )
            if not grouped:
                continue

            if has_lot_valuated:
                grouped_prods = Product.browse(list({row[0].id for row in grouped if row[0]}))
                if grouped_prods:
                    grouped_prods.fetch(['lot_valuated'])
            if has_value_field:
                _ensure_company_partners({row[1] for row in grouped if row[1]})

            product_totals = {}
            lot_valuated_products = set()
            non_lot_rows = []
            missing_by_comp = {}

            for row in grouped:
                if include_loc_group:
                    product, q_company, owner, location, qty_sum = row
                else:
                    product, q_company, owner, qty_sum = row
                    location = None
                if not product or not qty_sum:
                    continue
                if has_value_field and q_company:
                    if include_loc_group and (not location or not valued_loc_cache.get(location.id, False)):
                        continue
                    if owner and owner.id != comp_partner_cache.get(q_company.id):
                        continue
                if has_lot_valuated and product.lot_valuated:
                    lot_valuated_products.add(product.id)
                    continue
                cost_company = q_company or wh_company
                non_lot_rows.append((product, cost_company, qty_sum))
                if (product.id, cost_company.id) not in unit_cost_cache:
                    missing_by_comp.setdefault(cost_company, set()).add(product.id)

            self._populate_product_unit_costs(missing_by_comp, has_value_field, unit_cost_cache)
            for product, cost_company, qty_sum in non_lot_rows:
                unit_cost = unit_cost_cache.get((product.id, cost_company.id), 0.0)
                product_totals[product] = product_totals.get(product, 0.0) + (qty_sum * unit_cost)

            if lot_valuated_products:
                lot_groupby = ['product_id', 'lot_id', 'company_id', 'owner_id']
                if include_loc_group:
                    lot_groupby.append('location_id')
                lot_grouped = StockQuant._read_group(
                    [
                        ('location_id', 'in', new_loc_ids),
                        ('quantity', '!=', 0),
                        ('product_id', 'in', list(lot_valuated_products)),
                    ],
                    lot_groupby,
                    ['quantity:sum'],
                )
                if lot_grouped:
                    if has_value_field:
                        _ensure_company_partners({row[2] for row in lot_grouped if row[2]})
                    lot_rows = []
                    missing_lots_by_comp = {}
                    missing_lot_prods_by_comp = {}
                    for row in lot_grouped:
                        if include_loc_group:
                            product, lot, q_company, owner, location, qty_sum = row
                        else:
                            product, lot, q_company, owner, qty_sum = row
                            location = None
                        if not product or not qty_sum:
                            continue
                        if has_value_field and q_company:
                            if include_loc_group and (not location or not valued_loc_cache.get(location.id, False)):
                                continue
                            if owner and owner.id != comp_partner_cache.get(q_company.id):
                                continue
                        cost_company = q_company or wh_company
                        lot_rows.append((product, lot, cost_company, qty_sum))
                        if lot:
                            if (lot.id, cost_company.id) not in lot_cost_cache:
                                missing_lots_by_comp.setdefault(cost_company, {})[lot.id] = product
                        elif (product.id, cost_company.id) not in unit_cost_cache:
                            missing_lot_prods_by_comp.setdefault(cost_company, set()).add(product.id)

                    self._populate_lot_unit_costs(missing_lots_by_comp, has_value_field, lot_cost_cache)
                    self._populate_product_unit_costs(missing_lot_prods_by_comp, has_value_field, unit_cost_cache)
                    for product, lot, cost_company, qty_sum in lot_rows:
                        if lot:
                            unit_cost = lot_cost_cache.get((lot.id, cost_company.id), 0.0)
                        else:
                            unit_cost = unit_cost_cache.get((product.id, cost_company.id), 0.0)
                        product_totals[product] = product_totals.get(product, 0.0) + (qty_sum * unit_cost)

            wh_total = 0.0
            positive_products = [p for p, val in product_totals.items() if val > 0]
            if positive_products:
                prod_recs = Product.browse([p.id for p in positive_products])
                prod_recs.fetch(['supplier_taxes_id'])
                all_taxes = prod_recs.mapped('supplier_taxes_id')
                if all_taxes:
                    all_taxes.fetch([
                        'company_id', 'amount_type', 'amount',
                        'price_include', 'include_base_amount', 'children_tax_ids',
                    ])
                    child_taxes = all_taxes.mapped('children_tax_ids')
                    if child_taxes:
                        child_taxes.fetch([
                            'company_id', 'amount_type', 'amount',
                            'price_include', 'include_base_amount',
                        ])
                for product in positive_products:
                    wh_total += self._apply_purchase_gst(
                        product, product_totals[product], wh_company, wh_currency
                    )

            if self.currency_id and wh_currency and wh_currency != self.currency_id:
                wh_total = wh_currency._convert(wh_total, self.currency_id, self.company_id, today)
            total_inventory += wh_total

        return total_inventory

    def _get_fb_inventory_value(self):
        """Return total stock value (including purchase GST) across covered warehouses."""
        self.ensure_one()
        return self._compute_warehouses_inventory_value(self._get_fb_warehouses())

    def _get_fb_balance(self):
        """
        F&B balance_sum_insured = initial_sum_insured − current inventory value (incl. purchase GST).

        The sum_insured for F&B is NEVER reduced by shipments. Instead, the balance
        shows how much coverage sits above the stock currently held in the warehouse(es):
          • Uses each selected warehouse's actual stock valuation (in that warehouse's company).
          • Applies each product's purchase GST rate (supplier_taxes_id).
        """
        self.ensure_one()
        total_inventory = self._get_fb_inventory_value()
        return max(self.initial_sum_insured - total_inventory, 0.0)

    # ── Other computes ───────────────────────────────────────────────────────────────────

    @api.depends('initial_sum_insured', 'currency_id')
    def _compute_sum_insured_words(self):
        for rec in self:
            rec.sum_insured_words = amount_to_words(rec.initial_sum_insured, rec.currency_id)

    @api.depends('premium', 'currency_id')
    def _compute_premium_words(self):
        for rec in self:
            rec.premium_words = amount_to_words(rec.premium, rec.currency_id)

    @api.depends('premium', 'initial_sum_insured')
    def _compute_premium_pct(self):
        for rec in self:
            rec.premium_percentage = compute_premium_percentage(
                rec.premium, rec.initial_sum_insured
            )

    @api.depends('payment_ids.amount')
    def _compute_total_premium(self):
        for rec in self:
            rec.total_premium_paid = sum(rec.payment_ids.mapped('amount'))

    @api.depends('state', 'renewal_history_ids.is_policy_number_updated', 'renewal_history_ids.payment_id.state')
    def _compute_has_pending_renewal(self):
        for rec in self:
            rec.has_pending_renewal = bool(
                rec.state == 'under_renewal' or rec.renewal_history_ids.filtered(
                    lambda r: not r.is_policy_number_updated and (not r.payment_id or r.payment_id.state != 'cancel')
                )
            )

    @api.depends('renewal_history_ids.can_update_policy_no')
    def _compute_can_update_policy_number(self):
        for rec in self:
            rec.can_update_policy_number = any(rec.renewal_history_ids.mapped('can_update_policy_no'))

    @api.depends('payment_status', 'is_paid', 'state', 'expiry_date', 'topup_flag', 'renewal_history_ids')
    def _compute_show_update_policy_number_and_date(self):
        for rec in self:
            # Conditions to show button:
            # 1) payment status to be in Approved status (or paid)
            # 2) is_paid = TRUE
            # 3) policy status = Active
            # 4) expiry date is null
            # In case of top-up payment, this button won't be visible.
            rec.show_update_policy_number_and_date = bool(
                rec.state == 'active'
                and rec.is_paid
                and rec.payment_status in ('approved', 'paid')
                and not rec.expiry_date
                and not rec.topup_flag
            )

    @api.depends('state', 'expiry_date', 'has_pending_renewal')
    def _compute_show_renew_policy(self):
        for rec in self:
            if rec.has_pending_renewal or rec.state not in ('active', 'expired'):
                rec.show_renew_policy = False
            elif rec.state == 'expired':
                rec.show_renew_policy = True
            else:
                today = fields.Date.context_today(rec)
                rec.show_renew_policy = bool(
                    rec.expiry_date and (rec.expiry_date - today).days <= 30
                )

    def action_open_update_policy_and_date_wizard(self):
        """Open popup to enter policy number and expiry date."""
        self.ensure_one()
        context = {
            'default_policy_id': self.id,
            'default_old_policy_number': self.policy_number,
            'default_new_policy_number': self.policy_number if self.policy_number not in ('new policy', 'Draft', 'New') else '',
        }
        pending_hist = self.renewal_history_ids.filtered(lambda r: not r.is_policy_number_updated)[:1]
        if pending_hist:
            context['default_renewal_history_id'] = pending_hist.id
            if pending_hist.expired_policy_number:
                context['default_old_policy_number'] = pending_hist.expired_policy_number
        return {
            'type': 'ir.actions.act_window',
            'name': _('Update Policy Number and Date'),
            'res_model': 'insurance.update.policy.number.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': context,
        }

    @api.depends('state', 'can_update_policy_number', 'renewal_history_ids', 'is_paid')
    def _compute_is_policy_number_editable(self):
        for rec in self:
            if rec.can_update_policy_number:
                rec.is_policy_number_editable = True
            elif rec.state == 'draft' and not rec.renewal_history_ids and not rec.is_paid:
                rec.is_policy_number_editable = True
            else:
                rec.is_policy_number_editable = False

    # ── ORM overrides ────────────────────────────────────────────────────────────────────

    @api.model_create_multi
    def create(self, vals_list):
        return super().create(vals_list)

    # ── ORM overrides ─────────────────────────────────────────────────────────────────────

    def write(self, vals):
        if 'policy_number' in vals and not self.env.context.get('from_renewal_update'):
            for rec in self:
                # If policy is already created/paid, only allow changing policy_number if renewal payment is paid
                if rec.renewal_history_ids or rec.is_paid or rec.state != 'draft':
                    if not rec.can_update_policy_number:
                        raise UserError(
                            "Policy Number cannot be modified directly while payment is pending. "
                            "It can only be updated once the renewal payment is in 'In Process' or 'Paid' status."
                        )
                    # When updated directly in the field by the user:
                    pending = rec.renewal_history_ids.filtered(lambda r: r.can_update_policy_no)[:1]
                    if pending:
                        pending.write({
                            'is_policy_number_updated': True,
                            'new_policy_number': vals['policy_number'],
                        })
                        if rec.state == 'under_renewal':
                            vals['state'] = 'active'
                        rec.message_post(
                            body=(
                                f"<b>Policy Renewed:</b> Policy number updated from <b>{rec.policy_number}</b> "
                                f"to <b>{vals['policy_number']}</b>. Previous policy details moved to Renewal History."
                            ),
                            subtype_xmlid='mail.mt_note',
                        )
        # When payment is marked as paid on an under_renewal policy, move it to active stage
        if (vals.get('is_paid') or vals.get('payment_status') == 'paid') and 'state' not in vals:
            for rec in self:
                if rec.state == 'under_renewal':
                    vals['state'] = 'active'

        # When regular premium payment for a new policy is marked is_paid = True, set start_date as payment date
        if vals.get('is_paid') and not vals.get('start_date'):
            for rec in self:
                if not rec.has_pending_renewal and rec.state != 'under_renewal':
                    payment = rec.payment_ids.filtered(lambda p: not p.is_topup and p.state in ('posted', 'paid'))[:1]
                    if not payment:
                        payment = rec.payment_ids.filtered(lambda p: not p.is_topup)[:1]
                    if payment and payment.date:
                        vals['start_date'] = payment.date

        # Enforce: policy cannot be set to Active state unless premium is paid.
        # This only applies to explicit state changes (not on create).
        if vals.get('state') == 'active':
            for rec in self:
                new_is_paid = vals.get('is_paid', rec.is_paid)
                if not new_is_paid:
                    raise UserError(
                        f"Policy '{rec.policy_number}' cannot be set to Active until the "
                        f"insurance premium is paid. Please complete the payment "
                        f"request and approval process first."
                    )
        return super().write(vals)

    def _sync_existing_topup_records(self):
        """Idempotently sync top-up records for legacy payments if any (one-off helper)."""
        Topup = self.env['insurance.topup'].sudo()
        for policy in self:
            for payment in policy.payment_ids.filtered('is_topup'):
                existing = policy.topup_ids.filtered(
                    lambda t: t.payment_id == payment or (not t.payment_id and t.amount == payment.amount)
                )
                if existing:
                    if not existing[0].payment_id:
                        existing[0].write({
                            'payment_id': payment.id,
                            'payment_date': payment.date,
                            'state': 'approved' if payment.state in ('posted', 'paid') else existing[0].state,
                        })
                else:
                    state = 'approved' if payment.state in ('posted', 'paid') else (
                        'rejected' if payment.state == 'cancel' else 'pending'
                    )
                    Topup.create({
                        'policy_id': policy.id,
                        'current_sum_insured': policy.initial_sum_insured,
                        'amount': payment.amount,
                        'premium': payment.amount,
                        'payment_id': payment.id,
                        'payment_date': payment.date,
                        'date': payment.date or fields.Date.today(),
                        'state': state,
                        'approver_id': policy.pending_topup_approver_id.id if policy.pending_topup_approver_id else (policy.pending_payment_approver_id.id if policy.pending_payment_approver_id else False),
                        'notes': f'Top-up linked to payment {payment.name or payment.id}',
                    })

    def read(self, fields=None, load='_classic_read'):
        if not self.env.context.get('in_auto_activate'):
            paid_renewals = self.filtered(lambda r: r.state == 'under_renewal' and r.is_paid)
            if paid_renewals:
                paid_renewals.sudo().with_context(in_auto_activate=True).write({'state': 'active'})
        return super().read(fields=fields, load=load)

    # ── Actions ──────────────────────────────────────────────────────────────────────────

    def action_mark_expired(self):
        for rec in self:
            if rec.state != 'active':
                raise UserError(_("Only active policies can be marked as expired."))
            rec.state = 'expired'
            # sum_insured and balance_sum_insured are computed fields;
            # switching state to 'expired' causes them to return their zero/fallback values.

    def action_check_expiry(self):
        today = fields.Date.today()
        expired = self.search([('state', '=', 'active'), ('expiry_date', '<', today)])
        expired.action_mark_expired()

    def action_send_expiry_reminders(self):
        today = fields.Date.today()
        threshold = today + timedelta(days=30)
        expiring = self.search([
            ('state', '=', 'active'),
            ('expiry_date', '<=', threshold),
            ('expiry_date', '>=', today),
        ])
        for pol in expiring:
            days_left = (pol.expiry_date - today).days
            pol.message_post(
                body=(
                    f"<b>Insurance Policy Expiry Reminder</b><br/>"
                    f"Policy <b>{pol.policy_number}</b> "
                    f"({pol.insurance_type_id.name}) is expiring on "
                    f"<b>{pol.expiry_date}</b> — "
                    f"<b>{days_left} day(s)</b> remaining. Please initiate renewal."
                ),
                subject="Insurance Policy Expiry Reminder",
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )

    def action_check_tolerance(self):
        """Evaluate tolerance breach on the current recordset.

        Called automatically after a stock picking is validated (real-time).
        Each policy is evaluated independently:
          - Marine (with warehouse): alert when Remaining Sum Insured ≤ tolerance % of limit.
          - F&B: alert when Balance Sum Insured ≤ tolerance % of limit.
          - Alert latch (tolerance_notified) prevents repeated notifications for the same breach.
          - Latch resets when coverage recovers above the threshold (mainly relevant for F&B
            as inventory can fluctuate — rising stock lowers the balance, shipping raises it).
        """
        for policy in self:
            if not policy.tolerance_percent or not policy.initial_sum_insured:
                continue
            if policy.state != 'active':
                continue

            if policy.is_marine and policy.warehouse_id:
                remaining = policy.sum_insured          # computed: initial − shipped
            elif policy.is_fire_burglary:
                remaining = policy.balance_sum_insured  # computed: initial − inventory
            else:
                continue

            threshold_amount = policy.initial_sum_insured * policy.tolerance_percent / 100.0
            breached = remaining <= threshold_amount

            if breached and not policy.tolerance_notified:
                policy._send_tolerance_alert(remaining, threshold_amount)
                policy.tolerance_notified = True
            elif not breached and policy.tolerance_notified:
                # Coverage recovered — reset latch so the next breach sends a fresh alert.
                policy.tolerance_notified = False

    def _send_tolerance_alert(self, remaining, threshold_amount):
        """Post a chatter message and notify all Insurance team members."""
        self.ensure_one()

        # Collect partner IDs of all users in both insurance groups.
        admin_group = self.env.ref(
            'ks_insurance_management.group_insurance_admin', raise_if_not_found=False)
        user_group = self.env.ref(
            'ks_insurance_management.group_insurance_user', raise_if_not_found=False)
        partners = self.env['res.partner']
        for group in filter(None, [admin_group, user_group]):
            partners |= group.users.mapped('partner_id')
        partner_ids = partners.ids

        if self.is_marine:
            field_label = 'Remaining Sum Insured'
        else:
            field_label = 'Balance Sum Insured'

        body = (
            f"<b>\u26a0\ufe0f Insurance Tolerance Alert</b><br/>"
            f"Policy <b>{self.policy_number}</b> "
            f"({self.insurance_type_id.name}) has reached the configured tolerance level.<br/><br/>"
            f"<b>{field_label}:</b> \u20b9{remaining:,.2f}<br/>"
            f"<b>Tolerance threshold ({self.tolerance_percent:.1f}% of Sum Insured):</b> "
            f"\u20b9{threshold_amount:,.2f}<br/>"
            f"<b>Original Sum Insured:</b> \u20b9{self.initial_sum_insured:,.2f}<br/><br/>"
            f"Please review the policy and consider renewal or top-up."
        )
        self.message_post(
            body=body,
            subject=f"Insurance Tolerance Alert \u2014 {self.policy_number}",
            partner_ids=partner_ids,
            message_type='comment',
            subtype_xmlid='mail.mt_comment',
        )

    # ── GRN Threshold Check Helpers (50% of Tolerance Limit) ─────────────────────────────

    def _get_grn_covered_warehouses(self):
        """Return the warehouses covered by this Fire & Burglary policy."""
        self.ensure_one()
        if self.policy_type == 'individual':
            warehouses = self.warehouse_id.sudo()
            if hasattr(self, 'additional_warehouse_id') and self.additional_warehouse_id:
                warehouses |= self.additional_warehouse_id.sudo()
            return warehouses
        if self.policy_type == 'floater' and self.floater_location_ids:
            return self.floater_location_ids.sudo()
        return self.env['stock.warehouse'].sudo().search(
            [('company_id', '=', self.company_id.id)]
        )

    @api.model
    def _get_grn_quant_base_value(self, quant, wh_company):
        """Return tax-excluded stock valuation amount for a quant in wh_company."""
        if 'value' in quant._fields and quant.company_id:
            return quant.value
        product = quant.product_id.with_company(wh_company)
        if 'avg_cost' in product._fields:
            if product.lot_valuated and quant.lot_id:
                unit_cost = quant.lot_id.with_company(wh_company).avg_cost
            else:
                unit_cost = product.avg_cost
            return quant.quantity * unit_cost
        return quant.quantity * product.standard_price

    def _apply_grn_purchase_gst(self, product, base_value, company, currency):
        """Apply product purchase GST (supplier_taxes_id) onto tax-excluded stock value."""
        if base_value <= 0:
            return 0.0
        all_taxes = product.sudo().supplier_taxes_id
        taxes = all_taxes._filter_taxes_by_company(company)
        if not taxes and self.company_id and self.company_id != company:
            taxes = all_taxes._filter_taxes_by_company(self.company_id)
        if not taxes:
            return currency.round(base_value) if currency else base_value
        res = taxes.sudo().with_context(force_price_include=False).compute_all(
            base_value,
            currency=currency,
            quantity=1.0,
            product=product.sudo().with_company(company),
            handle_price_include=False,
        )
        return res['total_included']

    def _get_grn_warehouse_stock_value(self):
        """Return total warehouse stock value (incl. purchase GST) in policy currency."""
        self.ensure_one()
        return self._compute_warehouses_inventory_value(self._get_grn_covered_warehouses())

    def _get_grn_threshold_limit(self):
        """Return GRN warning threshold = 50% of tolerance limit (Sum Insured × Tolerance %)."""
        self.ensure_one()
        if not self.initial_sum_insured or not self.tolerance_percent:
            return 0.0
        tolerance_limit = self.initial_sum_insured * (self.tolerance_percent / 100.0)
        return tolerance_limit * 0.5

    def _send_grn_threshold_alert(self, picking, stock_value, threshold_amount):
        """Notify all followers of this insurance policy when GRN stock exceeds 50% of tolerance limit."""
        self.ensure_one()
        follower_partners = self.sudo().message_follower_ids.mapped('partner_id')
        partner_ids = follower_partners.ids
        currency_symbol = self.currency_id.symbol or '\u20b9'
        warehouse = picking.picking_type_id.warehouse_id
        tolerance_limit = (self.initial_sum_insured or 0.0) * (self.tolerance_percent or 0.0) / 100.0

        body = Markup(
            "<b>&#9888;&#65039; GRN Warehouse Stock Threshold Alert</b><br/>"
            "GRN Receipt <b>%(grn)s</b> at warehouse <b>%(warehouse)s</b> caused the "
            "insured warehouse stock value to exceed the 50%% tolerance threshold for policy "
            "<b>%(policy)s</b> (%(policy_type)s).<br/><br/>"
            "<b>Warehouse Stock Value (Incl. GST):</b> %(sym)s%(stock_val)s<br/>"
            "<b>Threshold (50%% of Tolerance Limit):</b> %(sym)s%(threshold)s<br/>"
            "<b>Tolerance Limit (%(tol_pct).1f%% of Sum Insured):</b> %(sym)s%(tol_limit)s<br/>"
            "<b>Sum Insured:</b> %(sym)s%(sum_insured)s"
        ) % {
            'grn': picking.name or '',
            'warehouse': warehouse.display_name if warehouse else '',
            'policy': self.policy_number or '',
            'policy_type': self.insurance_type_id.name or '',
            'sym': currency_symbol,
            'stock_val': f"{stock_value:,.2f}",
            'threshold': f"{threshold_amount:,.2f}",
            'tol_pct': self.tolerance_percent or 0.0,
            'tol_limit': f"{tolerance_limit:,.2f}",
            'sum_insured': f"{self.initial_sum_insured:,.2f}",
        }

        self.sudo().message_post(
            body=body,
            subject=_("GRN Insurance Threshold Alert \u2014 %s") % (self.policy_number or ''),
            partner_ids=partner_ids,
            message_type='comment',
            subtype_xmlid='mail.mt_comment',
        )

        internal_partners = follower_partners.filtered(
            lambda p: any(not u.share for u in p.user_ids)
        )
        for partner in internal_partners:
            try:
                self.env['bus.bus'].sudo()._sendone(
                    partner,
                    'simple_notification',
                    {
                        'type': 'warning',
                        'title': _("GRN Stock Threshold Exceeded: %s") % (self.policy_number or ''),
                        'message': _(
                            "GRN %(grn)s at %(wh)s pushed warehouse stock value to %(sym)s%(val)s "
                            "(threshold: %(sym)s%(thr)s)."
                        ) % {
                            'grn': picking.name or '',
                            'wh': warehouse.name if warehouse else '',
                            'sym': currency_symbol,
                            'val': f"{stock_value:,.2f}",
                            'thr': f"{threshold_amount:,.2f}",
                        },
                        'sticky': True,
                    },
                )
            except Exception:
                pass

    def action_renew_policy(self):
        """Open the renewal wizard to renew this policy in-place."""
        self.ensure_one()
        if self.state == 'under_renewal' or self.has_pending_renewal:
            raise UserError(
                _("A renewal is already in progress for this policy. "
                  "Please update the policy number for the pending renewal first before creating a new renewal.")
            )
        if not self.show_renew_policy:
            if self.state == 'active' and not self.expiry_date:
                raise UserError(_("Cannot renew an active policy without an Expiry Date."))
            if self.state == 'active' and self.expiry_date:
                days_left = (self.expiry_date - fields.Date.context_today(self)).days
                raise UserError(_(
                    "Renewal can only be initiated within 30 days of expiry. "
                    "This policy still has %s day(s) remaining until %s."
                ) % (days_left, self.expiry_date))
            raise UserError(_("Only Expired policies or Active policies expiring within 30 days can be renewed."))
        return {
            'type': 'ir.actions.act_window',
            'name': 'Renew Policy',
            'res_model': 'insurance.policy.renew.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_policy_id': self.id,
            },
        }

    def deduct_from_balance(self, amount):
        """Legacy no-op. sum_insured (Marine) and balance_sum_insured (F&B) are now
        computed automatically from stock data and cannot be written to directly."""
        pass

    def _get_avg_inventory(self):
        """Used by Fire & Burglary reports to get current inventory value (incl. purchase GST)."""
        self.ensure_one()
        return self._get_fb_inventory_value()

    def action_view_declarations(self):
        self.ensure_one()
        if not self.is_category_marine:
            raise UserError(
                _("Declarations are only allowed for policies under the Marine category.")
            )
        return {
            'type': 'ir.actions.act_window',
            'name': 'Declarations',
            'res_model': 'insurance.declaration',
            'view_mode': 'list,form',
            'domain': [('policy_id', '=', self.id)],
            'context': {
                'default_policy_id': self.id,
                'default_declaration_type': 'marine',
                'default_company_id': self.company_id.id,
            },
        }

    # ── Constraints ──────────────────────────────────────────────────────────────────────

    @api.constrains('policy_type', 'floater_location_ids')
    def _check_floater_locations(self):
        for rec in self:
            if rec.policy_type == 'floater' and not rec.floater_location_ids:
                raise UserError(
                    "Floater policy must have at least one covered location."
                )

    @api.constrains('start_date', 'expiry_date')
    def _check_policy_dates(self):
        for rec in self:
            if rec.start_date and rec.expiry_date and rec.expiry_date < rec.start_date:
                raise UserError("Expiry Date must be on or after Start Date.")

    @api.constrains('policy_number')
    def _check_policy_number_unique(self):
        for rec in self:
            if not rec.policy_number:
                continue
            duplicate = self.search([
                ('policy_number', '=', rec.policy_number),
                ('id', '!=', rec.id),
            ], limit=1)
            if duplicate:
                raise UserError(
                    f"Policy Number '{rec.policy_number}' is already used by policy "
                    f"'{duplicate.policy_number}'. Each policy must have a unique policy number."
                )

    @api.constrains('initial_sum_insured', 'premium')
    def _check_sum_insured_and_premium(self):
        for rec in self:
            if rec.initial_sum_insured <= 0:
                raise UserError("Sum Insured must be greater than zero.")
            if rec.premium <= 0:
                raise UserError("Premium must be greater than zero.")

    @api.constrains('company_id', 'additional_company_ids', 'warehouse_id',
                    'floater_location_ids', 'policy_type')
    def _check_additional_company_and_warehouse(self):
        for rec in self:
            if rec.company_id and rec.company_id in rec.additional_company_ids:
                raise ValidationError(
                    _("Main Company cannot also be selected under Additional Company.")
                )
            if rec.policy_type == 'individual' and rec.warehouse_id and rec.company_id:
                if rec.warehouse_id.company_id != rec.company_id:
                    raise ValidationError(
                        _("Warehouse '%(wh)s' must belong to company '%(comp)s'.") % {
                            'wh': rec.warehouse_id.name,
                            'comp': rec.company_id.name,
                        }
                    )
            if rec.policy_type == 'floater' and rec.floater_location_ids:
                allowed_companies = rec.company_id | rec.additional_company_ids
                invalid_whs = rec.floater_location_ids.filtered(
                    lambda wh: wh.company_id not in allowed_companies
                )
                if invalid_whs:
                    raise ValidationError(
                        _("Floater warehouses (%(whs)s) must belong to the Company or Additional Companies.") % {
                            'whs': ', '.join(invalid_whs.mapped('name')),
                        }
                    )
