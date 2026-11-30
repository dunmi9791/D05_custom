# -*- coding: utf-8 -*-
{
    'name': "d05_customs",

    'summary': "Short (1 phrase/line) summary of the module's purpose",

    'description': """
Long description of module's purpose
    """,

    'author': "My Company",
    'website': "https://www.yourcompany.com",

    # Categories can be used to filter modules in modules listing
    # Check https://github.com/odoo/odoo/blob/15.0/odoo/addons/base/data/ir_module_category_data.xml
    # for the full list
    'category': 'Uncategorized',
    'version': '17.0.1.3.0',
    'post_init_hook': 'post_init_hook',

    # any module necessary for this one to work correctly
    'depends': ['base', 'sale', 'sale_stock', 'account', 'om_account_accountant', 'stock'],

    # always loaded
    'data': [
        'records/groups.xml',
        'security/central_price_security.xml',
        'security/ir.model.access.csv',
        'security/pricelist_line_security.xml',
        'security/customer_outstanding_security.xml',
        'security/rules.xml',
        'views/customer_view.xml',
        'views/customer_outstanding_views.xml',
        'views/views.xml',
        'views/templates.xml',
        'reports/sale_order_report.xml',
        'reports/paper.xml',
        'views/report_actions.xml',
        'views/sale_order_form_view.xml',
        'views/minimum_price_views.xml',
        'views/pricelist_line_views.xml',

    ],
    'assets': {
            'web.assets_backend': [
                'D05_custom/static/src/css/report_style.css',
            ],
            'web.report_assets_common': [
                'D05_custom/static/src/css/report_style.css',
            ],
        },
    # only loaded in demonstration mode
    'demo': [
        'demo/demo.xml',
    ],
}

