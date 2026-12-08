# -*- coding: utf-8 -*-
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestSingleValueAttribute(HttpCase):
    """Verify single-value attributes appear selected in configurator and in descriptions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.attr_colour = cls.env['product.attribute'].create({
            'name': 'Test Colour',
            'display_type': 'radio',
            'create_variant': 'always',
        })
        cls.val_mix = cls.env['product.attribute.value'].create({
            'name': 'Mix Colour',
            'attribute_id': cls.attr_colour.id,
        })
        cls.val_blue = cls.env['product.attribute.value'].create({
            'name': 'Blue',
            'attribute_id': cls.attr_colour.id,
        })

        cls.attr_variant = cls.env['product.attribute'].create({
            'name': 'Test Variant',
            'display_type': 'radio',
            'create_variant': 'always',
        })
        cls.val_128 = cls.env['product.attribute.value'].create({
            'name': '128 GB',
            'attribute_id': cls.attr_variant.id,
        })
        cls.val_256 = cls.env['product.attribute.value'].create({
            'name': '256 GB',
            'attribute_id': cls.attr_variant.id,
        })

        cls.attr_box = cls.env['product.attribute'].create({
            'name': 'Test Box Type',
            'display_type': 'radio',
            'create_variant': 'always',
        })
        cls.val_loose = cls.env['product.attribute.value'].create({
            'name': 'Loose',
            'attribute_id': cls.attr_box.id,
        })

        cls.attr_no_variant = cls.env['product.attribute'].create({
            'name': 'Test Seal',
            'display_type': 'radio',
            'create_variant': 'no_variant',
        })
        cls.val_sealed = cls.env['product.attribute.value'].create({
            'name': 'Sealed',
            'attribute_id': cls.attr_no_variant.id,
        })

        cls.template = cls.env['product.template'].create({
            'name': 'Test Phone',
            'attribute_line_ids': [
                (0, 0, {
                    'attribute_id': cls.attr_colour.id,
                    'value_ids': [(6, 0, [cls.val_mix.id, cls.val_blue.id])],
                }),
                (0, 0, {
                    'attribute_id': cls.attr_variant.id,
                    'value_ids': [(6, 0, [cls.val_128.id, cls.val_256.id])],
                }),
                (0, 0, {
                    'attribute_id': cls.attr_box.id,
                    'value_ids': [(6, 0, [cls.val_loose.id])],
                }),
            ],
        })
        cls.variant = cls.template.product_variant_ids.filtered(
            lambda v: cls.val_mix in v.product_template_attribute_value_ids.product_attribute_value_id
            and cls.val_128 in v.product_template_attribute_value_ids.product_attribute_value_id
        )[:1]
        cls.variant.default_code = 'ABC-2079'

        cls.partner = cls.env['res.partner'].create({'name': 'Test Partner'})

    def test_01_combination_name_and_display_name_include_single_value(self):
        combination_name = self.variant.product_template_attribute_value_ids._get_combination_name()
        self.assertEqual(combination_name, 'Mix Colour, 128 GB, Loose')
        self.assertIn('Loose', self.variant.display_name)
        self.assertEqual(
            self.variant.display_name,
            '[ABC-2079] Test Phone (Mix Colour, 128 GB, Loose)',
        )

    def test_02_po_and_so_line_descriptions_include_single_value(self):
        po = self.env['purchase.order'].create({'partner_id': self.partner.id})
        po_line = self.env['purchase.order.line'].new({
            'order_id': po.id,
            'product_id': self.variant.id,
            'product_qty': 1.0,
        })
        po_line.onchange_product_id()
        self.assertIn('Loose', po_line.name)
        self.assertIn('(Mix Colour, 128 GB, Loose)', po_line.name)

        so = self.env['sale.order'].create({'partner_id': self.partner.id})
        so_line = self.env['sale.order.line'].create({
            'order_id': so.id,
            'product_id': self.variant.id,
            'product_uom_qty': 1.0,
        })
        self.assertIn('Loose', so_line.name)
        self.assertIn('(Mix Colour, 128 GB, Loose)', so_line.name)

    def test_03_single_value_no_variant_in_so_description(self):
        tmpl = self.env['product.template'].create({
            'name': 'Test Phone NoVar',
            'attribute_line_ids': [
                (0, 0, {
                    'attribute_id': self.attr_colour.id,
                    'value_ids': [(6, 0, [cls_val.id for cls_val in (self.val_mix, self.val_blue)])],
                }),
                (0, 0, {
                    'attribute_id': self.attr_no_variant.id,
                    'value_ids': [(6, 0, [self.val_sealed.id])],
                }),
            ],
        })
        variant = tmpl.product_variant_ids[:1]
        no_var_ptav = tmpl.attribute_line_ids.filtered(
            lambda l: l.attribute_id == self.attr_no_variant
        ).product_template_value_ids[:1]
        so = self.env['sale.order'].create({'partner_id': self.partner.id})
        so_line = self.env['sale.order.line'].create({
            'order_id': so.id,
            'product_id': variant.id,
            'product_uom_qty': 1.0,
            'product_no_variant_attribute_value_ids': [(6, 0, no_var_ptav.ids)],
        })
        self.assertIn('Test Seal: Sealed', so_line.name)

    def test_04_configurator_get_values_contains_selected_single_value(self):
        self.authenticate('admin', 'admin')
        product_data_res = self.make_jsonrpc_request(
            '/sale/product_configurator/get_values',
            {
                'product_template_id': self.template.id,
                'quantity': 1,
                'currency_id': self.env.company.currency_id.id,
                'so_date': '2026-12-08',
                'ptav_ids': [],
            },
        )
        product_data = product_data_res['products'][0]
        self.assertIn('Loose', product_data['display_name'])
        box_line = next(
            (l for l in product_data['attribute_lines'] if l['attribute']['name'] == 'Test Box Type'),
            None,
        )
        self.assertIsNotNone(box_line)
        self.assertEqual(len(box_line['attribute_values']), 1)
        self.assertEqual(box_line['attribute_values'][0]['name'], 'Loose')
        self.assertEqual(
            box_line['selected_attribute_value_ids'],
            [box_line['attribute_values'][0]['id']],
        )
