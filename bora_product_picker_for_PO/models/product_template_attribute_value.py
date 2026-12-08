# -*- coding: utf-8 -*-
from odoo import models


class ProductTemplateAttributeValue(models.Model):
    _inherit = 'product.template.attribute.value'

    def _get_combination_name(self):
        """Include single-value attribute lines in the variant combination name.

        Core Odoo filters out single-value attribute lines via
        ``_filter_single_value_lines()``. Keep them so variant display names
        and order line descriptions reflect single-value attributes too.
        """
        ptavs = self._without_no_variant_attributes().with_prefetch(self._prefetch_ids)
        return ", ".join([ptav.name for ptav in ptavs])
