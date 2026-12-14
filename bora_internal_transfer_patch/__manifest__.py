# -*- coding: utf-8 -*-
{
    'name': 'Bora Internal Transfer Patch',
    'version': '18.0.1.0.0',
    'summary': 'Internal transfer issue fixes patch for inter-company lot sync, PO approval bypass, and quant validations',
    'description': """
        This module provides patch fixes for internal transfer issues:
        - Bypasses purchase order approval workflow for inter-company auto-generated purchase orders.
        - Bidirectional sync of move line lots, serials, IMEIs, and origins between inter-company delivery and receipt pickings.
        - Scopes IMEI and serial uniqueness checks to active company, positive quantities, and internal locations to prevent invalid blockages during transfers.
        - Ensures inter-company warehouse fallback and exposes the Warehouse setting when Generate Purchase Orders is enabled.
        - Copies Incoterm, Incoterm Location, and Payment Terms across inter-company PO/SO transactions.
        - Allows easy uninstallation if patch is no longer required.
    """,
    'author': 'Bora Multicorp',
    'category': 'Inventory/Stock',
    'depends': [
        'base',
        'stock',
        'purchase',
        'sale_management',
        'ks_product_master',
        'ks_purchase_approval',
        'ks_sale_order',
        'sale_purchase_stock_inter_company_rules',
    ],
    'data': [
        'views/res_company_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
