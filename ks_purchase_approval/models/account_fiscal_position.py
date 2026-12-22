# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.tools import float_compare, unique


class AccountFiscalPosition(models.Model):
    _inherit = 'account.fiscal.position'

    @api.model
    def _get_in_gst_tax_kind_and_rate(self, tax):
        """Return (kind, rate) for Indian GST taxes, or (False, 0.0).

        kind is one of: 'gst_group', 'igst', 'cgst', 'sgst'.
        """
        if not tax:
            return False, 0.0
        if tax.amount_type == 'group' and tax.children_tax_ids:
            child_types = {getattr(c, 'l10n_in_tax_type', False) for c in tax.children_tax_ids}
            if child_types <= {'cgst', 'sgst'} and bool(child_types & {'cgst', 'sgst'}):
                return 'gst_group', sum(c.amount for c in tax.children_tax_ids)
            if child_types == {'igst'}:
                return 'igst', sum(c.amount for c in tax.children_tax_ids)
            return False, 0.0

        t_type = getattr(tax, 'l10n_in_tax_type', False)
        if t_type in ('cgst', 'sgst', 'igst'):
            return t_type, tax.amount
        return False, 0.0

    def _is_in_igst_fpos(self):
        """Return True if this fiscal position maps taxes to IGST (Inter-State / SEZ / Export)."""
        self.ensure_one()
        return any(
            m.tax_dest_id and getattr(m.tax_dest_id, 'l10n_in_tax_type', False) == 'igst'
            for m in self.tax_ids
        )

    def _is_in_intra_fpos(self):
        """Return True if this fiscal position is an Indian Intra-State (CGST+SGST) position."""
        self.ensure_one()
        if not self.country_id or self.country_id.code != 'IN':
            return False
        if self._is_in_igst_fpos():
            return False
        if 'oc' in (self.state_ids.mapped('code') or []):
            return False
        return bool(self.state_ids) or 'intra' in (self.name or '').lower() or 'within' in (self.name or '').lower()

    @api.model
    def _resolve_in_tax_use(self, tax):
        """Return 'purchase' or 'sale' for a tax (inferring from parent group if type_tax_use == 'none')."""
        if tax.type_tax_use in ('purchase', 'sale'):
            return tax.type_tax_use
        parent_group = self.env['account.tax'].sudo().search([
            ('children_tax_ids', 'in', [tax.id]),
            ('type_tax_use', 'in', ('purchase', 'sale')),
        ], limit=1)
        if parent_group:
            return parent_group.type_tax_use
        name = (tax.name or '').strip().upper()
        if name.endswith(' P') or 'PURCHASE' in name:
            return 'purchase'
        if name.endswith(' S') or 'SALE' in name:
            return 'sale'
        return tax.type_tax_use

    @api.model
    def _find_in_gst_tax(self, target_kind, rate, ref_tax, company):
        """Find matching Indian GST tax ('igst' or 'gst_group') of given rate and scope."""
        AccountTax = self.env['account.tax'].sudo()
        company_ids_order = [company.id] + [c.id for c in company.parent_ids if c.id != company.id]
        ref_rc = getattr(ref_tax, 'l10n_in_reverse_charge', False)
        tax_use = self._resolve_in_tax_use(ref_tax)

        domain = AccountTax._check_company_domain(company) + [
            ('type_tax_use', '=', tax_use),
            ('price_include', '=', ref_tax.price_include),
            ('active', '=', True),
        ]
        if target_kind == 'igst':
            domain += [('amount_type', '=', 'percent')]
        else:
            domain += [('amount_type', '=', 'group')]

        candidates = AccountTax.search(domain)
        matched = self.env['account.tax'].sudo()
        for tax in candidates:
            if getattr(tax, 'l10n_in_reverse_charge', False) != ref_rc:
                continue
            kind, t_rate = self._get_in_gst_tax_kind_and_rate(tax)
            if kind == target_kind and float_compare(t_rate, rate, precision_digits=4) == 0:
                matched |= tax

        if not matched:
            return self.env['account.tax']

        for cid in company_ids_order:
            comp_match = matched.filtered(lambda t: t.company_id.id == cid)
            if comp_match:
                return comp_match[0]
        return matched[0]

    def map_tax(self, taxes):
        """Ensure Indian fiscal positions normalize GST <-> IGST bidirectionally without mixing."""
        if not self or len(self) != 1 or not taxes or 'l10n_in_tax_type' not in self.env['account.tax']._fields:
            return super().map_tax(taxes)

        company = (self.company_id or taxes[:1].company_id or self.env.company).sudo()
        is_in_context = (
            (self.country_id and self.country_id.code == 'IN')
            or (company.country_id and company.country_id.code == 'IN')
        )
        if not is_in_context:
            return super().map_tax(taxes)

        is_igst_fp = self._is_in_igst_fpos()
        is_intra_fp = self._is_in_intra_fpos()
        if not (is_igst_fp or is_intra_fp):
            return super().map_tax(taxes)

        tax_map = self.tax_map or {}
        mapped_ids = []

        if is_igst_fp:
            # Pair standalone CGST + SGST taxes on the same line if present
            standalone_cgst = []
            standalone_sgst = []
            other_taxes = []
            for tax in taxes:
                if tax.id in tax_map:
                    mapped_ids.extend(tax_map[tax.id])
                    continue
                kind, rate = self._get_in_gst_tax_kind_and_rate(tax)
                if kind == 'cgst':
                    standalone_cgst.append((tax, rate))
                elif kind == 'sgst':
                    standalone_sgst.append((tax, rate))
                else:
                    other_taxes.append((tax, kind, rate))

            for tax, kind, rate in other_taxes:
                if kind == 'gst_group':
                    igst_tax = self._find_in_gst_tax('igst', rate, tax, company)
                    mapped_ids.append(igst_tax.id if igst_tax else tax.id)
                else:
                    mapped_ids.append(tax.id)

            # Match standalone CGST+SGST pairs into IGST
            used_sgst = set()
            for cgst_tax, c_rate in standalone_cgst:
                paired = False
                for idx, (sgst_tax, s_rate) in enumerate(standalone_sgst):
                    if idx in used_sgst:
                        continue
                    if (
                        sgst_tax.type_tax_use == cgst_tax.type_tax_use
                        and sgst_tax.price_include == cgst_tax.price_include
                        and float_compare(c_rate, s_rate, precision_digits=4) == 0
                    ):
                        igst_tax = self._find_in_gst_tax('igst', c_rate + s_rate, cgst_tax, company)
                        if igst_tax:
                            mapped_ids.append(igst_tax.id)
                            used_sgst.add(idx)
                            paired = True
                            break
                if not paired:
                    mapped_ids.append(cgst_tax.id)
            for idx, (sgst_tax, _s_rate) in enumerate(standalone_sgst):
                if idx not in used_sgst:
                    mapped_ids.append(sgst_tax.id)
        else:
            # Intra-state Indian fiscal position: convert any IGST tax to CGST+SGST group tax
            for tax in taxes:
                kind, rate = self._get_in_gst_tax_kind_and_rate(tax)
                if kind == 'igst':
                    gst_tax = self._find_in_gst_tax('gst_group', rate, tax, company)
                    if gst_tax:
                        mapped_ids.extend(tax_map.get(gst_tax.id, [gst_tax.id]))
                        continue
                mapped_ids.extend(tax_map.get(tax.id, [tax.id]))

        return self.env['account.tax'].browse(unique(mapped_ids))
