# -*- coding: utf-8 -*-
from odoo.tools import SQL, sql


EMPTY_BANK_INFO = {
    'ad_code': '',
    'swift_code': '',
    'branch': '',
    'branch_sol_id': '',
    'bank_name': '',
    'acc_number': '',
    'ifsc_code': '',
    'city': '',
}


def extract_bank_info_dict(bank_rec):
    """Extract normalized bank details dict from a res.partner.bank or res.bank record."""
    if not bank_rec:
        return dict(EMPTY_BANK_INFO)
    if bank_rec._name == 'res.partner.bank':
        bank = bank_rec.bank_id
        journal = bank_rec.journal_id[:1] if bank_rec.journal_id else False
        acc_number = bank_rec.acc_number or (getattr(bank, 'bic', None) if bank else None) or ''
    else:
        bank = bank_rec
        journal = False
        acc_number = getattr(bank, 'bic', None) or ''

    return {
        'bank_name': (bank.name if bank else '') or '',
        'acc_number': acc_number,
        'swift_code': (
            (getattr(bank, 'swift_code', None) or getattr(bank, 'bic', None) if bank else None)
            or ''
        ),
        'ad_code': (
            (getattr(bank, 'bank_ad_code', None) if bank else None)
            or (getattr(journal, 'bank_ad_code', None) if journal else None)
            or ''
        ),
        'ifsc_code': (
            (getattr(bank, 'ifsc_code', None) if bank else None)
            or (getattr(journal, 'ifsc_code', None) if journal else None)
            or ''
        ),
        'branch': (
            (getattr(bank, 'branch', None) or getattr(bank, 'branch_sol_id', None) if bank else None)
            or (getattr(journal, 'branch', None) or getattr(journal, 'branch_sol_id', None) if journal else None)
            or ''
        ),
        'branch_sol_id': (
            (getattr(bank, 'branch_sol_id', None) if bank else None)
            or (getattr(journal, 'branch_sol_id', None) if journal else None)
            or ''
        ),
        'city': (getattr(bank, 'city', None) if bank else None) or '',
    }


def migrate_ks_bank_id_to_partner_bank(cr, table_name):
    """Migrate legacy res.bank IDs in ks_bank_id to res.partner.bank before FK update."""
    cr.execute(
        """
        SELECT fk.conname
        FROM pg_constraint AS fk
        JOIN pg_class AS c1 ON fk.conrelid = c1.oid
        JOIN pg_class AS c2 ON fk.confrelid = c2.oid
        JOIN pg_attribute AS a1 ON a1.attrelid = c1.oid AND fk.conkey[1] = a1.attnum
        WHERE fk.contype = 'f'
          AND c1.relname = %s
          AND a1.attname = 'ks_bank_id'
          AND c2.relname = 'res_bank'
        """,
        (table_name,),
    )
    legacy_fks = [row[0] for row in cr.fetchall()]
    if not legacy_fks:
        return
    for conname in legacy_fks:
        sql.drop_constraint(cr, table_name, conname)
    cr.execute(
        SQL(
            """
            UPDATE %s AS tbl
            SET ks_bank_id = (
                SELECT rpb.id
                FROM res_partner_bank AS rpb
                LEFT JOIN res_company AS rc ON rc.id = tbl.company_id
                LEFT JOIN res_bank AS rb ON rb.id = tbl.ks_bank_id
                WHERE rpb.active IS TRUE
                  AND (
                      rpb.bank_id = tbl.ks_bank_id
                      OR (
                          rb.bic IS NOT NULL
                          AND rb.bic != ''
                          AND rpb.sanitized_acc_number = regexp_replace(UPPER(rb.bic), '[^A-Z0-9]', '', 'g')
                      )
                  )
                ORDER BY
                    (rpb.partner_id = rc.partner_id) DESC NULLS LAST,
                    (rpb.company_id = tbl.company_id) DESC NULLS LAST,
                    rpb.id ASC
                LIMIT 1
            )
            WHERE tbl.ks_bank_id IS NOT NULL
            """,
            SQL.identifier(table_name),
        )
    )


_DUBAI_HK_COUNTRY_CODES = ('AE', 'HK')
_DUBAI_HK_COUNTRY_KEYWORDS = ('dubai', 'emirates', 'hong kong', 'hongkong', 'uae')
_DUBAI_HK_LOCALITY_KEYWORDS = ('dubai', 'hong kong', 'hongkong')


