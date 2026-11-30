# -*- coding: utf-8 -*-
"""Upgrade hook for 17.0.1.1.0.

Fills each company's minimum from the sales price. Safe to run again:
companies that already have a minimum recorded are skipped, and the SQL
does not rewrite orders or pricelist lines.
"""


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api
    from odoo.addons.D05_custom.models.price_floor import populate_minimum_prices

    env = api.Environment(cr, SUPERUSER_ID, {})
    populate_minimum_prices(env)
