# -*- coding: utf-8 -*-

from odoo import models, api, _
from odoo.exceptions import ValidationError


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    @api.constrains('imei', 'imei2')
    def _check_imei_uniqueness(self):
        if len(self) > 1:
            self.fetch([
                'imei', 'imei2', 'product_id', 'lot_id', 'location_id',
                'inventory_quantity_set', 'inventory_quantity', 'quantity', 'company_id',
            ])

        pending_checks = []
        for record in self:
            if not record.imei and not record.imei2:
                continue

            # check if tracking is enabled on product template
            tmpl = record.product_id.product_tmpl_id
            tracking = tmpl.tracking
            is_mobile = getattr(tmpl, 'is_mobile_category_selected', False) or getattr(tmpl, 'is_mobile', False)

            # If tracking is enabled (serial/lot), serial number (lot_id) must be present
            if tracking != 'none' and not record.lot_id.id:
                raise ValidationError(_('Please enter serial number.'))

            if not is_mobile or record.location_id.usage not in ('internal', 'transit'):
                continue

            # If writing off or zeroing out stock in inventory adjustment, do not block
            if getattr(record, 'inventory_quantity_set', False) and record.inventory_quantity <= 0:
                continue
            if record.quantity <= 0 and not getattr(record, 'inventory_quantity_set', False):
                continue

            # Ensure IMEIs are valid
            if record.imei and record.imei2:
                if not record.imei.isdigit() or len(record.imei) != 15:
                    raise ValidationError(
                        f"IMEI number '{record.imei}' must be a 15-digit number for product '{tmpl.name}'")
                if not record.imei2.isdigit() or len(record.imei2) != 15:
                    raise ValidationError(
                        f"IMEI 2 number '{record.imei2}' must be a 15-digit number for product '{tmpl.name}'")

                # check if brand is samsung or oneplus, as these two brands have imei1 and imei2 field's same value
                brand_record = tmpl.brand_id
                brand_name = brand_record.name if brand_record else ''
                is_brand_samsung_or_oneplus = bool(
                    brand_name and brand_name.lower() in ('samsung', 'oneplus')
                )

                if not is_brand_samsung_or_oneplus and (record.imei == record.imei2):
                    raise ValidationError(
                        f"Both IMEI numbers must be different for product '{tmpl.name}'")

                pending_checks.append((record, record.imei))
                pending_checks.append((record, record.imei2))
            elif record.imei:
                pending_checks.append((record, record.imei))

        conflict = self._find_conflicting_imei_quants(pending_checks)
        if conflict:
            _rec, imei_val = conflict
            raise ValidationError(
                _('IMEI number must be unique, the IMEI number(%s) is already used in another stock item.' % imei_val))
