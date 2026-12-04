# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, _

from .vendor_approval import IFSC_NOT_FOUND_SUMMARY

_logger = logging.getLogger(__name__)


class SurveyUserInput(models.Model):
    _inherit = "survey.user_input"

    kyc_error_message = fields.Char(
        string="KYC Processing Error",
        help="Stores any error that occurred while creating the KYC record from this survey response.",
        readonly=True,
    )

    def _get_skipped_questions(self):
        result = super()._get_skipped_questions()
        if not result:
            return result
        has_file_data_q_ids = self.user_input_line_ids.filtered(
            lambda l: l.question_id.question_type == 'que_sh_file' and l.value_ans_sh_file
        ).mapped('question_id')
        return result - has_file_data_q_ids

    def save_line_que_sh_file(self, question, old_answers, answer, answer_type):
        file_list = answer if isinstance(answer, list) else ([answer] if isinstance(answer, dict) else [])
        has_new_file = any(isinstance(f, dict) and f.get('datas') for f in file_list)
        if not has_new_file:
            existing = self.env['survey.user_input.line'].sudo().search([
                ('user_input_id', '=', self.id),
                ('question_id', '=', question.id),
                ('answer_type', '=', 'ans_sh_file'),
                ('value_ans_sh_file', '!=', False),
            ])
            if existing:
                self.env['survey.user_input.line'].sudo().search([
                    ('user_input_id', '=', self.id),
                    ('question_id', '=', question.id),
                    ('skipped', '=', True),
                ]).unlink()
                return existing
        return super().save_line_que_sh_file(question, old_answers, answer, answer_type)

    def _save_line_matrix(self, question, old_answers, answers, comment):
        """
        Override: preserve pre-filled ans_sh_file lines for matrix cells where no
        new file was uploaded. The parent (sh_survey_matrix_adv) calls
        old_answers.sudo().unlink() unconditionally, which destroys pre-filled
        binary data when the vendor doesn't re-upload the file.
        """
        if question.matrix_subtype != 'sh_custom_matrix':
            return super()._save_line_matrix(question, old_answers, answers, comment)

        # Capture existing file cell data BEFORE super() unlinks them
        existing_files = {}
        for line in old_answers:
            if line.answer_type == 'ans_sh_file' and line.value_ans_sh_file:
                key = (line.suggested_answer_id.id, line.matrix_row_id.id)
                existing_files[key] = {
                    'data': line.value_ans_sh_file,
                    'fname': line.value_ans_sh_file_fname,
                    'col_id': line.suggested_answer_id.id,
                    'row_id': line.matrix_row_id.id,
                }

        result = super()._save_line_matrix(question, old_answers, answers, comment)

        if not existing_files:
            return result

        # Re-create file lines for cells where no new file was submitted by the vendor
        for (col_id, row_id), file_info in existing_files.items():
            new_for_cell = result.filtered(
                lambda l, c=col_id, r=row_id: (
                    l.suggested_answer_id.id == c
                    and l.matrix_row_id.id == r
                    and l.answer_type == 'ans_sh_file'
                )
            )
            if not new_for_cell:
                self.env['survey.user_input.line'].sudo().create({
                    'user_input_id': self.id,
                    'question_id': question.id,
                    'survey_id': question.survey_id.id,
                    'answer_type': 'ans_sh_file',
                    'value_ans_sh_file': file_info['data'],
                    'value_ans_sh_file_fname': file_info['fname'],
                    'skipped': False,
                    'suggested_answer_id': col_id,
                    'matrix_row_id': row_id,
                })

        return result

    # -------------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------------

    def _find_partner_by_email(self, email, overseas=False):
        if not email:
            return self.env['res.partner'].browse()
        Partner = self.env['res.partner'].sudo()
        if overseas:
            # Overseas partners can be vendors, customers, or both — match on is_overseas only
            partner = Partner.search([
                ('email', '=ilike', email),
                ('is_overseas', '=', True),
            ], limit=1)
            if partner:
                return partner
        else:
            # Indian vendor survey: match vendor first, then fall back to overseas
            partner = Partner.search([
                ('email', '=ilike', email),
                ('is_vendor', '=', True),
            ], limit=1)
            if partner:
                return partner
            partner = Partner.search([
                ('email', '=ilike', email),
                ('is_overseas', '=', True),
            ], limit=1)
            if partner:
                return partner
        # Fallback: match contact by email even when vendor/overseas flags are not yet set
        partner = Partner.search([
            ('email', '=ilike', email),
            ('user_ids', '=', False),
        ], order='is_company desc, id asc', limit=1)
        if partner:
            return partner
        return Partner.search([
            ('email', '=ilike', email),
        ], order='is_company desc, id asc', limit=1)

    def _resolve_kyc_partner(self, vendor_email, fallback_email='', overseas=False):
        """Resolve matching res.partner from submitted email, fallback email, or survey partner_id."""
        partner = self._find_partner_by_email(vendor_email, overseas=overseas)
        if not partner and fallback_email and fallback_email.lower() != (vendor_email or '').lower():
            partner = self._find_partner_by_email(fallback_email, overseas=overseas)
        if not partner and self.partner_id:
            p = self.partner_id.sudo()
            is_internal_user_partner = bool(p.user_ids.filtered(lambda u: not u.share))
            email_matches = (p.email or '').strip().lower() == (vendor_email or '').strip().lower()
            if not is_internal_user_partner or email_matches or not vendor_email:
                partner = p
        return partner

    def _get_email_from_lines(self, email_question_xmlid):
        """Read submitted email from the survey answer lines (fallback when self.email is empty)."""
        q = self.env.ref(email_question_xmlid, raise_if_not_found=False)
        if not q:
            return ''
        line = self.user_input_line_ids.filtered(lambda l: l.question_id == q)[:1]
        return (line.value_char_box or '').strip()

    def _create_attachment(self, fname, data):
        return self.env['ir.attachment'].sudo().create({
            'name': fname,
            'datas': data,
            'type': 'binary',
        }).id

    def _parse_file_line(self, line, field, field_name, attachments_by_field, values):
        file_data = line.value_ans_sh_file
        file_name = line.value_ans_sh_file_fname or f"file_{line.id}"
        if not file_data:
            return
        if isinstance(file_data, list):
            for entry in file_data:
                d = entry.get("datas") or entry.get("value")
                f = entry.get("filename") or file_name
                if not d:
                    continue
                if field.type == 'binary':
                    values[field_name] = d
                else:
                    attachments_by_field.setdefault(field_name, []).append(self._create_attachment(f, d))
        else:
            if field.type == 'binary':
                values[field_name] = file_data
            else:
                attachments_by_field.setdefault(field_name, []).append(self._create_attachment(file_name, file_data))

    def _build_matrix_maps(self, question):
        """Return (row_data_map, line_map) for a matrix question."""
        matrix_lines = self.user_input_line_ids.filtered(
            lambda l: l.question_id == question and l.matrix_row_id and l.answer_type
        )
        row_data_map = {}
        line_map = {}
        for ml in matrix_lines:
            row_id = ml.matrix_row_id.id
            col_name = (ml.suggested_answer_id.value or '').strip()
            if not col_name:
                continue
            val = getattr(ml, f"value_{ml.answer_type}", None)
            if isinstance(val, models.BaseModel):
                val = val.id
            row_data_map.setdefault(row_id, {})[col_name] = val
            line_map.setdefault(row_id, {})[col_name] = ml
        return row_data_map, line_map

    def _set_kyc_error(self, message):
        """Store error message on this input record (shown on the thank-you page)."""
        _logger.error("KYC survey (input %s): %s", self.id, message)
        try:
            self.sudo().write({'kyc_error_message': message})
        except Exception:
            pass  # Don't let error storage itself break anything

    def _save_kyc_record(self, values, attachments_by_field, vendor_email, overseas=False, fallback_email=''):
        """Find partner, create/update KYC record, update partner flags."""
        # Finalise many2many attachment commands
        KycModel = self.env['res.partner.kyc.approval'].sudo()
        for field_name, att_ids in attachments_by_field.items():
            field = KycModel._fields.get(field_name)
            if field and field.type == 'many2many':
                values[field_name] = [(6, 0, att_ids)]

        _logger.info("KYC survey (input %s): email=%r fallback=%r keys=%s", self.id, vendor_email, fallback_email, list(values.keys()))

        partner = self._resolve_kyc_partner(vendor_email, fallback_email=fallback_email, overseas=overseas)
        if not partner and not vendor_email and not fallback_email:
            self._set_kyc_error(
                "Your KYC form was submitted but we could not link it to your account because "
                "no email address was found in your submission. Please contact your point of contact "
                "at Bora Multicorp to resolve this."
            )
            return

        if not partner:
            self._set_kyc_error(
                f"Your KYC form was submitted but no registered contact was found for the email address "
                f"'{vendor_email or fallback_email}'. Please ensure your email matches the one registered in our system, "
                f"or contact your point of contact at Bora Multicorp."
            )
            return

        partner = partner.sudo()
        _logger.info("KYC survey (input %s): matched partner '%s' (id=%s)", self.id, partner.name, partner.id)
        values['partner_id'] = partner.id

        # Keep survey participation linked to the resolved contact and clear stale errors
        input_updates = {}
        if self.partner_id != partner:
            input_updates['partner_id'] = partner.id
        if self.kyc_error_message:
            input_updates['kyc_error_message'] = False
        if input_updates:
            self.sudo().write(input_updates)

        try:
            existing_kyc = KycModel.search(
                [('partner_id', '=', partner.id)], order='create_date desc', limit=1
            )

            # Always update existing KYC record when one already exists for this partner;
            # creating a second record violates res.partner.kyc.approval uniqueness when is_kyc=True.
            if existing_kyc:
                # Re-KYC / re-submission: clear o2m children first, then update
                _logger.info("KYC survey (input %s): Re-KYC — updating record %s", self.id, existing_kyc.id)
                for director in existing_kyc.directors_detail:
                    director.write({
                        'aadhaar_card_attachments': [(5,)],
                        'pan_card_attachments': [(5,)],
                        'govt_id_attachments': [(5,)],
                    })
                for bank in existing_kyc.bank_detail:
                    bank.write({'bank_cheque_attachments': [(5,)]})
                for k in ('directors_detail', 'bank_detail', 'address_detail'):
                    if isinstance(values.get(k), list):
                        values[k] = [(5,)] + values[k]
                existing_kyc.write(values)
                kyc_record = existing_kyc
            else:
                _logger.info("KYC survey (input %s): creating new KYC record for partner %s", self.id, partner.id)
                kyc_record = KycModel.create(values)

            # Rebind all attachments to the KYC record (direct & line attachments)
            kyc_record._rebind_attachments()

            partner.write({
                'is_kyc': True,
                'rejection_date': False,
                'rejection_reason': False,
                'is_rejected': False,
            })

            self._sync_kyc_bank_details_to_partner(partner, kyc_record, overseas=overseas)
            _logger.info("KYC record %s saved OK for partner %s", kyc_record.id, partner.id)

        except Exception as e:
            _logger.exception("KYC survey (input %s): unexpected error saving KYC record", self.id)
            self._set_kyc_error(
                f"Your KYC form was received but could not be saved due to a technical error: {e}. "
                f"Please contact your point of contact at Bora Multicorp with this message."
            )

    def _find_matching_bank_by_ifsc(self, ifsc, overseas=False):
        """Find a res.bank record whose ifsc_code (or swift_code for overseas) matches ``ifsc``."""
        return self.env['res.partner.kyc.approval']._find_matching_bank_by_ifsc(
            ifsc, overseas=overseas
        )

    def _schedule_ifsc_not_found_activities(self, partner, bank_name, acc_number, ifsc):
        """Notify all Global Banking Approval users with a To-Do activity on res.partner."""
        return self.env['res.partner.kyc.approval']._schedule_ifsc_not_found_activities(
            partner, bank_name, acc_number, ifsc
        )

    def _sync_kyc_bank_details_to_partner(self, partner, kyc_record, overseas=False):
        """Populate res.partner.bank from KYC bank lines and log cheque docs in partner chatter."""
        return kyc_record.sudo()._sync_bank_details_to_partner(overseas=overseas)

    def _extract_matrix_bank_rows(self, row_data_map, line_map, overseas=False):
        """Convert custom bank matrix rows into One2many (0, 0, vals) commands for bank_detail."""
        bank_cmds = []
        for row_id, row in row_data_map.items():
            row_lines = line_map.get(row_id, {})
            lower_row = {(k or '').strip().lower(): v for k, v in row.items()}

            bank_name = row.get('Bank Name') or lower_row.get('bank name')
            acc_no = row.get('Account Number') or lower_row.get('account number') or lower_row.get('account no')
            ifsc_key = 'swift code' if overseas else 'ifsc code'
            ifsc_val = (
                row.get('SWIFT Code' if overseas else 'IFSC Code')
                or lower_row.get(ifsc_key)
                or lower_row.get('ifsc code')
                or lower_row.get('swift code')
            )

            # Fall back to column flags (is_acc_no / is_ifsc) if column headers differ
            cheque_ml = row_lines.get('Cancelled Cheque')
            for col_name, ml in row_lines.items():
                ans = ml.suggested_answer_id
                if not acc_no and getattr(ans, 'is_acc_no', False):
                    acc_no = ml.value_text_box or ml.value_char_box
                if not ifsc_val and getattr(ans, 'is_ifsc', False):
                    ifsc_val = ml.value_text_box or ml.value_char_box
                if not cheque_ml and ml.answer_type == 'ans_sh_file':
                    cheque_ml = ml

            cheque_file = (
                row.get('Cancelled Cheque')
                or lower_row.get('cancelled cheque')
                or (cheque_ml.value_ans_sh_file if cheque_ml else None)
            )
            cheque_fname = (cheque_ml.value_ans_sh_file_fname if cheque_ml else None) or 'cheque'
            cheque_cmds = []
            if isinstance(cheque_file, list):
                for entry in cheque_file:
                    if isinstance(entry, dict):
                        data = entry.get('datas') or entry.get('value')
                        fname = entry.get('filename') or cheque_fname
                        if data:
                            cheque_cmds.append((0, 0, {'name': fname, 'type': 'binary', 'datas': data}))
            elif cheque_file:
                cheque_cmds.append((0, 0, {'name': cheque_fname, 'type': 'binary', 'datas': cheque_file}))

            if not any([bank_name, acc_no, ifsc_val, cheque_cmds]):
                continue

            vals = {
                'bank_name': bank_name,
                'account_no': acc_no,
                'ifsc_code': ifsc_val,
                'bank_cheque_attachments': cheque_cmds or False,
            }
            if overseas:
                vals['iban_no'] = row.get('IBAN No') or lower_row.get('iban no') or False
                vals['intermediate_bank_code'] = (
                    row.get('Intermediate Bank Code')
                    or lower_row.get('intermediate bank code')
                    or False
                )
            bank_cmds.append((0, 0, vals))
        return bank_cmds

    # -------------------------------------------------------------------------
    # _mark_done override
    # -------------------------------------------------------------------------

    def _mark_done(self):
        super()._mark_done()

        vendor_survey = self.env.ref("ks_contact.vendor_kyc_form_survey", raise_if_not_found=False)
        overseas_survey = self.env.ref("ks_contact.overseas_kyc_form_survey", raise_if_not_found=False)

        if overseas_survey and self.survey_id == overseas_survey:
            self._process_overseas_kyc_survey()
        elif vendor_survey and self.survey_id == vendor_survey:
            self._process_vendor_kyc_survey()

    # -------------------------------------------------------------------------
    # Indian vendor KYC survey
    # -------------------------------------------------------------------------

    def _process_vendor_kyc_survey(self):
        Q = self.env.ref
        KycModel = self.env['res.partner.kyc.approval']

        # email question handled separately (not a field on KYC model)
        email_q = Q("ks_contact.email_kyc_survey", raise_if_not_found=False)

        question_map = {
            Q("ks_contact.point_of_contact_kyc_survey").id:            "point_of_contact",
            Q("ks_contact.company_point_of_contact_kyc_survey").id:    "poc_user",
            Q("ks_contact.business_name_kyc_survey").id:               "business_legal_name",
            Q("ks_contact.is_same_trade_name_kyc_survey").id:          "is_same_trade_name",
            Q("ks_contact.business_trade_name_kyc_survey").id:         "business_trade_name",
            Q("ks_contact.business_constitution_kyc_survey").id:       "const_business",
            Q("ks_contact.no_of_director_kyc_survey").id:              "no_partner_director",
            Q("ks_contact.gst_no_kyc_survey").id:                      "gst_no",
            Q("ks_contact.pan_card_no_kyc_survey").id:                 "pan_no",
            Q("ks_contact.pan_card_document_kyc_survey").id:           "pan_card_document",
            Q("ks_contact.aadhaar_pan_link_kyc_survey").id:            "aadhaar_pan_link",
            Q("ks_contact.registration_kyc_survey").id:                "license_registered",
            Q("ks_contact.udyam_certificate_kyc_survey").id:           "udyam_number",
            Q("ks_contact.gst_duration_kyc_survey").id:                "gst_return_duration",
            Q("ks_contact.gst_certificate_kyc_survey").id:             "gst_certificate",
            Q("ks_contact.shop_act_document_kyc_survey").id:           "shop_act_document",
            Q("ks_contact.udyam_document_kyc_survey").id:              "udyam_document",
            Q("ks_contact.shop_photos_kyc_survey").id:                 "shop_photos",
            Q("ks_contact.shop_videos_kyc_survey").id:                 "shop_videos",
            Q("ks_contact.comp_google_loc_kyc_survey").id:             "comp_google_loc",
            Q("ks_contact.partnership_llp_kyc_survey").id:             "partner_llp",
            Q("ks_contact.incorporation_certificate_kyc_survey").id:   "incorporation_certificate",
            Q("ks_contact.moa_aoa_kyc_survey").id:                     "moa_aoa",
            Q("ks_contact.cin_no_kyc_survey").id:                      "cin_no",
            Q("ks_contact.electricity_bill_kyc_survey").id:            "electricity_bill",
        }
        matrix_q_ids = {
            Q("ks_contact.matrix_bank_address_kyc_survey").id:      "bank",
            Q("ks_contact.matrix_director_detail_kyc_survey").id:   "director",
            Q("ks_contact.matrix_address_detail_kyc_survey").id:    "address",
        }

        values = {}
        attachments_by_field = {}
        submitted_email = ''
        fallback_email = (self.email or '').strip()
        processed_matrix_ids = set()

        for line in self.user_input_line_ids:
            q_id = line.question_id.id
            qtype = line.question_id.question_type

            # Extract email for partner lookup (prefer explicitly submitted email answer)
            if email_q and q_id == email_q.id:
                submitted_email = (line.value_char_box or '').strip() or submitted_email
                continue

            field_name = question_map.get(q_id)
            if field_name:
                field = KycModel._fields.get(field_name)
                if qtype in ("char_box", "text_box"):
                    values[field_name] = line.value_char_box
                elif qtype == "simple_choice":
                    values[field_name] = line.suggested_answer_id.value or line.value_char_box
                elif qtype == "multiple_choice":
                    values[field_name] = ",".join(line.suggested_answer_ids.mapped("value")) or line.value_char_box
                elif qtype == "que_sh_many2one":
                    user = self.env['res.users'].search([('name', '=', line.suggested_answer_id.value)], limit=1)
                    values[field_name] = user.id if user else False
                elif qtype == "que_sh_file" and field:
                    self._parse_file_line(line, field, field_name, attachments_by_field, values)
                continue

            matrix_type = matrix_q_ids.get(q_id)
            if matrix_type and q_id not in processed_matrix_ids:
                processed_matrix_ids.add(q_id)
                row_data_map, line_map = self._build_matrix_maps(line.question_id)

                if matrix_type == "bank":
                    values['bank_detail'] = self._extract_matrix_bank_rows(
                        row_data_map, line_map, overseas=False
                    )

                elif matrix_type == "director":
                    values['directors_detail'] = []
                    for row_id, row in row_data_map.items():
                        def _att(col, _row=row, _lmap=line_map, _row_id=row_id):
                            f = _row.get(col)
                            ml = _lmap[_row_id].get(col)
                            fname = (ml.value_ans_sh_file_fname if ml else None) or col
                            return [(0, 0, {'name': fname, 'datas': f, 'type': 'binary'})] if f else False
                        values['directors_detail'].append((0, 0, {
                            'designation': row.get('Designation'),
                            'name': row.get('Name'),
                            'contact_no': row.get('Contact Number'),
                            'email': row.get('Email Address'),
                            'aadhaar_card_attachments': _att('Aadhaar Card'),
                            'pan_card_attachments': _att('PAN Card'),
                        }))

                elif matrix_type == "address":
                    values['address_detail'] = [
                        (0, 0, {
                            'business_street': row.get('Address'),
                            'business_city': row.get('City Name'),
                            'business_pincode': row.get('Pincode'),
                            'business_phone': row.get('Contact Number'),
                            'business_email': row.get('Email'),
                            'business_state_id': self.env['res.country.state'].search(
                                [('name', '=', row.get('State'))], limit=1).id or False,
                            'business_country_id': self.env['res.country'].search(
                                [('name', '=', row.get('Country'))], limit=1).id or False,
                        })
                        for row in row_data_map.values()
                    ]

        vendor_email = submitted_email or fallback_email
        self._save_kyc_record(
            values, attachments_by_field, vendor_email, fallback_email=fallback_email
        )

    # -------------------------------------------------------------------------
    # Overseas KYC survey
    # -------------------------------------------------------------------------

    def _process_overseas_kyc_survey(self):
        Q = self.env.ref
        KycModel = self.env['res.partner.kyc.approval']

        email_q = Q("ks_contact.overseas_email_kyc_survey", raise_if_not_found=False)

        question_map = {
            Q("ks_contact.overseas_poc_kyc_survey").id:              "point_of_contact",
            Q("ks_contact.overseas_company_poc_kyc_survey").id:      "poc_user",
            Q("ks_contact.overseas_business_name_kyc_survey").id:    "business_legal_name",
            Q("ks_contact.overseas_same_trade_name_kyc_survey").id:  "is_same_trade_name",
            Q("ks_contact.overseas_trade_name_kyc_survey").id:       "business_trade_name",
            Q("ks_contact.overseas_const_business_kyc_survey").id:   "const_business",
            Q("ks_contact.overseas_no_directors_kyc_survey").id:     "no_partner_director",
            Q("ks_contact.overseas_company_reg_doc_kyc_survey").id:  "company_reg_document",
            Q("ks_contact.overseas_company_reg_doc_expiry_survey").id: "company_reg_doc_expiry",
            Q("ks_contact.overseas_auth_person_id_doc_kyc_survey").id: "authorized_person_id_document",
            Q("ks_contact.overseas_auth_person_id_expiry_survey").id:  "authorized_person_id_expiry",
        }
        matrix_q_ids = {
            Q("ks_contact.overseas_matrix_bank_kyc_survey").id:      "bank",
            Q("ks_contact.overseas_matrix_director_kyc_survey").id:  "director",
            Q("ks_contact.overseas_matrix_address_kyc_survey").id:   "address",
        }

        values = {}
        attachments_by_field = {}
        submitted_email = ''
        fallback_email = (self.email or '').strip()
        processed_matrix_ids = set()

        for line in self.user_input_line_ids:
            q_id = line.question_id.id
            qtype = line.question_id.question_type

            # Extract email for partner lookup (prefer explicitly submitted email answer)
            if email_q and q_id == email_q.id:
                submitted_email = (line.value_char_box or '').strip() or submitted_email
                continue

            field_name = question_map.get(q_id)
            if field_name:
                field = KycModel._fields.get(field_name)
                if qtype in ("char_box", "text_box"):
                    values[field_name] = line.value_char_box
                elif qtype == "date":
                    values[field_name] = line.value_date or False
                elif qtype == "simple_choice":
                    values[field_name] = line.suggested_answer_id.value or line.value_char_box
                elif qtype == "que_sh_many2one":
                    user = self.env['res.users'].search([('name', '=', line.suggested_answer_id.value)], limit=1)
                    values[field_name] = user.id if user else False
                elif qtype == "que_sh_file" and field:
                    self._parse_file_line(line, field, field_name, attachments_by_field, values)
                continue

            matrix_type = matrix_q_ids.get(q_id)
            if matrix_type and q_id not in processed_matrix_ids:
                processed_matrix_ids.add(q_id)
                row_data_map, line_map = self._build_matrix_maps(line.question_id)

                if matrix_type == "bank":
                    values['bank_detail'] = self._extract_matrix_bank_rows(
                        row_data_map, line_map, overseas=True
                    )

                elif matrix_type == "director":
                    values['directors_detail'] = []
                    for row_id, row in row_data_map.items():
                        govt_id_file = row.get('Govt. ID (Passport / Emirates ID / HKID)')
                        govt_id_ml = line_map[row_id].get('Govt. ID (Passport / Emirates ID / HKID)')
                        govt_id_fname = (govt_id_ml.value_ans_sh_file_fname if govt_id_ml else None) or 'govt_id'
                        govt_id_expiry = row.get('Govt. ID Expiry Date') or False
                        values['directors_detail'].append((0, 0, {
                            'designation': row.get('Designation'),
                            'name': row.get('Name'),
                            'contact_no': row.get('Contact Number'),
                            'email': row.get('Email Address'),
                            'govt_id_attachments': [(0, 0, {'name': govt_id_fname, 'type': 'binary', 'datas': govt_id_file})] if govt_id_file else False,
                            'govt_id_expiry': govt_id_expiry,
                        }))

                elif matrix_type == "address":
                    values['address_detail'] = [
                        (0, 0, {
                            'business_street': row.get('Address'),
                            'business_city': row.get('City Name'),
                            'business_pincode': row.get('Postcode'),
                            'business_phone': row.get('Contact Number'),
                            'business_email': row.get('Email'),
                            'business_state_id': self.env['res.country.state'].search(
                                [('name', '=', row.get('State / Emirate / Region'))], limit=1).id or False,
                            'business_country_id': self.env['res.country'].search(
                                [('name', '=', row.get('Country'))], limit=1).id or False,
                        })
                        for row in row_data_map.values()
                    ]

        vendor_email = submitted_email or fallback_email
        self._save_kyc_record(
            values, attachments_by_field, vendor_email, overseas=True, fallback_email=fallback_email
        )