def _is_dubai_or_hk_location(country, state, city, extra_code=''):
    """Return True if the given country, state, or city matches Dubai (AE) or Hong Kong (HK)."""
    code = ((country.code if country else '') or extra_code or '').strip().upper()
    if code in _DUBAI_HK_COUNTRY_CODES:
        return True
    if country:
        name = (country.with_context(lang='en_US').name or country.name or '').strip().lower()
        if any(k in name for k in _DUBAI_HK_COUNTRY_KEYWORDS):
            return True
    if state:
        state_name = (state.with_context(lang='en_US').name or state.name or '').strip().lower()
        if any(k in state_name for k in _DUBAI_HK_LOCALITY_KEYWORDS):
            return True
    city_name = (city or '').strip().lower()
    return any(k in city_name for k in _DUBAI_HK_LOCALITY_KEYWORDS)


def is_dubai_or_hk_company(record):
    """Return True if the record's company (or ancestor branch parent) is in Dubai (AE) or Hong Kong (HK)."""
    comp = ((record[:1].company_id if record else False) or record.env.company).sudo()
    visited = set()

    while comp and comp.id not in visited:
        visited.add(comp.id)
        partner = comp.partner_id.sudo() if comp.partner_id else False
        country = comp.country_id or (partner and partner.country_id)
        state = partner.state_id.sudo() if (partner and partner.state_id) else getattr(comp, 'state_id', False)
        city = (partner.city if partner else '') or getattr(comp, 'city', '') or ''
        if _is_dubai_or_hk_location(country, state, city, extra_code=getattr(comp, 'country_code', '')):
            return True

        # Respect an explicit non-Dubai/non-HK country on the branch itself.
        if country:
            return False

        comp = comp.parent_id.sudo() if comp.parent_id else False
    return False


def is_dubai_or_hk_customer(record):
    """Return True if the record's customer/invoice/shipping partner is in Dubai (AE) or Hong Kong (HK)."""
    if not record:
        return False
    rec = record[:1].sudo()
    partners = []
    for attr in ('partner_id', 'partner_invoice_id', 'partner_shipping_id'):
        p = getattr(rec, attr, False)
        if p:
            partners.append(p)
    if rec.partner_id:
        for attr in ('commercial_partner_id', 'parent_id'):
            p = getattr(rec.partner_id, attr, False)
            if p:
                partners.append(p)
    seen = set()
    for partner in partners:
        if partner.id in seen:
            continue
        seen.add(partner.id)
        if _is_dubai_or_hk_location(partner.country_id, partner.state_id, partner.city):
            return True
    return False


def is_export_customer(record):
    """Return True if customer is outside the company country (or non-IN if unset)."""
    cust_country = False
    for partner in (
        getattr(record, 'partner_shipping_id', False),
        record.partner_id,
        record.partner_id.commercial_partner_id if record.partner_id else False,
        record.partner_id.parent_id if record.partner_id else False,
    ):
        if partner and partner.country_id:
            cust_country = partner.country_id
            break

    company = record.company_id or record.env.company
    comp_country = (
        company.country_id
        or (company.partner_id and company.partner_id.country_id)
    ) if company else False

    if cust_country:
        if comp_country:
            return (cust_country.code or '').upper() != (comp_country.code or '').upper()
        return (cust_country.code or '').upper() != 'IN'

    if record.partner_id and (
        getattr(record.partner_id, 'is_overseas', False)
        or (record.partner_id.commercial_partner_id and getattr(record.partner_id.commercial_partner_id, 'is_overseas', False))
    ):
        return True
    return False


def get_available_partner_banks(record):
    """Return res.partner.bank recordset allowed for this record's company and customer."""
    PartnerBank = record.env['res.partner.bank']
    company = record.company_id or record.env.company
    if not company:
        return PartnerBank

    company_partner_ids = list(record.env['res.company'].sudo()._get_company_partner_ids())
    has_partner_company_ids = 'company_ids' in record.env['res.partner']._fields
    own_partner_ids = [company.partner_id.id] if company.partner_id else []

    domain = [
        '|',
        ('partner_id', 'in', own_partner_ids),
        ('journal_id.company_id', '=', company.id),
    ]
    parent_company = company.sudo().parent_id
    if parent_company and parent_company.partner_id:
        domain = [
            '|',
            '&',
            ('partner_id', '=', parent_company.partner_id.id),
            ('company_id', 'in', [False, company.id]),
            *domain,
        ]

    is_dubai_hk = (
        record.is_dubai_or_hk_customer()
        if hasattr(record, 'is_dubai_or_hk_customer')
        else False
    )
    if is_dubai_hk or is_export_customer(record):
        company_scope_domain = [('company_id', '=', company.id)]
        if has_partner_company_ids:
            company_scope_domain = [
                '|',
                ('company_id', '=', company.id),
                '&',
                ('partner_id', 'in', company_partner_ids),
                ('partner_id.company_ids', 'in', [company.id]),
            ]
        export_branch = [
            '&',
            *company_scope_domain,
            '|',
            ('partner_id', 'in', company_partner_ids),
            ('partner_id.supplier_rank', '=', 0),
        ]
        domain = ['|', *domain, *export_branch]

    return PartnerBank.search(domain)
