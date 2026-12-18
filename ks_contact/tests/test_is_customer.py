# -*- coding: utf-8 -*-
from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPartnerIsCustomer(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.country_in = cls.env.ref('base.in')
        cls.partner_mgr_group = cls.env.ref('base.group_partner_manager')
        cls.system_group = cls.env.ref('base.group_system')

        cls.edit_user = cls.env['res.users'].create({
            'name': 'Contact Editor User',
            'login': 'contact_editor_user',
            'email': 'contact_editor@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.partner_mgr_group.id])],
        })
        cls.admin_user = cls.env['res.users'].create({
            'name': 'Contact Admin User',
            'login': 'contact_admin_user',
            'email': 'contact_admin@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.partner_mgr_group.id, cls.system_group.id])],
        })
        cls.readonly_user = cls.env['res.users'].create({
            'name': 'Contact ReadOnly User',
            'login': 'contact_readonly_user',
            'email': 'contact_readonly@example.com',
            'company_id': cls.company.id,
            'company_ids': [(4, cls.company.id)],
            'groups_id': [(6, 0, [cls.env.ref('base.group_user').id])],
        })

    def _create_approved_regular_vendor(self):
        return self.env['res.partner'].create({
            'name': 'Approved Regular Vendor',
            'is_company': True,
            'is_vendor': True,
            'vendor_type': 'regular',
            'is_kyc': True,
            'is_approved': True,
            'approval_status': 'approved',
            'supplier_rank': 1,
            'email': 'approved_regular@example.com',
            'country_id': self.country_in.id,
        })

    def test_01_is_customer_not_readonly_in_form_view(self):
        """is_customer must not have readonly='is_kyc' in the partner form view."""
        for user in (self.edit_user, self.admin_user):
            view = self.env['res.partner'].with_user(user).get_view(view_type='form')
            doc = etree.fromstring(view['arch'])
            nodes = doc.xpath("//field[@name='is_customer']")
            self.assertTrue(nodes, "is_customer field should be present in res.partner form view")
            for node in nodes:
                self.assertFalse(
                    node.get('readonly'),
                    "is_customer should not be forced readonly on the form view",
                )

    def test_02_edit_access_user_and_admin_can_mark_is_customer_and_log_note(self):
        """Users with edit access can mark is_customer=True on approved regular vendors and generate a log note."""
        partner = self._create_approved_regular_vendor()
        self.assertFalse(partner.is_customer)
        self.assertEqual(partner.customer_rank, 0)

        # End user with edit access marks is_customer=True
        partner.with_user(self.edit_user).write({'is_customer': True})
        self.env.flush_all()
        self.env.cr.precommit.run()

        self.assertTrue(partner.is_customer)
        self.assertGreaterEqual(partner.customer_rank, 1)

        note_subtype = self.env.ref('mail.mt_note')
        tracking_msgs = partner.message_ids.filtered(
            lambda m: m.subtype_id == note_subtype
            and any(tv.field_id.name == 'is_customer' for tv in m.tracking_value_ids)
        )
        self.assertTrue(tracking_msgs, "Changing is_customer should create a tracking log note in chatter")

        # Admin user can also toggle is_customer
        partner.with_user(self.admin_user).write({'is_customer': False})
        partner.with_user(self.admin_user).write({'is_customer': True})
        self.assertTrue(partner.is_customer)

    def test_03_user_without_edit_access_cannot_mark_is_customer(self):
        """Users without write access on res.partner cannot modify is_customer."""
        partner = self._create_approved_regular_vendor()
        with self.assertRaises(AccessError):
            partner.with_user(self.readonly_user).write({'is_customer': True})
