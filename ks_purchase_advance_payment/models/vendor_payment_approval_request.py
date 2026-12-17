# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, is_html_empty


class VendorPaymentApprovalRequest(models.Model):
    _name = 'vendor.payment.approval.request'
    _description = 'Vendor Payment Approval Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc'
    _rec_name = 'purchase_order_id'

    purchase_order_id = fields.Many2one(
        'purchase.order',
        string='Purchase Order',
        required=True,
        ondelete='cascade',
        index=True,
    )
    approval_type = fields.Selection(
        [
            ('regular', 'Regular'),
            ('advance', 'Advance'),
            ('part_payment', 'Part Payment'),
        ],
        string='Approval Type',
        required=True,
        default='regular',
        copy=False,
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('pending_approval', 'Pending Approval'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='draft',
        required=True,
        copy=False,
    )
    request_user_id = fields.Many2one(
        'res.users',
        string='Requested By',
        default=lambda self: self.env.user,
        readonly=True,
    )
    request_date = fields.Datetime(string='Request Date', default=fields.Datetime.now, readonly=True)
    approval_line_ids = fields.One2many(
        'vendor.payment.approval.line',
        'request_id',
        string='Approval Lines',
        copy=False,
    )
    approve_reason = fields.Text(string='Approval Reason', readonly=True)
    reject_reason = fields.Text(string='Rejection Reason', readonly=True)
    reject_user_id = fields.Many2one('res.users', string='Rejected By', readonly=True)
    reject_date = fields.Datetime(string='Rejection Date', readonly=True)
    company_id = fields.Many2one(
        'res.company',
        related='purchase_order_id.company_id',
        store=True,
    )
    partner_id = fields.Many2one(
        'res.partner',
        related='purchase_order_id.partner_id',
        string='Vendor',
        store=True,
    )
    po_amount_total = fields.Monetary(
        related='purchase_order_id.amount_total',
        string='PO Total',
        currency_field='currency_id',
    )
    currency_id = fields.Many2one(
        related='purchase_order_id.currency_id',
        string='Currency',
    )
    po_state = fields.Selection(
        related='purchase_order_id.state',
        string='PO Status',
    )
    assigned_approver_id = fields.Many2one(
        'res.users',
        string='Assigned Approver',
        copy=False,
        tracking=True,
        help='The user responsible for approving this request. Only this user can click Approve.',
    )
    purchase_tds_amount = fields.Monetary(
        string='Purchase TDS Amount',
        related='purchase_order_id.amount_tds',
        readonly=True,
        currency_field='currency_id',
        store=True,
    )
    amount_for_approval = fields.Monetary(
        string='Amount for Approval',
        currency_field='currency_id',
        tracking=True,
        help='The amount that needs to be paid. Used when creating the vendor bill.',
    )
    vendor_bill_id = fields.Many2one(
        'account.move',
        string='Vendor Bill',
        copy=False,
        readonly=True,
        ondelete='set null',
    )
    remark = fields.Html(
        string='Remark',
        copy=False,
    )
    ks_can_approve = fields.Boolean(
        compute='_compute_ks_can_approve',
        help='True only for the current user if it is their turn to approve.',
    )
    ks_is_requester = fields.Boolean(
        compute='_compute_ks_is_requester',
        help='True if the current user is the one who requested this approval.',
    )
    document_ids = fields.One2many(
        'vendor.payment.approval.document',
        'request_id',
        string='Documents',
        copy=False,
    )
    po_order_line_ids = fields.Many2many(
        'purchase.order.line',
        string='Order Lines',
        compute='_compute_po_order_line_ids',
    )
    doc_vendor_bill = fields.Boolean(
        string='Vendor Bill',
        default=True,
        copy=False,
    )
    doc_vendor_bill_number = fields.Char(
        string='Vendor Bill Document Number',
        copy=False,
    )
    doc_vendor_bill_attachment_ids = fields.Many2many(
        'ir.attachment',
        'vendor_payment_approval_vendor_bill_att_rel',
        'request_id',
        'attachment_id',
        string='Vendor Bill',
        copy=False,
    )
    doc_eway_bill = fields.Boolean(
        string='E-Way Bill',
        default=False,
        copy=False,
    )
    doc_eway_bill_number = fields.Char(
        string='E-Way Bill Document Number',
        copy=False,
    )
    doc_eway_bill_attachment_ids = fields.Many2many(
        'ir.attachment',
        'vendor_payment_approval_eway_bill_att_rel',
        'request_id',
        'attachment_id',
        string='E-Way Bill',
        copy=False,
    )
    doc_imei_sheet = fields.Boolean(
        string='IMEI Sheet',
        default=False,
        copy=False,
    )
    doc_imei_sheet_number = fields.Char(
        string='IMEI Sheet Document Number',
        copy=False,
    )
    doc_imei_sheet_attachment_ids = fields.Many2many(
        'ir.attachment',
        'vendor_payment_approval_imei_sheet_att_rel',
        'request_id',
        'attachment_id',
        string='IMEI Sheet',
        copy=False,
    )
    doc_other = fields.Boolean(
        string='Other',
        default=False,
        copy=False,
    )
    doc_other_number = fields.Char(
        string='Other Document Number',
        copy=False,
    )
    doc_other_attachment_ids = fields.Many2many(
        'ir.attachment',
        'vendor_payment_approval_other_att_rel',
        'request_id',
        'attachment_id',
        string='Other',
        copy=False,
    )

    _DOC_CATEGORIES = (
        ('doc_vendor_bill', 'doc_vendor_bill_number', 'doc_vendor_bill_attachment_ids', 'Vendor Bill'),
        ('doc_eway_bill', 'doc_eway_bill_number', 'doc_eway_bill_attachment_ids', 'E-Way Bill'),
        ('doc_imei_sheet', 'doc_imei_sheet_number', 'doc_imei_sheet_attachment_ids', 'IMEI Sheet'),
        ('doc_other', 'doc_other_number', 'doc_other_attachment_ids', 'Other'),
    )
    _KS_DOC_SYNC_FIELDS = frozenset({
        'doc_vendor_bill_attachment_ids',
        'doc_eway_bill_attachment_ids',
        'doc_imei_sheet_attachment_ids',
        'doc_other_attachment_ids',
        'document_ids',
        'purchase_order_id',
        'vendor_bill_id',
        'state',
    })

    @api.depends('request_user_id')
    @api.depends_context('uid')
    def _compute_ks_is_requester(self):
        for rec in self:
            rec.ks_is_requester = rec.request_user_id == self.env.user

    @api.depends(
        'purchase_order_id',
        'purchase_order_id.order_line',
        'purchase_order_id.order_line.display_type',
        'purchase_order_id.order_line.product_id',
        'purchase_order_id.order_line.ks_is_advance_line',
    )
    def _compute_po_order_line_ids(self):
        for rec in self:
            if rec.purchase_order_id:
                rec.po_order_line_ids = rec.purchase_order_id.order_line.filtered(
                    lambda l: not l.display_type and l.product_id and not l.ks_is_advance_line
                )
            else:
                rec.po_order_line_ids = False

    @api.depends('state', 'approval_line_ids.state', 'approval_line_ids.user_id',
                 'approval_line_ids.approver_type')
    @api.depends_context('uid')
    def _compute_ks_can_approve(self):
        current_user = self.env.user
        for rec in self:
            if rec.state != 'pending_approval':
                rec.ks_can_approve = False
                continue
            # Find current user's pending line
            my_line = rec.approval_line_ids.filtered(
                lambda l: l.user_id == current_user and l.state == 'pending'
            )[:1]
            if not my_line:
                rec.ks_can_approve = False
                continue
            # If approver2, approver1 must have approved first
            if my_line.approver_type == 'approver2':
                approver1_done = rec.approval_line_ids.filtered(
                    lambda l: l.approver_type == 'approver1' and l.state == 'approved'
                )
                rec.ks_can_approve = bool(approver1_done)
            else:
                rec.ks_can_approve = True

    @api.onchange('purchase_order_id')
    def _onchange_purchase_order_id(self):
        if self.purchase_order_id:
            po = self.purchase_order_id
            if not self.approval_type:
                self.approval_type = 'regular' if po.has_vendor_bill else 'advance'
            net_payable = getattr(po, 'amount_net_payable', None)
            self.amount_for_approval = net_payable if net_payable is not None else po.amount_total

    @api.onchange('approval_type')
    def _onchange_approval_type_documents(self):
        if self.approval_type in ('regular', 'with_bill'):
            self.doc_vendor_bill = True

    def _rebind_attachments(self):
        """Ensure uploaded document attachments are linked to this approval request."""
        attachment_fields = tuple(att_f for _chk_f, _num_f, att_f, _label in self._DOC_CATEGORIES)
        for rec in self:
            attachments = self.env['ir.attachment']
            for field_name in attachment_fields:
                attachments |= rec[field_name]
            to_update = attachments.filtered(
                lambda a: a.res_model != self._name or a.res_id != rec.id
            )
            if to_update:
                to_update.sudo().write({
                    'res_model': self._name,
                    'res_id': rec.id,
                })

    def _ks_collect_document_attachments(self):
        """Return ordered dict {att_id: (attachment, target_name)} for active requests."""
        desired_map = {}
        attachment_fields = tuple(att_f for _chk_f, _num_f, att_f, _label in self._DOC_CATEGORIES)
        active_reqs = self.sudo().filtered(lambda r: r.state not in ('rejected', 'cancelled'))
        if not active_reqs:
            return desired_map

        for req in active_reqs:
            for field_name in attachment_fields:
                for att in req[field_name]:
                    if att.exists() and att.id not in desired_map:
                        desired_map[att.id] = (att, att.name)

        legacy_docs = active_reqs.mapped('document_ids')
        if legacy_docs:
            doc_by_id = {doc.id: doc for doc in legacy_docs}
            legacy_atts = self.env['ir.attachment'].sudo().search([
                ('res_model', '=', 'vendor.payment.approval.document'),
                ('res_id', 'in', legacy_docs.ids),
                ('res_field', '=', 'document_attachment'),
            ], order='id asc')
            for att in legacy_atts:
                doc = doc_by_id.get(att.res_id)
                target_name = (doc.document_filename if doc and doc.document_filename else att.name)
                if att.id not in desired_map:
                    desired_map[att.id] = (att, target_name)

        return desired_map

    def _ks_get_linked_vendor_bills(self):
        """Find all non-cancelled vendor bills linked to these approval requests."""
        AccountMove = self.env['account.move'].sudo()
        bills = AccountMove
        po_ids = set()
        po_names = set()

        for req in self.sudo():
            if req.vendor_bill_id:
                bills |= req.vendor_bill_id
            if req.purchase_order_id:
                po_ids.add(req.purchase_order_id.id)
                if req.purchase_order_id.name:
                    po_names.add(req.purchase_order_id.name)

        if po_ids:
            bills |= AccountMove.search([
                ('move_type', '=', 'in_invoice'),
                ('state', '!=', 'cancel'),
                ('line_ids.purchase_line_id.order_id', 'in', list(po_ids)),
            ])

        if po_names:
            name_list = list(po_names)
            domain = [('move_type', '=', 'in_invoice'), ('state', '!=', 'cancel')]
            if len(name_list) == 1:
                domain.append(('invoice_origin', 'ilike', name_list[0]))
            else:
                domain.extend(['|'] * (len(name_list) - 1))
                for name in name_list:
                    domain.append(('invoice_origin', 'ilike', name))
            origin_bills = AccountMove.search(domain).filtered(
                lambda m: bool({o.strip() for o in (m.invoice_origin or '').split(',') if o.strip()} & po_names)
            )
            bills |= origin_bills

        return bills.filtered(lambda m: m._ks_is_vendor_bill_for_attachment_sync())

    def _ks_sync_vendor_bill_attachments(self):
        if self.env.context.get('skip_attachment_sync'):
            return
        bills = self._ks_get_linked_vendor_bills()
        if bills:
            bills._ks_sync_payment_approval_attachments()

    @api.model_create_multi
    def create(self, vals_list):
        """Set approval_type and amount_for_approval from PO when not provided."""
        for vals in vals_list:
            po_id = vals.get('purchase_order_id')
            if po_id:
                po = self.env['purchase.order'].browse(po_id)
                if po.exists():
                    if not vals.get('approval_type'):
                        vals['approval_type'] = 'regular' if po.has_vendor_bill else 'advance'
                    if 'amount_for_approval' not in vals or not vals.get('amount_for_approval'):
                        net_payable = getattr(po, 'amount_net_payable', None)
                        vals['amount_for_approval'] = net_payable if net_payable is not None else po.amount_total
        requests = super().create(vals_list)
        requests._rebind_attachments()
        requests._create_payment_tracker_records()
        requests._ks_sync_vendor_bill_attachments()
        return requests

    def write(self, vals):
        need_sync = not self.env.context.get('skip_attachment_sync') and bool(self._KS_DOC_SYNC_FIELDS & set(vals))
        old_bills = self.env['account.move'].sudo()
        if need_sync and ('purchase_order_id' in vals or 'vendor_bill_id' in vals):
            old_bills = self._ks_get_linked_vendor_bills()
        res = super().write(vals)
        if any(att_f in vals for _chk_f, _num_f, att_f, _label in self._DOC_CATEGORIES):
            self._rebind_attachments()
        if need_sync:
            bills = old_bills | self._ks_get_linked_vendor_bills()
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return res

    def unlink(self):
        bills = self.env['account.move'].sudo()
        if not self.env.context.get('skip_attachment_sync'):
            bills = self._ks_get_linked_vendor_bills()
        res = super().unlink()
        if bills and not self.env.context.get('skip_attachment_sync'):
            bills = bills.exists().filtered(lambda m: m._ks_is_vendor_bill_for_attachment_sync())
            if bills:
                bills._ks_sync_payment_approval_attachments()
        return res

    @api.constrains('approval_type', 'remark')
    def _check_remark_for_part_payment(self):
        for rec in self:
            if rec.approval_type == 'part_payment' and is_html_empty(rec.remark):
                raise ValidationError(_('Remark is required when Approval Type is Part Payment.'))

    def _has_any_new_document_data(self):
        self.ensure_one()
        return any(
            (getattr(self, num_f) or '').strip() or bool(getattr(self, att_f))
            for _chk_f, num_f, att_f, _label in self._DOC_CATEGORIES
        )

    def _validate_required_documents(self):
        """Validate required supporting documents according to approval_type:
        - Regular: 'Vendor Bill' (checkbox, document number, attachment) required.
        - Advance: 'Vendor Bill' or 'Other' (checkbox, document number, attachment) required.
        - Part Payment: 'Vendor Bill' or 'Other' (checkbox, document number, attachment) required.
        Any checked category must also have a Document Number and at least one Attachment.
        """
        for rec in self:
            req_label = rec.display_name or rec.purchase_order_id.name or _('this request')

            # Preserve compatibility for existing in-flight records using legacy document_ids
            if rec.state != 'draft' and rec.document_ids and not rec._has_any_new_document_data():
                attached_types = {
                    d.document_type
                    for d in rec.document_ids
                    if d.document_attachment and d.document_type
                }
                if rec.approval_type in ('regular', 'with_bill') and 'vendor_invoice' in attached_types:
                    continue
                if rec.approval_type in ('advance', 'without_bill', 'part_payment') and attached_types.intersection({'vendor_invoice', 'other'}):
                    continue

            for chk_f, num_f, att_f, label in self._DOC_CATEGORIES:
                is_checked = bool(getattr(rec, chk_f))
                has_number = bool((getattr(rec, num_f) or '').strip())
                has_att = bool(getattr(rec, att_f))

                if is_checked and (not has_number or not has_att):
                    missing = []
                    if not has_number:
                        missing.append(_('Document Number'))
                    if not has_att:
                        missing.append(_('Attachment'))
                    raise ValidationError(
                        _("Supporting document validation failed for %s:\n"
                          "%s is required when '%s' is checked.")
                        % (req_label, _(' and ').join(missing), label)
                    )
                if not is_checked and (has_number or has_att):
                    raise ValidationError(
                        _("Supporting document validation failed for %s:\n"
                          "Please check the '%s' checkbox for the provided document details.")
                        % (req_label, label)
                    )

            if rec.approval_type in ('regular', 'with_bill'):
                if not rec.doc_vendor_bill:
                    raise ValidationError(
                        _("Supporting document validation failed for %s:\n"
                          "'Vendor Bill' checkbox, Document Number, and Attachment are required for Regular approval.")
                        % req_label
                    )
            elif rec.approval_type in ('advance', 'without_bill', 'part_payment'):
                approval_label = _('Advance') if rec.approval_type in ('advance', 'without_bill') else _('Part Payment')
                if not (rec.doc_vendor_bill or rec.doc_other):
                    raise ValidationError(
                        _("Supporting document validation failed for %s:\n"
                          "'Vendor Bill' or 'Other' checkbox, Document Number, and Attachment are required for %s approval.")
                        % (req_label, approval_label)
                    )

    @api.constrains(
        'state', 'approval_type', 'document_ids',
        'doc_vendor_bill', 'doc_vendor_bill_number', 'doc_vendor_bill_attachment_ids',
        'doc_eway_bill', 'doc_eway_bill_number', 'doc_eway_bill_attachment_ids',
        'doc_imei_sheet', 'doc_imei_sheet_number', 'doc_imei_sheet_attachment_ids',
        'doc_other', 'doc_other_number', 'doc_other_attachment_ids',
    )
    def _check_required_documents_constraint(self):
        for rec in self:
            if rec.state in ('pending_approval', 'approved'):
                rec._validate_required_documents()

    @api.constrains('amount_for_approval', 'purchase_order_id', 'state')
    def _check_total_amount_within_po_total(self):
        """Total amount_for_approval across all non-rejected requests must not exceed the original PO total.

        We use the sum of actual product lines (excluding advance deduction lines) as the
        reference total, because po.amount_total decreases each time an advance deduction
        line is added and would produce false positives.
        """
        adv_product_tmpl = self.env.ref(
            'ks_purchase_advance_payment.product_template_advance_deduction',
            raise_if_not_found=False,
        )
        adv_variant_ids = set(
            adv_product_tmpl.sudo().product_variant_ids.ids
        ) if adv_product_tmpl else set()

        for rec in self:
            if rec.state == 'rejected':
                continue
            po = rec.sudo().purchase_order_id
            if not po:
                continue

            # Original PO total: po.amount_total already accounts for rounding (e.g. ks_round_off) and taxes.
            # If advance deduction lines exist on the PO, restore the amounts deducted by them.
            deduction_lines = po.order_line.filtered(
                lambda l: not l.display_type
                          and l.product_id
                          and l.product_id.id in adv_variant_ids
            )
            deduction_amount = sum(abs(l.price_total) for l in deduction_lines)
            original_total = (po.amount_total or 0.0) + deduction_amount

            # Fallback if amount_total is 0 but lines exist
            if not original_total:
                original_lines = po.order_line.filtered(
                    lambda l: not l.display_type
                              and l.product_id
                              and l.product_id.id not in adv_variant_ids
                )
                original_total = sum(original_lines.mapped('price_total')) - getattr(po, 'ks_round_off', 0.0)

            if not original_total:
                continue

            all_active = self.search([
                ('purchase_order_id', '=', po.id),
                ('state', '!=', 'rejected'),
            ])
            total_requested = sum(all_active.mapped('amount_for_approval'))
            precision = po.currency_id.rounding or 0.01
            if float_compare(total_requested, original_total, precision_rounding=precision) > 0:
                raise ValidationError(
                    _(
                        'Payment approval request cannot be created for Purchase Order %s.\n'
                        'The requested total amount (%s %.2f) exceeds the PO total (%s %.2f).'
                    ) % (
                        po.name,
                        po.currency_id.symbol, total_requested,
                        po.currency_id.symbol, original_total,
                    )
                )

    def action_update_approvals(self):
        """Open the Update Approvals wizard. Only the requester can call this."""
        self.ensure_one()
        if self.state != 'pending_approval':
            raise UserError(_('Update Approvals is only available for pending requests.'))
        if self.request_user_id != self.env.user:
            raise UserError(_('Only the user who requested this approval can update the approvers.'))
        return {
            'name': _('Update Approvers'),
            'type': 'ir.actions.act_window',
            'res_model': 'vendor.payment.approval.update.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def action_submit_and_open_wizard(self):
        """Open the submit wizard so the user picks Approver 1 and Approver 2 before submitting."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Only draft requests can be submitted.'))
        if self.amount_for_approval <= 0:
            raise UserError(_('Amount for Approval should be greater than 0.'))
        if self.approval_type == 'part_payment' and is_html_empty(self.remark):
            raise ValidationError(_('Remark is required when Approval Type is Part Payment.'))
        self._validate_required_documents()
        return {
            'name': _('Send for Approval'),
            'type': 'ir.actions.act_window',
            'res_model': 'vendor.payment.approval.submit.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_id': self.id,
                'default_request_id': self.id,
            },
        }

    def action_submit(self):
        """Submit for approval: create lines from config and set state to pending."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only draft requests can be submitted.'))
            if rec.approval_type == 'part_payment' and is_html_empty(rec.remark):
                raise ValidationError(_('Remark is required when Approval Type is Part Payment.'))
            rec._validate_required_documents()
            config = self.env['vendor.payment.approval.config'].get_config()
            if not config:
                raise UserError(
                    _(
                        'No active approval configuration found. '
                        'Please set up Vendor Payment Approval Settings (Purchase → Configuration).'
                    )
                )
            is_two_way = config.is_two_way_approval()
            if not config.ks_approver_1_ids:
                raise UserError(_('Approver 1 Users must be configured in Vendor Payment Approval Settings.'))
            if is_two_way and not config.ks_approver_2_ids:
                raise UserError(_('Approver 2 Users must be configured when using Two Level Approval mode.'))

            lines = [
                (5, 0, 0),
                (0, 0, {
                    'user_id': config.ks_approver_1_ids[0].id,
                    'approver_type': 'approver1',
                    'sequence': 10,
                }),
            ]
            if is_two_way:
                display_all = config.is_display_all_user() if hasattr(config, 'is_display_all_user') else config.display_all_user_checkbox in ('yes', 'true', True)
                if display_all:
                    app2_users = config.ks_approver_2_ids.filtered(lambda u: u.id != config.ks_approver_1_ids[0].id) or config.ks_approver_2_ids
                    for u in app2_users:
                        lines.append((0, 0, {
                            'user_id': u.id,
                            'approver_type': 'approver2',
                            'sequence': 20,
                        }))
                else:
                    lines.append((0, 0, {
                        'user_id': config.ks_approver_2_ids[0].id,
                        'approver_type': 'approver2',
                        'sequence': 20,
                    }))
            rec.sudo().write({
                'state': 'pending_approval',
                'approval_line_ids': lines,
            })
            rec._notify_next_approver()
        return True

    def _notify_next_approver(self):
        """Assign activity to pending approvers of the current pending stage."""
        self.ensure_one()
        pending_lines = self.approval_line_ids.filtered(lambda l: l.state == 'pending')
        if not pending_lines:
            return
        next_seq = min(pending_lines.mapped('sequence'))
        next_lines = pending_lines.filtered(lambda l: l.sequence == next_seq)
        type_label = dict(self._fields['approval_type'].selection).get(self.approval_type, self.approval_type)
        todo_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        for line in next_lines:
            if line.user_id:
                existing_act = self.activity_ids.filtered(
                    lambda a: (not todo_type or a.activity_type_id == todo_type) and a.user_id == line.user_id
                )
                if not existing_act:
                    self.activity_schedule(
                        'mail.mail_activity_data_todo',
                        user_id=line.user_id.id,
                        note=_('Vendor payment approval (%s) requested for PO %s.') % (type_label, self.purchase_order_id.name),
                        summary=_('Vendor Payment Approval: %s') % self.purchase_order_id.name,
                    )

    def action_approve_wizard(self):
        """Open approve wizard. Only the current approver-in-turn may proceed."""
        for rec in self:
            if not rec.ks_can_approve:
                raise UserError(
                    _('You are not the current approver for this request or it is not your turn yet.')
                )
            if rec.approval_type == 'part_payment' and is_html_empty(rec.remark):
                raise ValidationError(_('Remark is required when Approval Type is Part Payment.'))
            rec._validate_required_documents()
        return {
            'name': _('Approve Payment Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'vendor.payment.approval.approve.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_request_ids': [(6, 0, self.ids)],
                'active_ids': self.ids,
            },
        }

    def action_reject_wizard(self):
        """Open reject wizard (single or bulk)."""
        return {
            'name': _('Reject Payment Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'vendor.payment.approval.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_request_ids': [(6, 0, self.ids)],
                'active_ids': self.ids,
            },
        }

    def _do_approve(self, reason):
        """Approve this request (called from wizard). Current user must be next approver."""
        self.ensure_one()
        if self.state != 'pending_approval':
            raise UserError(_('Only pending requests can be approved.'))
        if self.approval_type == 'part_payment' and is_html_empty(self.remark):
            raise ValidationError(_('Remark is required when Approval Type is Part Payment.'))
        self._validate_required_documents()
        current_user = self.env.user
        my_line = self.approval_line_ids.filtered(
            lambda l: l.user_id == current_user and l.state == 'pending'
        )[:1]
        if not my_line:
            raise UserError(
                _('You are not the next approver for this request, or it has already been processed.')
            )
        if my_line.approver_type == 'approver2':
            approver1_done = self.approval_line_ids.filtered(
                lambda l: l.approver_type == 'approver1' and l.state == 'approved'
            )
            if not approver1_done:
                raise UserError(_('Approver 1 must approve before Approver 2 can approve.'))
        my_line.write({
            'state': 'approved',
            'remark': reason or '',
            'action_date': fields.Datetime.now(),
        })
        # Cancel other pending lines at the same level (e.g. if send to all was used)
        other_pending_same_level = self.approval_line_ids.filtered(
            lambda l: l.id != my_line.id and l.approver_type == my_line.approver_type and l.state == 'pending'
        )
        if other_pending_same_level:
            other_pending_same_level.write({
                'state': 'cancelled',
                'remark': _('Approved by %s') % current_user.name,
                'action_date': fields.Datetime.now(),
            })
        self.activity_unlink(['mail.mail_activity_data_todo'])
        next_pending = self.approval_line_ids.filtered(lambda l: l.state == 'pending').sorted('sequence')[:1]
        if not next_pending:
            self.sudo().write({
                'state': 'approved',
                'approve_reason': reason,
            })
            self._notify_banking_team()
            self._create_payment_tracker_records()
        else:
            self._notify_next_approver()
        return True

    def _create_payment_tracker_records(self):
        """Called on request creation — always create fresh tracker records (approved=False).
        Called again after both approvals — update approved=True on this request's records only.
        """
        if 'ks.payment.tracker' not in self.env:
            return

        for req in self:
            po = req.purchase_order_id
            if not po:
                continue

            fully_approved = req.state == 'approved'

            if fully_approved:
                existing = self.env['ks.payment.tracker'].search([
                    ('payment_approval_request_id', '=', req.id)
                ])
                if existing:
                    existing.write({'approved': True})
                continue

            product_lines = po.order_line.filtered(lambda l: l.product_id)
            if not product_lines:
                continue

            vals_list = []
            for line in product_lines:
                vals_list.append({
                    'company_id': po.company_id.id,
                    'purchase_order_id': po.id,
                    'purchase_line_id': line.id,
                    'payment_approval_request_id': req.id,
                    'user_id': po.user_id.id or False,
                    'product_id': line.product_id.id,
                    'product_qty': line.product_qty,
                    'price_unit': line.price_unit,
                    'price_subtotal': line.price_unit_incl,
                    'purchase_date': po.date_order.date() if po.date_order else False,
                    'ks_destination': getattr(po, 'ks_destination', False) or False,
                    'ks_despatched_through': getattr(po, 'ks_despatched_through', False) or False,
                    'ks_remarks': getattr(po, 'ks_remarks', False) or False,
                    'ks_invoice': getattr(po, 'ks_invoice', False) or False,
                    'ks_e_invoices': getattr(po, 'ks_e_invoices', False) or False,
                    'ks_e_way_bill': getattr(po, 'ks_e_way_bill', False) or False,
                    'ks_imei_serial_no': getattr(po, 'ks_imei_serial_no', False) or False,
                    'ks_docket': getattr(po, 'ks_docket', False) or False,
                    'ks_ewaybill_no': getattr(po, 'ks_ewaybill_no', False) or False,
                    'ks_docket_no': getattr(po, 'ks_docket_no', False) or False,
                    'ks_vehicle_no': getattr(po, 'ks_vehicle_no', False) or False,
                    'ks_transporter': getattr(po, 'ks_transporter', False) or False,
                    'approved': False,
                })

            self.env['ks.payment.tracker'].create(vals_list)

    def _do_reject(self, reason):
        """Reject this request (called from wizard)."""
        self.ensure_one()
        if self.state != 'pending_approval':
            raise UserError(_('Only pending requests can be rejected.'))
        current_user = self.env.user
        my_line = self.approval_line_ids.filtered(
            lambda l: l.user_id == current_user and l.state == 'pending'
        )[:1]
        if not my_line:
            raise UserError(_('You are not an approver for this request, or it has already been processed.'))
        my_line.write({
            'state': 'rejected',
            'remark': reason or '',
            'action_date': fields.Datetime.now(),
        })
        self.approval_line_ids.filtered(lambda l: l.state == 'pending').write({
            'state': 'cancelled',
            'remark': _('Request rejected by another approver'),
        })
        self.write({
            'state': 'rejected',
            'reject_reason': reason or '',
            'reject_user_id': current_user.id,
            'reject_date': fields.Datetime.now(),
        })
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def _auto_create_bill(self):
        """Automatically create a draft vendor bill when the request is fully approved.
        Bill lines mirror the PO product lines. The unit prices are scaled proportionally
        so that the bill total equals amount_for_approval.
        The bill is linked back to the originating PO via purchase_id and invoice_origin.
        Skips silently if a bill already exists or amount is not set.
        """
        self.ensure_one()
        if self.vendor_bill_id or not self.amount_for_approval or self.amount_for_approval <= 0:
            return

        po = self.purchase_order_id
        product_lines = po.order_line.filtered(lambda l: not l.display_type and l.product_id)
        if not product_lines:
            return

        po_total = sum(product_lines.mapped('price_subtotal'))
        # Scale factor so that bill total == amount_for_approval
        scale = (self.amount_for_approval / po_total) if po_total else 1.0

        invoice_line_vals = []
        for line in product_lines:
            account = line.product_id.product_tmpl_id.get_product_accounts().get('expense')
            if not account:
                account = self.env['account.account'].search([
                    ('account_type', '=', 'expense'),
                    ('company_ids', 'in', [po.company_id.id]),
                    ('deprecated', '=', False),
                ], limit=1)
            if not account:
                continue
            invoice_line_vals.append((0, 0, {
                'product_id': line.product_id.id,
                'name': line.name,
                'quantity': line.product_qty,
                'product_uom_id': line.product_uom.id,
                'price_unit': line.price_unit * scale,
                'account_id': account.id,
                'purchase_line_id': line.id,
                'currency_id': self.currency_id.id,
            }))

        if not invoice_line_vals:
            return

        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.partner_id.id,
            'currency_id': self.currency_id.id,
            'company_id': self.company_id.id,
            'invoice_origin': po.name,
            'purchase_id': po.id,
            'ref': po.name,
            'invoice_line_ids': invoice_line_vals,
        })
        self.vendor_bill_id = bill.id

    def _notify_banking_team(self):
        """Send an email to all Banking Team users configured in Purchase Settings
        when the approval request reaches the 'approved' state.
        """
        self.ensure_one()
        param = self.env['ir.config_parameter'].sudo().get_param(
            'ks_purchase_advance_payment.banking_team_user_ids', ''
        )
        user_ids = [int(i) for i in param.split(',') if i.strip().isdigit()]
        if not user_ids:
            return

        users = self.env['res.users'].sudo().browse(user_ids).exists()
        recipients = users.filtered(lambda u: u.email)
        if not recipients:
            return

        template = self.env.ref(
            'ks_purchase_advance_payment.mail_template_banking_team_notification',
            raise_if_not_found=False,
        )
        if not template:
            return

        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for user in recipients:
            template.with_context(base_url=base_url).send_mail(
                self.id,
                email_values={'email_to': user.email, 'email_cc': False},
                force_send=True,
            )

    def action_view_vendor_bill(self):
        """Smart button: open the linked vendor bill."""
        self.ensure_one()
        return {
            'name': _('Vendor Bill'),
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'view_mode': 'form',
            'res_id': self.vendor_bill_id.id,
        }

    def _cancel_for_po_edit(self, po_name):
        """Cancel this request because the linked PO has been approved for editing.
        Sends an activity to each pending approver so they are aware of the cancellation.
        """
        self.ensure_one()
        pending_approvers = self.approval_line_ids.filtered(
            lambda l: l.state == 'pending'
        ).mapped('user_id')
        for user in pending_approvers:
            self.activity_schedule(
                'mail.mail_activity_data_todo',
                user_id=user.id,
                summary=_('Payment Request Cancelled: %s') % po_name,
                note=_(
                    'The payment approval request for Purchase Order %s has been cancelled '
                    'because the PO has been approved for editing.'
                ) % po_name,
            )
        self.write({'state': 'cancelled'})
        self.message_post(
            body=_(
                'Payment approval request cancelled: Purchase Order <b>%s</b> '
                'has been approved for editing.'
            ) % po_name,
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )

    def action_reset_to_draft(self):
        for rec in self:
            if rec.state not in ('pending_approval', 'rejected'):
                raise UserError(_('Only pending or rejected requests can be reset.'))
        self.write({
            'state': 'draft',
            'approval_line_ids': [(5, 0, 0)],
            'approve_reason': False,
            'reject_reason': False,
            'reject_user_id': False,
            'reject_date': False,
        })
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True


