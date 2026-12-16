# -*- coding: utf-8 -*-
{
    'name': "Vendor KYC",

    'summary': "Custom Contact",
    'category': 'Uncategorized',
    'version': '0.1',
    'license': 'LGPL-3',
    # any module necessary for this one to work correctly
    'depends': ['l10n_in','base', 'contacts', 'account', 'accountant', 'purchase', 'sale', 'sale_management', 'survey', 'case_sensitive_widget', 'sh_survey_matrix_adv','base_multi_company', 'ks_contact_access_rights','ks_sale_order'],
    # always loaded
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'security/kyc_approval_rules.xml',
        'data/master_data.xml',
        'data/mail_template_data.xml',
        'data/kyc_expiry_request_cron.xml',
        'data/kyc_expired_action_required_mail_template.xml',
        'data/vendor_kyc_data.xml',
        'data/overseas_kyc_data.xml',
        'wizard/vendor_kyc_views.xml',
        'wizard/approve_request_views.xml',
        'wizard/reject_request_views.xml',
        'wizard/partner_approval_user_picker_wizard.xml',
        'wizard/partner_approve_request_views.xml',
        'wizard/partner_reject_request_views.xml',
        'wizard/re_kyc_request_views.xml',
        'wizard/rekyc_reject_views.xml',
        'wizard/survey_invite_inherit.xml',
        'wizard/vendor_kyc_approval_users_picker_wizard.xml',
        'wizard/vendor_suspended_by_admin_wizard.xml',
        'views/stock_picking_view.xml',
        'views/vendor_approval_res_config.xml',
        'views/custom_partner.xml',
        'views/master_view.xml',
        'views/survey_views.xml',
        'views/vendor_approval_views.xml',
        'views/survey_templates.xml',
        'views/contacts_field_changes.xml',
        'views/res_partner_bank_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ks_contact/static/src/css/kyc_form.css',
            'ks_contact/static/src/js/partner_bank_popup.js',
        ],
        'survey.survey_assets': [
            'ks_contact/static/src/js/survey_file_prefill.js',
        ],
    },

}
