# -*- coding: utf-8 -*-

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestInsurancePartnerLink(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.insurer_tag = cls.env['res.partner.category'].create({'name': 'Insurer'})
        cls.agent_tag = cls.env['res.partner.category'].create({'name': 'Insurance Agent'})
        cls.other_tag = cls.env['res.partner.category'].create({'name': 'Customer'})

        cls.insurer_partner = cls.env['res.partner'].create({
            'name': 'BAJAJ ALLIANZ',
            'is_company': True,
            'phone': '+91 20 6602 6666',
            'email': 'support@bajajallianz.co.in',
            'street': 'GE Plaza, Airport Road',
            'city': 'Pune',
            'zip': '411006',
            'category_id': [(6, 0, [cls.insurer_tag.id])],
        })
        cls.agent_partner = cls.env['res.partner'].create({
            'name': 'Anjali Karnawat',
            'is_company': False,
            'phone': '+91 98765 43210',
            'email': 'anjali@example.com',
            'street': 'MG Road',
            'city': 'Pune',
            'category_id': [(6, 0, [cls.agent_tag.id])],
        })
        cls.other_partner = cls.env['res.partner'].create({
            'name': 'Other Contact',
            'category_id': [(6, 0, [cls.other_tag.id])],
        })

    def test_01_insurer_partner_domain_and_copy(self):
        company = self.env['insurance.company'].create({
            'partner_id': self.insurer_partner.id,
        })
        self.assertEqual(company.name, 'BAJAJ ALLIANZ')
        self.assertEqual(company.phone, '+91 20 6602 6666')
        self.assertEqual(company.email, 'support@bajajallianz.co.in')
        self.assertIn('GE Plaza, Airport Road', company.address)

        # Updating contact syncs to insurance.company
        self.insurer_partner.write({'email': 'claims@bajajallianz.co.in'})
        self.assertEqual(company.email, 'claims@bajajallianz.co.in')

        # Internal link redirects to res.partner
        action = company.get_formview_action()
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertEqual(action['res_id'], self.insurer_partner.id)

    def test_02_agent_partner_domain_and_copy(self):
        agent = self.env['insurance.agent'].create({
            'partner_id': self.agent_partner.id,
        })
        self.assertEqual(agent.name, 'Anjali Karnawat')
        self.assertEqual(agent.phone, '+91 98765 43210')
        self.assertEqual(agent.email, 'anjali@example.com')
        self.assertIn('MG Road', agent.address)

        # Updating contact syncs to insurance.agent
        self.agent_partner.write({'phone': '+91 99999 00000'})
        self.assertEqual(agent.phone, '+91 99999 00000')

        # Internal link redirects to res.partner
        action = agent.get_formview_action()
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertEqual(action['res_id'], self.agent_partner.id)

    def test_03_tag_domains(self):
        company_domain = eval(self.env['insurance.company']._fields['partner_id'].domain)
        agent_domain = eval(self.env['insurance.agent']._fields['partner_id'].domain)

        insurers = self.env['res.partner'].search(company_domain)
        agents = self.env['res.partner'].search(agent_domain)

        self.assertIn(self.insurer_partner, insurers)
        self.assertNotIn(self.agent_partner, insurers)
        self.assertNotIn(self.other_partner, insurers)

        self.assertIn(self.agent_partner, agents)
        self.assertNotIn(self.insurer_partner, agents)
        self.assertNotIn(self.other_partner, agents)
