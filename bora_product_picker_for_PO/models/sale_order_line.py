# -*- coding: utf-8 -*-
from odoo import models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _get_sale_order_line_multiline_description_variants(self):
        """Also describe single-value no_variant attributes selected in configurator."""
        res = super()._get_sale_order_line_multiline_description_variants()
        custom_ptavs = self.product_custom_attribute_value_ids.custom_product_template_attribute_value_id
        single_no_variant_ptavs = self.product_no_variant_attribute_value_ids._origin.filtered(
            lambda ptav: ptav.display_type != 'multi'
            and ptav.attribute_line_id.value_count == 1
            and ptav not in custom_ptavs
        )
        if not single_no_variant_ptavs:
            return res
        if not res:
            res = "\n"
        for ptav in single_no_variant_ptavs:
            res += "\n" + ptav.display_name
        return res