class VendorPaymentApprovalLine(models.Model):
    _name = 'vendor.payment.approval.line'
    _description = 'Vendor Payment Approval Line'
    _order = 'sequence, id'

    request_id = fields.Many2one(
        'vendor.payment.approval.request',
        string='Request',
        required=False,
        ondelete='cascade',
    )
    payment_id = fields.Many2one(
        'account.payment',
        string='Payment',
        required=False,
        ondelete='cascade',
    )
    user_id = fields.Many2one('res.users', string='Approver', required=True)
    approver_type = fields.Selection(
        [('approver1', 'Approver 1'), ('approver2', 'Approver 2')],
        string='Type',
        required=True,
    )
    sequence = fields.Integer(default=10)
    state = fields.Selection(
        [
            ('pending', 'Pending'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='pending',
        required=True,
    )
    remark = fields.Text(string='Reason')
    action_date = fields.Datetime(string='Date')


class VendorPaymentApprovalDocument(models.Model):
    _name = 'vendor.payment.approval.document'
    _description = 'Payment Approval Request Document'
    _order = 'document_type, id'

    request_id = fields.Many2one(
        'vendor.payment.approval.request',
        string='Payment Request',
        required=True,
        ondelete='cascade',
    )
    document_type = fields.Selection(
        [
            ('vendor_invoice', 'Vendor Invoice'),
            ('eway_bill', 'E-Way Bill'),
            ('imei_sheet', 'IMEI Sheet'),
            ('other', 'Other'),
        ],
        string='Document Type',
        required=True,
    )
    document_number = fields.Char(string='Document Number', required=True)
    document_attachment = fields.Binary(string='Attachment', attachment=True, required=True)
    document_filename = fields.Char(string='Filename')

    @api.model_create_multi
    def create(self, vals_list):
        docs = super().create(vals_list)
        if not self.env.context.get('skip_attachment_sync'):
            docs.mapped('request_id')._ks_sync_vendor_bill_attachments()
        return docs

    def write(self, vals):
        old_reqs = self.mapped('request_id') if 'request_id' in vals else self.env['vendor.payment.approval.request']
        res = super().write(vals)
        if not self.env.context.get('skip_attachment_sync') and (
            {'document_attachment', 'document_filename', 'request_id'} & set(vals)
        ):
            (old_reqs | self.mapped('request_id'))._ks_sync_vendor_bill_attachments()
        return res

    def unlink(self):
        reqs = self.mapped('request_id')
        res = super().unlink()
        if reqs and not self.env.context.get('skip_attachment_sync'):
            reqs.exists()._ks_sync_vendor_bill_attachments()
        return res
